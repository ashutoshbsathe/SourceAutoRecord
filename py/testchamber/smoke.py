"""End-to-end live-game smoke suite for the TestChamber (bendy) harness.

Exercises Gates G1-G8 against a live Portal 2 SAR Harness instance:
  - g1: Handshake/PhysicsConstants, visible/seen, corners[4], OBBs, beams,
        portal matrix_to_linked M, camera-FOV-gated raycast, frame-sync,
        and OBS_GLOBAL vs OBS_EGOCENTRIC.
  - g2: All 8 typed motor commands (goto, move, look/look_at, wait,
        use/press/grab, place/orient, shoot, traverse) + fail-fast ActionError.
  - g3: Atomic .p2sav SaveState/LoadState round-trip, fast load latency,
        clean Valve SAVE/ directory, and bit-exact state/seen/portal restore.
  - g4: Exploration + obs_ckpt + dual-role laser NumPy solve + Azorae M @ p.
  - g5: Fizzler dedup, airlock/scaffolding suppression, door open state,
        enriched Raycast SurfaceKind & ignore_transparent, egocentric + .p2sav.
  - g6: Excursion funnels, hard light bridges, unified portal provenance,
        in_funnel NOT_GROUND guard, bridge walk/place/raycast, egocentric + .p2sav.
  - g7: Faith plates, turrets, moving platforms/pistons, floor button variants,
        and egocentric + .p2sav round-trip.
  - g8: Gels, paint sprayers, painted cubes, paint_power/on_ground proprioception,
        MoveStop reflex (airborne/edge_jump/landed + stairs), white-gel portal,
        and egocentric + .p2sav round-trip.

Usage:
    PYTHONPATH=py uv run python -m testchamber.smoke
    PYTHONPATH=py uv run python -m testchamber.smoke --gate g1 --attach
    PYTHONPATH=py uv run python -m testchamber.smoke --address localhost:50000
"""

import argparse
import json
import math
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import grpc
import numpy as np
from game_launcher import DEFAULT_GAME_ARGS
from game_launcher import DEFAULT_GAMESCOPE_ARGS
from game_launcher import STEAM_ROOT
from game_launcher import GameInstance
from game_launcher import get_instance_specific_args
from p2harness import P2Harness

from .bendy import ActionError
from .bendy import Bendy
from .bendy import ObsCkpt
from .world import Entity
from .world import Panel
from .world import PhysicsConstants

DEFAULT_AZORAE_MAP = 'workshop/927053855830294446/1522623535'
DEFAULT_DUAL_ROLE_MAP = 'workshop/17093866141393312246/1782237070'
DEFAULT_G5_FIZZLER_MAP = 'workshop/1008186498344588142/1587302363'
DEFAULT_G5_DOOR_MAP = 'workshop/773991568444874262/1579996332'
DEFAULT_G5_SURFACE_MAP = 'workshop/797611191256573720/1553906433'
DEFAULT_G6_BRIDGE_MAP = 'workshop/925933608038984203/1528060246'
DEFAULT_G6_BRIDGE_PLACE_MAP = 'workshop/796321048332079361/1397670623'
DEFAULT_G6_FUNNEL_MAP = 'workshop/650003524254855359/1447706644'
DEFAULT_G7_CATAPULT_MAP = 'workshop/931567283150289173/1532030374'
DEFAULT_G7_MOVER_MAP = 'workshop/2020475078799287825/1686428355'
DEFAULT_G7_HAMMER_MAP = 'workshop/40859876106313880/above_01'
DEFAULT_G7_TURRET_MAP = 'workshop/595859641594197894/cubejump_practice_1'
DEFAULT_G7_BALL_BTN_MAP = 'workshop/928173417862098216/1462057267'
DEFAULT_G8_GEL_MAP = 'workshop/922549774202969884/1522174181'
DEFAULT_G8_STAIRS_MAP = 'workshop/433820153439287144/1437124440'
DEFAULT_G8_WHITE_GEL_MAP = 'sp_a3_end'

_SCAFFOLD_FIZZLER_SUFFIXES = ('-fizz_invis', '-dn_fizz', '-lift_fizzler')

_GRABBABLE_CLASSES = frozenset(
    {'prop_weighted_cube', 'prop_monster_box', 'npc_portal_turret_floor'}
)
_FLOOR_BUTTON_CLASSES = frozenset(
    {
        'prop_floor_button',
        'prop_floor_cube_button',
        'prop_floor_ball_button',
        'prop_under_floor_button',
    }
)
_LOAD_MAX_LATENCY_MS = 1500.0


class CheckError(Exception):
    """Raised when a smoke gate assertion fails."""


class SkipGate(Exception):
    """Raised when an optional map-specific check cannot run locally."""


def require(condition: bool, message: str) -> None:
    """Fail the active gate check with message unless condition holds."""
    if not condition:
        raise CheckError(message)


def _norm_deg(delta: float) -> float:
    """Wrap an angle difference into [-180, 180]."""
    return (delta + 180.0) % 360.0 - 180.0


def _portal2_dir() -> Path:
    """Resolve the local Portal 2 game directory from STEAM_ROOT."""
    return Path(os.path.expanduser(STEAM_ROOT)) / 'steamapps/common/Portal 2/portal2'


def resolve_valve_save_dir(override: str = '') -> Path | None:
    """Return Portal 2's SAVE/ directory if present on disk, else None."""
    if override:
        return Path(override)
    base = _portal2_dir()
    for name in ('SAVE', 'save'):
        candidate = base / name
        if candidate.is_dir():
            return candidate
    return None


def map_is_installed(map_name: str) -> bool:
    """Return True if a workshop map BSP exists under the local Portal 2 dir."""
    if not map_name or not map_name.startswith('workshop/'):
        return True
    bsp = _portal2_dir() / 'maps' / f'{map_name}.bsp'
    return bsp.is_file()


def _find_temp_sav_leftovers(save_dir: Path | None) -> list[str]:
    """Return any lingering _p2h_tmp_* files under Portal 2's SAVE tree."""
    if save_dir is None or not save_dir.is_dir():
        return []
    return sorted(str(p.relative_to(save_dir)) for p in save_dir.rglob('_p2h_tmp_*'))


@dataclass
class SmokeConfig:
    """Configuration shared across Gate G1-G8 runners."""

    primary_map: str = DEFAULT_AZORAE_MAP
    dual_role_map: str = DEFAULT_DUAL_ROLE_MAP
    azorae_map: str = DEFAULT_AZORAE_MAP
    g5_fizzler_map: str = DEFAULT_G5_FIZZLER_MAP
    g5_door_map: str = DEFAULT_G5_DOOR_MAP
    g5_surface_map: str = DEFAULT_G5_SURFACE_MAP
    g6_bridge_map: str = DEFAULT_G6_BRIDGE_MAP
    g6_bridge_place_map: str = DEFAULT_G6_BRIDGE_PLACE_MAP
    g6_funnel_map: str = DEFAULT_G6_FUNNEL_MAP
    out_dir: Path | None = None
    save_dir: Path | None = None
    corridor_ticks: int = 0
    valve_save_dir: Path | None = None
    check_local_maps: bool = True


@dataclass
class GateResult:
    """Recorded outcome for one executed gate check."""

    name: str
    status: str
    elapsed_s: float
    detail: str


class SmokeContext:
    """Shared transport, Bendy factory, and artifact sink for smoke gates."""

    def __init__(
        self,
        transport: Any,
        config: SmokeConfig,
        *,
        physics: PhysicsConstants | None = None,
        map_available: Callable[[str], bool] | None = None,
    ):
        """Initialize smoke context bound to a P2Harness or mock transport."""
        self.transport = transport
        self.config = config
        self.physics = physics
        self._map_available = map_available or map_is_installed
        self.saved_frames: list[str] = []

    def is_map_available(self, map_name: str) -> bool:
        """Check whether map_name is available for map-specific checks."""
        if not self.config.check_local_maps:
            return True
        return self._map_available(map_name)

    def ensure_physics(self) -> PhysicsConstants:
        """Perform InitialHandshake once and cache the returned PhysicsConstants."""
        if self.physics is None:
            resp = self.transport.handshake()
            pb_phys = (
                resp.physics if resp is not None and resp.HasField('physics') else None
            )
            self.physics = PhysicsConstants.from_proto(pb_phys)
        return self.physics

    def make_bendy(self, *, max_rollbacks: int = 5) -> Bendy:
        """Construct a fresh Bendy handle configured with cached physics & save_dir."""
        save_dir = self.config.save_dir
        if save_dir is not None:
            save_dir = save_dir.resolve()
            save_dir.mkdir(parents=True, exist_ok=True)
        return Bendy(
            self.transport,
            save_dir=save_dir,
            max_rollbacks=max_rollbacks,
            physics=self.ensure_physics(),
        )

    def save_ckpt_png(self, stem: str, ckpt: ObsCkpt) -> Path | None:
        """Write an ObsCkpt PNG frame under out_dir if pixels were captured."""
        if self.config.out_dir is None or ckpt.frame_png is None:
            return None
        self.config.out_dir.mkdir(parents=True, exist_ok=True)
        path = self.config.out_dir / f'{stem}.png'
        path.write_bytes(ckpt.frame_png)
        self.saved_frames.append(str(path))
        return path


def _clear_corridor(bendy: Bendy, ticks: int) -> None:
    """Walk forward briefly after reset to step out of an entry corridor."""
    if ticks > 0:
        bendy.step_raw(ticks, forward=True)


def _candidate_panels(bendy: Bendy) -> list[Panel]:
    """Order panels by visibility, proximity to player elevation, and distance."""
    me_pos = bendy.me.pos
    return sorted(
        bendy.panels,
        key=lambda p: (
            0 if p.visible else 1,
            abs(float(p.center[2] - me_pos[2])),
            float(np.linalg.norm(p.center - me_pos)),
        ),
    )


def _shoot_linked_portals(
    bendy: Bendy, *, preferred_blue: np.ndarray | None = None
) -> tuple[Panel | None, Panel | None]:
    """Place linked blue and orange portals on distinct chamber panels."""
    panels = _candidate_panels(bendy)
    require(len(panels) >= 2, f'need >=2 panels to link portals, got {len(panels)}')

    blue_panel: Panel | None = None
    if preferred_blue is not None:
        try:
            bendy.shoot('blue', preferred_blue)
        except ActionError:
            pass

    if not bendy.portals.blue.active:
        for panel in panels:
            try:
                bendy.shoot('blue', panel.center)
                if bendy.portals.blue.active:
                    blue_panel = panel
                    break
            except ActionError:
                continue
    require(bendy.portals.blue.active, 'failed to place blue portal on any panel')

    orange_panel: Panel | None = None
    blue_center = bendy.portals.blue.center
    for panel in panels:
        if blue_panel is not None and panel.id == blue_panel.id:
            continue
        if float(np.linalg.norm(panel.center - blue_center)) < 96.0:
            continue
        try:
            bendy.shoot('orange', panel.center)
            if bendy.portals.orange.active and bendy.portals.blue.linked:
                orange_panel = panel
                break
        except ActionError:
            continue

    require(
        bendy.portals.orange.active and bendy.portals.blue.linked,
        'failed to place linked orange portal',
    )
    return blue_panel, orange_panel


def _assert_portal_matrix_convention(bendy: Bendy) -> str:
    """Verify 4x4 portal linkage matrix M maps blue center/normal onto orange."""
    pb = bendy.portals.blue
    po = bendy.portals.orange
    require(pb.active and po.active and pb.linked and po.linked, 'portals not linked')
    require(pb.M is not None and pb.M.shape == (4, 4), 'missing 4x4 blue.M')
    require(po.M is not None and po.M.shape == (4, 4), 'missing 4x4 orange.M')

    mapped_center = (pb.M @ np.append(pb.center, 1.0))[:3]
    center_err = float(np.linalg.norm(mapped_center - po.center))
    require(
        center_err < 4.0,
        f'M @ blue.center missed orange.center by {center_err:.2f}u',
    )

    mapped_normal = pb.M[:3, :3] @ pb.normal
    normal_err = float(np.linalg.norm(mapped_normal + po.normal))
    require(
        normal_err < 0.15,
        f'M[:3,:3] @ blue.normal != -orange.normal (err={normal_err:.3f})',
    )

    inv_err = float(np.max(np.abs(po.M @ pb.M - np.eye(4))))
    require(inv_err < 1e-2, f'orange.M @ blue.M != I (max err={inv_err:.4f})')
    return f'center_err={center_err:.2f}u normal_err={normal_err:.3f}'


