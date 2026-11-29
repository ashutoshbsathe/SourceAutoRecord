"""Offline pytest coverage for py/testchamber/smoke.py CLI and Gates G1-G4."""

import math
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np
import pytest
from p2harness import harness_pb2 as pb
from testchamber import smoke


def _vec(x: float, y: float, z: float) -> pb.Vector3:
    """Build a protobuf Vector3."""
    return pb.Vector3(x=float(x), y=float(y), z=float(z))


def _norm_deg(delta: float) -> float:
    """Wrap an angle difference into [-180, 180]."""
    return (delta + 180.0) % 360.0 - 180.0


def _portal_matrix(
    src_pos: np.ndarray,
    src_n: np.ndarray,
    dst_pos: np.ndarray,
    dst_n: np.ndarray,
) -> list[float]:
    """Build a rigid 4x4 portal transform mapping src->dst and src_n->-dst_n."""

    def _basis(normal: np.ndarray) -> np.ndarray:
        n = normal / np.linalg.norm(normal)
        up = np.array([0.0, 0.0, 1.0]) if abs(n[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
        right = np.cross(up, n)
        right /= np.linalg.norm(right)
        true_up = np.cross(n, right)
        return np.column_stack([n, right, true_up])

    b_src = _basis(src_n)
    b_dst = _basis(-dst_n)
    # Mirror right axis across portal plane so determinant stays +1.
    b_dst[:, 1] *= -1.0
    rot = b_dst @ b_src.T
    t = dst_pos - rot @ src_pos
    mat = np.eye(4, dtype=np.float32)
    mat[:3, :3] = rot.astype(np.float32)
    mat[:3, 3] = t.astype(np.float32)
    return mat.reshape(-1).tolist()


class SmokeMockTransport:
    """Stateful in-memory harness mock faithfully simulating Gates G1-G4."""

    def __init__(
        self,
        *,
        include_portals: bool = True,
        break_frame_sync: bool = False,
        break_fov_raycast: bool = False,
        break_portal_matrix: bool = False,
    ):
        """Initialize synthetic chamber state and fault-injection switches."""
        self.include_portals = include_portals
        self.break_frame_sync = break_frame_sync
        self.break_fov_raycast = break_fov_raycast
        self.break_portal_matrix = break_portal_matrix

        self.obs_mode = pb.OBS_GLOBAL
        self.tick = 10
        self.pos = np.array([192.0, 192.0, 0.0], dtype=np.float32)
        self.yaw = 0.0
        self.pitch = 0.0
        self.held_mark = 0
        self.agent_loop_started = False

        self.cube_pos = np.array([256.0, 192.0, 18.0], dtype=np.float32)
        self.cube_yaw = 0.0
        self.btn_pos = np.array([448.0, 448.0, 8.0], dtype=np.float32)
        self.ped_pos = np.array([128.0, 256.0, 32.0], dtype=np.float32)
        self.recv_pos = np.array([768.0, 448.0, 32.0], dtype=np.float32)
        self.emitter_pos = np.array([448.0, 0.0, 32.0], dtype=np.float32)

        self.ped_pressed = False
        self.btn_pressed = False
        self.recv_powered = False

        self.seen_ents: set[int] = set()
        self.seen_panels: set[int] = set()
        self.seen_beams: set[int] = set()

        self.blue_portal: tuple[np.ndarray, np.ndarray] | None = None
        self.orange_portal: tuple[np.ndarray, np.ndarray] | None = None
        self.saves: dict[str, dict[str, Any]] = {}

        self._panels = [
            (
                1,
                np.array([0.0, -1.0, 0.0], dtype=np.float32),
                [
                    (384.0, 768.0, 0.0),
                    (512.0, 768.0, 0.0),
                    (512.0, 768.0, 128.0),
                    (384.0, 768.0, 128.0),
                ],
            ),
            (
                2,
                np.array([-1.0, 0.0, 0.0], dtype=np.float32),
                [
                    (768.0, 128.0, 0.0),
                    (768.0, 256.0, 0.0),
                    (768.0, 256.0, 128.0),
                    (768.0, 128.0, 128.0),
                ],
            ),
            (
                3,
                np.array([1.0, 0.0, 0.0], dtype=np.float32),
                [
                    (0.0, 128.0, 0.0),
                    (0.0, 256.0, 0.0),
                    (0.0, 256.0, 128.0),
                    (0.0, 128.0, 128.0),
                ],
            ),
        ]
        self._update_visibility()

    def _in_fov(self, target: np.ndarray) -> bool:
        """Return True if target lies within +-55 deg horizontally of camera yaw."""
        d = target[:2] - self.pos[:2]
        if float(np.linalg.norm(d)) < 1e-3:
            return True
        bearing = math.degrees(math.atan2(float(d[1]), float(d[0])))
        return abs(_norm_deg(bearing - self.yaw)) <= 55.0

    def _entity_specs(self) -> list[tuple[int, str, str, np.ndarray, dict[str, Any]]]:
        """Return live puzzle entity tuples."""
        return [
            (
                1,
                'prop_weighted_cube',
                'cube1',
                self.cube_pos,
                {'m_nCubeType': 2, 'm_bActivated': self.btn_pressed},
            ),
            (
                2,
                'prop_floor_button',
                'btn1',
                self.btn_pos,
                {'m_bButtonState': self.btn_pressed},
            ),
            (
                3,
                'prop_button',
                'ped1',
                self.ped_pos,
                {'m_nSequence': 3 if self.ped_pressed else 0},
            ),
            (
                4,
                'point_laser_target',
                'recv1',
                self.recv_pos,
                {'m_bPowered': self.recv_powered},
            ),
            (
                5,
                'env_portal_laser',
                'emit1',
                self.emitter_pos,
                {'m_bLaserOn': True},
            ),
        ]

    def _update_visibility(self) -> None:
        """Mark currently in-FOV entities, panels, and beams as seen."""
        for mark, _, _, pos, _ in self._entity_specs():
            if self._in_fov(pos):
                self.seen_ents.add(mark)
        for pid, _, corners in self._panels:
            center = np.mean(np.array(corners, dtype=np.float32), axis=0)
            if self._in_fov(center):
                self.seen_panels.add(pid)
        if self._in_fov(self.emitter_pos) or self._in_fov(self.btn_pos):
            self.seen_beams.add(5)

    def _build_state(self) -> pb.GameState:
        """Serialize current synthetic world state into a GameState proto."""
        st = pb.GameState(
            position=_vec(*self.pos),
            eye_pos=_vec(self.pos[0], self.pos[1], self.pos[2] + 64.0),
            velocity=_vec(0.0, 0.0, 0.0),
            camera=_vec(self.pitch, self.yaw, 0.0),
            health=100,
            is_crouching=False,
            server_tick=self.tick,
            held_mark=self.held_mark,
        )
        st.entity_snapshot.is_full_snapshot = True
        st.entity_snapshot.tick = self.tick

        ego = self.obs_mode == pb.OBS_EGOCENTRIC
        for mark, cls, name, pos, fields in self._entity_specs():
            vis = self._in_fov(pos)
            seen = mark in self.seen_ents
            if ego and not seen:
                continue
            es = st.entity_snapshot.entities.add()
            es.entity_index = 10 + mark
            es.serial_number = 100 + mark
            es.class_name = cls
            es.target_name = name
            es.mark = mark
            es.visible = vis
            es.seen = seen
            es.position.CopyFrom(_vec(*pos))
            es.angles.CopyFrom(_vec(0.0, self.cube_yaw if mark == 1 else 0.0, 0.0))
            es.velocity.CopyFrom(_vec(0.0, 0.0, 0.0))
            es.obb_mins.CopyFrom(_vec(-16.0, -16.0, -16.0))
            es.obb_maxs.CopyFrom(_vec(16.0, 16.0, 16.0))
            for k, v in fields.items():
                f = es.fields.add()
                f.name = k
                if isinstance(v, bool):
                    f.bool_val = v
                else:
                    f.int_val = int(v)

        if self.include_portals:
            for pid, normal, corners in self._panels:
                arr = np.array(corners, dtype=np.float32)
                center = arr.mean(axis=0)
                vis = self._in_fov(center)
                seen = pid in self.seen_panels
                if ego and not seen:
                    continue
                sm = st.surface_marks.add()
                sm.mark = pid
                sm.plane_normal.CopyFrom(_vec(*normal))
                sm.center.CopyFrom(_vec(*center))
                sm.mins.CopyFrom(_vec(*arr.min(axis=0)))
                sm.maxs.CopyFrom(_vec(*arr.max(axis=0)))
                sm.visible = vis
                sm.seen = seen
                for c in corners:
                    sm.corners.add().CopyFrom(_vec(*c))

        linked = self.blue_portal is not None and self.orange_portal is not None
        if self.blue_portal is not None:
            bp_pos, bp_n = self.blue_portal
            st.blue_portal.active = True
            st.blue_portal.linked = linked
            st.blue_portal.mouth_center.CopyFrom(_vec(*bp_pos))
            st.blue_portal.mouth_normal.CopyFrom(_vec(*bp_n))
            if linked:
                assert self.orange_portal is not None
                op_pos, op_n = self.orange_portal
                mat = (
                    np.eye(4, dtype=np.float32).reshape(-1).tolist()
                    if self.break_portal_matrix
                    else _portal_matrix(bp_pos, bp_n, op_pos, op_n)
                )
                st.blue_portal.matrix_to_linked.extend(mat)

        if self.orange_portal is not None:
            op_pos, op_n = self.orange_portal
            st.orange_portal.active = True
            st.orange_portal.linked = linked
            st.orange_portal.mouth_center.CopyFrom(_vec(*op_pos))
            st.orange_portal.mouth_normal.CopyFrom(_vec(*op_n))
            if linked:
                assert self.blue_portal is not None
                bp_pos, bp_n = self.blue_portal
                mat = (
                    np.eye(4, dtype=np.float32).reshape(-1).tolist()
                    if self.break_portal_matrix
                    else _portal_matrix(op_pos, op_n, bp_pos, bp_n)
                )
                st.orange_portal.matrix_to_linked.extend(mat)

        beam_seen = 5 in self.seen_beams
        if not ego or beam_seen:
            bi = st.beams.add()
            bi.emitter_mark = 5
            bi.visible = self._in_fov(self.emitter_pos)
            bi.seen = beam_seen
            bi.origin.CopyFrom(_vec(*self.emitter_pos))
            bi.forward.CopyFrom(_vec(0.0, 1.0, 0.0))
            bi.endpoint.CopyFrom(_vec(448.0, 768.0, 32.0))

        return st

    def handshake(self) -> pb.HandshakeResponse:
        """Return synthetic HandshakeResponse with valid PhysicsConstants."""
        return pb.HandshakeResponse(
            game_version='Portal 2 mock',
            map_name='mock_chamber',
            shm_width=16,
            shm_height=12,
            shm_size=16 * 12 * 3,
            shm_name='mock_shm',
            physics=pb.PhysicsConstants(
                tickrate=60.0,
                gravity=600.0,
                walk_speed=175.0,
                jump_speed=158.75,
                player_eye_z=64.0,
                grab_range=96.0,
            ),
        )

    def reset(
        self, map_name: str = '', obs_mode: int = 0, copy_pixels: bool = False
    ) -> pb.ResetResponse:
        """Reset synthetic chamber state for the requested map and obs_mode."""
        self.obs_mode = obs_mode
        self.tick = 10
        self.pos = np.array([192.0, 192.0, 0.0], dtype=np.float32)
        self.yaw = 0.0
        self.pitch = 0.0
        self.held_mark = 0
        self.cube_pos = np.array([256.0, 192.0, 18.0], dtype=np.float32)
        self.cube_yaw = 0.0
        self.ped_pressed = False
        self.btn_pressed = False
        self.recv_powered = False
        self.blue_portal = None
        self.orange_portal = None
        self.seen_ents.clear()
        self.seen_panels.clear()
        self.seen_beams.clear()
        self._update_visibility()
        return pb.ResetResponse(success=True, initial_state=self._build_state())

    def start_agent_loop(self) -> None:
        """Mark the mock AgentLoop active."""
        self.agent_loop_started = True

    def stop_agent_loop(self) -> None:
        """Mark the mock AgentLoop inactive."""
        self.agent_loop_started = False

    def observe(self, copy_pixels: bool = False) -> pb.GameState:
        """Return current GameState snapshot."""
        self._update_visibility()
        return self._build_state()

    def get_shm_pixels(self) -> np.ndarray:
        """Return a deterministic RGB frame keyed by yaw unless fault-injected."""
        fill = 42 if self.break_frame_sync else int((self.yaw + 180.0) % 250)
        return np.full((12, 16, 3), fill, dtype=np.uint8)

    def raycast(self, yaw: float, pitch: float) -> pb.RaycastResponse:
        """Simulate camera-FOV-gated raycast."""
        delta = abs(_norm_deg(yaw - self.yaw))
        if delta > 55.0 and not self.break_fov_raycast:
            return pb.RaycastResponse(hit=False, out_of_fov=True)
        rad = math.radians(yaw)
        hit_pos = self.pos + np.array(
            [math.cos(rad) * 200.0, math.sin(rad) * 200.0, 64.0], dtype=np.float32
        )
        return pb.RaycastResponse(
            hit=True,
            pos=_vec(*hit_pos),
            normal=_vec(-math.cos(rad), -math.sin(rad), 0.0),
            dist=200.0,
            portalable=True,
            hit_mark=0,
            out_of_fov=False,
        )

    def _update_dual_role(self) -> None:
        """Evaluate button press and laser receiver power from cube pose."""
        on_btn = float(np.linalg.norm(self.cube_pos[:2] - self.btn_pos[:2])) <= 24.0
        self.btn_pressed = on_btn
        if on_btn:
            d = self.recv_pos - self.btn_pos
            want_yaw = math.degrees(math.atan2(float(d[1]), float(d[0])))
            self.recv_powered = abs(_norm_deg(self.cube_yaw - want_yaw)) <= 3.0
        else:
            self.recv_powered = False

    def step_agent_loop(self, msg: pb.AgentMessage) -> pb.EnvironmentMessage:
        """Execute a raw ActionRequest tick bundle."""
        n = max(1, msg.action.num_ticks)
        self.tick += n
        if msg.action.key_forward:
            rad = math.radians(self.yaw)
            self.pos = self.pos + np.array(
                [math.cos(rad) * 16.0, math.sin(rad) * 16.0, 0.0], dtype=np.float32
            )
        self._update_visibility()
        return pb.EnvironmentMessage(success=True, state=self._build_state())

    def step_macro(
        self, req: pb.MacroRequest, copy_pixels: bool = False
    ) -> tuple[pb.MacroResult, pb.GameState]:
        """Simulate all 8 typed MacroRequest commands."""
        which = req.WhichOneof('cmd')
        if which == 'look':
            if req.look.WhichOneof('mode') == 'angles':
                ang = req.look.angles
                if ang.relative:
                    self.yaw = _norm_deg(self.yaw + ang.yaw)
                    self.pitch = float(np.clip(self.pitch + ang.pitch, -89.0, 89.0))
                else:
                    self.yaw = _norm_deg(ang.yaw)
                    self.pitch = float(np.clip(ang.pitch, -89.0, 89.0))
            else:
                pt = req.look.point
                d = np.array([pt.x, pt.y, pt.z], dtype=np.float32) - self.pos
                self.yaw = _norm_deg(math.degrees(math.atan2(float(d[1]), float(d[0]))))
            self.tick += 1
            res = pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=1)
        elif which == 'wait':
            self.tick += req.wait.ticks
            res = pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=req.wait.ticks)
        elif which == 'move':
            self.tick += req.move.ticks
            rad = math.radians(self.yaw)
            sign = -1.0 if req.move.dir == pb.BACK else 1.0
            self.pos = self.pos + np.array(
                [sign * math.cos(rad) * 32.0, sign * math.sin(rad) * 32.0, 0.0],
                dtype=np.float32,
            )
            res = pb.MacroResult(
                ok=True, code=pb.OK, moved_dist=32.0, ticks_elapsed=req.move.ticks
            )
        elif which == 'goto':
            tgt = req.goto.target
            self.pos = np.array([tgt.x - 32.0, tgt.y, 0.0], dtype=np.float32)
            self.tick += 10
            res = pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=10)
        elif which == 'use':
            mark = req.use.target_mark
            self.tick += 2
            if mark == 0:
                self.held_mark = 0
                res = pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=2)
            elif mark == 1 and req.use.expect_grab:
                self.held_mark = 1
                self.btn_pressed = False
                self.recv_powered = False
                res = pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=2)
            elif mark == 3 and not req.use.expect_grab:
                self.ped_pressed = True
                res = pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=2)
            else:
                res = pb.MacroResult(
                    ok=False, code=pb.BAD_MARK, detail=f'unknown mark {mark}'
                )
        elif which == 'place':
            self.tick += 4
            if req.place.prop_mark > 0:
                if req.place.prop_mark != 1:
                    res = pb.MacroResult(ok=False, code=pb.BAD_MARK)
                else:
                    self.cube_yaw = req.place.yaw
                    self._update_dual_role()
                    res = pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=4)
            else:
                if self.held_mark != 1:
                    res = pb.MacroResult(ok=False, code=pb.NOT_HOLDING)
                else:
                    p = req.place.pos
                    self.cube_pos = np.array([p.x, p.y, 18.0], dtype=np.float32)
                    if req.place.has_yaw:
                        self.cube_yaw = req.place.yaw
                    self.held_mark = 0
                    self._update_dual_role()
                    res = pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=4)
        elif which == 'shoot':
            self.tick += 3
            tgt = np.array(
                [req.shoot.target.x, req.shoot.target.y, req.shoot.target.z],
                dtype=np.float32,
            )
            best_panel = min(
                self._panels,
                key=lambda rec: float(
                    np.linalg.norm(np.mean(np.array(rec[2]), axis=0) - tgt)
                ),
            )
            normal = best_panel[1]
            if req.shoot.color == pb.BLUE:
                self.blue_portal = (tgt, normal)
            else:
                self.orange_portal = (tgt, normal)
            res = pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=3)
        elif which == 'traverse':
            self.tick += 5
            if self.blue_portal is None or self.orange_portal is None:
                res = pb.MacroResult(
                    ok=False, code=pb.UNLINKED, detail='portals unlinked'
                )
            else:
                dst_pos, dst_n = (
                    self.orange_portal
                    if req.traverse.color == pb.BLUE
                    else self.blue_portal
                )
                self.pos = dst_pos + dst_n * 32.0
                res = pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=5)
        else:
            res = pb.MacroResult(ok=False, code=pb.CANCELLED, detail='unset cmd')

        self._update_visibility()
        return res, self._build_state()

    def save_state(self, save_dir: str, tag: str) -> pb.SaveResponse:
        """Persist synthetic snapshot and create a real .p2sav file."""
        out = Path(save_dir) / f'{tag}.p2sav'
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b'p2sav-mock-payload')
        self.saves[tag] = {
            'tick': self.tick,
            'pos': self.pos.copy(),
            'yaw': self.yaw,
            'pitch': self.pitch,
            'held_mark': self.held_mark,
            'cube_pos': self.cube_pos.copy(),
            'cube_yaw': self.cube_yaw,
            'seen_ents': set(self.seen_ents),
            'seen_panels': set(self.seen_panels),
            'seen_beams': set(self.seen_beams),
            'blue_portal': self.blue_portal,
            'orange_portal': self.orange_portal,
        }
        return pb.SaveResponse(ok=True, path=str(out))

    def load_state(
        self, save_dir: str, tag: str, copy_pixels: bool = False
    ) -> pb.LoadResponse:
        """Restore synthetic snapshot by tag."""
        snap = self.saves.get(tag)
        if snap is None:
            return pb.LoadResponse(ok=False, error=f'missing tag {tag}')
        self.tick = snap['tick']
        self.pos = snap['pos'].copy()
        self.yaw = snap['yaw']
        self.pitch = snap['pitch']
        self.held_mark = snap['held_mark']
        self.cube_pos = snap['cube_pos'].copy()
        self.cube_yaw = snap['cube_yaw']
        self.seen_ents = set(snap['seen_ents'])
        self.seen_panels = set(snap['seen_panels'])
        self.seen_beams = set(snap['seen_beams'])
        self.blue_portal = snap['blue_portal']
        self.orange_portal = snap['orange_portal']
        self._update_visibility()
        return pb.LoadResponse(ok=True, state=self._build_state())

    def close(self) -> None:
        """No-op close hook matching P2Harness."""


