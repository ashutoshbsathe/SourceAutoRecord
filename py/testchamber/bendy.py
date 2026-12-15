"""Stateful Bendy actor, exceptions, monotonic ledger, and obs_ckpt."""

import io
import re
from collections.abc import Iterable
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from typing import NoReturn

import numpy as np
from p2harness import harness_pb2
from PIL import Image

from .world import Beam
from .world import Bridge
from .world import Entity
from .world import EntityCollection
from .world import Funnel
from .world import Panel
from .world import PanelCollection
from .world import PhysicsConstants
from .world import PlayerView
from .world import Portal
from .world import PortalsView
from .world import RaycastHit
from .world import WorldSnapshot
from .world import WorldView
from .world import semantic_diff

MAX_FRAMES_PER_TURN = 6
MAX_CKPTS_PER_TURN = 24
MAX_CKPT_TEXT_BYTES = 16_384

_VALID_TAG_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')

_MOVE_DIR_MAP = {
    'forward': harness_pb2.FORWARD,
    'back': harness_pb2.BACK,
    'backward': harness_pb2.BACK,
    'left': harness_pb2.LEFT,
    'right': harness_pb2.RIGHT,
}

_MOVE_STOP_MAP: dict[str | None, int] = {
    None: harness_pb2.MOVE_STOP_NONE,
    'airborne': harness_pb2.MOVE_STOP_AIRBORNE,
    'edge_jump': harness_pb2.MOVE_STOP_EDGE_JUMP,
    'landed': harness_pb2.MOVE_STOP_LANDED,
}

_PORTAL_COLOR_MAP = {
    'blue': harness_pb2.BLUE,
    'orange': harness_pb2.ORANGE,
}

_OBS_MODE_MAP = {
    'global': harness_pb2.OBS_GLOBAL,
    'egocentric': harness_pb2.OBS_EGOCENTRIC,
}


class ActionError(Exception):
    """Catchable mechanical failure returned by an engine motor primitive."""

    def __init__(
        self,
        code: str,
        detail: str = '',
        result: harness_pb2.MacroResult | None = None,
    ):
        """Store failure code, detail string, and optional MacroResult proto."""
        self.code = code
        self.detail = detail
        self.result = result
        msg = f'{code}: {detail}' if detail else code
        super().__init__(msg)


class _HarnessAbort(BaseException):
    """Uncatchable terminal stop signal (SOLVED, DIED, BUDGET_EXHAUSTED, GIVE_UP)."""

    def __init__(self, stop_reason: str, detail: str = ''):
        """Store terminal stop_reason and detail string."""
        self.stop_reason = stop_reason
        self.detail = detail
        msg = f'{stop_reason}: {detail}' if detail else stop_reason
        super().__init__(msg)


class _TurnStop(BaseException):
    """Uncatchable non-terminal turn halt (e.g. DIED_ROLLBACK)."""

    def __init__(self, stop_reason: str, detail: str = ''):
        """Store non-terminal stop_reason and detail string."""
        self.stop_reason = stop_reason
        self.detail = detail
        msg = f'{stop_reason}: {detail}' if detail else stop_reason
        super().__init__(msg)


@dataclass
class Ledger:
    """Monotonic episode accounting unaffected by savestate rollbacks."""

    total_actions: int = 0
    total_ticks: int = 0
    rollbacks_used: int = 0
    max_rollbacks: int = 5
    total_turns: int = 0
    max_actions: int | None = None
    max_ticks: int | None = None

    def copy(self) -> 'Ledger':
        """Return an independent snapshot of current ledger values."""
        return Ledger(
            total_actions=self.total_actions,
            total_ticks=self.total_ticks,
            rollbacks_used=self.rollbacks_used,
            max_rollbacks=self.max_rollbacks,
            total_turns=self.total_turns,
            max_actions=self.max_actions,
            max_ticks=self.max_ticks,
        )


@dataclass(frozen=True)
class ActionRecord:
    """One recorded action or sensing call in a turn trace."""

    method: str
    args: str
    ok: bool
    code: str
    detail: str
    ticks: int


@dataclass(frozen=True)
class ObsCkpt:
    """One Python-side observation checkpoint captured during a turn."""

    label: str
    tick: int
    text: str
    frame_png: bytes | None = None


def _vec3_pb(pt: np.ndarray | Sequence[float]) -> harness_pb2.Vector3:
    """Convert a 3-element coordinate sequence into a protobuf Vector3."""
    arr = np.asarray(pt, dtype=np.float32).reshape(-1)
    if arr.size != 3:
        raise ValueError(f'expected 3D vector, got shape {np.asarray(pt).shape}')
    return harness_pb2.Vector3(x=float(arr[0]), y=float(arr[1]), z=float(arr[2]))


def _portal_color(color: str | int) -> int:
    """Normalize portal color name or enum to harness_pb2.PortalColor."""
    if isinstance(color, str):
        key = color.strip().lower()
        if key in _PORTAL_COLOR_MAP:
            return _PORTAL_COLOR_MAP[key]
        raise ValueError(f'invalid portal color {color!r}; expected blue or orange')
    if isinstance(color, int) and not isinstance(color, bool):
        if color in (harness_pb2.BLUE, harness_pb2.ORANGE):
            return color
    raise ValueError(f'invalid portal color {color!r}')


def _move_dir(direction: str | int) -> int:
    """Normalize move direction string or enum to harness_pb2.MoveDir."""
    if isinstance(direction, str):
        key = direction.strip().lower()
        if key in _MOVE_DIR_MAP:
            return _MOVE_DIR_MAP[key]
        raise ValueError(
            f'invalid move dir {direction!r}; expected forward|back|left|right'
        )
    if isinstance(direction, int) and not isinstance(direction, bool):
        if direction in (
            harness_pb2.FORWARD,
            harness_pb2.BACK,
            harness_pb2.LEFT,
            harness_pb2.RIGHT,
        ):
            return direction
    raise ValueError(f'invalid move dir {direction!r}')