def _try_grab_reachable_cube(bendy: Bendy) -> Entity | None:
    """Walk to and grab the nearest reachable grabbable cube, or return None."""
    me_pos = bendy.me.pos
    cands = sorted(
        (e for e in bendy.entities if e.cls in _GRABBABLE_CLASSES),
        key=lambda e: (
            abs(float(e.pos[2] - me_pos[2])),
            float(np.linalg.norm(e.pos - me_pos)),
        ),
    )
    for cube in cands:
        try:
            bendy.goto(cube.pos)
            bendy.grab(cube)
            if bendy.me.held_mark == cube.mark:
                return cube
        except ActionError:
            continue
    return None


def _place_nearby(bendy: Bendy, *, yaw: float | None = None) -> None:
    """Place the currently held prop at a fair nearby floor position."""
    base_yaw = bendy.me.yaw
    last_err: ActionError | None = None
    for dist in (48.0, 36.0):
        for offset in (0.0, 45.0, -45.0, 90.0, -90.0, 180.0):
            rad = math.radians(base_yaw + offset)
            pt = bendy.me.pos + np.array(
                [math.cos(rad) * dist, math.sin(rad) * dist, 0.0],
                dtype=np.float32,
            )
            try:
                bendy.place(pt, yaw=yaw)
                return
            except ActionError as exc:
                last_err = exc
    raise CheckError(f'failed to place held prop nearby: {last_err}')


def run_gate_g1(ctx: SmokeContext) -> str:
    """Verify handshake physics, sensing telemetry, M, FOV raycast, and obs_mode."""
    bendy = ctx.make_bendy()
    bendy.start_episode(
        ctx.config.primary_map, obs_mode='global', auto_save_start=False
    )
    _clear_corridor(bendy, ctx.config.corridor_ticks)

    phys = bendy.physics
    require(phys.tickrate > 0.0, f'bad tickrate: {phys.tickrate}')
    require(phys.gravity > 0.0, f'bad gravity: {phys.gravity}')
    require(phys.walk_speed > 0.0, f'bad walk_speed: {phys.walk_speed}')
    require(phys.jump_speed > 0.0, f'bad jump_speed: {phys.jump_speed}')
    require(phys.player_eye_z > 0.0, f'bad player_eye_z: {phys.player_eye_z}')
    require(
        abs(phys.grab_range - 96.0) < 1e-2,
        f'unexpected grab_range: {phys.grab_range}',
    )
    require(
        bool(np.all(np.isfinite(bendy.me.pos)))
        and bool(np.all(np.isfinite(bendy.me.eye_pos))),
        'non-finite player pos or eye_pos',
    )
    require(
        float(bendy.me.eye_pos[2]) > float(bendy.me.pos[2]),
        f'eye_pos.z ({bendy.me.eye_pos[2]:.1f}) <= pos.z ({bendy.me.pos[2]:.1f})',
    )

    for yaw in (0.0, 90.0, 180.0, -90.0):
        bendy.look(yaw=yaw, pitch=0.0)

    require(len(bendy.entities) > 0, 'no entities in global observation')
    for ent in bendy.entities:
        require(ent.obb_mins.shape == (3,), f'bad obb_mins on mark {ent.mark}')
        require(ent.obb_maxs.shape == (3,), f'bad obb_maxs on mark {ent.mark}')
        require(isinstance(ent.visible, bool), 'entity.visible not bool')
        require(isinstance(ent.seen, bool), 'entity.seen not bool')
    require(any(e.seen for e in bendy.entities), 'no entity marked seen after sweep')

    require(len(bendy.panels) > 0, 'no panels in global observation')
    for panel in bendy.panels:
        require(panel.corners.shape == (4, 3), f'panel S{panel.id} missing 4 corners')
        require(
            panel.kind in ('floor', 'ceiling', 'wall', 'angled'),
            f'unexpected panel kind {panel.kind!r}',
        )
        require(isinstance(panel.visible, bool), 'panel.visible not bool')
        require(isinstance(panel.seen, bool), 'panel.seen not bool')
    require(any(p.seen for p in bendy.panels), 'no panel marked seen after sweep')

    for beam in bendy.beams:
        require(bool(np.all(np.isfinite(beam.origin))), 'non-finite beam origin')
        require(bool(np.all(np.isfinite(beam.endpoint))), 'non-finite beam endpoint')
        fwd_norm = float(np.linalg.norm(beam.forward))
        require(abs(fwd_norm - 1.0) < 0.05, f'non-unit beam forward ({fwd_norm:.3f})')
        require(beam.length > 0.0, f'zero-length beam {beam.emitter_mark}')
        require(isinstance(beam.visible, bool), 'beam.visible not bool')
        require(isinstance(beam.seen, bool), 'beam.seen not bool')

    n_global_ents = len(bendy.entities)
    n_global_panels = len(bendy.panels)

    _shoot_linked_portals(bendy)
    m_detail = _assert_portal_matrix_convention(bendy)

    bendy.look(yaw=bendy.me.yaw, pitch=0.0)
    fwd_hit = bendy.raycast(yaw=bendy.me.yaw, pitch=0.0)
    require(not fwd_hit.out_of_fov, 'center-screen raycast returned out_of_fov=True')
    require(fwd_hit.hit, 'center-screen raycast missed')
    require(fwd_hit.dist > 0.0, f'bad raycast dist {fwd_hit.dist}')
    require(bool(np.all(np.isfinite(fwd_hit.pos))), 'non-finite raycast hit pos')
    require(
        abs(float(np.linalg.norm(fwd_hit.normal)) - 1.0) < 0.15,
        'non-unit raycast normal',
    )

    behind_yaw = _norm_deg(bendy.me.yaw + 180.0)
    back_hit = bendy.raycast(yaw=behind_yaw, pitch=0.0)
    require(back_hit.out_of_fov, 'behind-camera raycast did not set out_of_fov=True')
    require(not back_hit.hit, 'out-of-FOV raycast unexpectedly reported hit=True')

    bendy.begin_turn()
    bendy.look(yaw=0.0, pitch=0.0)
    require(
        abs(_norm_deg(bendy.me.yaw - 0.0)) < 3.0,
        f'yaw after look(0) was {bendy.me.yaw:.1f}',
    )
    ckpt0 = bendy.obs_ckpt(frame=True, label='g1_yaw_0')
    ctx.save_ckpt_png('g1_yaw_0', ckpt0)

    bendy.look(yaw=180.0, pitch=0.0)
    require(
        abs(_norm_deg(bendy.me.yaw - 180.0)) < 3.0,
        f'yaw after look(180) was {bendy.me.yaw:.1f}',
    )
    ckpt180 = bendy.obs_ckpt(frame=True, label='g1_yaw_180')
    ctx.save_ckpt_png('g1_yaw_180', ckpt180)
    require(
        ckpt0.frame_png is not None and ckpt180.frame_png is not None,
        'SHM frame capture returned None during frame-sync check',
    )
    require(
        ckpt0.frame_png != ckpt180.frame_png,
        'frame-sync failed: 0 deg and 180 deg PNG frames are identical',
    )

    bendy.start_episode(
        ctx.config.primary_map, obs_mode='egocentric', auto_save_start=False
    )
    _clear_corridor(bendy, ctx.config.corridor_ticks)
    require(
        all(e.seen for e in bendy.entities),
        'egocentric mode leaked unseen entities',
    )
    require(
        all(p.seen for p in bendy.panels),
        'egocentric mode leaked unseen panels',
    )
    ego_init_ents = len(bendy.entities)
    ego_init_panels = len(bendy.panels)
    require(
        ego_init_ents <= n_global_ents and ego_init_panels <= n_global_panels,
        'egocentric initial observation exceeded global counts',
    )

    for yaw in (0.0, 90.0, 180.0, -90.0):
        bendy.look(yaw=yaw, pitch=0.0)
    require(
        all(e.seen for e in bendy.entities) and all(p.seen for p in bendy.panels),
        'egocentric mode leaked unseen items after sweep',
    )
    require(
        len(bendy.entities) >= ego_init_ents and len(bendy.panels) >= ego_init_panels,
        'egocentric seen counts shrank during sweep',
    )

    return (
        f'physics ok (tickrate={phys.tickrate:.0f}), '
        f'ents={n_global_ents} panels={n_global_panels} beams={len(bendy.beams)}, '
        f'M({m_detail}), raycast FOV ok, frame-sync ok, '
        f'ego ents {ego_init_ents}->{len(bendy.entities)}/{n_global_ents}'
    )


def run_gate_g2(ctx: SmokeContext) -> str:
    """Exercise all 8 typed motor commands through Bendy + fail-fast ActionError."""
    bendy = ctx.make_bendy()
    bendy.start_episode(
        ctx.config.primary_map, obs_mode='global', auto_save_start=False
    )
    _clear_corridor(bendy, ctx.config.corridor_ticks)

    bendy.look(yaw=30.0, pitch=5.0)
    require(
        abs(_norm_deg(bendy.me.yaw - 30.0)) < 3.0,
        f'look(30) left yaw at {bendy.me.yaw:.1f}',
    )
    bendy.look(yaw=15.0, pitch=0.0, relative=True)
    require(
        abs(_norm_deg(bendy.me.yaw - 45.0)) < 3.0,
        f'relative look(+15) left yaw at {bendy.me.yaw:.1f}',
    )

    tick_before = bendy.tick
    bendy.wait(5)
    require(bendy.tick > tick_before, f'wait(5) did not advance tick ({tick_before})')

    try:
        move_res = bendy.move('forward', 15)
        move_status = f'OK({move_res.moved_dist:.0f}u)'
    except ActionError as exc:
        require(
            exc.code in ('WALL', 'EDGE', 'STUCK'),
            f'unexpected move failure code: {exc.code}',
        )
        move_status = exc.code

    fail_grab_ok = False
    try:
        bendy.grab(999999)
    except ActionError as exc:
        require(exc.code == 'BAD_MARK', f'expected BAD_MARK on grab(999999), got {exc}')
        fail_grab_ok = True
    require(fail_grab_ok, 'grab(999999) did not raise ActionError')

    fail_trav_ok = False
    try:
        bendy.traverse('blue')
    except ActionError as exc:
        require(
            exc.code in ('UNLINKED', 'BAD_MARK', 'NOT_AT_MOUTH'),
            f'unexpected unlinked traverse code: {exc.code}',
        )
        fail_trav_ok = True
    require(fail_trav_ok, 'unlinked traverse did not raise ActionError')

    btn = bendy.entities.first(cls='prop_button')
    pressed_btn = False
    if btn is not None:
        bendy.look_at(btn)
        try:
            bendy.goto(btn.pos)
            bendy.press(btn)
            pressed_btn = True
        except ActionError:
            pass
    elif len(bendy.entities) > 0:
        bendy.look_at(next(iter(bendy.entities)))

    bendy.use()

    _shoot_linked_portals(bendy)
    try:
        bendy.traverse('blue')
        trav_status = 'OK'
    except ActionError as exc:
        require(
            exc.code in ('NOT_AT_MOUTH', 'NO_ROUTE', 'STUCK', 'NOT_GROUND'),
            f'unexpected traverse error: {exc.code}',
        )
        trav_status = exc.code

    cube = _try_grab_reachable_cube(bendy)
    if cube is None and ctx.config.dual_role_map != ctx.config.primary_map:
        if ctx.is_map_available(ctx.config.dual_role_map):
            bendy.start_episode(
                ctx.config.dual_role_map, obs_mode='global', auto_save_start=False
            )
            _clear_corridor(bendy, ctx.config.corridor_ticks)
            cube = _try_grab_reachable_cube(bendy)
    require(cube is not None, 'no reachable grabbable cube for grab/place/orient check')

    bendy.look_at(cube)
    _place_nearby(bendy, yaw=45.0)
    require(bendy.me.held_mark is None, 'held_mark not cleared after place()')
    bendy.orient(cube, 90.0)

    return (
        f'8 cmds exercised: look/look_at/wait ok, move={move_status}, '
        f'grab/place/orient(mark={cube.mark}) ok, press={pressed_btn}, '
        f'shoot+traverse={trav_status}, ActionError fail-fast ok'
    )