def test_smoke_cli_parser_and_gate_resolution() -> None:
    """CLI parser supports --gate, --address, --attach, --map, and --out-dir."""
    parser = smoke.build_parser()
    args = parser.parse_args(
        [
            '--gate',
            'g3',
            '--address',
            'localhost:50007',
            '--map',
            'custom_map',
            '--dual-role-map',
            'custom_laser',
            '--azorae-map',
            'custom_azorae',
            '--out-dir',
            'out_test',
            '--corridor-ticks',
            '0',
        ]
    )
    assert args.gate == 'g3'
    assert args.address == 'localhost:50007'
    assert args.map == 'custom_map'
    assert args.dual_role_map == 'custom_laser'
    assert args.azorae_map == 'custom_azorae'
    assert args.out_dir == 'out_test'
    assert args.corridor_ticks == 0
    assert smoke.resolve_gate_names('all') == ['g1', 'g2', 'g3', 'g4']
    assert smoke.resolve_gate_names('g2') == ['g2']


def test_all_four_gates_pass_offline(tmp_path: Path) -> None:
    """Gates G1, G2, G3, and G4 all pass against SmokeMockTransport."""
    valve_save = tmp_path / 'valve_SAVE'
    valve_save.mkdir()
    out_dir = tmp_path / 'artifacts'
    cfg = smoke.SmokeConfig(
        primary_map='mock_azorae',
        dual_role_map='mock_dual_role',
        azorae_map='mock_azorae',
        out_dir=out_dir,
        save_dir=out_dir / 'saves',
        corridor_ticks=10,
        valve_save_dir=valve_save,
        check_local_maps=False,
    )
    ctx = smoke.SmokeContext(SmokeMockTransport(), cfg)
    results, failures = smoke.run_gates(ctx, ['g1', 'g2', 'g3', 'g4'])
    assert failures == 0
    assert [r.status for r in results] == ['PASS', 'PASS', 'PASS', 'PASS']
    assert (out_dir / 'g1_yaw_0.png').is_file()
    assert (out_dir / 'g1_yaw_180.png').is_file()
    assert (out_dir / 'g4_dual_role.png').is_file()
    assert (out_dir / 'g4_azorae_portals.png').is_file()
    assert (out_dir / 'saves' / 'g3_primary.p2sav').is_file()