def _move_stop(stop_on: str | int | None) -> int:
    """Normalize move stop_on mode string or enum to harness_pb2.MoveStop."""
    if stop_on is None:
        return harness_pb2.MOVE_STOP_NONE
    if isinstance(stop_on, str):
        key = stop_on.strip().lower()
        if key in _MOVE_STOP_MAP:
            return _MOVE_STOP_MAP[key]
        raise ValueError(
            f'invalid stop_on {stop_on!r}; expected None|airborne|edge_jump|landed'
        )
    if isinstance(stop_on, int) and not isinstance(stop_on, bool):
        if stop_on in (
            harness_pb2.MOVE_STOP_NONE,
            harness_pb2.MOVE_STOP_AIRBORNE,
            harness_pb2.MOVE_STOP_EDGE_JUMP,
            harness_pb2.MOVE_STOP_LANDED,
        ):
            return stop_on
    raise ValueError(f'invalid stop_on {stop_on!r}')


def _obs_mode(mode: str | int) -> int:
    """Normalize observation mode string or enum to harness_pb2.ObsMode."""
    if isinstance(mode, str):
        key = mode.strip().lower()
        if key in _OBS_MODE_MAP:
            return _OBS_MODE_MAP[key]
        raise ValueError(f'invalid obs_mode {mode!r}; expected global or egocentric')
    if isinstance(mode, int) and not isinstance(mode, bool):
        if mode in (harness_pb2.OBS_GLOBAL, harness_pb2.OBS_EGOCENTRIC):
            return mode
    raise ValueError(f'invalid obs_mode {mode!r}')


def _resolve_mark(target: Entity | int) -> int:
    """Extract an integer entity mark from an Entity or int."""
    if isinstance(target, Entity):
        return target.mark
    if isinstance(target, (int, np.integer)) and not isinstance(target, bool):
        mark = int(target)
        if mark > 0:
            return mark
    raise ValueError(f'expected Entity or positive mark int, got {target!r}')


def _validate_tag(tag: str) -> str:
    """Validate savestate tag against path traversal and illegal characters."""
    if not isinstance(tag, str) or not _VALID_TAG_RE.match(tag):
        raise ValueError(
            f'invalid savestate tag {tag!r}; expected 1-64 chars in [A-Za-z0-9_-]'
        )
    return tag


def _result_code_name(code: int) -> str:
    """Map a ResultCode enum value to its string name."""
    try:
        return harness_pb2.ResultCode.Name(code)
    except ValueError:
        return f'UNKNOWN_{code}'


def _encode_png(rgb: np.ndarray) -> bytes:
    """Encode an (H, W, 3) uint8 RGB array into PNG bytes via Pillow."""
    buf = io.BytesIO()
    Image.fromarray(np.asarray(rgb, dtype=np.uint8), mode='RGB').save(buf, format='PNG')
    return buf.getvalue()


def _truncate_utf8(text: str, max_bytes: int) -> str:
    """Truncate text so its UTF-8 encoding does not exceed max_bytes."""
    if max_bytes <= 0:
        return ''
    encoded = text.encode('utf-8')
    if len(encoded) <= max_bytes:
        return text
    suffix = b'...(truncated)'
    if max_bytes <= len(suffix):
        return encoded[:max_bytes].decode('utf-8', errors='ignore')
    trimmed = encoded[: max_bytes - len(suffix)].decode('utf-8', errors='ignore')
    return trimmed + suffix.decode('ascii')


def _fmt_vec(v: np.ndarray) -> str:
    """Format a 3D vector concisely."""
    return f'({v[0]:.1f},{v[1]:.1f},{v[2]:.1f})'


_AIRLOCK_WORLDPORTAL_JUMP = 1000.0
_AIRLOCK_MAX_APPROACH_ITERS = 10
_AIRLOCK_APPROACH_WALK_TICKS = 40
_AIRLOCK_APPROACH_WAIT_TICKS = 20
_AIRLOCK_VESTIBULE_TRIGGER_TICKS = 45
_AIRLOCK_DOOR_OPEN_WAIT_TICKS = 130
_AIRLOCK_CHAMBER_WALK_TICKS = 140
_AIRLOCK_SETTLE_TICKS = 35