def _verify_p2sav_roundtrip(
    ctx: SmokeContext,
    bendy: Bendy,
    tag: str,
    *,
    expect_portals: bool,
    expect_held: bool,
) -> float:
    """Save, mutate, load, and verify exact restoration; returns load latency ms."""
    saved_held = bendy.me.held_mark
    saved_marks = sorted(e.mark for e in bendy.entities)
    saved_seen_ents = {e.mark for e in bendy.entities if e.seen}
    saved_seen_panels = {p.id for p in bendy.panels if p.seen}
    saved_blue = bendy.portals.blue
    saved_orange = bendy.portals.orange

    if expect_held:
        require(saved_held is not None, 'expected held_mark before save')
    if expect_portals:
        require(
            saved_blue.active and saved_orange.active and saved_blue.linked,
            'expected linked portals before save',
        )

    p2sav_path = bendy.save(tag)
    p2sav = Path(p2sav_path)
    require(p2sav.is_file() and p2sav.stat().st_size > 0, f'bad .p2sav: {p2sav_path}')
    leftovers = _find_temp_sav_leftovers(ctx.config.valve_save_dir)
    require(not leftovers, f'Valve SAVE/ temp leftovers after save: {leftovers}')

    if bendy.me.held_mark is not None:
        bendy.use()
        if bendy.me.held_mark is not None:
            _place_nearby(bendy)
        require(bendy.me.held_mark is None, 'failed to drop cube before load test')

    bendy.look(yaw=_norm_deg(bendy.me.yaw + 90.0), pitch=0.0)
    try:
        bendy.move('back', 15)
    except ActionError:
        pass
    ledger_before = bendy.ledger.copy()

    t0 = time.perf_counter()
    bendy.load(tag)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    require(
        elapsed_ms < _LOAD_MAX_LATENCY_MS,
        f'load latency {elapsed_ms:.0f}ms exceeded {_LOAD_MAX_LATENCY_MS:.0f}ms',
    )
    leftovers = _find_temp_sav_leftovers(ctx.config.valve_save_dir)
    require(not leftovers, f'Valve SAVE/ temp leftovers after load: {leftovers}')
    require(
        bendy.ledger.rollbacks_used == ledger_before.rollbacks_used + 1,
        'rollback counter did not increment monotonically',
    )
    require(
        bendy.ledger.total_actions >= ledger_before.total_actions,
        'total_actions regressed on load',
    )
    require(
        bendy.me.held_mark == saved_held,
        f'held_mark mismatch after load: {bendy.me.held_mark} != {saved_held}',
    )
    restored_marks = sorted(e.mark for e in bendy.entities)
    require(
        restored_marks == saved_marks,
        f'entity marks changed across load: {restored_marks} != {saved_marks}',
    )
    restored_seen_ents = {e.mark for e in bendy.entities if e.seen}
    require(
        saved_seen_ents <= restored_seen_ents,
        f'lost seen entity marks: {sorted(saved_seen_ents - restored_seen_ents)}',
    )
    restored_seen_panels = {p.id for p in bendy.panels if p.seen}
    require(
        saved_seen_panels <= restored_seen_panels,
        f'lost seen panels: {sorted(saved_seen_panels - restored_seen_panels)}',
    )
    if saved_blue.active:
        require(bendy.portals.blue.active, 'blue portal inactive after load')
        require(
            bendy.portals.blue.linked == saved_blue.linked,
            'blue portal link bit changed after load',
        )
        err_b = float(np.linalg.norm(bendy.portals.blue.center - saved_blue.center))
        require(err_b < 2.0, f'blue portal shifted by {err_b:.2f}u after load')
    if saved_orange.active:
        require(bendy.portals.orange.active, 'orange portal inactive after load')
        err_o = float(np.linalg.norm(bendy.portals.orange.center - saved_orange.center))
        require(err_o < 2.0, f'orange portal shifted by {err_o:.2f}u after load')
    return elapsed_ms


def run_gate_g3(ctx: SmokeContext) -> str:
    """Verify atomic .p2sav SaveState/LoadState latency, hygiene, and exact restore."""
    bendy = ctx.make_bendy(max_rollbacks=5)
    bendy.start_episode(
        ctx.config.primary_map, obs_mode='global', auto_save_start=False
    )
    _clear_corridor(bendy, ctx.config.corridor_ticks)

    has_portals = len(bendy.panels) >= 2
    if has_portals:
        _shoot_linked_portals(bendy)
    cube = _try_grab_reachable_cube(bendy)

    latencies: list[float] = []
    if has_portals or cube is not None:
        latencies.append(
            _verify_p2sav_roundtrip(
                ctx,
                bendy,
                'g3_primary',
                expect_portals=has_portals,
                expect_held=cube is not None,
            )
        )

    if cube is None:
        require(
            ctx.is_map_available(ctx.config.dual_role_map),
            'no reachable cube on primary map and dual_role_map unavailable',
        )
        bendy.start_episode(
            ctx.config.dual_role_map, obs_mode='global', auto_save_start=False
        )
        _clear_corridor(bendy, ctx.config.corridor_ticks)
        cube = _try_grab_reachable_cube(bendy)
        require(cube is not None, 'failed to grab cube on dual_role_map for G3')
        latencies.append(
            _verify_p2sav_roundtrip(
                ctx,
                bendy,
                'g3_held_cube',
                expect_portals=False,
                expect_held=True,
            )
        )

    max_ms = max(latencies)
    return (
        f'save/load round-trip ({len(latencies)}x, max {max_ms:.0f}ms), '
        f'held_mark={cube.mark}, portals={has_portals}, Valve SAVE/ clean'
    )


def _run_g4_dual_role(ctx: SmokeContext) -> str:
    """Run exploration, obs_ckpt, and dual-role laser NumPy solve recipe."""
    map_name = ctx.config.dual_role_map
    if not ctx.is_map_available(map_name):
        raise SkipGate(f'dual-role map not installed locally: {map_name}')

    bendy = ctx.make_bendy()
    bendy.start_episode(map_name, obs_mode='global', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)
    bendy.begin_turn()

    for yaw in (0.0, 90.0, 180.0, -90.0):
        bendy.look(yaw=yaw, pitch=0.0)
        ckpt = bendy.obs_ckpt(label=f'g4_yaw_{int(yaw)}')
        ctx.save_ckpt_png(f'g4_yaw_{int(yaw)}', ckpt)

    cube = bendy.entities.first(cls='prop_weighted_cube', cube_type='reflective')
    require(cube is not None, 'no reflective cube in dual-role chamber')
    buttons = [e for e in bendy.entities if e.cls in _FLOOR_BUTTON_CLASSES]
    require(bool(buttons), 'no floor button in dual-role chamber')
    targets = bendy.entities.where(cls='point_laser_target')
    require(bool(targets), 'no point_laser_target in dual-role chamber')
    require(bool(bendy.beams), 'no active laser beams in dual-role chamber')

    matched_btn = None
    matched_beam = None
    best_lat = float('inf')
    for beam in bendy.beams:
        fwd_xy = beam.forward[:2]
        fwd_norm = float(np.linalg.norm(fwd_xy))
        if fwd_norm < 1e-4:
            continue
        fwd_xy = fwd_xy / fwd_norm
        for btn in buttons:
            rel_xy = btn.pos[:2] - beam.origin[:2]
            along = float(np.dot(rel_xy, fwd_xy))
            if along <= 0.0:
                continue
            lat = float(np.linalg.norm(rel_xy - along * fwd_xy))
            if lat <= 24.0 and lat < best_lat:
                best_lat = lat
                matched_btn = btn
                matched_beam = beam

    beam_desc = [
        (
            b.emitter_mark,
            tuple(round(float(x), 1) for x in b.origin),
            tuple(round(float(x), 2) for x in b.forward),
        )
        for b in bendy.beams
    ]
    btn_desc = [(b.mark, tuple(round(float(x), 1) for x in b.pos)) for b in buttons]
    require(
        matched_btn is not None and matched_beam is not None,
        f'no floor button within 24u of any active laser beam '
        f'(beams={beam_desc}, buttons={btn_desc})',
    )

    ordered_targets = sorted(
        targets,
        key=lambda t: abs(float(t.pos[2] - matched_btn.pos[2])),
    )
    first_recv = ordered_targets[0]
    d = first_recv.pos - matched_btn.pos
    yaw_deg = float(np.degrees(np.arctan2(d[1], d[0])))

    bendy.goto(cube.pos)
    bendy.grab(cube)
    bendy.goto(matched_btn.pos)
    bendy.place(matched_btn.pos, yaw=yaw_deg)
    bendy.wait(20)

    powered_recv = first_recv
    if not bendy.entities[first_recv.mark].state.get('powered'):
        for alt in ordered_targets[1:]:
            d_alt = alt.pos - matched_btn.pos
            alt_yaw = float(np.degrees(np.arctan2(d_alt[1], d_alt[0])))
            bendy.orient(cube, alt_yaw)
            bendy.wait(20)
            if bendy.entities[alt.mark].state.get('powered'):
                powered_recv = alt
                yaw_deg = alt_yaw
                break

    ckpt = bendy.obs_ckpt([matched_btn, powered_recv], frame=True, label='g4_dual_role')
    ctx.save_ckpt_png('g4_dual_role', ckpt)

    btn_pressed = bool(bendy.entities[matched_btn.mark].state.get('pressed'))
    recv_powered = bool(bendy.entities[powered_recv.mark].state.get('powered'))
    require(btn_pressed, f'floor button {matched_btn.mark} not pressed after place()')
    require(
        recv_powered,
        f'laser target {powered_recv.mark} not powered at yaw={yaw_deg:.1f}',
    )
    return (
        f'dual-role ok (btn={matched_btn.mark} pressed, '
        f'recv={powered_recv.mark} powered, lat={best_lat:.1f}u, yaw={yaw_deg:.1f})'
    )


def _run_g4_azorae_portal(ctx: SmokeContext) -> str:
    """Verify Azorae portal linkage matrix M @ p and exited beam geometry."""
    map_name = ctx.config.azorae_map
    if not ctx.is_map_available(map_name):
        raise SkipGate(f'Azorae map not installed locally: {map_name}')

    bendy = ctx.make_bendy()
    bendy.start_episode(map_name, obs_mode='global', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)
    bendy.begin_turn()

    preferred_blue = bendy.beams[0].endpoint if bendy.beams else None
    _shoot_linked_portals(bendy, preferred_blue=preferred_blue)
    m_detail = _assert_portal_matrix_convention(bendy)

    beam_note = 'no beam'
    if bendy.beams:
        beam = bendy.beams[0]
        m = bendy.portals.blue.M
        assert m is not None
        exit_origin = (m @ np.append(beam.endpoint, 1.0))[:3]
        exit_dir = m[:3, :3] @ beam.forward
        require(bool(np.all(np.isfinite(exit_origin))), 'non-finite exit_origin')
        exit_norm = float(np.linalg.norm(exit_dir))
        require(abs(exit_norm - 1.0) < 0.05, f'non-unit exit_dir ({exit_norm:.3f})')
        beam_note = f'exit_dir_norm={exit_norm:.3f}'

    ckpt = bendy.obs_ckpt('portals', frame=True, label='g4_azorae_portals')
    ctx.save_ckpt_png('g4_azorae_portals', ckpt)
    return f'azorae M @ p ok ({m_detail}, {beam_note})'


def run_gate_g4(ctx: SmokeContext) -> str:
    """Run G4 end-to-end NumPy recipes: dual-role laser + Azorae portal M @ p."""
    parts: list[str] = []
    skipped: list[str] = []

    for fn in (_run_g4_dual_role, _run_g4_azorae_portal):
        try:
            parts.append(fn(ctx))
        except SkipGate as exc:
            skipped.append(str(exc))

    if not parts and skipped:
        raise SkipGate('; '.join(skipped))
    if skipped:
        parts.extend(f'SKIP({s})' for s in skipped)
    return '; '.join(parts)


def _step_onto_floor_button(bendy: Bendy, btn: Entity) -> None:
    """Walk onto a floor button plunger and settle until pressed."""
    bendy.goto(btn.pos)
    for _ in range(4):
        if bendy.entities[btn.mark].state.get('pressed'):
            break
        dist = float(np.linalg.norm(btn.pos[:2] - bendy.me.pos[:2]))
        if dist < 8.0:
            bendy.wait(10)
            continue
        aim_btn = np.array(
            [btn.pos[0], btn.pos[1], bendy.me.eye_pos[2]], dtype=np.float32
        )
        bendy.look_at(aim_btn)
        try:
            bendy.move('forward', max(6, min(24, int(dist / 3.5))))
        except ActionError:
            pass
        bendy.wait(10)


def _assert_foundation_hygiene(bendy: Bendy) -> None:
    """Verify airlock doors and scaffolding cleansers are suppressed."""
    for ent in bendy.entities:
        if ent.cls == 'prop_testchamber_door':
            require(
                'airlock_door' not in ent.name.lower(),
                f'suppressed airlock_door leaked: {ent.name!r}',
            )
        elif ent.cls == 'trigger_portal_cleanser':
            require(
                ent.name != '@exit_elevator_cleanser'
                and not ent.name.endswith(_SCAFFOLD_FIZZLER_SUFFIXES),
                f'scaffolding cleanser leaked: {ent.name!r}',
            )