@pytest.mark.parametrize(
    ('fault_kwarg', 'expected_substr'),
    [
        ('break_frame_sync', 'frame-sync failed'),
        ('break_fov_raycast', 'out_of_fov'),
        ('break_portal_matrix', 'M @ blue.center'),
    ],
)
def test_gate_g1_detects_regressions(
    tmp_path: Path, fault_kwarg: str, expected_substr: str
) -> None:
    """Gate G1 catches broken frame-sync, FOV raycast, and portal matrix M."""
    cfg = smoke.SmokeConfig(
        out_dir=tmp_path / 'out',
        save_dir=tmp_path / 'saves',
        corridor_ticks=0,
        check_local_maps=False,
    )
    ctx = smoke.SmokeContext(SmokeMockTransport(**{fault_kwarg: True}), cfg)
    results, failures = smoke.run_gates(ctx, ['g1'])
    assert failures == 1
    assert results[0].status == 'FAIL'
    assert expected_substr in results[0].detail


def test_gate_g3_fails_on_valve_temp_sav_leftover(tmp_path: Path) -> None:
    """Gate G3 catches lingering _p2h_tmp_* files inside nested SteamID SAVE dirs."""
    valve_save = tmp_path / 'valve_SAVE'
    steam_dir = valve_save / '76561198966338639'
    steam_dir.mkdir(parents=True)
    (steam_dir / '_p2h_tmp_0.sav').write_bytes(b'leftover')
    cfg = smoke.SmokeConfig(
        out_dir=tmp_path / 'out',
        save_dir=tmp_path / 'saves',
        corridor_ticks=0,
        valve_save_dir=valve_save,
        check_local_maps=False,
    )
    ctx = smoke.SmokeContext(SmokeMockTransport(), cfg)
    results, failures = smoke.run_gates(ctx, ['g3'])
    assert failures == 1
    assert '76561198966338639/_p2h_tmp_0.sav' in results[0].detail


