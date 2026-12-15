"""Pure-physics PeTI arrival airlock entry helper."""

from collections.abc import Callable
from typing import Any

import numpy as np
from p2harness import harness_pb2

from .world import WorldSnapshot

_WORLDPORTAL_JUMP = 1000.0
_MAX_APPROACH_ITERS = 10
_APPROACH_WALK_TICKS = 40
_APPROACH_WAIT_TICKS = 20
_VESTIBULE_TRIGGER_TICKS = 45
_DOOR_OPEN_WAIT_TICKS = 130
_CHAMBER_WALK_TICKS = 140
_SETTLE_TICKS = 35


def _vec3_pb(pt: np.ndarray) -> harness_pb2.Vector3:
    arr = np.asarray(pt, dtype=np.float32).reshape(-1)
    return harness_pb2.Vector3(x=float(arr[0]), y=float(arr[1]), z=float(arr[2]))


def clear_peti_airlock(
    transport: Any,
    ingest: Callable[[harness_pb2.GameState], WorldSnapshot],
    snap: WorldSnapshot,
    *,
    copy_pixels: bool = False,
) -> WorldSnapshot:
    """Walk out of the detached PeTI arrival airlock without billing the ledger."""

    def step_ticks(
        ticks: int,
        *,
        forward: bool = False,
        left: bool = False,
        right: bool = False,
        copy_px: bool = False,
    ) -> WorldSnapshot:
        remaining = max(1, int(ticks))
        out: WorldSnapshot | None = None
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
                copy_pixels_to_shm=copy_px and remaining == 0,
            )
            env = transport.step_agent_loop(msg)
            if not env.success:
                raise RuntimeError(env.error_message or 'setup tick step failed')
            out = ingest(env.state)
        assert out is not None
        return out

    def step_goto(target: np.ndarray) -> WorldSnapshot:
        req = harness_pb2.MacroRequest(
            goto=harness_pb2.GoToCmd(target=_vec3_pb(target), reaim_on_stop=False)
        )
        _, state = transport.step_macro(req, copy_pixels=False)
        return ingest(state)

    def step_look(target: np.ndarray) -> WorldSnapshot:
        req = harness_pb2.MacroRequest(look=harness_pb2.LookCmd(point=_vec3_pb(target)))
        _, state = transport.step_macro(req, copy_pixels=False)
        return ingest(state)

    crossed_portal = False
    for _ in range(_MAX_APPROACH_ITERS):
        prev = snap.me.pos.copy()
        snap = step_ticks(_APPROACH_WALK_TICKS, forward=True)
        if float(np.linalg.norm(snap.me.pos - prev)) > _WORLDPORTAL_JUMP:
            crossed_portal = True
            break
        prev_wait = snap.me.pos.copy()
        snap = step_ticks(_APPROACH_WAIT_TICKS)
        if float(np.linalg.norm(snap.me.pos - prev_wait)) > _WORLDPORTAL_JUMP:
            crossed_portal = True
            break

    if not crossed_portal:
        if copy_pixels:
            return ingest(transport.observe(copy_pixels=True))
        return snap

    snap = step_ticks(_VESTIBULE_TRIGGER_TICKS, forward=True)
    snap = step_ticks(_DOOR_OPEN_WAIT_TICKS)

    door = snap.entities.by_name('@entrance_door')
    if door is None:
        snap = step_ticks(75, forward=True)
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
                snap = step_ticks(30)
            if waited_open:
                snap = step_ticks(30)
            snap = step_goto(door.pos - inward * 64.0)
            aim = np.array(
                [door.pos[0], door.pos[1], snap.me.eye_pos[2]], dtype=np.float32
            )
            snap = step_look(aim)
            dist_xy = float(np.linalg.norm(door.pos[:2] - snap.me.pos[:2]))
            walk_ticks = max(25, min(50, int((dist_xy + 24.0) / 2.6)))
            snap = step_ticks(walk_ticks, forward=True)
        snap = step_goto(door.pos + inward * 120.0)
    else:
        before_r = snap.me.pos.copy()
        snap = step_ticks(55, right=True)
        if float(np.linalg.norm(snap.me.pos - before_r)) < 24.0:
            snap = step_ticks(55, left=True)
        snap = step_ticks(_CHAMBER_WALK_TICKS, forward=True)

    return step_ticks(_SETTLE_TICKS, copy_px=copy_pixels)