def _run_g5_fizzler_and_raycast(ctx: SmokeContext) -> str:
    """Verify split fizzler dedup, unioned bounds, door suppression, fizzler raycast."""
    map_name = ctx.config.g5_fizzler_map
    if not ctx.is_map_available(map_name):
        raise SkipGate(f'G5 fizzler map not installed locally: {map_name}')

    bendy = ctx.make_bendy()
    bendy.start_episode(map_name, obs_mode='global', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)
    _assert_foundation_hygiene(bendy)

    fiz21 = bendy.entities.where(cls='trigger_portal_cleanser', name='fiz21-brush')
    require(len(fiz21) == 1, f'expected 1 deduped fiz21-brush, got {len(fiz21)}')
    fiz21_h = float(fiz21[0].obb_maxs[2] - fiz21[0].obb_mins[2])
    require(
        fiz21_h >= 300.0,
        f'fiz21-brush Z span {fiz21_h:.1f}u not unioned (expected >=300u)',
    )

    fiz15 = bendy.entities.where(cls='trigger_portal_cleanser', name='fiz15-brush')
    require(len(fiz15) == 1, f'expected 1 deduped fiz15-brush, got {len(fiz15)}')
    fiz15_h = float(fiz15[0].obb_maxs[2] - fiz15[0].obb_mins[2])
    require(
        fiz15_h >= 200.0,
        f'fiz15-brush Z span {fiz15_h:.1f}u not unioned (expected >=200u)',
    )
    require(
        fiz15[0].state.get('active') is True,
        f'fiz15-brush not active: {fiz15[0].state}',
    )

    ent_door = bendy.entities.by_name('@entrance_door')
    require(
        ent_door is not None and isinstance(ent_door.state.get('open'), bool),
        f'@entrance_door missing bool open state: {ent_door}',
    )

    bendy.goto([1344.0, 256.0, 128.0])
    aim = np.array(
        [fiz15[0].pos[0], fiz15[0].pos[1], bendy.me.eye_pos[2]], dtype=np.float32
    )
    bendy.look_at(aim)
    hit_fiz = bendy.raycast(bendy.me.yaw, bendy.me.pitch)
    require(
        hit_fiz.hit and not hit_fiz.out_of_fov,
        f'fizzler raycast failed: {hit_fiz}',
    )
    require(
        hit_fiz.surface == 'fizzler',
        f'expected fizzler surface, got {hit_fiz.surface!r}',
    )
    require(not hit_fiz.portalable, 'active fizzler reported portalable=True')
    require(
        hit_fiz.hit_mark == fiz15[0].mark,
        f'fizzler hit_mark {hit_fiz.hit_mark} != {fiz15[0].mark}',
    )

    hit_thru = bendy.raycast(bendy.me.yaw, bendy.me.pitch, ignore_transparent=True)
    require(
        hit_thru.hit and not hit_thru.out_of_fov,
        f'ignore_transparent fizzler raycast failed: {hit_thru}',
    )
    require(
        hit_thru.surface != 'fizzler',
        'ignore_transparent=True stopped on active fizzler',
    )
    require(
        hit_thru.dist > hit_fiz.dist + 32.0,
        f'ignore_transparent dist {hit_thru.dist:.1f}u <= fizzler {hit_fiz.dist:.1f}u',
    )

    return (
        f'fizzler dedup ok (fiz21_z={fiz21_h:.0f}u, '
        f'raycast fizzler={hit_fiz.dist:.0f}u -> '
        f'{hit_thru.surface}@{hit_thru.dist:.0f}u)'
    )


def _run_g5_door_and_egocentric(ctx: SmokeContext) -> str:
    """Verify real door open flip, scaffolding suppression, egocentric, and .p2sav."""
    map_name = ctx.config.g5_door_map
    if not ctx.is_map_available(map_name):
        raise SkipGate(f'G5 door map not installed locally: {map_name}')

    bendy = ctx.make_bendy(max_rollbacks=5)
    bendy.start_episode(map_name, obs_mode='global', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)
    _assert_foundation_hygiene(bendy)

    chdr37 = bendy.entities.by_name('chdr37-door')
    bt38 = bendy.entities.by_name('bt38-btn')
    require(chdr37 is not None, 'chdr37-door not found')
    require(bt38 is not None, 'bt38-btn not found')
    require(
        chdr37.state.get('open') is False,
        f'chdr37-door started open: {chdr37.state}',
    )

    chdr85 = bendy.entities.by_name('chdr85-door')
    bendy.goto([3008.0, 180.0, 256.0])
    bendy.look_at([3008.0, 180.0, 318.0])
    bendy.wait(30)
    if chdr85 is not None and not bendy.entities[chdr85.mark].state.get('open'):
        try:
            bendy.move('forward', 25)
        except ActionError:
            pass
        bendy.use()
        bendy.wait(60)
    if chdr85 is not None:
        require(
            bendy.entities[chdr85.mark].state.get('open') is True,
            f'chdr85-door failed to open: {bendy.entities[chdr85.mark].state}',
        )
        bendy.wait(60)

    bendy.goto([2896.0, 192.0, 256.0])
    bendy.goto([3008.0, 320.0, 256.0])
    bendy.goto([3008.0, 608.0, 256.0])
    me_pos_str = tuple(round(float(v), 1) for v in bendy.me.pos)
    require(
        float(bendy.me.pos[1]) > 520.0,
        f'failed to cross chdr85-door: me.pos={me_pos_str}',
    )
    bendy.goto([2944.0, 1088.0, 256.0])
    _step_onto_floor_button(bendy, bt38)
    bendy.wait(60)
    bt38_dist = float(np.linalg.norm(bt38.pos[:2] - bendy.me.pos[:2]))
    me_pos_str = tuple(round(float(v), 1) for v in bendy.me.pos)
    require(
        bendy.entities[bt38.mark].state.get('pressed') is True,
        f'bt38-btn not pressed: {bendy.entities[bt38.mark].state} '
        f'(me.pos={me_pos_str}, dist={bt38_dist:.1f}u)',
    )
    require(
        bendy.entities[chdr37.mark].state.get('open') is True,
        f'chdr37-door did not open after bt38-btn: {bendy.entities[chdr37.mark].state}',
    )

    bendy.start_episode(map_name, obs_mode='egocentric', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)
    _assert_foundation_hygiene(bendy)
    require(
        all(e.seen for e in bendy.entities) and all(p.seen for p in bendy.panels),
        'egocentric mode leaked unseen items',
    )
    for yaw in (0.0, 90.0, 180.0, -90.0):
        bendy.look(yaw=yaw, pitch=0.0)
    require(
        all(e.seen for e in bendy.entities) and all(p.seen for p in bendy.panels),
        'egocentric mode leaked unseen items after sweep',
    )
    for door in bendy.entities.where(cls='prop_testchamber_door'):
        require(
            isinstance(door.state.get('open'), bool),
            f'door {door.mark} missing bool open state in egocentric mode',
        )

    load_ms = _verify_p2sav_roundtrip(
        ctx,
        bendy,
        'g5_ego_door',
        expect_portals=False,
        expect_held=False,
    )
    require(
        all(e.seen for e in bendy.entities) and all(p.seen for p in bendy.panels),
        'egocentric .p2sav restore leaked unseen items',
    )
    return f'door chdr37 open False->True ok, ego + .p2sav ({load_ms:.0f}ms)'


def _g5_goto(bendy: Bendy, target: Any, step: str) -> None:
    """Run goto with step and player-position context on ActionError."""
    try:
        bendy.goto(target)
    except ActionError as exc:
        pos_s = tuple(round(float(v), 1) for v in bendy.me.pos)
        raise CheckError(f'{step}: {exc} (me.pos={pos_s})') from exc


def _run_g5_surfaces(ctx: SmokeContext) -> str:
    """Verify Raycast classifies glass, grating, goo, and portalable behind glass."""
    map_name = ctx.config.g5_surface_map
    if not ctx.is_map_available(map_name):
        raise SkipGate(f'G5 surface map not installed locally: {map_name}')

    bendy = ctx.make_bendy()
    bendy.start_episode(map_name, obs_mode='global', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)
    _assert_foundation_hygiene(bendy)
    me_pos_s = tuple(round(float(v), 1) for v in bendy.me.pos)
    require(
        float(bendy.me.pos[0]) > 140.0,
        f'1553906433 airlock did not clear: me.pos={me_pos_s}',
    )

    fiz7 = bendy.entities.where(cls='trigger_portal_cleanser', name='fiz7-brush')
    require(len(fiz7) == 1, f'expected 1 deduped fiz7-brush, got {len(fiz7)}')
    fiz7_h = float(fiz7[0].obb_maxs[2] - fiz7[0].obb_mins[2])
    require(fiz7_h >= 300.0, f'fiz7-brush Z span {fiz7_h:.1f}u not unioned (>=300u)')

    _g5_goto(bendy, [192.0, 448.0, 256.0], '1553906433 west-of-panel')
    _g5_goto(bendy, [544.0, 608.0, 256.0], '1553906433 glass-vantage')
    bendy.look_at([640.0, 608.0, 320.0])
    hit_glass = bendy.raycast(bendy.me.yaw, bendy.me.pitch)
    require(
        hit_glass.hit and not hit_glass.out_of_fov,
        f'glass raycast failed: {hit_glass}',
    )
    require(
        hit_glass.surface == 'glass',
        f'expected surface=glass, got {hit_glass.surface!r}',
    )
    require(not hit_glass.portalable, 'glass reported portalable=True')

    hit_behind = bendy.raycast(bendy.me.yaw, bendy.me.pitch, ignore_transparent=True)
    require(
        hit_behind.hit and not hit_behind.out_of_fov,
        f'ignore_transparent glass raycast failed: {hit_behind}',
    )
    require(
        hit_behind.dist > hit_glass.dist + 32.0,
        f'ignore_transparent dist {hit_behind.dist:.1f}u '
        f'<= glass {hit_glass.dist:.1f}u',
    )
    require(
        hit_behind.portalable and hit_behind.surface == 'portalable',
        f'expected portalable behind glass, got {hit_behind.surface!r} '
        f'(portalable={hit_behind.portalable})',
    )

    _g5_goto(bendy, [448.0, 656.0, 256.0], '1553906433 pre-laser')
    bendy.look(yaw=90.0, pitch=0.0)
    try:
        bendy.move('forward', 35, jump=True)
    except ActionError as exc:
        pos_s = tuple(round(float(v), 1) for v in bendy.me.pos)
        raise CheckError(f'1553906433 laser-jump: {exc} (me.pos={pos_s})') from exc
    _g5_goto(bendy, [448.0, 928.0, 256.0], '1553906433 grate-goo-vantage')
    bendy.look_at([448.0, 1728.0, 255.0])
    hit_grate = bendy.raycast(bendy.me.yaw, bendy.me.pitch)
    require(
        hit_grate.hit and not hit_grate.out_of_fov,
        f'grating raycast failed: {hit_grate}',
    )
    require(
        hit_grate.surface == 'grating',
        f'expected surface=grating, got {hit_grate.surface!r}',
    )
    require(not hit_grate.portalable, 'grating reported portalable=True')

    hit_past_grate = bendy.raycast(
        bendy.me.yaw, bendy.me.pitch, ignore_transparent=True
    )
    require(
        hit_past_grate.hit and not hit_past_grate.out_of_fov,
        f'ignore_transparent grating raycast failed: {hit_past_grate}',
    )
    require(
        hit_past_grate.surface != 'grating',
        'ignore_transparent=True stopped on grating',
    )
    require(
        hit_past_grate.dist > hit_grate.dist + 16.0,
        f'ignore_transparent dist {hit_past_grate.dist:.1f}u '
        f'<= grating {hit_grate.dist:.1f}u',
    )

    bendy.look_at([448.0, 1440.0, 96.0])
    hit_goo = bendy.raycast(bendy.me.yaw, bendy.me.pitch)
    require(hit_goo.hit and not hit_goo.out_of_fov, f'goo raycast failed: {hit_goo}')
    require(hit_goo.surface == 'goo', f'expected surface=goo, got {hit_goo.surface!r}')
    require(not hit_goo.portalable, 'goo reported portalable=True')

    return (
        f'surfaces ok (glass@{hit_glass.dist:.0f}u->portalable@{hit_behind.dist:.0f}u, '
        f'grating@{hit_grate.dist:.0f}u->{hit_past_grate.surface}'
        f'@{hit_past_grate.dist:.0f}u, goo@{hit_goo.dist:.0f}u)'
    )


def run_gate_g5(ctx: SmokeContext) -> str:
    """Run G5 foundation & Raycast surface verification across canonical maps."""
    parts: list[str] = []
    skipped: list[str] = []

    for fn in (
        _run_g5_fizzler_and_raycast,
        _run_g5_door_and_egocentric,
        _run_g5_surfaces,
    ):
        try:
            parts.append(fn(ctx))
        except SkipGate as exc:
            skipped.append(str(exc))

    if not parts and skipped:
        raise SkipGate('; '.join(skipped))
    if skipped:
        parts.extend(f'SKIP({s})' for s in skipped)
    return '; '.join(parts)