class Bendy:
    """Stateful Python SDK actor wrapping the Portal 2 gRPC harness."""

    def __init__(
        self,
        transport: Any,
        *,
        save_dir: str | Path | None = None,
        max_rollbacks: int = 5,
        max_actions: int | None = None,
        max_ticks: int | None = None,
        allow_give_up: bool = False,
        physics: PhysicsConstants | None = None,
        off_map_dist: float = 2500.0,
    ):
        """Bind Bendy to a P2Harness (or duck-typed mock transport)."""
        self._transport = transport
        self._save_dir = str(save_dir) if save_dir is not None else None
        self._allow_give_up = bool(allow_give_up)
        self._world = WorldView(off_map_dist=off_map_dist)
        self._physics = physics or PhysicsConstants()
        self._handshaken = physics is not None
        self._ledger = Ledger(
            max_rollbacks=max_rollbacks,
            max_actions=max_actions,
            max_ticks=max_ticks,
        )
        self._episode_map = ''

        self._action_seq = 0
        self._last_server_tick = -1
        self._terminal_abort: _HarnessAbort | None = None
        self._turn_stop: _TurnStop | None = None
        self._last_save_tag: str | None = None

        self._turn_start_snapshot: WorldSnapshot | None = None
        self._last_diff_snapshot: WorldSnapshot | None = None
        self._turn_trace: list[ActionRecord] = []
        self._turn_ckpts: list[ObsCkpt] = []
        self._turn_frames = 0
        self._turn_ckpt_bytes = 0
        self._turn_loads = 0
        self._turn_max_loads: int | None = None
        self._turn_max_actions: int | None = None
        self._last_frame_action_seq = -1
        self._last_frame_png: bytes | None = None

    def _require_world(self) -> WorldSnapshot:
        """Return the latest WorldSnapshot or raise if not yet synchronized."""
        snap = self._world.snapshot
        if snap is None:
            raise RuntimeError(
                'world state not initialized; call start_episode() or sync() first'
            )
        return snap

    @property
    def world(self) -> WorldSnapshot:
        """Current immutable WorldSnapshot."""
        return self._require_world()

    @property
    def me(self) -> PlayerView:
        """Current PlayerView snapshot."""
        return self._require_world().me

    @property
    def entities(self) -> EntityCollection:
        """Current marked EntityCollection."""
        return self._require_world().entities

    @property
    def panels(self) -> PanelCollection:
        """Current portalable PanelCollection."""
        return self._require_world().panels

    @property
    def portals(self) -> PortalsView:
        """Current blue and orange portal snapshots."""
        return self._require_world().portals

    @property
    def beams(self) -> list[Beam]:
        """Current list of active laser beams."""
        return list(self._require_world().beams)

    @property
    def funnels(self) -> list[Funnel]:
        """Current list of active excursion funnel segments."""
        return list(self._require_world().funnels)

    @property
    def bridges(self) -> list[Bridge]:
        """Current list of active hard light bridge quads."""
        return list(self._require_world().bridges)

    @property
    def physics(self) -> PhysicsConstants:
        """Engine physics constants."""
        return self._physics

    @property
    def tick(self) -> int:
        """Current server tick."""
        return self._require_world().tick

    @property
    def solved(self) -> bool:
        """Whether the chamber exit signal has latched."""
        return self._require_world().solved

    @property
    def ledger(self) -> Ledger:
        """Monotonic episode ledger."""
        return self._ledger

    @property
    def save_dir(self) -> str | None:
        """Configured savestate directory, or None if disabled."""
        return self._save_dir

    @property
    def allow_give_up(self) -> bool:
        """Whether bendy.give_up() terminates the episode or raises ActionError."""
        return self._allow_give_up

    def _ensure_handshake(self) -> None:
        """Fetch handshake physics constants once from the transport."""
        if self._handshaken:
            return
        resp = self._transport.handshake()
        if resp is not None:
            pb_phys = resp.physics if resp.HasField('physics') else None
            self._physics = PhysicsConstants.from_proto(pb_phys)
            if not self._episode_map and resp.map_name:
                self._episode_map = resp.map_name
        self._handshaken = True

    def _ingest(self, state: harness_pb2.GameState) -> WorldSnapshot:
        """Merge a GameState proto into the running WorldView."""
        return self._world.observe(state, self._physics)

    def _step_setup_ticks(
        self,
        ticks: int,
        *,
        forward: bool = False,
        left: bool = False,
        right: bool = False,
        copy_pixels: bool = False,
    ) -> WorldSnapshot:
        """Advance raw engine ticks in small chunks without billing the ledger."""
        remaining = max(1, int(ticks))
        snap: WorldSnapshot | None = None
        while remaining > 0:
            chunk = min(50, remaining)
            remaining -= chunk
            msg = harness_pb2.AgentMessage(
                action=harness_pb2.ActionRequest(
                    num_ticks=chunk,
                    key_forward=forward,
                    key_left=left,
                    key_right=right,
                ),
                copy_pixels_to_shm=copy_pixels and remaining == 0,
            )
            env = self._transport.step_agent_loop(msg)
            if not env.success:
                raise RuntimeError(env.error_message or 'setup tick step failed')
            snap = self._ingest(env.state)
        assert snap is not None
        return snap

    def _step_setup_goto(self, target: np.ndarray) -> WorldSnapshot:
        """Run an unbilled GoToCmd during pre-episode chamber entry."""
        req = harness_pb2.MacroRequest(
            goto=harness_pb2.GoToCmd(target=_vec3_pb(target), reaim_on_stop=False)
        )
        _, state = self._transport.step_macro(req, copy_pixels=False)
        return self._ingest(state)

    def _step_setup_look(self, target: np.ndarray) -> WorldSnapshot:
        """Run an unbilled LookCmd during pre-episode chamber entry."""
        req = harness_pb2.MacroRequest(look=harness_pb2.LookCmd(point=_vec3_pb(target)))
        _, state = self._transport.step_macro(req, copy_pixels=False)
        return self._ingest(state)

    def _clear_peti_airlock(
        self, snap: WorldSnapshot, *, copy_pixels: bool = False
    ) -> WorldSnapshot:
        """Walk out of the detached PeTI arrival airlock using pure physics."""
        crossed_portal = False
        for _ in range(_AIRLOCK_MAX_APPROACH_ITERS):
            prev = snap.me.pos.copy()
            snap = self._step_setup_ticks(_AIRLOCK_APPROACH_WALK_TICKS, forward=True)
            if float(np.linalg.norm(snap.me.pos - prev)) > _AIRLOCK_WORLDPORTAL_JUMP:
                crossed_portal = True
                break
            prev_wait = snap.me.pos.copy()
            snap = self._step_setup_ticks(_AIRLOCK_APPROACH_WAIT_TICKS)
            if (
                float(np.linalg.norm(snap.me.pos - prev_wait))
                > _AIRLOCK_WORLDPORTAL_JUMP
            ):
                crossed_portal = True
                break

        if not crossed_portal:
            if copy_pixels:
                return self._ingest(self._transport.observe(copy_pixels=True))
            return snap

        # Cross vestibule trigger to close airlock door and open @entrance_door.
        snap = self._step_setup_ticks(_AIRLOCK_VESTIBULE_TRIGGER_TICKS, forward=True)
        snap = self._step_setup_ticks(_AIRLOCK_DOOR_OPEN_WAIT_TICKS)

        door = snap.entities.by_name('@entrance_door')
        if door is None:
            snap = self._step_setup_ticks(75, forward=True)
            door = snap.entities.by_name('@entrance_door')
        if door is not None:
            yaw_rad = float(np.radians(snap.me.yaw))
            inward = np.array([np.cos(yaw_rad), np.sin(yaw_rad), 0.0], dtype=np.float32)
            if float(np.dot(snap.me.pos[:2] - door.pos[:2], inward[:2])) < 0.0:
                waited_open = False
                for _ in range(3):
                    live_door = snap.entities.get(door.mark, door)
                    if live_door.state.get('open', True):
                        break
                    waited_open = True
                    snap = self._step_setup_ticks(30)
                if waited_open:
                    snap = self._step_setup_ticks(30)
                snap = self._step_setup_goto(door.pos - inward * 64.0)
                aim = np.array(
                    [door.pos[0], door.pos[1], snap.me.eye_pos[2]], dtype=np.float32
                )
                snap = self._step_setup_look(aim)
                dist_xy = float(np.linalg.norm(door.pos[:2] - snap.me.pos[:2]))
                walk_ticks = max(25, min(50, int((dist_xy + 24.0) / 2.6)))
                snap = self._step_setup_ticks(walk_ticks, forward=True)
            snap = self._step_setup_goto(door.pos + inward * 120.0)
        else:
            before_r = snap.me.pos.copy()
            snap = self._step_setup_ticks(55, right=True)
            if float(np.linalg.norm(snap.me.pos - before_r)) < 24.0:
                snap = self._step_setup_ticks(55, left=True)
            snap = self._step_setup_ticks(_AIRLOCK_CHAMBER_WALK_TICKS, forward=True)

        return self._step_setup_ticks(_AIRLOCK_SETTLE_TICKS, copy_pixels=copy_pixels)

    def start_episode(
        self,
        map_name: str = '',
        *,
        obs_mode: str | int = 'global',
        copy_pixels: bool = False,
        auto_save_start: bool = True,
        skip_airlock: bool = True,
    ) -> WorldSnapshot:
        """Reset into a chamber, start AgentLoop, sync state, and auto-save 'start'."""
        self._ensure_handshake()
        mode_val = _obs_mode(obs_mode)
        will_clear = skip_airlock and map_name.startswith('workshop/')
        resp = self._transport.reset(
            map_name=map_name,
            obs_mode=mode_val,
            copy_pixels=copy_pixels and not will_clear,
        )
        if not resp.success:
            raise RuntimeError(resp.error_message or 'reset failed')

        self._transport.start_agent_loop()
        self._world.reset()
        self._terminal_abort = None
        self._turn_stop = None
        self._last_save_tag = None
        self._episode_map = map_name or self._episode_map

        if resp.HasField('initial_state'):
            snap = self._ingest(resp.initial_state)
        else:
            snap = self._ingest(
                self._transport.observe(copy_pixels=copy_pixels and not will_clear)
            )
        if will_clear:
            snap = self._clear_peti_airlock(snap, copy_pixels=copy_pixels)
        self._last_diff_snapshot = snap
        self._last_server_tick = snap.tick

        if auto_save_start and self._save_dir:
            save_resp = self._transport.save_state(self._save_dir, 'start')
            if not save_resp.ok:
                raise RuntimeError(
                    save_resp.error or 'failed to auto-save start checkpoint'
                )
            self._last_save_tag = 'start'
        return snap

    def sync(self, *, copy_pixels: bool = False) -> WorldSnapshot:
        """Handshake if needed and pull a fresh observation without resetting."""
        self._ensure_handshake()
        snap = self._ingest(self._transport.observe(copy_pixels=copy_pixels))
        self._last_server_tick = snap.tick
        if self._last_diff_snapshot is None:
            self._last_diff_snapshot = snap
        return snap

    def begin_turn(
        self,
        *,
        max_loads: int | None = None,
        max_actions: int | None = None,
    ) -> None:
        """Reset per-turn checkpoint, trace, and frame counters."""
        snap = self._world.snapshot
        self._turn_start_snapshot = snap
        self._last_diff_snapshot = snap
        self._turn_trace = []
        self._turn_ckpts = []
        self._turn_frames = 0
        self._turn_ckpt_bytes = 0
        self._turn_loads = 0
        self._turn_max_loads = max_loads
        self._turn_max_actions = max_actions
        self._turn_stop = None
        self._last_frame_action_seq = -1
        self._last_frame_png = None

    def capture_frame_png(self) -> bytes | None:
        """Fetch a frame-synced SHM screenshot and encode it as PNG bytes."""
        state = self._transport.observe(copy_pixels=True)
        self._ingest(state)
        try:
            pixels = self._transport.get_shm_pixels()
        except RuntimeError:
            return None
        if pixels is None:
            return None
        png = _encode_png(pixels)
        self._last_frame_action_seq = self._action_seq
        self._last_frame_png = png
        return png

    @property
    def frame_is_fresh(self) -> bool:
        """True if a PNG frame was captured after the most recent state change."""
        return (
            self._last_frame_png is not None
            and self._last_frame_action_seq == self._action_seq
        )

    @property
    def turn_trace(self) -> tuple[ActionRecord, ...]:
        """Recorded action trace for the current turn."""
        return tuple(self._turn_trace)

    @property
    def turn_ckpts(self) -> tuple[ObsCkpt, ...]:
        """Recorded obs_ckpt entries for the current turn."""
        return tuple(self._turn_ckpts)

    @property
    def terminal_abort(self) -> _HarnessAbort | None:
        """Latched terminal abort signal if one fired."""
        return self._terminal_abort

    @property
    def turn_stop(self) -> _TurnStop | None:
        """Latched non-terminal turn halt signal for the current turn."""
        return self._turn_stop

    def scene_summary(self) -> str:
        """Return a compact textual summary of the current world snapshot."""
        return self._format_scene_summary()

    def _abort(self, stop_reason: str, detail: str = '') -> NoReturn:
        """Record and raise an uncatchable _HarnessAbort."""
        exc = _HarnessAbort(stop_reason, detail)
        self._terminal_abort = exc
        raise exc

    def _guard_abort(self) -> None:
        """Re-raise a latched abort or turn stop before issuing any transport call."""
        if self._terminal_abort is not None:
            raise self._terminal_abort
        if self._turn_stop is not None:
            raise self._turn_stop

    def _check_turn_actions(self) -> None:
        """Halt the turn if the per-turn action cap has been reached."""
        if (
            self._turn_max_actions is not None
            and len(self._turn_trace) >= self._turn_max_actions
        ):
            halt = _TurnStop(
                'TURN_ACTION_LIMIT',
                f'reached {self._turn_max_actions} actions in one turn',
            )
            self._turn_stop = halt
            raise halt

    def _check_budget(self) -> None:
        """Abort if a terminal abort already fired or action/tick budgets ran out."""
        self._guard_abort()
        if (
            self._ledger.max_actions is not None
            and self._ledger.total_actions >= self._ledger.max_actions
        ):
            self._abort(
                'BUDGET_EXHAUSTED',
                f'actions {self._ledger.total_actions}/{self._ledger.max_actions}',
            )
        if (
            self._ledger.max_ticks is not None
            and self._ledger.total_ticks >= self._ledger.max_ticks
        ):
            self._abort(
                'BUDGET_EXHAUSTED',
                f'ticks {self._ledger.total_ticks}/{self._ledger.max_ticks}',
            )

    def _try_death_rollback(self, *, reason: str = 'player died') -> None:
        """Auto-restore the latest checkpoint on death when rollback budget remains."""
        tag = self._last_save_tag
        if (
            not self._save_dir
            or not tag
            or self._ledger.max_rollbacks <= 0
            or self._ledger.rollbacks_used >= self._ledger.max_rollbacks
        ):
            return
        resp = self._transport.load_state(self._save_dir, tag, copy_pixels=False)
        if not resp.ok:
            return
        self._ledger.rollbacks_used += 1
        self._action_seq += 1
        self._world.reset()
        restored = self._ingest(resp.state)
        self._last_server_tick = restored.tick
        if restored.me.health <= 0:
            return
        used = self._ledger.rollbacks_used
        cap = self._ledger.max_rollbacks
        self._turn_trace.append(
            ActionRecord(
                method='auto_rollback',
                args=repr(tag),
                ok=True,
                code='DIED_ROLLBACK',
                detail=f'tick={restored.tick} ({used}/{cap})',
                ticks=0,
            )
        )
        self._check_budget()
        halt = _TurnStop(
            'DIED_ROLLBACK',
            f'{reason}; auto-restored {tag!r} ({used}/{cap})',
        )
        self._turn_stop = halt
        raise halt

    def _check_terminal(self, snap: WorldSnapshot) -> None:
        """Check solved, death, and budget termination conditions in priority order."""
        if snap.solved:
            self._abort('SOLVED', f'exit_signal_mask={snap.exit_signal_mask}')
        reloaded = self._last_server_tick > 0 and snap.tick < self._last_server_tick
        if snap.me.health <= 0 or reloaded:
            reason = (
                'player died'
                if snap.me.health <= 0
                else (
                    f'engine reloaded on death '
                    f'(tick {self._last_server_tick}->{snap.tick})'
                )
            )
            self._try_death_rollback(reason=reason)
            self._abort(
                'DIED',
                'player health reached 0' if snap.me.health <= 0 else reason,
            )
        self._last_server_tick = snap.tick
        self._check_budget()

    def _resolve_point(self, pos_or_obj: Any) -> np.ndarray:
        """Extract a 3D world point from an Entity, Panel, Portal, Beam, or array."""
        if isinstance(pos_or_obj, Entity):
            live = self._world.snapshot
            if live is not None:
                ent = live.entities.get(pos_or_obj.mark, pos_or_obj)
                return ent.pos
            return pos_or_obj.pos
        if isinstance(pos_or_obj, Panel):
            live = self._world.snapshot
            if live is not None:
                panel = live.panels.get(pos_or_obj.id, pos_or_obj)
                return panel.center
            return pos_or_obj.center
        if isinstance(pos_or_obj, Portal):
            return pos_or_obj.center
        if isinstance(pos_or_obj, Beam):
            return pos_or_obj.origin
        if isinstance(pos_or_obj, Funnel):
            return pos_or_obj.at(0.5)
        if isinstance(pos_or_obj, Bridge):
            return pos_or_obj.center
        arr = np.asarray(pos_or_obj, dtype=np.float32).reshape(-1)
        if arr.size != 3:
            raise ValueError(f'expected 3D point or world object, got {pos_or_obj!r}')
        return arr

    def _run_macro(
        self, method: str, args_str: str, req: harness_pb2.MacroRequest
    ) -> harness_pb2.MacroResult:
        """Execute one typed MacroRequest, update state/ledger, and check errors."""
        self._check_budget()
        self._check_turn_actions()
        result, state = self._transport.step_macro(req, copy_pixels=False)
        ticks = max(0, int(result.ticks_elapsed))
        self._ledger.total_actions += 1
        self._ledger.total_ticks += ticks
        self._action_seq += 1

        snap = self._ingest(state)
        code_name = _result_code_name(result.code)
        self._turn_trace.append(
            ActionRecord(
                method=method,
                args=args_str,
                ok=bool(result.ok),
                code=code_name,
                detail=result.detail,
                ticks=ticks,
            )
        )

        self._check_terminal(snap)
        if not result.ok:
            raise ActionError(code_name, result.detail, result)
        return result

    def goto(self, pos: Any, *, reaim_on_stop: bool = False) -> harness_pb2.MacroResult:
        """Navigate on foot to a 3D point (or world object)."""
        pt = self._resolve_point(pos)
        req = harness_pb2.MacroRequest(
            goto=harness_pb2.GoToCmd(
                target=_vec3_pb(pt), reaim_on_stop=bool(reaim_on_stop)
            )
        )
        return self._run_macro('goto', _fmt_vec(pt), req)

    def move(
        self,
        dir: str | int,
        ticks: int,
        *,
        jump: bool = False,
        crouch: bool = False,
        stop_on: str | int | None = None,
    ) -> harness_pb2.MacroResult:
        """Hold a movement direction for a fixed number of ticks or until stop_on."""
        dir_val = _move_dir(dir)
        stop_val = _move_stop(stop_on)
        n_ticks = int(ticks)
        req = harness_pb2.MacroRequest(
            move=harness_pb2.MoveCmd(
                dir=dir_val,
                ticks=n_ticks,
                jump=bool(jump),
                crouch=bool(crouch),
                stop_on=stop_val,
            )
        )
        flags = ''
        if jump:
            flags += ', jump=True'
        if crouch:
            flags += ', crouch=True'
        if stop_on is not None:
            flags += f', stop_on={stop_on!r}'
        return self._run_macro('move', f'{dir!r}, {n_ticks}{flags}', req)

    def look(
        self, yaw: float, pitch: float = 0.0, *, relative: bool = False
    ) -> harness_pb2.MacroResult:
        """Set or offset camera view angles in degrees."""
        req = harness_pb2.MacroRequest(
            look=harness_pb2.LookCmd(
                angles=harness_pb2.LookAngles(
                    yaw=float(yaw), pitch=float(pitch), relative=bool(relative)
                )
            )
        )
        rel = ', relative=True' if relative else ''
        return self._run_macro('look', f'yaw={yaw:.1f}, pitch={pitch:.1f}{rel}', req)

    def look_at(self, pos_or_obj: Any) -> harness_pb2.MacroResult:
        """Aim the camera directly at a 3D world point or object."""
        pt = self._resolve_point(pos_or_obj)
        req = harness_pb2.MacroRequest(look=harness_pb2.LookCmd(point=_vec3_pb(pt)))
        return self._run_macro('look_at', _fmt_vec(pt), req)

    def wait(self, ticks: int) -> harness_pb2.MacroResult:
        """Advance the frozen world by the requested number of ticks."""
        n_ticks = int(ticks)
        req = harness_pb2.MacroRequest(wait=harness_pb2.WaitCmd(ticks=n_ticks))
        return self._run_macro('wait', str(n_ticks), req)

    def use(self) -> harness_pb2.MacroResult:
        """Pulse raw +use without targeting a specific entity mark."""
        req = harness_pb2.MacroRequest(
            use=harness_pb2.UseCmd(target_mark=0, expect_grab=False)
        )
        return self._run_macro('use', '', req)

    def press(self, target: Entity | int) -> harness_pb2.MacroResult:
        """Aim at and press a target entity within reach."""
        mark = _resolve_mark(target)
        req = harness_pb2.MacroRequest(
            use=harness_pb2.UseCmd(target_mark=mark, expect_grab=False)
        )
        return self._run_macro('press', str(mark), req)

    def grab(self, target: Entity | int) -> harness_pb2.MacroResult:
        """Grab a carryable entity within reach and confirm m_hAttachedObject."""
        mark = _resolve_mark(target)
        req = harness_pb2.MacroRequest(
            use=harness_pb2.UseCmd(target_mark=mark, expect_grab=True)
        )
        return self._run_macro('grab', str(mark), req)

    def place(self, pos: Any, *, yaw: float | None = None) -> harness_pb2.MacroResult:
        """Place the held object cleanly at pos (within reach) with optional yaw."""
        pt = self._resolve_point(pos)
        req = harness_pb2.MacroRequest(
            place=harness_pb2.PlaceCmd(
                pos=_vec3_pb(pt),
                has_yaw=yaw is not None,
                yaw=float(yaw) if yaw is not None else 0.0,
                prop_mark=0,
            )
        )
        yaw_s = f', yaw={yaw:.1f}' if yaw is not None else ''
        return self._run_macro('place', f'{_fmt_vec(pt)}{yaw_s}', req)

    def orient(self, cube: Entity | int, yaw: float) -> harness_pb2.MacroResult:
        """Rotate a nearby seated cube flat in place to an absolute yaw in degrees."""
        mark = _resolve_mark(cube)
        req = harness_pb2.MacroRequest(
            place=harness_pb2.PlaceCmd(has_yaw=True, yaw=float(yaw), prop_mark=mark)
        )
        return self._run_macro('orient', f'{mark}, yaw={yaw:.1f}', req)

    def shoot(self, color: str | int, pos: Any) -> harness_pb2.MacroResult:
        """Fire a blue or orange portal aimed at a 3D world point."""
        color_val = _portal_color(color)
        pt = self._resolve_point(pos)
        req = harness_pb2.MacroRequest(
            shoot=harness_pb2.ShootPortalCmd(color=color_val, target=_vec3_pb(pt))
        )
        return self._run_macro('shoot', f'{color!r}, {_fmt_vec(pt)}', req)

    def traverse(
        self,
        color: str | int,
        *,
        jump: bool = False,
        drop: Entity | int | None = None,
    ) -> harness_pb2.MacroResult:
        """Pass through, jump into, or drop a held object into a linked portal."""
        color_val = _portal_color(color)
        drop_mark = 0 if drop is None else _resolve_mark(drop)
        req = harness_pb2.MacroRequest(
            traverse=harness_pb2.TraverseCmd(
                color=color_val, jump=bool(jump), drop_mark=drop_mark
            )
        )
        extra = ''
        if jump:
            extra += ', jump=True'
        if drop_mark:
            extra += f', drop={drop_mark}'
        return self._run_macro('traverse', f'{color!r}{extra}', req)

    def raycast(
        self,
        yaw: float,
        pitch: float,
        *,
        ignore_transparent: bool = False,
    ) -> RaycastHit:
        """Cast a camera-FOV-gated ray along (yaw, pitch) without advancing ticks."""
        self._guard_abort()
        self._check_turn_actions()
        resp = self._transport.raycast(
            float(yaw), float(pitch), ignore_transparent=bool(ignore_transparent)
        )
        hit = RaycastHit.from_proto(resp)
        detail = (
            'out_of_fov'
            if hit.out_of_fov
            else (
                f'dist={hit.dist:.1f} surface={hit.surface} portalable={hit.portalable}'
                if hit.hit
                else 'miss'
            )
        )
        ign = ', ignore_transparent=True' if ignore_transparent else ''
        self._turn_trace.append(
            ActionRecord(
                method='raycast',
                args=f'yaw={yaw:.1f}, pitch={pitch:.1f}{ign}',
                ok=not hit.out_of_fov,
                code='OUT_OF_FOV' if hit.out_of_fov else 'OK',
                detail=detail,
                ticks=0,
            )
        )
        return hit

    def save(self, tag: str) -> str:
        """Save an atomic .p2sav checkpoint under save_dir."""
        self._guard_abort()
        self._check_turn_actions()
        clean_tag = _validate_tag(tag)
        if not self._save_dir:
            raise ActionError('NO_SAVE_DIR', 'savestates are not configured')
        resp = self._transport.save_state(self._save_dir, clean_tag)
        self._turn_trace.append(
            ActionRecord(
                method='save',
                args=repr(clean_tag),
                ok=bool(resp.ok),
                code='OK' if resp.ok else 'SAVE_FAILED',
                detail=resp.path if resp.ok else resp.error,
                ticks=0,
            )
        )
        if not resp.ok:
            raise ActionError('SAVE_FAILED', resp.error)
        self._last_save_tag = clean_tag
        return resp.path

    def load(self, tag: str) -> WorldSnapshot:
        """Restore a .p2sav checkpoint, enforcing rollback and per-script caps."""
        self._check_budget()
        self._check_turn_actions()
        clean_tag = _validate_tag(tag)
        if not self._save_dir:
            raise ActionError('NO_SAVE_DIR', 'savestates are not configured')
        if self._ledger.max_rollbacks <= 0:
            raise ActionError(
                'ROLLBACK_DISABLED', 'rollbacks disabled (max_rollbacks=0)'
            )
        if self._ledger.rollbacks_used >= self._ledger.max_rollbacks:
            raise ActionError(
                'ROLLBACK_LIMIT',
                f'rollback budget exhausted '
                f'({self._ledger.rollbacks_used}/{self._ledger.max_rollbacks})',
            )
        if (
            self._turn_max_loads is not None
            and self._turn_loads >= self._turn_max_loads
        ):
            raise ActionError(
                'LOAD_LIMIT_PER_SCRIPT',
                f'at most {self._turn_max_loads} load() allowed per script',
            )

        resp = self._transport.load_state(self._save_dir, clean_tag, copy_pixels=False)
        if not resp.ok:
            self._turn_trace.append(
                ActionRecord(
                    method='load',
                    args=repr(clean_tag),
                    ok=False,
                    code='LOAD_FAILED',
                    detail=resp.error,
                    ticks=0,
                )
            )
            raise ActionError('LOAD_FAILED', resp.error)

        self._ledger.rollbacks_used += 1
        self._turn_loads += 1
        self._action_seq += 1
        self._last_save_tag = clean_tag
        self._world.reset()
        snap = self._ingest(resp.state)
        self._last_server_tick = snap.tick
        self._turn_trace.append(
            ActionRecord(
                method='load',
                args=repr(clean_tag),
                ok=True,
                code='OK',
                detail=f'tick={snap.tick}',
                ticks=0,
            )
        )
        self._check_terminal(snap)
        return snap

    def step_raw(
        self,
        num_ticks: int = 1,
        *,
        forward: bool = False,
        backward: bool = False,
        left: bool = False,
        right: bool = False,
        use: bool = False,
        jump: bool = False,
        crouch: bool = False,
        zoom_in: bool = False,
        zoom_out: bool = False,
        portal_primary: bool = False,
        portal_secondary: bool = False,
        mouse_dx: float = 0.0,
        mouse_dy: float = 0.0,
        copy_pixels: bool = False,
    ) -> WorldSnapshot:
        """Send a raw ActionRequest escape-hatch tick bundle via AgentLoop."""
        self._check_budget()
        self._check_turn_actions()
        n_ticks = max(1, int(num_ticks))
        action = harness_pb2.ActionRequest(
            num_ticks=n_ticks,
            key_forward=bool(forward),
            key_backward=bool(backward),
            key_left=bool(left),
            key_right=bool(right),
            key_use=bool(use),
            key_jump=bool(jump),
            key_crouch=bool(crouch),
            key_zoomin=bool(zoom_in),
            key_zoomout=bool(zoom_out),
            portal_primary=bool(portal_primary),
            portal_secondary=bool(portal_secondary),
            mouse_dx=float(mouse_dx),
            mouse_dy=float(mouse_dy),
        )
        msg = harness_pb2.AgentMessage(
            action=action, copy_pixels_to_shm=bool(copy_pixels)
        )
        env = self._transport.step_agent_loop(msg)
        self._ledger.total_actions += 1
        self._ledger.total_ticks += n_ticks
        self._action_seq += 1

        snap = self._ingest(env.state)
        self._turn_trace.append(
            ActionRecord(
                method='step_raw',
                args=f'num_ticks={n_ticks}',
                ok=bool(env.success),
                code='OK' if env.success else 'RAW_ACTION_FAILED',
                detail=env.error_message,
                ticks=n_ticks,
            )
        )
        self._check_terminal(snap)
        if not env.success:
            raise ActionError('RAW_ACTION_FAILED', env.error_message)
        return snap

    def give_up(self, reason: str = '') -> NoReturn:
        """Terminate the episode voluntarily when stuck with no path forward."""
        if not self._allow_give_up:
            detail = (
                'this benchmark chamber is verified solvable; '
                'keep exploring or load() a checkpoint'
            )
            self._turn_trace.append(
                ActionRecord(
                    method='give_up',
                    args=repr(reason),
                    ok=False,
                    code='GIVE_UP_DISABLED',
                    detail=detail,
                    ticks=0,
                )
            )
            raise ActionError('GIVE_UP_DISABLED', detail)
        self._turn_trace.append(
            ActionRecord(
                method='give_up',
                args=repr(reason),
                ok=True,
                code='GIVE_UP',
                detail=reason,
                ticks=0,
            )
        )
        self._abort('GIVE_UP', reason)

    def _format_entity(self, ent: Entity) -> str:
        """Format an entity using its freshest live state if available."""
        live = self.entities.get(ent.mark, ent)
        tag = f' "{live.name}"' if live.name else ''
        return (
            f'[{live.mark}] {live.cls}{tag} pos={_fmt_vec(live.pos)} '
            f'vis={live.visible} seen={live.seen} state={live.state}'
        )

    def _format_panel(self, panel: Panel) -> str:
        """Format a panel using its freshest live state if available."""
        live = self.panels.get(panel.id, panel)
        return (
            f'S{live.id} {live.kind} center={_fmt_vec(live.center)} '
            f'n={_fmt_vec(live.normal)} vis={live.visible} seen={live.seen}'
        )

    def _format_beam(self, beam: Beam) -> str:
        """Format a beam using its freshest live state if available."""
        live = next(
            (
                b
                for b in self.world.beams
                if b.emitter_mark == beam.emitter_mark and b.segment == beam.segment
            ),
            beam,
        )
        src = f' src={live.source}' if live.segment > 0 else ''
        return (
            f'beam[{live.emitter_mark}]{src} origin={_fmt_vec(live.origin)} '
            f'fwd={_fmt_vec(live.forward)} end={_fmt_vec(live.endpoint)} '
            f'len={live.length:.1f}u vis={live.visible}'
        )

    def _format_funnel(self, funnel: Funnel) -> str:
        """Format an excursion funnel segment using its freshest live state."""
        live = next(
            (
                f
                for f in self.world.funnels
                if f.emitter_mark == funnel.emitter_mark and f.segment == funnel.segment
            ),
            funnel,
        )
        return (
            f'funnel[{live.emitter_mark}.{live.segment}] src={live.source} '
            f'origin={_fmt_vec(live.origin)} end={_fmt_vec(live.endpoint)} '
            f'speed={live.speed:.0f} len={live.length:.1f}u vis={live.visible}'
        )

    def _format_bridge(self, bridge: Bridge) -> str:
        """Format a hard light bridge quad using its freshest live state."""
        live = next(
            (
                br
                for br in self.world.bridges
                if br.emitter_mark == bridge.emitter_mark
                and br.segment == bridge.segment
            ),
            bridge,
        )
        return (
            f'bridge[{live.emitter_mark}.{live.segment}] {live.kind} '
            f'src={live.source} center={_fmt_vec(live.center)} '
            f'n={_fmt_vec(live.normal)} vis={live.visible}'
        )

    def _format_portals(self) -> str:
        """Format blue and orange portal slots."""
        parts = []
        for color in ('blue', 'orange'):
            p = self.portals[color]
            if not p.active:
                parts.append(f'portal.{color}: inactive')
            else:
                parts.append(
                    f'portal.{color}: center={_fmt_vec(p.center)} '
                    f'n={_fmt_vec(p.normal)} linked={p.linked} '
                    f'M={"yes" if p.M is not None else "no"}'
                )
        return '\n'.join(parts)

    def _format_beams(self) -> str:
        """Format all active laser beams."""
        if not self.world.beams:
            return 'beams: none'
        return '\n'.join(self._format_beam(b) for b in self.world.beams)

    def _format_funnels(self) -> str:
        """Format all active excursion funnel segments."""
        if not self.world.funnels:
            return 'funnels: none'
        return '\n'.join(self._format_funnel(f) for f in self.world.funnels)

    def _format_bridges(self) -> str:
        """Format all active hard light bridge quads."""
        if not self.world.bridges:
            return 'bridges: none'
        return '\n'.join(self._format_bridge(br) for br in self.world.bridges)

    def _format_pose_line(self) -> str:
        """Build a 1-line player pose/status header for checkpoints and summaries."""
        snap = self.world
        me = snap.me
        extra = ''
        if me.in_funnel:
            extra += ' in_funnel=True'
        if me.paint_power is not None:
            extra += f' paint={me.paint_power}'
        if not me.on_ground:
            extra += ' on_ground=False'
        return (
            f'tick={snap.tick} pos={_fmt_vec(me.pos)} eye={_fmt_vec(me.eye_pos)} '
            f'yaw={me.yaw:.1f} pitch={me.pitch:.1f} health={me.health} '
            f'held={me.held_mark}{extra}'
        )

    def _format_scene_summary(self) -> str:
        """Build a full textual summary for episode init and obs_ckpt('full')."""
        snap = self.world
        lines = [self._format_pose_line()]
        if snap.entities:
            lines.append('entities:')
            for ent in snap.entities:
                lines.append('  ' + self._format_entity(ent))
        else:
            lines.append('entities: none')
        if snap.panels:
            vis_cnt = sum(1 for p in snap.panels if p.visible)
            lines.append(f'panels ({vis_cnt}/{len(snap.panels)} visible):')
            for panel in snap.panels:
                lines.append('  ' + self._format_panel(panel))
        else:
            lines.append('panels: none')
        lines.append(self._format_portals())
        if snap.beams:
            lines.append(self._format_beams())
        if snap.funnels:
            lines.append(self._format_funnels())
        if snap.bridges:
            lines.append(self._format_bridges())
        return '\n'.join(lines)

    def _format_ckpt_thing(self, thing: Any) -> str:
        """Format any supported obs_ckpt target (single item or nested iterable)."""
        if thing is None:
            pose = self._format_pose_line()
            diff = semantic_diff(self._last_diff_snapshot, self.world)
            self._last_diff_snapshot = self.world
            if diff and diff != '(no state change)':
                return f'{pose}\n{diff}'
            return pose
        if isinstance(thing, str):
            key = thing.strip().lower()
            if key == 'full':
                return self._format_scene_summary()
            if key == 'diff':
                diff = semantic_diff(self._last_diff_snapshot, self.world)
                self._last_diff_snapshot = self.world
                return diff
            if key == 'portals':
                return self._format_portals()
            if key == 'beams':
                return self._format_beams()
            if key == 'funnels':
                return self._format_funnels()
            if key == 'bridges':
                return self._format_bridges()
            return thing
        if isinstance(thing, Entity):
            return self._format_entity(thing)
        if isinstance(thing, Panel):
            return self._format_panel(thing)
        if isinstance(thing, Beam):
            return self._format_beam(thing)
        if isinstance(thing, Funnel):
            return self._format_funnel(thing)
        if isinstance(thing, Bridge):
            return self._format_bridge(thing)
        if isinstance(thing, Portal):
            return (
                f'portal active={thing.active} linked={thing.linked} '
                f'center={_fmt_vec(thing.center)} n={_fmt_vec(thing.normal)}'
            )
        if isinstance(thing, (EntityCollection, PanelCollection)):
            return '\n'.join(self._format_ckpt_thing(item) for item in thing)
        if isinstance(thing, Iterable) and not isinstance(
            thing, (bytes, bytearray, np.ndarray)
        ):
            return '\n'.join(self._format_ckpt_thing(item) for item in thing)
        return str(thing)

    def obs_ckpt(
        self,
        thing: Any = None,
        *,
        frame: bool | None = None,
        label: str = '',
    ) -> ObsCkpt:
        """Record an in-script observation checkpoint and optional SHM PNG frame."""
        self._guard_abort()
        if len(self._turn_ckpts) >= MAX_CKPTS_PER_TURN:
            return ObsCkpt(
                label=label,
                tick=self.tick,
                text='(obs_ckpt cap reached)',
                frame_png=None,
            )

        want_frame = (thing is None) if frame is None else bool(frame)
        frame_png: bytes | None = None
        frame_note = ''
        if want_frame:
            if self._turn_frames < MAX_FRAMES_PER_TURN:
                frame_png = self.capture_frame_png()
                if frame_png is not None:
                    self._turn_frames += 1
            else:
                frame_note = (
                    f' [frame omitted: per-turn cap '
                    f'{MAX_FRAMES_PER_TURN}/{MAX_FRAMES_PER_TURN}]'
                )

        raw_text = self._format_ckpt_thing(thing) + frame_note
        remaining = MAX_CKPT_TEXT_BYTES - self._turn_ckpt_bytes
        text = _truncate_utf8(raw_text, remaining)
        self._turn_ckpt_bytes += len(text.encode('utf-8'))

        ckpt = ObsCkpt(
            label=label or f'ckpt_{len(self._turn_ckpts)}',
            tick=self.tick,
            text=text,
            frame_png=frame_png,
        )
        self._turn_ckpts.append(ckpt)
        return ckpt