def test_smoke_context_resolves_relative_save_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SmokeContext.make_bendy resolves relative save_dir to an absolute path."""
    monkeypatch.chdir(tmp_path)
    cfg = smoke.SmokeConfig(
        out_dir=Path('rel_out'),
        save_dir=Path('rel_out/saves'),
        corridor_ticks=0,
        check_local_maps=False,
    )
    ctx = smoke.SmokeContext(SmokeMockTransport(), cfg)
    bendy = ctx.make_bendy()
    assert bendy.save_dir is not None
    assert Path(bendy.save_dir).is_absolute()
    assert Path(bendy.save_dir) == (tmp_path / 'rel_out/saves').resolve()


def test_gate_g4_skips_missing_local_workshop_maps(tmp_path: Path) -> None:
    """Gate G4 cleanly reports SKIP when Workshop maps are absent locally."""
    cfg = smoke.SmokeConfig(
        out_dir=tmp_path / 'out',
        save_dir=tmp_path / 'saves',
        corridor_ticks=0,
        check_local_maps=True,
    )
    ctx = smoke.SmokeContext(
        SmokeMockTransport(), cfg, map_available=lambda _name: False
    )
    results, failures = smoke.run_gates(ctx, ['g4'])
    assert failures == 0
    assert results[0].status == 'SKIP'


def test_smoke_main_attach_runs_without_launching_game(tmp_path: Path) -> None:
    """main(--address ...) connects without launching GameInstance and writes JSON."""
    out_dir = tmp_path / 'smoke_out'
    valve_save = tmp_path / 'valve_SAVE'
    valve_save.mkdir()
    transport = SmokeMockTransport()

    with (
        mock.patch.object(smoke, 'P2Harness', return_value=transport),
        mock.patch.object(smoke, 'GameInstance') as mock_launcher,
        mock.patch.object(smoke, 'map_is_installed', return_value=True),
    ):
        rc = smoke.main(
            [
                '--gate',
                'all',
                '--address',
                'localhost:50000',
                '--out-dir',
                str(out_dir),
                '--corridor-ticks',
                '0',
                '--valve-save-dir',
                str(valve_save),
            ]
        )

    assert rc == 0
    mock_launcher.assert_not_called()
    summary_path = out_dir / 'summary.json'
    assert summary_path.is_file()
    summary = summary_path.read_text(encoding='utf-8')
    assert '"status": "PASS"' in summary