def _run_g6_bridges_portal_and_ego(ctx: SmokeContext) -> str:
    """Verify bridge sensing, raycast, portal clone, walk over goo, ego + .p2sav."""
    map_name = ctx.config.g6_bridge_map
    if not ctx.is_map_available(map_name):
        raise SkipGate(f'G6 bridge map not installed locally: {map_name}')

    bendy = ctx.make_bendy(max_rollbacks=5)
    bendy.start_episode(map_name, obs_mode='global', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)

    proj = bendy.entities.first(cls='prop_wall_projector')
    require(proj is not None, 'no prop_wall_projector on 1528060246')
    require(
        proj.state.get('active') is True,
        f'bridge projector not active: {proj.state}',
    )
    primaries = [b for b in bendy.bridges if b.source == 'emitter' and b.segment == 0]
    require(bool(primaries), f'no primary bridge in bendy.bridges: {bendy.bridges}')
    b0 = primaries[0]
    require(b0.kind == 'floor', f'expected floor bridge, got {b0.kind!r}')
    require(b0.corners.shape == (4, 3), f'bad bridge corners shape {b0.corners.shape}')
    require(
        b0.emitter_mark == proj.mark,
        f'bridge emitter_mark {b0.emitter_mark} != projector {proj.mark}',
    )
    require(
        float(np.linalg.norm(b0.uv(0.5, 0.5) - b0.center)) < 1e-2,
        'bridge uv(0.5, 0.5) != center',
    )
    u_rt, v_rt = b0.world_to_uv(b0.uv(0.25, 0.75))
    require(
        abs(u_rt - 0.25) < 1e-2 and abs(v_rt - 0.75) < 1e-2,
        f'bridge world_to_uv round-trip failed: ({u_rt:.3f}, {v_rt:.3f})',
    )

    _g5_goto(bendy, [448.0, 192.0, 384.0], '1528060246 bridge-vantage')
    bendy.look_at(b0.center)
    hit_br = bendy.raycast(bendy.me.yaw, bendy.me.pitch)
    require(hit_br.hit and not hit_br.out_of_fov, f'bridge raycast failed: {hit_br}')
    require(
        hit_br.surface == 'bridge',
        f'expected surface=bridge, got {hit_br.surface!r}',
    )
    require(not hit_br.portalable, 'bridge reported portalable=True')

    hit_thru = bendy.raycast(bendy.me.yaw, bendy.me.pitch, ignore_transparent=True)
    require(
        hit_thru.hit and not hit_thru.out_of_fov,
        f'ignore_transparent bridge raycast failed: {hit_thru}',
    )
    require(
        hit_thru.surface != 'bridge',
        'ignore_transparent=True stopped on light bridge',
    )
    require(
        hit_thru.dist > hit_br.dist + 32.0,
        f'ignore_transparent dist {hit_thru.dist:.1f}u <= bridge {hit_br.dist:.1f}u',
    )

    bendy.shoot('blue', [896.0, 576.0, 576.0])
    bendy.shoot('orange', [256.0, 0.0, 440.0])
    bendy.wait(15)
    require(bendy.portals.blue.linked, 'bridge portals did not link')
    clones = [
        b
        for b in bendy.bridges
        if b.segment >= 1 and b.source in ('blue', 'orange') and b.kind == 'floor'
    ]
    require(bool(clones), f'no portal-projected bridge clone: {bendy.bridges}')
    b1 = clones[0]
    require(
        b1.source == 'orange',
        f'expected orange bridge clone, got {b1.source!r}',
    )

    mount_pt = np.array([b1.center[0], 256.0, b1.center[2]], dtype=np.float32)
    _g5_goto(bendy, mount_pt, '1528060246 mount-clone-bridge')
    mid_pt = b1.uv(0.5, 0.5)
    _g5_goto(bendy, mid_pt, '1528060246 walk-bridge-over-goo')
    walk_y = float(bendy.me.pos[1])
    require(
        walk_y > 500.0 and abs(float(bendy.me.pos[2]) - float(b1.center[2])) < 16.0,
        f'did not reach bridge midpoint over goo: me.pos={bendy.me.pos}, '
        f'target={mid_pt}',
    )

    bendy.start_episode(map_name, obs_mode='egocentric', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)
    require(
        all(b.seen for b in bendy.bridges),
        'egocentric mode leaked unseen bridge',
    )
    bendy.look_at([448.0, 576.0, 528.0])
    require(
        bool(bendy.bridges) and all(b.seen for b in bendy.bridges),
        f'bridge not seen in egocentric mode: {bendy.bridges}',
    )
    bendy.look(yaw=_norm_deg(bendy.me.yaw + 180.0), pitch=0.0)
    require(
        not any(b.visible for b in bendy.bridges)
        and all(b.seen for b in bendy.bridges),
        f'bridge still visible or unseen after 180 deg turn: {bendy.bridges}',
    )
    saved_bridges = {(b.emitter_mark, b.segment) for b in bendy.bridges if b.seen}
    load_ms = _verify_p2sav_roundtrip(
        ctx,
        bendy,
        'g6_ego_bridge',
        expect_portals=False,
        expect_held=False,
    )
    restored_bridges = {(b.emitter_mark, b.segment) for b in bendy.bridges if b.seen}
    require(
        not any(b.visible for b in bendy.bridges)
        and all(b.seen for b in bendy.bridges)
        and saved_bridges <= restored_bridges,
        f'seen_bridges lost across .p2sav: {saved_bridges} -> {restored_bridges}',
    )
    return (
        f'bridges ok (raycast bridge@{hit_br.dist:.0f}u->{hit_thru.surface}, '
        f'clone={b1.source} walk_y={walk_y:.0f}, ego+.p2sav {load_ms:.0f}ms)'
    )


def _run_g6_bridge_place(ctx: SmokeContext) -> str:
    """Verify grabbing a cube and placing it cleanly on a light bridge over goo."""
    map_name = ctx.config.g6_bridge_place_map
    if not ctx.is_map_available(map_name):
        raise SkipGate(f'G6 bridge-place map not installed locally: {map_name}')

    bendy = ctx.make_bendy()
    bendy.start_episode(map_name, obs_mode='global', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)

    b0 = next(
        (b for b in bendy.bridges if b.source == 'emitter' and b.kind == 'floor'),
        None,
    )
    require(b0 is not None, f'no floor bridge on 1397670623: {bendy.bridges}')
    cube: Entity | None = None
    for _ in range(6):
        cube = bendy.entities.first(cls='prop_weighted_cube')
        if (
            cube is not None
            and float(cube.pos[2]) < 300.0
            and float(np.linalg.norm(cube.vel)) < 5.0
        ):
            break
        bendy.wait(20)
    require(cube is not None, 'no prop_weighted_cube on 1397670623')
    cube = bendy.entities[cube.mark]
    require(
        float(cube.pos[2]) < 300.0,
        f'1397670623 cube did not settle on floor: pos={cube.pos}',
    )

    _g5_goto(bendy, [192.0, 768.0, 256.0], '1397670623 approach-cube')
    _g5_goto(bendy, bendy.entities[cube.mark].pos, '1397670623 goto-cube')
    bendy.grab(cube)
    require(bendy.me.held_mark == cube.mark, 'failed to grab cube on 1397670623')

    bz = float(b0.center[2])
    bx = float(b0.center[0])
    _g5_goto(bendy, [448.0, 960.0, 256.0], '1397670623 approach-bridge')
    _g5_goto(bendy, [bx, 960.0, bz], '1397670623 mount-bridge')
    _g5_goto(bendy, [bx, 1120.0, bz], '1397670623 bridge-over-goo')
    require(
        1024.0 < float(bendy.me.pos[1]) < 1408.0
        and abs(float(bendy.me.pos[2]) - bz) < 16.0,
        f'not standing on bridge over goo: me.pos={bendy.me.pos}, bz={bz:.1f}',
    )

    place_pt = np.array([bx, 1184.0, bz], dtype=np.float32)
    bendy.place(place_pt)
    require(bendy.me.held_mark is None, 'held_mark not cleared after bridge place()')
    placed = bendy.entities[cube.mark]
    require(
        abs(float(placed.pos[2]) - bz) < 36.0,
        f'placed cube z={placed.pos[2]:.1f} drifted from bridge z={bz:.1f}',
    )
    return (
        f'bridge place ok (cube={cube.mark} '
        f'at y={placed.pos[1]:.0f}, z={placed.pos[2]:.0f})'
    )


def _run_g6_funnels_and_ego(ctx: SmokeContext) -> str:
    """Verify funnels, polarity flip, portal clone, in_funnel/NOT_GROUND, ego+.p2sav."""
    map_name = ctx.config.g6_funnel_map
    if not ctx.is_map_available(map_name):
        raise SkipGate(f'G6 funnel map not installed locally: {map_name}')

    bendy = ctx.make_bendy(max_rollbacks=5)
    bendy.start_episode(map_name, obs_mode='global', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)

    tbeam = bendy.entities.by_name('tbeam23-tbeam')
    btn24 = bendy.entities.by_name('button24-button')
    require(tbeam is not None, 'tbeam23-tbeam not found')
    require(btn24 is not None, 'button24-button not found')
    require(
        tbeam.state.get('active') is True and tbeam.state.get('reversed') is False,
        f'unexpected initial tbeam state: {tbeam.state}',
    )
    f0 = next(
        (f for f in bendy.funnels if f.emitter_mark == tbeam.mark and f.segment == 0),
        None,
    )
    require(f0 is not None, f'no primary funnel for tbeam23: {bendy.funnels}')
    require(
        f0.source == 'emitter' and not f0.reversed and f0.speed > 0.0,
        f'unexpected primary funnel: {f0}',
    )
    require(
        f0.length > 200.0 and float(f0.flow_dir[2]) > 0.9,
        f'unexpected primary funnel geometry: len={f0.length:.1f}, flow={f0.flow_dir}',
    )

    _g5_goto(bendy, [704.0, 960.0, 128.0], '1447706644 down-stairs')
    _step_onto_floor_button(bendy, btn24)
    bendy.wait(20)
    require(
        bendy.entities[btn24.mark].state.get('pressed') is True,
        f'button24 not pressed: {bendy.entities[btn24.mark].state}',
    )
    require(
        bendy.entities[tbeam.mark].state.get('reversed') is True
        and float(bendy.entities[tbeam.mark].state.get('speed', 0.0)) < 0.0,
        f'tbeam did not reverse on button24: {bendy.entities[tbeam.mark].state}',
    )
    f_rev = next(
        (f for f in bendy.funnels if f.emitter_mark == tbeam.mark and f.segment == 0),
        None,
    )
    require(
        f_rev is not None and f_rev.reversed and float(f_rev.flow_dir[2]) < -0.9,
        f'funnel segment did not reflect polarity flip: {f_rev}',
    )

    _g5_goto(bendy, [704.0, 800.0, 128.0], '1447706644 step-off-btn24')
    bendy.wait(25)
    require(
        bendy.entities[tbeam.mark].state.get('reversed') is False,
        f'tbeam did not un-reverse: {bendy.entities[tbeam.mark].state}',
    )

    bendy.shoot('blue', [448.0, 704.0, 640.0])
    bendy.shoot('orange', [1024.0, 576.0, 192.0])
    bendy.wait(15)
    require(bendy.portals.blue.linked, 'funnel portals did not link')
    f_portal = next(
        (
            f
            for f in bendy.funnels
            if f.segment >= 1 and f.source == 'orange' and f.length > 100.0
        ),
        None,
    )
    require(
        f_portal is not None,
        f'no orange portal-projected funnel segment: {bendy.funnels}',
    )

    _g5_goto(bendy, [448.0, 792.0, 128.0], '1447706644 funnel-entry')
    for _ in range(3):
        if bendy.me.in_funnel and float(bendy.me.pos[2]) > 142.0:
            break
        bendy.look_at([448.0, 704.0, float(bendy.me.eye_pos[2])])
        try:
            bendy.move('forward', 25, jump=True)
        except ActionError:
            pass
        bendy.wait(10)
    require(
        bendy.me.in_funnel and float(bendy.me.pos[2]) > 142.0,
        f'player not lifted in funnel '
        f'(in_funnel={bendy.me.in_funnel}, me.pos={bendy.me.pos})',
    )

    got_not_ground = False
    try:
        bendy.goto([704.0, 800.0, 128.0])
    except ActionError as exc:
        require(
            exc.code == 'NOT_GROUND',
            f'expected NOT_GROUND in funnel goto, got {exc.code}: {exc.detail}',
        )
        got_not_ground = True
    require(got_not_ground, 'goto() while in_funnel did not fail fast with NOT_GROUND')

    z0 = float(bendy.me.pos[2])
    bendy.wait(30)
    z1 = float(bendy.me.pos[2])
    require(
        z1 > z0 + 30.0, f'funnel wait(30) did not lift player: z {z0:.1f}->{z1:.1f}'
    )

    bendy.look(yaw=0.0, pitch=0.0)
    bendy.move('forward', 35)
    require(
        float(bendy.me.pos[0]) > 495.0,
        f'funnel move exit failed: me.pos={bendy.me.pos}',
    )

    bendy.start_episode(map_name, obs_mode='egocentric', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)
    require(
        all(f.seen for f in bendy.funnels),
        'egocentric mode leaked unseen funnel',
    )
    _g5_goto(bendy, [704.0, 960.0, 128.0], '1447706644 ego-down-stairs')
    bendy.look_at([448.0, 704.0, 256.0])
    require(
        bool(bendy.funnels) and all(f.seen for f in bendy.funnels),
        f'funnel not seen in egocentric mode: {bendy.funnels}',
    )
    bendy.look(yaw=_norm_deg(bendy.me.yaw + 180.0), pitch=0.0)
    require(
        not any(f.visible for f in bendy.funnels)
        and all(f.seen for f in bendy.funnels),
        f'funnel still visible or unseen after 180 deg turn: {bendy.funnels}',
    )
    saved_funnels = {(f.emitter_mark, f.segment) for f in bendy.funnels if f.seen}
    load_ms = _verify_p2sav_roundtrip(
        ctx,
        bendy,
        'g6_ego_funnel',
        expect_portals=False,
        expect_held=False,
    )
    restored_funnels = {(f.emitter_mark, f.segment) for f in bendy.funnels if f.seen}
    require(
        not any(f.visible for f in bendy.funnels)
        and all(f.seen for f in bendy.funnels)
        and saved_funnels <= restored_funnels,
        f'seen_funnels lost across .p2sav: {saved_funnels} -> {restored_funnels}',
    )
    return (
        f'funnels ok (rev flip, portal={f_portal.source}, '
        f'in_funnel+NOT_GROUND dz={z1 - z0:.0f}u, ego+.p2sav {load_ms:.0f}ms)'
    )


def run_gate_g6(ctx: SmokeContext) -> str:
    """Run G6 continuous-field verification: bridges, funnels, provenance, ego."""
    parts: list[str] = []
    skipped: list[str] = []

    for fn in (
        _run_g6_bridges_portal_and_ego,
        _run_g6_bridge_place,
        _run_g6_funnels_and_ego,
    ):
        try:
            parts.append(fn(ctx))
        except SkipGate as exc:
            skipped.append(str(exc))

    if not parts and skipped:
        raise SkipGate('; '.join(skipped))
    if skipped:
        parts.extend(f'SKIP({s})' for s in skipped)
    return '; '.join(parts)


def _exec_setup(
    ctx: SmokeContext, bendy: Bendy, cmd: str, *, wait_ticks: int = 5
) -> None:
    """Run a harness setup console command and refresh Bendy's snapshot."""
    ctx.transport.execute_command(f'sv_cheats 1; {cmd}')
    bendy.wait(wait_ticks)


def _wait_cube_settle(
    bendy: Bendy,
    cube_mark: int,
    *,
    max_z: float,
    rounds: int = 12,
    ticks: int = 20,
) -> Entity:
    """Wait until a dropped cube lands below max_z and stops moving."""
    cube = bendy.entities[cube_mark]
    for _ in range(rounds):
        prev_pos = cube.pos.copy()
        bendy.wait(ticks)
        cube = bendy.entities[cube_mark]
        moved = float(np.linalg.norm(cube.pos - prev_pos))
        if (
            float(cube.pos[2]) < max_z
            and moved < 2.0
            and float(np.linalg.norm(cube.vel)) < 5.0
        ):
            break
    return cube


def _run_g7_catapult_piston_and_cube_btn(ctx: SmokeContext) -> str:
    """Verify catapult filter/launch, parent-chained leaf piston, and cube button."""
    map_name = DEFAULT_G7_CATAPULT_MAP
    if ctx.config.check_local_maps and not map_is_installed(map_name):
        raise SkipGate(f'G7 catapult map not installed locally: {map_name}')

    bendy = ctx.make_bendy()
    bendy.start_episode(map_name, obs_mode='global', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)

    cats = bendy.entities.where('trigger_catapult')
    require(
        not any('fiz19' in e.name for e in cats),
        f'noise catapult fiz19-brush was not filtered: {[e.name for e in cats]}',
    )
    fp17 = bendy.entities.by_name('fp17-trigger')
    require(
        fp17 is not None and fp17.cls == 'trigger_catapult',
        f'fp17-trigger missing from entities: {cats}',
    )
    assert fp17 is not None
    lt = fp17.state.get('launch_target')
    require(
        fp17.state.get('active') is True
        and lt is not None
        and float(np.linalg.norm(lt - np.array((0.0, 704.0, 448.0)))) < 16.0
        and float(fp17.state.get('player_speed', 0.0)) > 800.0
        and abs(float(np.linalg.norm(fp17.state['launch_dir'])) - 1.0) < 1e-3,
        f'bad fp17-trigger state: {fp17.state}',
    )

    movers = bendy.entities.where('func_movelinear')
    require(
        not any(
            'elev_exit' in e.name or 'pist1' in e.name or 'pist2' in e.name
            for e in movers
        ),
        f'non-leaf or elevator movelinear leaked: {[e.name for e in movers]}',
    )
    pist = bendy.entities.by_name('pl89-pist3')
    require(
        pist is not None and pist.cls == 'func_movelinear',
        f'pl89-pist3 missing from func_movelinear: {[e.name for e in movers]}',
    )
    assert pist is not None
    p_start = pist.state['start_pos']
    p_end = pist.state['end_pos']
    pist_span = float(p_end[2] - p_start[2])
    require(
        abs(float(p_start[2]) + 64.0) < 16.0
        and abs(float(p_end[2]) - 320.0) < 16.0
        and pist_span > 350.0
        and abs(float(pist.state['speed']) - 150.0) < 10.0
        and pist.state['phase'] == 'start',
        f'pl89-pist3 parent-chained bounds wrong: {pist.state}',
    )

    _g5_goto(bendy, [1856.0, 320.0, 640.0], '1532030374 grate-vantage')
    bendy.shoot('blue', [1984.0, 384.0, 704.0])
    bendy.shoot('orange', [1216.0, 320.0, 896.0])
    bendy.wait(10)
    require(bendy.portals.blue.linked, '1532030374 portals did not link through grate')
    bendy.traverse('blue')
    bendy.wait(60)
    require(
        float(bendy.me.pos[2]) < 430.0,
        f'portal drop onto z=384 deck failed: me.pos={bendy.me.pos}',
    )

    bt15 = bendy.entities.by_name('bt15-btn')
    require(
        bt15 is not None
        and bt15.cls == 'prop_floor_cube_button'
        and bt15.state.get('pressed') is False,
        f'bt15-btn missing or pre-pressed: {bt15}',
    )
    assert bt15 is not None
    _g5_goto(bendy, [1344.0, 576.0, 384.0], '1532030374 to-bt28-1')
    _g5_goto(bendy, [1344.0, 944.0, 384.0], '1532030374 to-bt28-2')
    bt28 = bendy.entities.by_name('bt28-output')
    require(bt28 is not None, 'bt28-output dropper button missing')
    assert bt28 is not None
    bendy.press(bt28)
    cube = bendy.entities.first('prop_weighted_cube')
    require(cube is not None, 'cd27-box missing after bt28 press')
    assert cube is not None
    cube = _wait_cube_settle(bendy, cube.mark, max_z=460.0)
    _g5_goto(bendy, [1344.0, 768.0, 384.0], '1532030374 to-cd27')
    bendy.grab(cube)
    _g5_goto(bendy, bt15.pos, '1532030374 carry-to-bt15')
    bendy.place(bt15.pos, yaw=0.0)
    bendy.wait(15)
    bt15_after = bendy.entities[bt15.mark]
    require(
        bt15_after.state.get('pressed') is True,
        f'prop_floor_cube_button bt15-btn did not press: {bt15_after.state}',
    )

    _g5_goto(bendy, [1344.0, 576.0, 384.0], '1532030374 pit-detour-1')
    _g5_goto(bendy, [1056.0, 576.0, 384.0], '1532030374 pit-detour-2')
    _g5_goto(bendy, [1056.0, 704.0, 384.0], '1532030374 fp17-approach')
    bendy.goto(fp17.pos)
    v_launch = float(np.linalg.norm(bendy.me.vel))
    vx_launch = float(bendy.me.vel[0])
    vz_launch = float(bendy.me.vel[2])
    require(
        v_launch > 600.0 and vx_launch < -400.0 and vz_launch > 200.0,
        f'goto(fp17) did not preserve launch momentum: vel={bendy.me.vel}',
    )
    x0 = float(bendy.me.pos[0])
    bendy.wait(3)
    require(
        float(bendy.me.pos[0]) < x0 - 20.0,
        f'faith plate flight did not coast west: x {x0:.1f}->{bendy.me.pos[0]:.1f}',
    )
    return (
        f'catapult+piston+cube_btn ok (fp17 v={v_launch:.0f}u/s -> '
        f'x={bendy.me.pos[0]:.0f}, pl89_span={pist_span:.0f}u, bt15=True)'
    )


def _run_g7_moving_platform_and_ego(ctx: SmokeContext) -> str:
    """Verify raillift filter, moving goto on/off + place, and ego + .p2sav."""
    map_name = DEFAULT_G7_MOVER_MAP
    if ctx.config.check_local_maps and not map_is_installed(map_name):
        raise SkipGate(f'G7 mover map not installed locally: {map_name}')

    bendy = ctx.make_bendy()
    bendy.start_episode(map_name, obs_mode='global', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)

    movers = bendy.entities.where('func_movelinear')
    require(
        not any('elev_exit' in e.name for e in movers),
        f'elev_exit was not filtered out: {[e.name for e in movers]}',
    )
    lift = bendy.entities.by_name('raillift59-track_lift_movelinear')
    require(
        lift is not None and lift.cls == 'func_movelinear',
        f'raillift59 missing: {[e.name for e in movers]}',
    )
    assert lift is not None
    require(
        abs(float(lift.state['start_pos'][0]) - 1856.0) < 16.0
        and abs(float(lift.state['end_pos'][0]) - 2752.0) < 16.0
        and abs(float(lift.state['speed']) - 100.0) < 5.0
        and lift.state['moving'] is False
        and lift.state['phase'] == 'start',
        f'raillift59 initial state wrong: {lift.state}',
    )

    _exec_setup(
        ctx,
        bendy,
        'ent_fire le9-laser TurnOff; ent_fire fiz28-brush Disable; '
        'ent_fire delay55 SetStateATrue; setpos_exact 1856 1388 132',
        wait_ticks=35,
    )
    _exec_setup(
        ctx,
        bendy,
        'ent_fire cd13-box* AddOutput "origin 1856 1420 152"',
        wait_ticks=15,
    )
    cube = bendy.entities.by_name('cd13-box')
    require(cube is not None, 'cd13-box missing on 1686428355')
    assert cube is not None
    bendy.grab(cube)

    _exec_setup(
        ctx,
        bendy,
        'ent_fire raillift59-track_lift_movelinear SetPosition 1',
        wait_ticks=4,
    )
    lift_mv = bendy.entities[lift.mark]
    require(
        lift_mv.state['moving'] is True and lift_mv.state['phase'] == 'to_end',
        f'raillift59 did not start moving to_end: {lift_mv.state}',
    )

    bendy.place([float(lift_mv.pos[0]), 1448.0, 128.0])
    cube_placed = bendy.entities[cube.mark]
    require(
        bendy.me.held_mark is None and abs(float(cube_placed.pos[1]) - 1472.0) < 72.0,
        f'moving-platform place() missed deck: cube.pos={cube_placed.pos}',
    )

    lift_now = bendy.entities[lift.mark]
    require(
        lift_now.state['moving'] is True,
        f'raillift59 stopped before boarding: {lift_now.state}',
    )
    bendy.goto([float(lift_now.pos[0]) + 16.0, 1472.0, 128.0])
    require(
        abs(float(bendy.me.pos[1]) - 1472.0) < 72.0,
        f'goto onto moving raillift59 missed platform: me.pos={bendy.me.pos}',
    )

    x_on = float(bendy.me.pos[0])
    bendy.wait(20)
    x_rode = float(bendy.me.pos[0])
    require(
        x_rode > x_on + 15.0,
        f'riding raillift59 did not carry player east: x {x_on:.1f}->{x_rode:.1f}',
    )

    _exec_setup(
        ctx,
        bendy,
        'ent_fire raillift59-track_lift_movelinear SetPosition 0',
        wait_ticks=5,
    )
    lift_rev = bendy.entities[lift.mark]
    require(
        lift_rev.state['moving'] is True and lift_rev.state['phase'] == 'to_start',
        f'raillift59 did not reverse to_start: {lift_rev.state}',
    )
    for _ in range(12):
        if float(bendy.me.pos[0]) < 2000.0:
            break
        bendy.wait(15)
    off_x = float(np.clip(bendy.me.pos[0], 1856.0, 1984.0))
    bendy.goto([off_x, 1344.0, 128.0])
    require(
        float(bendy.me.pos[1]) < 1412.0,
        f'goto off moving raillift59 failed: me.pos={bendy.me.pos}',
    )

    bendy.start_episode(map_name, obs_mode='egocentric', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)
    require(
        all(e.seen for e in bendy.entities.where('func_movelinear')),
        'egocentric mode leaked unseen func_movelinear',
    )
    _exec_setup(ctx, bendy, 'setpos_exact 1856 1344 132', wait_ticks=40)
    bendy.look_at([1856.0, 1472.0, 128.0])
    ego_lift = bendy.entities.by_name('raillift59-track_lift_movelinear')
    require(
        ego_lift is not None and ego_lift.seen is True,
        f'raillift59 not seen in egocentric mode: {ego_lift}',
    )
    assert ego_lift is not None
    bendy.look(yaw=_norm_deg(bendy.me.yaw + 180.0), pitch=45.0)
    bendy.wait(5)
    ego_away = bendy.entities[ego_lift.mark]
    require(
        ego_away.visible is False and ego_away.seen is True,
        f'raillift59 still visible after 180 deg turn: {ego_away}',
    )
    load_ms = _verify_p2sav_roundtrip(
        ctx,
        bendy,
        'g7_ego_mover',
        expect_portals=False,
        expect_held=False,
    )
    ego_restored = bendy.entities.get(ego_lift.mark)
    require(
        ego_restored is not None
        and ego_restored.visible is False
        and ego_restored.seen is True,
        f'raillift59 seen/visible state wrong after .p2sav: {ego_restored}',
    )
    return (
        f'mover ok (raillift59 ride dx={x_rode - x_on:.0f}u on/off + place, '
        f'ego+.p2sav {load_ms:.0f}ms)'
    )


def _run_g7_turret_unnamed_and_buttons(ctx: SmokeContext) -> str:
    """Verify Hammer unnamed plates, turret grab/tip, and ball button flip."""
    bits: list[str] = []

    if not ctx.config.check_local_maps or map_is_installed(DEFAULT_G7_HAMMER_MAP):
        bendy = ctx.make_bendy()
        bendy.start_episode(
            DEFAULT_G7_HAMMER_MAP,
            obs_mode='global',
            auto_save_start=False,
            skip_airlock=False,
        )
        cats = bendy.entities.where('trigger_catapult')
        unnamed = [e for e in cats if e.name == '']
        require(
            len(unnamed) >= 2
            and all(e.state.get('launch_target') is not None for e in unnamed),
            f'unnamed Hammer faith plates missing: {cats}',
        )
        turrets = bendy.entities.where('npc_portal_turret_floor')
        require(
            bool(turrets)
            and all(
                t.state.get('alive') is True and t.state.get('tipped') is False
                for t in turrets
            ),
            f'above_01 turrets unexpected initial state: {turrets}',
        )
        under_btns = bendy.entities.where('prop_under_floor_button')
        require(
            bool(under_btns) and all('pressed' in b.state for b in under_btns),
            f'prop_under_floor_button missing or undecoded: {under_btns}',
        )
        bits.append(f'above_01(unnamed_fp={len(unnamed)}, under_btn={len(under_btns)})')

    if not ctx.config.check_local_maps or map_is_installed(DEFAULT_G7_TURRET_MAP):
        bendy = ctx.make_bendy()
        bendy.start_episode(
            DEFAULT_G7_TURRET_MAP, obs_mode='global', auto_save_start=False
        )
        _clear_corridor(bendy, ctx.config.corridor_ticks)
        _g5_goto(bendy, [832.0, 448.0, 256.0], 'cj-corridor-1')
        _g5_goto(bendy, [832.0, 48.0, 256.0], 'cj-office-door')
        bendy.look_at([832.0, 5.0, 313.0])
        bendy.use()
        bendy.wait(45)
        bendy.look_at([832.0, -40.0, float(bendy.me.eye_pos[2])])
        bendy.move('forward', 35)
        turret = bendy.entities.by_name('InstanceAuto1-turret')
        require(
            turret is not None
            and turret.cls == 'npc_portal_turret_floor'
            and turret.state.get('alive') is True
            and turret.state.get('tipped') is False,
            f'InstanceAuto1-turret missing or not upright: {turret}',
        )
        assert turret is not None
        bendy.grab(turret)
        require(
            bendy.me.held_mark == turret.mark,
            f'failed to grab turret {turret.mark}: held={bendy.me.held_mark}',
        )
        for pitch in (60.0, 72.0):
            bendy.look(yaw=-90.0, pitch=pitch)
            try:
                bendy.move('forward', 14)
            except ActionError:
                pass
            bendy.use()
            bendy.wait(150)
            t_now = bendy.entities[turret.mark]
            if t_now.state.get('tipped') is True and t_now.state.get('alive') is False:
                break
            if bendy.me.held_mark is None:
                bendy.grab(t_now)
        t_after = bendy.entities[turret.mark]
        require(
            t_after.state.get('tipped') is True
            and t_after.state.get('alive') is False
            and t_after.state.get('laser_on') is False,
            f'turret did not tip/die cleanly: ang={t_after.angles} {t_after.state}',
        )
        bits.append('turret(grab+tip alive=False)')

    if not ctx.config.check_local_maps or map_is_installed(DEFAULT_G7_BALL_BTN_MAP):
        bendy = ctx.make_bendy()
        bendy.start_episode(
            DEFAULT_G7_BALL_BTN_MAP, obs_mode='global', auto_save_start=False
        )
        _clear_corridor(bendy, ctx.config.corridor_ticks)
        _exec_setup(ctx, bendy, 'ent_fire trigger_portal_cleanser Disable')
        ball_btn = bendy.entities.by_name('button12-button')
        require(
            ball_btn is not None
            and ball_btn.cls == 'prop_floor_ball_button'
            and ball_btn.state.get('pressed') is False,
            f'button12-button missing or pre-pressed: {ball_btn}',
        )
        assert ball_btn is not None
        sphere = bendy.entities.first('prop_weighted_cube', cube_type='sphere')
        require(sphere is not None, 'sphere missing on 1462057267')
        assert sphere is not None
        sphere = _wait_cube_settle(bendy, sphere.mark, max_z=40.0, rounds=10)
        for step in range(3):
            sphere = bendy.entities[sphere.mark]
            if float(np.linalg.norm(sphere.pos - bendy.me.eye_pos)) <= 84.0:
                break
            _g5_goto(bendy, sphere.pos, f'1462057267 to-sphere-{step}')
        bendy.grab(bendy.entities[sphere.mark])
        _g5_goto(bendy, [192.0, 624.0, 0.0], '1462057267 to-ball-btn')
        bendy.place(ball_btn.pos)
        bendy.wait(20)
        ball_after = bendy.entities[ball_btn.mark]
        require(
            ball_after.state.get('pressed') is True,
            f'prop_floor_ball_button did not press: {ball_after.state}',
        )
        bits.append('ball_btn=True')

    if not bits:
        raise SkipGate('no G7 turret/Hammer/ball-button maps installed locally')
    return ', '.join(bits)


def run_gate_g7(ctx: SmokeContext) -> str:
    """Run G7 faith-plate, turret, moving-platform, and floor-button verification."""
    parts: list[str] = []
    skipped: list[str] = []

    for fn in (
        _run_g7_catapult_piston_and_cube_btn,
        _run_g7_moving_platform_and_ego,
        _run_g7_turret_unnamed_and_buttons,
    ):
        try:
            parts.append(fn(ctx))
        except SkipGate as exc:
            skipped.append(str(exc))

    if not parts and skipped:
        raise SkipGate('; '.join(skipped))
    if skipped:
        parts.extend(f'SKIP({s})' for s in skipped)
    return '; '.join(parts)


def _run_g8_gels_proprioception_and_ego(ctx: SmokeContext) -> str:
    """Verify sprayer dedup, painted cube, gel proprioception, MoveStop, and ego."""
    map_name = DEFAULT_G8_GEL_MAP
    if ctx.config.check_local_maps and not map_is_installed(map_name):
        raise SkipGate(f'G8 gel map not installed locally: {map_name}')

    bendy = ctx.make_bendy()
    bendy.start_episode(map_name, obs_mode='global', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)

    sprayers = bendy.entities.where('info_paint_sprayer')
    require(
        len(sprayers) == 3,
        f'expected 3 deduped info_paint_sprayer marks, got {len(sprayers)}: '
        f'{[s.name for s in sprayers]}',
    )
    require(
        all(s.name != '@pre_paint_sprayer' for s in sprayers),
        f'scaffolding @pre_paint_sprayer not suppressed: {[s.name for s in sprayers]}',
    )
    pd15 = bendy.entities.by_name('pd15-sprayer')
    pd23 = bendy.entities.by_name('pd23-sprayer')
    pd41 = bendy.entities.by_name('pd41-sprayer')
    require(
        pd15 is not None
        and pd15.state == {'active': True, 'paint_type': 'bounce'}
        and pd23 is not None
        and pd23.state == {'active': False, 'paint_type': 'speed'}
        and pd41 is not None
        and pd41.state == {'active': False, 'paint_type': 'speed'},
        f'unexpected sprayer states: {[(s.name, s.state) for s in sprayers]}',
    )
    assert pd23 is not None

    _exec_setup(ctx, bendy, 'ent_fire pd23-sprayer Start', wait_ticks=150)
    require(
        bendy.entities[pd23.mark].state.get('active') is True,
        f'pd23-sprayer did not activate: {bendy.entities[pd23.mark].state}',
    )

    _exec_setup(ctx, bendy, 'setpos_exact 192 704 132', wait_ticks=10)
    require(
        bendy.me.on_ground and bendy.me.paint_power == 'speed',
        f'expected grounded speed gel at (192,704,128), got '
        f'on_ground={bendy.me.on_ground} paint_power={bendy.me.paint_power!r}',
    )

    _exec_setup(ctx, bendy, 'setpos_exact 144 704 132', wait_ticks=5)
    bendy.look_at([192.0, 704.0, 128.0])
    _exec_setup(ctx, bendy, 'ent_create_portal_weighted_cube', wait_ticks=90)
    painted = bendy.entities.where('prop_weighted_cube', paint_type='speed')
    require(
        bool(painted),
        f'no orange-painted cube under pd23-sprayer: '
        f'{[(c.mark, c.state) for c in bendy.entities.where("prop_weighted_cube")]}',
    )

    _exec_setup(ctx, bendy, 'setpos_exact 1728 192 132', wait_ticks=15)
    bendy.look(yaw=180.0, pitch=0.0)
    res_b = bendy.move('forward', 120, stop_on='edge_jump')
    require(
        res_b.ticks_elapsed < 120
        and not bendy.me.on_ground
        and float(bendy.me.vel[2]) > 150.0,
        f'blue gel edge_jump did not exit mid-flight: '
        f'ticks={res_b.ticks_elapsed} on_ground={bendy.me.on_ground} '
        f'vel={bendy.me.vel} detail={res_b.detail!r}',
    )
    res_bl = bendy.move('forward', 150, stop_on='landed')
    require(
        res_bl.ticks_elapsed < 150 and bendy.me.on_ground,
        f'blue gel landed did not ground: ticks={res_bl.ticks_elapsed} '
        f'on_ground={bendy.me.on_ground} detail={res_bl.detail!r}',
    )

    res_air = bendy.move('forward', 30, jump=True, stop_on='airborne')
    require(
        res_air.ticks_elapsed < 15 and not bendy.me.on_ground,
        f'stop_on=airborne failed: ticks={res_air.ticks_elapsed} '
        f'on_ground={bendy.me.on_ground}',
    )
    res_al = bendy.move('forward', 60, stop_on='landed')
    require(
        res_al.ticks_elapsed < 60 and bendy.me.on_ground,
        f'stop_on=landed after jump failed: ticks={res_al.ticks_elapsed} '
        f'on_ground={bendy.me.on_ground}',
    )

    bendy.start_episode(map_name, obs_mode='egocentric', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)
    require(
        all(e.seen for e in bendy.entities),
        'egocentric mode leaked unseen entities on 1522174181',
    )
    _exec_setup(ctx, bendy, 'setpos_exact 1408 192 132', wait_ticks=40)
    bendy.look_at([1600.0, 192.0, 568.0])
    ego_pd15 = bendy.entities.by_name('pd15-sprayer')
    require(
        ego_pd15 is not None and ego_pd15.visible and ego_pd15.seen,
        f'pd15-sprayer not visible/seen in ego mode: {ego_pd15}',
    )
    assert ego_pd15 is not None
    bendy.look(yaw=180.0, pitch=45.0)
    bendy.wait(5)
    ego_pd15_away = bendy.entities[ego_pd15.mark]
    require(
        not ego_pd15_away.visible and ego_pd15_away.seen,
        f'pd15-sprayer stayed visible after 180 turn: {ego_pd15_away}',
    )
    load_ms = _verify_p2sav_roundtrip(
        ctx, bendy, 'g8_ego_gel', expect_portals=False, expect_held=False
    )
    ego_pd15_rt = bendy.entities.get(ego_pd15.mark)
    require(
        ego_pd15_rt is not None
        and not ego_pd15_rt.visible
        and ego_pd15_rt.seen
        and all(e.seen for e in bendy.entities),
        f'egocentric .p2sav lost seen sprayer or leaked unseen: {ego_pd15_rt}',
    )
    return (
        f'gels ok (sprayers=3, cube=speed, paint=speed, '
        f'bounce_jump={res_b.ticks_elapsed}t, ego+.p2sav {load_ms:.0f}ms)'
    )


def _run_g8_stairs_and_ledge(ctx: SmokeContext) -> str:
    """Verify edge_jump stays grounded on PeTI 27.9 deg stairs and fires on lip."""
    map_name = DEFAULT_G8_STAIRS_MAP
    if ctx.config.check_local_maps and not map_is_installed(map_name):
        raise SkipGate(f'G8 stairs map not installed locally: {map_name}')

    bendy = ctx.make_bendy()
    bendy.start_episode(map_name, obs_mode='global', auto_save_start=False)
    _clear_corridor(bendy, ctx.config.corridor_ticks)

    _exec_setup(ctx, bendy, 'setpos_exact 1180 2240 260', wait_ticks=15)
    bendy.look(yaw=180.0, pitch=0.0)
    res_stairs = bendy.move('forward', 55, stop_on='edge_jump')
    z_stairs = float(bendy.me.pos[2])
    require(
        bendy.me.on_ground and float(bendy.me.pos[0]) < 1040.0 and z_stairs < 240.0,
        f'false edge_jump on PeTI stairs: ticks={res_stairs.ticks_elapsed} '
        f'on_ground={bendy.me.on_ground} pos={bendy.me.pos} '
        f'detail={res_stairs.detail!r}',
    )

    _exec_setup(
        ctx,
        bendy,
        'ent_fire stairs67-ramp_down_relay Trigger; setpos_exact 1216 2240 260',
        wait_ticks=90,
    )
    bendy.look(yaw=180.0, pitch=0.0)
    res_edge = bendy.move('forward', 60, stop_on='edge_jump')
    require(
        res_edge.ticks_elapsed < 60
        and not bendy.me.on_ground
        and float(bendy.me.vel[2]) > 100.0
        and 'edge_jump' in res_edge.detail,
        f'sheer ledge edge_jump failed: ticks={res_edge.ticks_elapsed} '
        f'on_ground={bendy.me.on_ground} vel={bendy.me.vel} '
        f'detail={res_edge.detail!r}',
    )
    res_land = bendy.move('forward', 120, stop_on='landed')
    require(
        res_land.ticks_elapsed < 120
        and bendy.me.on_ground
        and float(bendy.me.pos[2]) < 160.0,
        f'sheer ledge landed failed: ticks={res_land.ticks_elapsed} '
        f'on_ground={bendy.me.on_ground} pos={bendy.me.pos}',
    )
    return (
        f'stairs_grounded(z={z_stairs:.0f}), '
        f'ledge_edge_jump({res_edge.ticks_elapsed}t->land={res_land.ticks_elapsed}t)'
    )


def _run_g8_white_gel_portal(ctx: SmokeContext) -> str:
    """Verify Raycast portal_gel classification and shoot() on painted black wall."""
    bendy = ctx.make_bendy()
    bendy.start_episode(
        DEFAULT_G8_WHITE_GEL_MAP,
        obs_mode='global',
        auto_save_start=False,
        skip_airlock=False,
    )
    _exec_setup(
        ctx,
        bendy,
        'give_portalgun; upgrade_portalgun; noclip; '
        'setpos_exact -872 188 -1064; '
        'ent_fire paint_duct_2 AddOutput "blob_spread_angle 5"; '
        'ent_fire paint_duct_2 AddOutput "max_blob_count 40"; '
        'ent_fire paint_duct_2 Start',
        wait_ticks=150,
    )
    try:
        bendy.look_at([-872.0, 48.0, -1000.0])
        base_yaw = bendy.me.yaw
        base_pitch = bendy.me.pitch
        gel_hit = None
        last_hit = None
        for dyaw, dpitch in (
            (0.0, 0.0),
            (0.0, -6.0),
            (0.0, 6.0),
            (-8.0, 0.0),
            (8.0, 0.0),
            (0.0, -12.0),
            (0.0, 12.0),
        ):
            cand = bendy.raycast(base_yaw + dyaw, base_pitch + dpitch)
            last_hit = cand
            if (
                cand.hit
                and not cand.out_of_fov
                and cand.portalable
                and cand.surface == 'portal_gel'
            ):
                gel_hit = cand
                break
        require(
            gel_hit is not None,
            f'white-gel raycast sweep found no portal_gel (last={last_hit})',
        )
        assert gel_hit is not None
        bendy.shoot('blue', gel_hit.pos)
        require(
            bendy.portals.blue.active,
            'shoot(blue) on white gel did not open portal',
        )
        return f'white_gel ok (portal_gel@{gel_hit.dist:.0f}u -> blue active)'
    finally:
        ctx.transport.execute_command('noclip')


def run_gate_g8(ctx: SmokeContext) -> str:
    """Run G8 gel, proprioception, MoveStop reflex, and white-gel portal checks."""
    parts: list[str] = []
    skipped: list[str] = []

    for fn in (
        _run_g8_gels_proprioception_and_ego,
        _run_g8_stairs_and_ledge,
        _run_g8_white_gel_portal,
    ):
        try:
            parts.append(fn(ctx))
        except SkipGate as exc:
            skipped.append(str(exc))

    if not parts and skipped:
        raise SkipGate('; '.join(skipped))
    if skipped:
        parts.extend(f'SKIP({s})' for s in skipped)
    return '; '.join(parts)


GATES: dict[str, Callable[[SmokeContext], str]] = {
    'g1': run_gate_g1,
    'g2': run_gate_g2,
    'g3': run_gate_g3,
    'g4': run_gate_g4,
    'g5': run_gate_g5,
    'g6': run_gate_g6,
    'g7': run_gate_g7,
    'g8': run_gate_g8,
}


def run_gates(ctx: SmokeContext, gate_names: list[str]) -> tuple[list[GateResult], int]:
    """Execute requested gates, print status lines, and return (results, fails)."""
    results: list[GateResult] = []
    failures = 0
    print(f'\n=== TestChamber smoke ({", ".join(gate_names)}) ===')
    for name in gate_names:
        fn = GATES[name]
        t0 = time.perf_counter()
        try:
            detail = fn(ctx)
            status = 'PASS'
        except SkipGate as exc:
            detail = str(exc)
            status = 'SKIP'
        except BaseException as exc:
            if isinstance(exc, KeyboardInterrupt):
                raise
            detail = f'{type(exc).__name__}: {exc}'
            status = 'FAIL'
            failures += 1
        elapsed = time.perf_counter() - t0
        results.append(
            GateResult(name=name, status=status, elapsed_s=elapsed, detail=detail)
        )
        print(f'  [{status}] {name} ({elapsed:.1f}s) -- {detail}')
    return results, failures


def wait_for_handshake(
    harness: P2Harness, instance: GameInstance | None, timeout: float
) -> Any:
    """Poll InitialHandshake until the server responds, the game dies, or timeout."""
    deadline = time.monotonic() + timeout
    attempt = 0
    while True:
        try:
            return harness.handshake()
        except grpc.RpcError as exc:
            if instance is not None and not instance.is_alive():
                raise RuntimeError(
                    f'game process died during boot; see {instance.log_file_path}'
                ) from exc
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f'gRPC server not reachable after {timeout:.0f}s'
                ) from exc
            attempt += 1
            print(f'  waiting for harness... (attempt {attempt})')
            time.sleep(min(3.0, 1.0 + 0.5 * attempt))


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser for testchamber.smoke."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        '--gate',
        choices=('g1', 'g2', 'g3', 'g4', 'g5', 'g6', 'g7', 'g8', 'all'),
        default='all',
        help='which verification gate to run (default: all)',
    )
    parser.add_argument(
        '--address',
        default='',
        help='connect to a running gRPC server (e.g. localhost:50000); implies attach',
    )
    parser.add_argument(
        '--attach',
        action='store_true',
        help='attach to an already-running instance without launching Portal 2',
    )
    parser.add_argument(
        '--launch',
        action='store_true',
        help='launch a fresh Portal 2 gamescope instance via game_launcher',
    )
    parser.add_argument(
        '--instance',
        type=int,
        default=0,
        help='instance index N -> gRPC port 50000 + N',
    )
    parser.add_argument(
        '--map',
        default=DEFAULT_AZORAE_MAP,
        help='primary chamber map for Gates G1-G3',
    )
    parser.add_argument(
        '--dual-role-map',
        default=DEFAULT_DUAL_ROLE_MAP,
        help='Workshop map for G4 dual-role laser NumPy solve',
    )
    parser.add_argument(
        '--azorae-map',
        default=DEFAULT_AZORAE_MAP,
        help='Workshop map for G4 Azorae portal M @ p verification',
    )
    parser.add_argument(
        '--out-dir',
        default='testchamber_smoke_out',
        help='directory for obs_ckpt PNGs, temporary .p2sav files, and summary.json',
    )
    parser.add_argument(
        '--corridor-ticks',
        type=int,
        default=0,
        help='extra forward ticks after reset (0 = off; PeTI airlock auto-skipped)',
    )
    parser.add_argument(
        '--timeout',
        type=float,
        default=180.0,
        help='boot wait timeout in seconds when launching Portal 2',
    )
    parser.add_argument(
        '--valve-save-dir',
        default='',
        help='override path to Portal 2 SAVE/ directory for G3 cleanup check',
    )
    return parser


def resolve_gate_names(gate_arg: str) -> list[str]:
    """Expand --gate into an ordered list of gate identifiers."""
    if gate_arg == 'all':
        return ['g1', 'g2', 'g3', 'g4', 'g5', 'g6', 'g7', 'g8']
    return [gate_arg]


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: launch or attach, execute requested gates, dump summary."""
    parser = build_parser()
    args = parser.parse_args(argv)

    should_launch = args.launch or (not args.attach and not args.address)
    address = args.address or f'localhost:{50000 + args.instance}'
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    config = SmokeConfig(
        primary_map=args.map,
        dual_role_map=args.dual_role_map,
        azorae_map=args.azorae_map,
        out_dir=out_dir,
        save_dir=out_dir / 'saves',
        corridor_ticks=args.corridor_ticks,
        valve_save_dir=resolve_valve_save_dir(args.valve_save_dir),
        check_local_maps=True,
    )

    gate_names = resolve_gate_names(args.gate)
    instance: GameInstance | None = None
    exit_code = 2
    try:
        if should_launch:
            print(f'Launching Portal 2 instance {args.instance} ...')
            instance = GameInstance(
                instance_id=args.instance,
                gamescope_args=DEFAULT_GAMESCOPE_ARGS.copy(),
                game_args=DEFAULT_GAME_ARGS.copy()
                + get_instance_specific_args(args.instance),
            )
            instance.start()

        print(f'Connecting to {address} ...')
        harness = P2Harness(address=address)
        try:
            hs = wait_for_handshake(harness, instance, args.timeout)
            pb_phys = hs.physics if hs.HasField('physics') else None
            phys = PhysicsConstants.from_proto(pb_phys)
            print(
                f'  handshake ok: {hs.shm_width}x{hs.shm_height} shm, '
                f'map={hs.map_name}, tickrate={phys.tickrate:.0f}'
            )
            ctx = SmokeContext(harness, config, physics=phys)
            results, failures = run_gates(ctx, gate_names)

            summary = {
                'address': address,
                'gates': [
                    {
                        'name': r.name,
                        'status': r.status,
                        'elapsed_s': round(r.elapsed_s, 3),
                        'detail': r.detail,
                    }
                    for r in results
                ],
                'saved_frames': ctx.saved_frames,
            }
            (out_dir / 'summary.json').write_text(
                json.dumps(summary, indent=2) + '\n', encoding='utf-8'
            )

            passed = sum(1 for r in results if r.status == 'PASS')
            skipped = sum(1 for r in results if r.status == 'SKIP')
            print(
                f'\n{passed}/{len(results)} passed ({skipped} skipped). '
                f'Artifacts in {out_dir}/'
            )
            exit_code = 1 if failures else 0
        finally:
            harness.close()
    except RuntimeError as exc:
        print(f'FATAL: {exc}')
    finally:
        if instance is not None:
            print('Tearing down game instance ...')
            instance.stop()
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
