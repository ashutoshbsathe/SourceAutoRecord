"""Offline pytest suite for py/p2harness/harness.py and py/testchamber/."""

import io
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest import mock

import numpy as np
import pytest
from p2harness import P2Harness
from p2harness import harness_pb2 as pb
from p2harness.harness import macro_timeout
from PIL import Image
from testchamber import DEFAULT_SKILL_PATH
from testchamber import MAX_CKPT_TEXT_BYTES
from testchamber import MAX_CKPTS_PER_TURN
from testchamber import MAX_FRAMES_PER_TURN
from testchamber import ActionError
from testchamber import Bendy
from testchamber import ModelReply
from testchamber import PhysicsConstants
from testchamber import WorldView
from testchamber import extract_bendycode
from testchamber import load_skill_prompt
from testchamber import run_episode
from testchamber import run_turn
from testchamber import semantic_diff
from testchamber.bendy import _HarnessAbort
from testchamber.repl import build_namespace
from testchamber.repl import format_banner


def make_vec(x: float, y: float, z: float) -> pb.Vector3:
    """Create a protobuf Vector3."""
    return pb.Vector3(x=x, y=y, z=z)


def make_ent(
    index: int,
    serial: int,
    *,
    cls: str = '',
    name: str = '',
    pos: tuple[float, float, float] = (0.0, 0.0, 0.0),
    angles: tuple[float, float, float] = (0.0, 0.0, 0.0),
    vel: tuple[float, float, float] = (0.0, 0.0, 0.0),
    obb_mins: tuple[float, float, float] = (-16.0, -16.0, -16.0),
    obb_maxs: tuple[float, float, float] = (16.0, 16.0, 16.0),
    mark: int = 0,
    visible: bool = True,
    seen: bool = True,
    fields: dict[str, Any] | None = None,
    deleted: bool = False,
) -> pb.EntityState:
    """Build an EntityState protobuf mirroring EntitySnapshotter output."""
    e = pb.EntityState(entity_index=index, serial_number=serial, deleted=deleted)
    if deleted:
        return e
    e.class_name = cls
    e.target_name = name
    e.mark = mark
    e.visible = visible
    e.seen = seen
    e.position.CopyFrom(make_vec(*pos))
    e.angles.CopyFrom(make_vec(*angles))
    e.velocity.CopyFrom(make_vec(*vel))
    e.obb_mins.CopyFrom(make_vec(*obb_mins))
    e.obb_maxs.CopyFrom(make_vec(*obb_maxs))
    for k, v in (fields or {}).items():
        f = e.fields.add()
        f.name = k
        if isinstance(v, bool):
            f.bool_val = v
        elif isinstance(v, int):
            f.int_val = v
        elif isinstance(v, float):
            f.float_val = v
        elif isinstance(v, tuple) and len(v) == 3:
            f.vec3_val.CopyFrom(make_vec(*v))
        else:
            f.string_val = str(v)
    return e


def make_panel(
    panel_id: int,
    normal: tuple[float, float, float],
    corners: list[tuple[float, float, float]],
    *,
    visible: bool = True,
    seen: bool = True,
) -> pb.SurfaceMark:
    """Build a SurfaceMark protobuf with explicit 4 corners."""
    arr = np.array(corners, dtype=np.float32)
    center = arr.mean(axis=0)
    mins = arr.min(axis=0)
    maxs = arr.max(axis=0)
    sm = pb.SurfaceMark(
        mark=panel_id,
        plane_normal=make_vec(*normal),
        center=make_vec(*center.tolist()),
        mins=make_vec(*mins.tolist()),
        maxs=make_vec(*maxs.tolist()),
        visible=visible,
        seen=seen,
    )
    for c in corners:
        sm.corners.append(make_vec(*c))
    return sm


def make_beam(
    emitter_mark: int,
    origin: tuple[float, float, float],
    forward: tuple[float, float, float],
    endpoint: tuple[float, float, float],
    *,
    visible: bool = True,
    seen: bool = True,
) -> pb.BeamInfo:
    """Build a BeamInfo protobuf."""
    return pb.BeamInfo(
        emitter_mark=emitter_mark,
        visible=visible,
        seen=seen,
        origin=make_vec(*origin),
        forward=make_vec(*forward),
        endpoint=make_vec(*endpoint),
    )


def make_state(
    *,
    tick: int = 10,
    pos: tuple[float, float, float] = (0.0, 0.0, 0.0),
    eye_pos: tuple[float, float, float] | None = None,
    vel: tuple[float, float, float] = (0.0, 0.0, 0.0),
    yaw: float = 0.0,
    pitch: float = 0.0,
    health: int = 100,
    crouching: bool = False,
    held_mark: int = 0,
    solved: bool = False,
    exit_signal_mask: int = 0,
    entities: list[pb.EntityState] | None = None,
    full: bool = True,
    panels: list[pb.SurfaceMark] | None = None,
    blue_portal: pb.PortalInfo | None = None,
    orange_portal: pb.PortalInfo | None = None,
    beams: list[pb.BeamInfo] | None = None,
) -> pb.GameState:
    """Build a GameState protobuf for offline tests."""
    st = pb.GameState(
        position=make_vec(*pos),
        velocity=make_vec(*vel),
        camera=make_vec(pitch, yaw, 0.0),
        health=health,
        is_crouching=crouching,
        server_tick=tick,
        chamber_complete=solved,
        exit_signal_mask=exit_signal_mask,
        held_mark=held_mark,
    )
    if eye_pos is not None:
        st.eye_pos.CopyFrom(make_vec(*eye_pos))
    st.entity_snapshot.is_full_snapshot = full
    st.entity_snapshot.tick = tick
    for e in entities or []:
        st.entity_snapshot.entities.append(e)
    for p in panels or []:
        st.surface_marks.append(p)
    if blue_portal is not None:
        st.blue_portal.CopyFrom(blue_portal)
    if orange_portal is not None:
        st.orange_portal.CopyFrom(orange_portal)
    for b in beams or []:
        st.beams.append(b)
    return st


@dataclass
class RecordedCall:
    """Captured transport invocation for assertions."""

    name: str
    args: tuple[Any, ...]
    kwargs: dict[str, Any]


class MockTransport:
    """Duck-typed in-memory P2Harness replacement for offline unit tests."""

    def __init__(self, initial_state: pb.GameState | None = None):
        """Initialize with a default living state and empty call log."""
        self.state = initial_state or make_state(tick=1)
        self.physics = pb.PhysicsConstants(
            tickrate=60.0,
            gravity=600.0,
            walk_speed=175.0,
            jump_speed=158.75,
            player_eye_z=64.0,
            grab_range=96.0,
        )
        self.calls: list[RecordedCall] = []
        self.saved_states: dict[str, pb.GameState] = {}
        self.macro_handler = None
        self.raycast_handler = None
        self.raw_handler = None
        self.frame_counter = 0
        self.shm_available = True
        self.agent_loop_started = False

    def handshake(self) -> pb.HandshakeResponse:
        """Return synthetic handshake metadata with PhysicsConstants."""
        self.calls.append(RecordedCall('handshake', (), {}))
        return pb.HandshakeResponse(
            game_version='Portal 2 mock',
            map_name='test_chamber',
            shm_width=16,
            shm_height=12,
            shm_size=16 * 12 * 3,
            shm_name='mock_shm',
            physics=self.physics,
        )

    def reset(
        self, map_name: str = '', obs_mode: int = 0, copy_pixels: bool = False
    ) -> pb.ResetResponse:
        """Record reset and return current state."""
        self.calls.append(
            RecordedCall(
                'reset',
                (),
                {
                    'map_name': map_name,
                    'obs_mode': obs_mode,
                    'copy_pixels': copy_pixels,
                },
            )
        )
        copy_st = pb.GameState()
        copy_st.CopyFrom(self.state)
        return pb.ResetResponse(success=True, initial_state=copy_st)

    def start_agent_loop(self) -> None:
        """Mark the AgentLoop stream started."""
        self.agent_loop_started = True
        self.calls.append(RecordedCall('start_agent_loop', (), {}))

    def observe(self, copy_pixels: bool = False) -> pb.GameState:
        """Return a copy of the current GameState."""
        self.calls.append(RecordedCall('observe', (), {'copy_pixels': copy_pixels}))
        if copy_pixels:
            self.frame_counter += 1
        copy_st = pb.GameState()
        copy_st.CopyFrom(self.state)
        return copy_st

    def get_shm_pixels(self) -> np.ndarray:
        """Return a deterministic RGB frame whose pixel value tracks frame_counter."""
        if not self.shm_available:
            raise RuntimeError('no shm')
        val = (self.frame_counter * 17) % 256
        return np.full((12, 16, 3), val, dtype=np.uint8)

    def raycast(self, yaw: float, pitch: float) -> pb.RaycastResponse:
        """Run custom raycast_handler or return a default in-FOV portalable hit."""
        self.calls.append(RecordedCall('raycast', (yaw, pitch), {}))
        if self.raycast_handler is not None:
            return self.raycast_handler(yaw, pitch)
        return pb.RaycastResponse(
            hit=True,
            pos=make_vec(100.0, 0.0, -64.0),
            normal=make_vec(0.0, 0.0, 1.0),
            dist=120.0,
            portalable=True,
            hit_mark=0,
            out_of_fov=False,
        )

    def save_state(self, save_dir: str, tag: str) -> pb.SaveResponse:
        """Persist a deep copy of current GameState keyed by tag."""
        self.calls.append(RecordedCall('save_state', (save_dir, tag), {}))
        copy_st = pb.GameState()
        copy_st.CopyFrom(self.state)
        self.saved_states[tag] = copy_st
        return pb.SaveResponse(ok=True, path=f'{save_dir}/{tag}.p2sav')

    def load_state(
        self, save_dir: str, tag: str, copy_pixels: bool = False
    ) -> pb.LoadResponse:
        """Restore a previously saved GameState or return not-found error."""
        self.calls.append(
            RecordedCall('load_state', (save_dir, tag), {'copy_pixels': copy_pixels})
        )
        if tag not in self.saved_states:
            return pb.LoadResponse(ok=False, error=f'missing save tag {tag!r}')
        restored = pb.GameState()
        restored.CopyFrom(self.saved_states[tag])
        self.state = restored
        out = pb.GameState()
        out.CopyFrom(self.state)
        return pb.LoadResponse(ok=True, state=out)

    def step_macro(
        self,
        macro_req: pb.MacroRequest,
        copy_pixels: bool = False,
        timeout: float | None = None,
    ) -> tuple[pb.MacroResult, pb.GameState]:
        """Dispatch a typed MacroRequest to macro_handler or default OK."""
        self.calls.append(
            RecordedCall(
                'step_macro',
                (macro_req,),
                {'copy_pixels': copy_pixels, 'timeout': timeout},
            )
        )
        if self.macro_handler is not None:
            res, st = self.macro_handler(macro_req, self.state)
            self.state = st
        else:
            self.state.server_tick += 5
            res = pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=5)
        out = pb.GameState()
        out.CopyFrom(self.state)
        return res, out

    def step_agent_loop(
        self, action_msg: pb.AgentMessage, timeout: float = 5.0
    ) -> pb.EnvironmentMessage:
        """Handle raw ActionRequest messages."""
        self.calls.append(RecordedCall('step_agent_loop', (action_msg,), {}))
        if self.raw_handler is not None:
            env = self.raw_handler(action_msg, self.state)
            self.state = env.state
            return env
        self.state.server_tick += action_msg.action.num_ticks
        out = pb.GameState()
        out.CopyFrom(self.state)
        return pb.EnvironmentMessage(state=out, success=True)


# --- P2Harness RPC wrapper tests ---


def test_p2harness_rpc_wrappers_and_backward_compat():
    """Verify P2Harness forwards updated RPC requests and preserves RL defaults."""
    with (
        mock.patch('p2harness.harness.grpc.insecure_channel') as mock_ch,
        mock.patch(
            'p2harness.harness.harness_pb2_grpc.Portal2HarnessStub'
        ) as mock_stub_cls,
    ):
        stub = mock_stub_cls.return_value
        h = P2Harness('localhost:50000')

        h.observe()
        obs_req = stub.Observe.call_args.args[0]
        assert isinstance(obs_req, pb.ObserveRequest)
        assert obs_req.copy_pixels_to_shm is False

        h.observe(copy_pixels=True)
        assert stub.Observe.call_args.args[0].copy_pixels_to_shm is True

        # Backward-compatible reset(map_name) call used by py/rl_challenge_env.py.
        h.reset('sp_a2_laser_chaining')
        rst_req = stub.Reset.call_args.args[0]
        assert rst_req.map_name == 'sp_a2_laser_chaining'
        assert rst_req.obs_mode == pb.OBS_GLOBAL
        assert rst_req.copy_pixels_to_shm is False

        h.reset('chamber_01', obs_mode=pb.OBS_EGOCENTRIC, copy_pixels=True)
        rst_req2 = stub.Reset.call_args.args[0]
        assert rst_req2.obs_mode == pb.OBS_EGOCENTRIC
        assert rst_req2.copy_pixels_to_shm is True

        h.raycast(45.0, -15.0, timeout=7.5)
        rc_req = stub.Raycast.call_args.args[0]
        assert rc_req.yaw == pytest.approx(45.0)
        assert rc_req.pitch == pytest.approx(-15.0)
        assert stub.Raycast.call_args.kwargs['timeout'] == 7.5

        h.save_state('/tmp/saves', 'mid', timeout=20.0)
        sv_req = stub.SaveState.call_args.args[0]
        assert sv_req.save_dir == '/tmp/saves'
        assert sv_req.tag == 'mid'
        assert stub.SaveState.call_args.kwargs['timeout'] == 20.0

        h.load_state('/tmp/saves', 'mid', copy_pixels=True, timeout=45.0)
        ld_req = stub.LoadState.call_args.args[0]
        assert ld_req.save_dir == '/tmp/saves'
        assert ld_req.tag == 'mid'
        assert ld_req.copy_pixels_to_shm is True
        assert stub.LoadState.call_args.kwargs['timeout'] == 45.0

        # Macro timeout selection via WhichOneof('cmd').
        assert macro_timeout('goto') == 120.0
        assert macro_timeout('move') == 120.0
        assert macro_timeout('traverse') == 120.0
        assert macro_timeout('look') == 30.0
        assert macro_timeout('shoot') == 30.0
        assert macro_timeout(None) == 30.0

        with mock.patch.object(h, 'step_agent_loop') as mock_step:
            mock_step.return_value = pb.EnvironmentMessage(
                macro_result=pb.MacroResult(ok=True), state=pb.GameState()
            )
            h.step_macro(pb.MacroRequest(goto=pb.GoToCmd(target=make_vec(1, 2, 3))))
            assert mock_step.call_args.kwargs['timeout'] == 120.0
            h.step_macro(pb.MacroRequest(wait=pb.WaitCmd(ticks=10)))
            assert mock_step.call_args.kwargs['timeout'] == 30.0

        h.close()
        mock_ch.return_value.close.assert_called_once()


# --- WorldView, collections, geometry, and filtering tests ---


def test_world_cube_types_and_status_decoding():
    """Verify all 5 cube types plus button/door/laser/fizzler state decoding."""
    ents = [
        make_ent(
            10 + i,
            1,
            cls='prop_weighted_cube',
            name=f'cube_{i}',
            pos=(100.0 * i, 0.0, 0.0),
            mark=i + 1,
            fields={'m_nCubeType': i, 'm_bActivated': i == 2},
        )
        for i in range(5)
    ] + [
        make_ent(
            20,
            1,
            cls='prop_floor_button',
            name='floor_btn',
            pos=(10.0, 10.0, 0.0),
            mark=10,
            fields={'m_bButtonState': True},
        ),
        make_ent(
            21,
            1,
            cls='prop_button',
            name='ped_btn',
            pos=(20.0, 10.0, 0.0),
            mark=11,
            fields={'m_nSequence': 3},
        ),
        make_ent(
            22,
            1,
            cls='point_laser_target',
            name='recv_1',
            pos=(30.0, 10.0, 64.0),
            mark=12,
            fields={'m_bPowered': True},
        ),
        make_ent(
            23,
            1,
            cls='trigger_portal_cleanser',
            name='fizz_1',
            pos=(40.0, 10.0, 64.0),
            mark=13,
            fields={'m_bDisabled': False},
        ),
        make_ent(
            24,
            1,
            cls='prop_testchamber_door',
            name='@exit_door',
            pos=(50.0, 10.0, 64.0),
            mark=14,
        ),
        make_ent(25, 1, cls='func_brush', name='ignored', mark=0),
    ]
    snap = WorldView().observe(make_state(entities=ents))
    expected_types = ['standard', 'companion', 'reflective', 'sphere', 'antique']
    for i, expected in enumerate(expected_types):
        cube = snap.entities[i + 1]
        assert cube.state['cube_type'] == expected
        assert cube.state['on_button'] is (i == 2)
    assert snap.entities[10].state == {'pressed': True}
    assert snap.entities[11].state == {'pressed': True}
    assert snap.entities[12].state == {'powered': True}
    assert snap.entities[13].state == {'active': True}
    assert snap.entities[14].state == {}
    assert 0 not in snap.entities
    assert snap.entities.first(cls='prop_weighted_cube', cube_type='sphere').mark == 4
    assert snap.entities.by_name('@exit_door').mark == 14


def test_world_delta_merge_deletions_and_serial_reuse():
    """Verify incremental snapshot merges, tombstones, and slot serial reuse."""
    wv = WorldView()
    full_st = make_state(
        tick=1,
        entities=[
            make_ent(
                2,
                1,
                cls='prop_weighted_cube',
                name='box',
                pos=(100.0, 0.0, 0.0),
                mark=1,
                visible=False,
                seen=False,
                fields={'m_nCubeType': 2, 'm_bActivated': False},
            ),
            make_ent(
                3,
                1,
                cls='prop_floor_button',
                name='btn',
                pos=(200.0, 0.0, 0.0),
                mark=2,
                fields={'m_bButtonState': False},
            ),
        ],
        full=True,
    )
    snap1 = wv.observe(full_st)
    assert len(snap1.entities) == 2
    assert snap1.entities[1].state == {'cube_type': 'reflective', 'on_button': False}

    # Delta updates only changed fields on slot 2; slot 3 is omitted and persists.
    delta_st = make_state(
        tick=2,
        entities=[
            make_ent(
                2,
                1,
                cls='prop_weighted_cube',
                name='box',
                pos=(200.0, 0.0, 0.0),
                mark=1,
                visible=True,
                seen=True,
                fields={'m_bActivated': True},
            ),
        ],
        full=False,
    )
    snap2 = wv.observe(delta_st)
    assert len(snap2.entities) == 2
    assert snap2.entities[1].state == {'cube_type': 'reflective', 'on_button': True}
    assert snap2.entities[1].seen is True
    assert snap2.entities[2].name == 'btn'

    diff = semantic_diff(snap1, snap2)
    assert 'on_button: False->True' in diff
    assert 'newly seen' in diff

    # Stale tombstone (wrong serial) must NOT delete slot 2.
    wv.observe(make_state(tick=3, entities=[make_ent(2, 99, deleted=True)], full=False))
    assert 1 in wv.snapshot.entities

    # Matching tombstone deletes slot 2 cleanly.
    snap4 = wv.observe(
        make_state(tick=4, entities=[make_ent(2, 1, deleted=True)], full=False)
    )
    assert 1 not in snap4.entities
    assert '- entity [1] prop_weighted_cube' in semantic_diff(snap2, snap4)

    # Reused slot 2 with new serial 2 starts with clean fields (no leaked m_bActivated).
    snap5 = wv.observe(
        make_state(
            tick=5,
            entities=[
                make_ent(
                    2,
                    2,
                    cls='prop_weighted_cube',
                    name='fresh',
                    pos=(120.0, 0.0, 0.0),
                    mark=1,
                    fields={'m_nCubeType': 3},
                )
            ],
            full=False,
        )
    )
    assert snap5.entities[1].state == {'cube_type': 'sphere', 'on_button': False}


def test_panel_kind_uv_world_to_uv_portal_matrix_and_beam():
    """Verify panel classification/UV round-trips, portal 4x4 M, and Beam helpers."""
    floor = make_panel(
        1, (0, 0, 1), [(0, 0, 0), (128, 0, 0), (128, 256, 0), (0, 256, 0)]
    )
    wall = make_panel(
        2, (1, 0, 0), [(0, 0, 0), (0, 128, 0), (0, 128, 256), (0, 0, 256)]
    )
    ceiling = make_panel(
        3, (0, 0, -1), [(0, 0, 512), (128, 0, 512), (128, 128, 512), (0, 128, 512)]
    )
    angled = make_panel(
        4,
        (0.7071, 0, 0.7071),
        [(0, 0, 0), (0, 128, 0), (-128, 128, 128), (-128, 0, 128)],
        visible=False,
        seen=True,
    )
    mat = np.eye(4, dtype=np.float32)
    mat[:3, 3] = [100.0, 200.0, 300.0]
    blue_pb = pb.PortalInfo(
        active=True,
        linked=True,
        mouth_center=make_vec(0, 64, 128),
        mouth_normal=make_vec(1, 0, 0),
        matrix_to_linked=mat.flatten().tolist(),
    )
    orange_pb = pb.PortalInfo(
        active=True,
        linked=False,
        mouth_center=make_vec(100, 264, 428),
        mouth_normal=make_vec(0, -1, 0),
    )
    beam_pb = make_beam(10, (0, 0, 100), (1, 0, 0), (400, 0, 100))

    snap = WorldView().observe(
        make_state(
            panels=[floor, wall, ceiling, angled],
            blue_portal=blue_pb,
            orange_portal=orange_pb,
            beams=[beam_pb],
        )
    )
    assert snap.panels[1].kind == 'floor'
    assert snap.panels[2].kind == 'wall'
    assert snap.panels[3].kind == 'ceiling'
    assert snap.panels[4].kind == 'angled'
    assert len(snap.panels.where(visible=True)) == 3
    assert len(snap.panels.where(kind='angled', seen=True)) == 1

    # Round-trip Panel.uv and world_to_uv on both axis-aligned and angled quads.
    for pid in (1, 2, 4):
        p = snap.panels[pid]
        pt = p.uv(0.25, 0.75)
        assert pt.dtype == np.float32
        u, v = p.world_to_uv(pt)
        assert u == pytest.approx(0.25, abs=1e-4)
        assert v == pytest.approx(0.75, abs=1e-4)

    # Portal 4x4 matrix and None when unlinked/absent.
    assert snap.portals.blue.M is not None
    assert snap.portals.blue.M.shape == (4, 4)
    assert snap.portals.blue.M.dtype == np.float32
    np.testing.assert_allclose(snap.portals.blue.M, mat)
    assert snap.portals.orange.M is None

    # Read-only numpy arrays guard frozen snapshot integrity.
    with pytest.raises(ValueError):
        snap.portals.blue.M[0, 0] = 99.0

    # Beam length and parametric .at(t).
    b = snap.beams[0]
    assert b.length == pytest.approx(400.0)
    np.testing.assert_allclose(b.at(0.0), [0.0, 0.0, 100.0])
    np.testing.assert_allclose(b.at(0.5), [200.0, 0.0, 100.0])
    np.testing.assert_allclose(b.at(1.0), [400.0, 0.0, 100.0])


def test_off_map_distractor_filter():
    """Filter baked off-map elevator/airlock distractors while keeping chamber ents."""
    panels = [
        make_panel(1, (0, 0, 1), [(0, 0, 0), (512, 0, 0), (512, 512, 0), (0, 512, 0)])
    ]
    ents = [
        make_ent(
            1,
            1,
            cls='prop_testchamber_door',
            name='@exit_door',
            pos=(500.0, 500.0, 64.0),
            mark=1,
            visible=False,
        ),
        make_ent(
            2,
            1,
            cls='prop_testchamber_door',
            name='@entrance_airlock',
            pos=(3900.0, 0.0, 64.0),
            mark=2,
            visible=False,
        ),
        make_ent(
            3,
            1,
            cls='prop_testchamber_door',
            name='departure_elevator_door',
            pos=(2000.0, 0.0, 64.0),
            mark=3,
            visible=False,
        ),
        make_ent(
            4,
            1,
            cls='prop_weighted_cube',
            name='far_offmap_prop',
            pos=(4600.0, 0.0, 0.0),
            mark=4,
            visible=False,
        ),
        make_ent(
            5,
            1,
            cls='prop_testchamber_door',
            name='@exit_airlock_door',
            pos=(600.0, 500.0, 64.0),
            mark=5,
            visible=False,
        ),
    ]
    snap = WorldView().observe(
        make_state(pos=(64.0, 64.0, 0.0), entities=ents, panels=panels)
    )
    assert 1 in snap.entities
    assert 5 in snap.entities
    assert 2 not in snap.entities
    assert 3 not in snap.entities
    assert 4 not in snap.entities


# --- Bendy SDK, ActionError vs _HarnessAbort, Ledger, Rollbacks, obs_ckpt ---


def test_bendy_all_imperative_methods_and_proto_encoding(tmp_path):
    """Verify every Bendy method encodes the exact typed protobuf command."""
    ent_cube = make_ent(
        1, 1, cls='prop_weighted_cube', name='cube1', pos=(100, 0, 0), mark=1
    )
    ent_btn = make_ent(2, 1, cls='prop_button', name='btn1', pos=(200, 0, 0), mark=2)
    transport = MockTransport(make_state(tick=1, entities=[ent_cube, ent_btn]))
    bendy = Bendy(transport, save_dir=tmp_path, max_rollbacks=2)
    bendy.start_episode('chamber_01', obs_mode='egocentric')

    assert bendy.physics == PhysicsConstants()
    assert 'start' in transport.saved_states
    assert transport.agent_loop_started

    cube = bendy.entities[1]
    btn = bendy.entities[2]

    bendy.goto([10.0, 20.0, 30.0], reaim_on_stop=True)
    bendy.move('forward', 25, jump=True, crouch=False)
    bendy.look(90.0, -15.0, relative=True)
    bendy.look_at(cube)
    bendy.wait(40)
    bendy.use()
    bendy.press(btn)
    bendy.grab(cube)
    bendy.place(btn.pos, yaw=45.0)
    bendy.orient(cube, 135.0)
    bendy.shoot('blue', [50.0, 60.0, 70.0])
    bendy.traverse('orange', jump=True, drop=cube)
    hit = bendy.raycast(90.0, 10.0)
    assert hit.hit and hit.portalable and not hit.out_of_fov
    bendy.step_raw(num_ticks=3, forward=True, jump=True)

    macro_reqs = [c.args[0] for c in transport.calls if c.name == 'step_macro']
    cmds = [r.WhichOneof('cmd') for r in macro_reqs]
    assert cmds == [
        'goto',
        'move',
        'look',
        'look',
        'wait',
        'use',
        'use',
        'use',
        'place',
        'place',
        'shoot',
        'traverse',
    ]
    assert macro_reqs[0].goto.reaim_on_stop is True
    assert macro_reqs[1].move.dir == pb.FORWARD and macro_reqs[1].move.jump is True
    assert macro_reqs[2].look.angles.relative is True
    assert macro_reqs[3].look.WhichOneof('mode') == 'point'
    assert macro_reqs[5].use.target_mark == 0 and macro_reqs[5].use.expect_grab is False
    assert macro_reqs[6].use.target_mark == 2 and macro_reqs[6].use.expect_grab is False
    assert macro_reqs[7].use.target_mark == 1 and macro_reqs[7].use.expect_grab is True
    assert macro_reqs[8].place.has_yaw is True and macro_reqs[8].place.prop_mark == 0
    assert macro_reqs[9].place.prop_mark == 1 and macro_reqs[
        9
    ].place.yaw == pytest.approx(135.0)
    assert macro_reqs[10].shoot.color == pb.BLUE
    assert macro_reqs[11].traverse.color == pb.ORANGE
    assert macro_reqs[11].traverse.jump is True
    assert macro_reqs[11].traverse.drop_mark == 1
    assert bendy.ledger.total_actions == 13
    assert bendy.ledger.total_ticks == 12 * 5 + 3


def test_action_error_catchable_vs_harness_abort_uncatchable():
    """ActionError inherits Exception; _HarnessAbort inherits BaseException."""
    transport = MockTransport(make_state(tick=1))

    def handler(req, state):
        cmd = req.WhichOneof('cmd')
        if cmd == 'goto':
            return pb.MacroResult(ok=False, code=pb.NO_ROUTE, detail='blocked'), state
        if cmd == 'wait':
            state.chamber_complete = True
            state.exit_signal_mask = 32
            return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=10), state
        if cmd == 'move':
            state.health = 0
            return pb.MacroResult(ok=False, code=pb.CANCELLED, detail='goo'), state
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=1), state

    transport.macro_handler = handler
    bendy = Bendy(transport)
    bendy.start_episode('m1', auto_save_start=False)

    # ActionError is catchable by `except Exception:`.
    caught = None
    try:
        bendy.goto([100, 0, 0])
    except Exception as exc:
        caught = exc
    assert isinstance(caught, ActionError)
    assert caught.code == 'NO_ROUTE'
    assert caught.detail == 'blocked'

    # SOLVED raises _HarnessAbort(BaseException) which bypasses `except Exception:`.
    with pytest.raises(_HarnessAbort) as exc_info:
        try:
            bendy.wait(10)
        except Exception:
            pytest.fail('except Exception must not catch _HarnessAbort(SOLVED)')
    assert exc_info.value.stop_reason == 'SOLVED'

    # DIED takes priority over !ok macro result and bypasses `except Exception:`.
    transport.state = make_state(tick=1)
    bendy2 = Bendy(transport)
    bendy2.start_episode('m1', auto_save_start=False)
    with pytest.raises(_HarnessAbort) as exc_info2:
        try:
            bendy2.move('forward', 20)
        except Exception:
            pytest.fail('except Exception must not catch _HarnessAbort(DIED)')
    assert exc_info2.value.stop_reason == 'DIED'

    # Budget exhaustion raises _HarnessAbort('BUDGET_EXHAUSTED').
    transport3 = MockTransport(make_state(tick=1))
    bendy3 = Bendy(transport3, max_actions=1)
    bendy3.start_episode('m1', auto_save_start=False)
    with pytest.raises(_HarnessAbort) as exc_info3:
        bendy3.wait(1)
    assert exc_info3.value.stop_reason == 'BUDGET_EXHAUSTED'


def test_savestate_rollback_monotonic_ledger_and_ironman(tmp_path):
    """Verify save/load, monotonic ledger across rollbacks, and Ironman mode."""
    transport = MockTransport(make_state(tick=1, pos=(0.0, 0.0, 0.0)))

    def handler(req, state):
        state.server_tick += 10
        state.position.x += 50.0
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=10), state

    transport.macro_handler = handler
    bendy = Bendy(transport, save_dir=tmp_path, max_rollbacks=2)
    bendy.start_episode('chamber', auto_save_start=True)

    bendy.move('forward', 10)
    assert bendy.me.pos[0] == pytest.approx(50.0)
    bendy.save('after_step')
    bendy.move('forward', 10)
    assert bendy.me.pos[0] == pytest.approx(100.0)
    assert bendy.ledger.total_actions == 2
    assert bendy.ledger.total_ticks == 20

    # Rollback restores world state while ledger stays strictly monotonic.
    bendy.load('after_step')
    assert bendy.me.pos[0] == pytest.approx(50.0)
    assert bendy.ledger.total_actions == 2
    assert bendy.ledger.total_ticks == 20
    assert bendy.ledger.rollbacks_used == 1

    bendy.load('start')
    assert bendy.me.pos[0] == pytest.approx(0.0)
    assert bendy.ledger.rollbacks_used == 2

    # Third rollback exceeds max_rollbacks=2.
    with pytest.raises(ActionError) as exc:
        bendy.load('start')
    assert exc.value.code == 'ROLLBACK_LIMIT'

    # Path traversal tag is rejected locally.
    with pytest.raises(ValueError):
        bendy.save('../escape')

    # Ironman mode (max_rollbacks=0) disables load() completely.
    ironman = Bendy(transport, save_dir=tmp_path, max_rollbacks=0)
    ironman.start_episode('chamber', auto_save_start=True)
    with pytest.raises(ActionError) as exc_iron:
        ironman.load('start')
    assert exc_iron.value.code == 'ROLLBACK_DISABLED'


def test_obs_ckpt_targets_png_and_caps():
    """Verify obs_ckpt formatting, Pillow PNG capture, and 6-frame/24-ckpt/16KB caps."""
    ent = make_ent(1, 1, cls='prop_floor_button', name='btn', pos=(100, 0, 0), mark=1)
    panel = make_panel(
        1, (0, 0, 1), [(0, 0, 0), (128, 0, 0), (128, 128, 0), (0, 128, 0)]
    )
    beam = make_beam(9, (0, 0, 64), (1, 0, 0), (200, 0, 64))
    transport = MockTransport(
        make_state(tick=5, entities=[ent], panels=[panel], beams=[beam])
    )
    bendy = Bendy(transport)
    bendy.start_episode('m1', auto_save_start=False)
    bendy.begin_turn()

    c0 = bendy.obs_ckpt(label='scene')
    assert c0.frame_png is not None
    img = Image.open(io.BytesIO(c0.frame_png))
    assert img.size == (16, 12)
    assert 'btn' in c0.text and 'S1' in c0.text

    c1 = bendy.obs_ckpt([bendy.entities[1], 'portals', 'beams'], frame=False)
    assert c1.frame_png is None
    assert 'prop_floor_button' in c1.text
    assert 'portal.blue' in c1.text
    assert 'beam[9]' in c1.text

    # Exhaust frame cap (6 total frames per turn) and ckpt count cap (24 per turn).
    for i in range(30):
        bendy.obs_ckpt(f'payload_{i}', frame=True, label=f'loop_{i}')

    assert len(bendy._turn_ckpts) == MAX_CKPTS_PER_TURN
    frames_taken = [c for c in bendy._turn_ckpts if c.frame_png is not None]
    assert len(frames_taken) == MAX_FRAMES_PER_TURN

    # Verify 16 KB text cap on a fresh turn.
    bendy.begin_turn()
    big = 'x' * 10_000
    bendy.obs_ckpt(big, frame=False, label='a')
    bendy.obs_ckpt(big, frame=False, label='b')
    total_bytes = sum(len(c.text.encode('utf-8')) for c in bendy._turn_ckpts)
    assert total_bytes <= MAX_CKPT_TEXT_BYTES


def test_repl_namespace_and_banner():
    """Verify repl helpers bind bendy, np, math, and ActionError."""
    transport = MockTransport(make_state(tick=7, pos=(10.0, 20.0, 30.0)))
    bendy = Bendy(transport)
    bendy.sync()
    ns = build_namespace(bendy)
    assert ns['bendy'] is bendy
    assert ns['np'] is np
    assert ns['ActionError'] is ActionError
    banner = format_banner(bendy, address='localhost:50000')
    assert 'localhost:50000' in banner
    assert 'tick=7' in banner


# --- bendycode runner, sandbox, example scripts, driver, & SKILL.md ---


def test_extract_bendycode_blocks():
    """Extract fenced bendycode blocks while ignoring other markdown fences."""
    reply = (
        'Let me inspect.\n'
        '```python\nprint("not bendycode")\n```\n'
        '```bendycode\nbendy.look(0)\n```\n'
        'Then act:\n'
        '```bendycode  \nbendy.wait(10)\n```\n'
    )
    blocks = extract_bendycode(reply)
    assert blocks == ['bendy.look(0)\n', 'bendy.wait(10)\n']
    assert extract_bendycode('just prose, no block') == []


def test_example_1_exploration_raycast_and_diff():
    """Run exploration, FOV raycast, gravity wait, and obs_ckpt diff end to end."""
    btn_pb = make_ent(
        5,
        1,
        cls='prop_button',
        name='drop_btn',
        pos=(128.0, 0.0, 32.0),
        mark=5,
        fields={'m_nSequence': 0},
    )
    transport = MockTransport(make_state(tick=1, entities=[btn_pb]))

    def handler(req, state):
        cmd = req.WhichOneof('cmd')
        state.server_tick += 10
        if cmd == 'look':
            state.camera.y = req.look.angles.yaw
            state.camera.x = req.look.angles.pitch
        elif cmd == 'goto':
            state.position.CopyFrom(req.goto.target)
        elif cmd == 'use' and req.use.target_mark == 5:
            state.entity_snapshot.is_full_snapshot = False
            del state.entity_snapshot.entities[:]
            state.entity_snapshot.entities.append(
                make_ent(
                    5,
                    1,
                    cls='prop_button',
                    name='drop_btn',
                    pos=(128.0, 0.0, 32.0),
                    mark=5,
                    fields={'m_nSequence': 3},
                )
            )
        elif cmd == 'wait':
            state.entity_snapshot.is_full_snapshot = False
            del state.entity_snapshot.entities[:]
            state.entity_snapshot.entities.append(
                make_ent(
                    6,
                    1,
                    cls='prop_weighted_cube',
                    name='dropped_cube',
                    pos=(192.0, 0.0, 0.0),
                    mark=6,
                    fields={'m_nCubeType': 0},
                )
            )
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=10), state

    transport.macro_handler = handler
    bendy = Bendy(transport)
    bendy.start_episode('ex1', auto_save_start=False)

    script = """\
for yaw in (0, 90, 180, -90):
    bendy.look(yaw=yaw, pitch=0)
    bendy.obs_ckpt(label=f'yaw_{yaw}')
hit = bendy.raycast(yaw=bendy.me.yaw, pitch=35)
print(f'pit: dist={hit.dist:.0f}u z={hit.pos[2]:.0f} portalable={hit.portalable}')
if btns := bendy.entities.where(cls='prop_button'):
    bendy.goto(btns[0].pos)
    bendy.press(btns[0])
    bendy.wait(120)
    bendy.obs_ckpt('diff', frame=True, label='after_dropper')
"""
    report = run_turn(bendy, script)
    assert report.stop_reason == 'COMPLETED'
    assert report.returned_early is False
    assert 'pit: dist=120u z=-64 portalable=True' in report.stdout
    assert len(report.ckpts) == 5
    assert 'after_dropper' == report.ckpts[-1].label
    assert '+ entity [6] prop_weighted_cube' in report.ckpts[-1].text
    # Script ended directly on obs_ckpt(frame=True), so no duplicate final frame.
    assert report.final_frame_png is None
    assert len(report.frames()) == 5


def test_example_2_dual_role_laser_solve():
    """Run dual-role reflector cube NumPy recipe through run_turn to SOLVED."""
    btn_pos = (256.0, 100.0, 0.0)
    recv_pos = (512.0, 100.0, 32.0)
    cube_pos = (64.0, 0.0, 0.0)
    door_pos = (512.0, 300.0, 0.0)

    ents = [
        make_ent(
            1,
            1,
            cls='prop_floor_button',
            name='btn_1',
            pos=btn_pos,
            mark=1,
            fields={'m_bButtonState': False},
        ),
        make_ent(
            2,
            1,
            cls='point_laser_target',
            name='recv_1',
            pos=recv_pos,
            mark=2,
            fields={'m_bPowered': False},
        ),
        make_ent(
            3,
            1,
            cls='prop_weighted_cube',
            name='ref_cube',
            pos=cube_pos,
            mark=3,
            fields={'m_nCubeType': 2, 'm_bActivated': False},
        ),
        make_ent(
            4,
            1,
            cls='prop_testchamber_door',
            name='@exit_door',
            pos=door_pos,
            mark=4,
        ),
    ]
    beam = make_beam(10, (0.0, 100.0, 32.0), (1.0, 0.0, 0.0), (600.0, 100.0, 32.0))
    transport = MockTransport(make_state(tick=1, entities=ents, beams=[beam]))

    def handler(req, state):
        cmd = req.WhichOneof('cmd')
        state.server_tick += 10
        state.entity_snapshot.is_full_snapshot = False
        del state.entity_snapshot.entities[:]
        if cmd == 'goto':
            state.position.CopyFrom(req.goto.target)
        elif cmd == 'use' and req.use.expect_grab:
            state.held_mark = req.use.target_mark
        elif cmd == 'place':
            assert req.place.has_yaw
            assert req.place.yaw == pytest.approx(0.0, abs=1e-3)
            state.held_mark = 0
            state.entity_snapshot.entities.append(
                make_ent(
                    1,
                    1,
                    cls='prop_floor_button',
                    name='btn_1',
                    pos=btn_pos,
                    mark=1,
                    fields={'m_bButtonState': True},
                )
            )
            state.entity_snapshot.entities.append(
                make_ent(
                    2,
                    1,
                    cls='point_laser_target',
                    name='recv_1',
                    pos=recv_pos,
                    mark=2,
                    fields={'m_bPowered': True},
                )
            )
        elif cmd == 'wait':
            state.chamber_complete = True
            state.exit_signal_mask = 32
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=10), state

    transport.macro_handler = handler
    bendy = Bendy(transport)
    bendy.start_episode('dual_role', auto_save_start=False)

    script = """\
import numpy as np

em = bendy.beams[0]
btn = bendy.entities.first(cls='prop_floor_button')
recv = bendy.entities.first(cls='point_laser_target')
cube = bendy.entities.first(cls='prop_weighted_cube', cube_type='reflective')
door = bendy.entities.by_name('@exit_door')

rel_xy = btn.pos[:2] - em.origin[:2]
fwd_xy = em.forward[:2] / np.linalg.norm(em.forward[:2])
assert np.linalg.norm(rel_xy - np.dot(rel_xy, fwd_xy) * fwd_xy) <= 24.0

d = recv.pos - btn.pos
yaw_deg = float(np.degrees(np.arctan2(d[1], d[0])))

bendy.goto(cube.pos)
bendy.grab(cube)
bendy.goto(btn.pos)
bendy.place(btn.pos, yaw=yaw_deg)
bendy.obs_ckpt([btn, recv], frame=True, label='dual_role_check')
assert bendy.entities[btn.mark].state['pressed']
assert bendy.entities[recv.mark].state['powered']
bendy.goto(door.pos)
bendy.move('forward', ticks=60)
bendy.wait(180)
"""
    report = run_turn(bendy, script)
    assert report.stop_reason == 'SOLVED'
    assert report.is_terminal is True
    assert report.returned_early is True
    assert report.stopped_at_line == 25
    assert "'pressed': True" in report.ckpts[0].text
    assert "'powered': True" in report.ckpts[0].text
    assert report.final_frame_png is not None
    assert 'SOLVED' in report.to_prompt_text()


def test_example_3_rollback_and_portal_matrix(tmp_path):
    """Run rollback and exact 4x4 portal linkage matrix M recipe via run_turn."""
    s2 = make_panel(
        2, (1, 0, 0), [(0, 1000, 0), (0, 1400, 0), (0, 1400, 400), (0, 1000, 400)]
    )
    t14 = make_ent(
        14,
        1,
        cls='point_laser_target',
        name='lasercatch42',
        pos=(448, 1280, 288),
        mark=14,
    )
    beam = make_beam(10, (832, -16, 146), (0, 1, 0), (832, 1280, 146))
    saved = make_state(tick=50, entities=[t14], panels=[s2], beams=[beam])

    transport = MockTransport(saved)
    bendy = Bendy(transport, save_dir=tmp_path, max_rollbacks=5)
    bendy.start_episode('azorae')
    bendy.save('fizzler_off')

    # Maps beam.endpoint -> (0,1248,288) and forward (0,1,0) -> (1,0,0),
    # 32u offset in Y from target t14 at (448,1280,288).
    rot = np.array(
        [[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32
    )
    p_in = np.array([832.0, 1280.0, 146.0], dtype=np.float32)
    p_out = np.array([0.0, 1248.0, 288.0], dtype=np.float32)
    mat = np.eye(4, dtype=np.float32)
    mat[:3, :3] = rot
    mat[:3, 3] = p_out - rot @ p_in

    def handler(req, state):
        cmd = req.WhichOneof('cmd')
        state.server_tick += 5
        if cmd == 'shoot' and req.shoot.color == pb.BLUE:
            state.blue_portal.CopyFrom(
                pb.PortalInfo(
                    active=True,
                    linked=False,
                    mouth_center=req.shoot.target,
                    mouth_normal=make_vec(0, -1, 0),
                )
            )
        elif cmd == 'shoot' and req.shoot.color == pb.ORANGE:
            state.orange_portal.CopyFrom(
                pb.PortalInfo(
                    active=True,
                    linked=True,
                    mouth_center=req.shoot.target,
                    mouth_normal=make_vec(1, 0, 0),
                )
            )
            state.blue_portal.linked = True
            del state.blue_portal.matrix_to_linked[:]
            state.blue_portal.matrix_to_linked.extend(mat.flatten().tolist())
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=5), state

    transport.macro_handler = handler

    miss_line = (
        "print(f'exited_beam_miss="
        "{np.linalg.norm(np.cross(t14.pos - exit_origin, exit_dir)):.1f}u')"
    )
    script = (
        'import numpy as np\n\n'
        "bendy.load('fizzler_off')\n"
        'bendy.goto(np.array([704.0, 860.0, 0.0]))\n'
        'beam, s2, t14 = bendy.beams[0], bendy.panels[2], bendy.entities[14]\n'
        "bendy.shoot('blue', beam.endpoint)\n"
        "bendy.shoot('orange', np.array([s2.center[0], t14.pos[1] - 32.0, "
        't14.pos[2]]))\n'
        'M = bendy.portals.blue.M\n'
        'exit_origin = (M @ np.append(beam.endpoint, 1.0))[:3]\n'
        'exit_dir = M[:3, :3] @ beam.forward\n'
        f'{miss_line}\n'
        "bendy.obs_ckpt([t14, 'portals'], frame=True, label='exit_side_rig')\n"
    )
    report = run_turn(bendy, script)
    assert report.stop_reason == 'COMPLETED'
    assert 'exited_beam_miss=32.0u' in report.stdout
    assert bendy.ledger.rollbacks_used == 1
    assert 'portal.blue' in report.ckpts[0].text
    assert 'lasercatch42' in report.ckpts[0].text
    assert report.final_frame_png is None


@pytest.mark.parametrize(
    'evil_script',
    [
        'import os\nprint(os.getcwd())',
        'import sys\nprint(sys.path)',
        'import subprocess\nsubprocess.run(["ls"])',
        'from os import path',
        'from . import bendy',
        'open("/etc/passwd")',
        'eval("1 + 1")',
        'exec("x = 1")',
        '().__class__.__bases__[0].__subclasses__()',
        'print(bendy._transport)',
        '__import__("os")',
        'getattr(bendy, "_transport")',
    ],
)
def test_runner_sandbox_blocks_escapes(evil_script):
    """Every unsafe import, builtin, dunder, and private-attribute escape fails."""
    transport = MockTransport(make_state(tick=1))
    bendy = Bendy(transport)
    bendy.start_episode('m1', auto_save_start=False)

    report = run_turn(bendy, evil_script)
    assert report.stop_reason == 'SCRIPT_ERROR'
    assert report.returned_early is True
    assert report.stopped_at_line == 1
    assert report.final_frame_png is not None


def test_runner_allows_numpy_and_math_imports_and_catches_action_error():
    """Safe imports work; caught ActionError resumes, uncaught reports line."""
    transport = MockTransport(make_state(tick=1))

    def handler(req, state):
        if req.WhichOneof('cmd') == 'goto':
            return pb.MacroResult(ok=False, code=pb.NO_ROUTE, detail='pit'), state
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=2), state

    transport.macro_handler = handler
    bendy = Bendy(transport)
    bendy.start_episode('m1', auto_save_start=False)

    # Caught ActionError lets script recover cleanly.
    r1 = run_turn(
        bendy,
        (
            'import numpy as np\n'
            'from math import atan2, degrees\n'
            'try:\n'
            '    bendy.goto([10, 0, 0])\n'
            'except ActionError as e:\n'
            '    print(f"recovered:{e.code}:{degrees(atan2(1, 0)):.0f}")\n'
            '    bendy.wait(2)\n'
        ),
    )
    assert r1.stop_reason == 'COMPLETED'
    assert 'recovered:NO_ROUTE:90' in r1.stdout
    assert r1.final_frame_png is not None

    # Uncaught ActionError reports exact line number in bendycode.
    r2 = run_turn(bendy, 'x = 1\ny = 2\nbendy.goto([10, 0, 0])\n')
    assert r2.stop_reason == 'ACTION_ERROR'
    assert r2.stopped_at_line == 3
    assert 'NO_ROUTE' in r2.error_detail


def test_runner_abort_cannot_be_swallowed_even_by_bare_except(tmp_path):
    """Both `except Exception:` and bare `except:` fail to suppress terminal aborts."""
    transport = MockTransport(make_state(tick=1))

    def solve_handler(req, state):
        state.chamber_complete = True
        state.exit_signal_mask = 32
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=1), state

    transport.macro_handler = solve_handler
    bendy = Bendy(transport, save_dir=tmp_path)
    bendy.start_episode('m1', auto_save_start=False)
    calls_before = len(transport.calls)

    r_bare = run_turn(
        bendy,
        (
            'try:\n'
            '    bendy.wait(1)\n'
            'except:\n'
            '    try:\n'
            '        bendy.raycast(0, 0)\n'
            '    except:\n'
            '        pass\n'
            '    try:\n'
            '        bendy.save("after_solve")\n'
            '    except:\n'
            '        pass\n'
            '    try:\n'
            '        bendy.obs_ckpt(label="after_solve")\n'
            '    except:\n'
            '        pass\n'
            '    bendy.move("forward", 10)\n'
        ),
    )
    assert r_bare.stop_reason == 'SOLVED'
    assert r_bare.is_terminal is True
    assert bendy.ledger.total_actions == 1
    post_call_names = [c.name for c in transport.calls[calls_before:]]
    assert post_call_names == ['step_macro', 'observe']

    # give_up also terminates cleanly.
    transport2 = MockTransport(make_state(tick=1))
    bendy2 = Bendy(transport2)
    bendy2.start_episode('m1', auto_save_start=False)
    r_give = run_turn(bendy2, 'bendy.give_up("trapped")\n')
    assert r_give.stop_reason == 'GIVE_UP'
    assert r_give.error_detail == 'trapped'
    assert r_give.is_terminal is True


def test_runner_enforces_max_loads_per_script_and_zero_blind_turn(tmp_path):
    """Enforce max_loads_per_script=1 and zero-blind-turn auto-frame logic."""
    transport = MockTransport(make_state(tick=1))
    bendy = Bendy(transport, save_dir=tmp_path, max_rollbacks=5)
    bendy.start_episode('m1', auto_save_start=True)

    # Two loads in one script must fail on the second load.
    r_loads = run_turn(bendy, 'bendy.load("start")\nbendy.load("start")\n')
    assert r_loads.stop_reason == 'ACTION_ERROR'
    assert r_loads.stopped_at_line == 2
    assert 'LOAD_LIMIT_PER_SCRIPT' in r_loads.error_detail
    assert bendy.ledger.rollbacks_used == 1

    # Stale frame (obs_ckpt followed by action) triggers final_frame_png auto-capture.
    r_stale = run_turn(bendy, 'bendy.obs_ckpt(label="mid")\nbendy.wait(5)\n')
    assert r_stale.stop_reason == 'COMPLETED'
    assert r_stale.final_frame_png is not None
    assert [lbl for lbl, _ in r_stale.frames()] == ['mid', 'final']

    # Fresh frame (script ends on obs_ckpt(frame=True)) omits duplicate final frame.
    r_fresh = run_turn(bendy, 'bendy.wait(5)\nbendy.obs_ckpt(label="end")\n')
    assert r_fresh.stop_reason == 'COMPLETED'
    assert r_fresh.final_frame_png is None
    assert [lbl for lbl, _ in r_fresh.frames()] == ['end']


class FakeChatBackend:
    """Deterministic scripted ChatBackend recording every call for driver tests."""

    def __init__(self, replies: list[ModelReply | str]):
        """Queue ordered model replies."""
        self._replies = list(replies)
        self.received: list[tuple[str, list[tuple[str, bytes]], str | None]] = []

    def send(
        self,
        text: str,
        images: Any = (),
        *,
        system: str | None = None,
    ) -> ModelReply | str:
        """Record incoming user message and return the next queued reply."""
        self.received.append((text, list(images), system))
        return self._replies.pop(0)


def test_driver_nudge_solve_and_jsonl_trajectory(tmp_path):
    """Driver injects SKILL.md + PNG, nudges missing code, solves, and logs JSONL."""
    transport = MockTransport(make_state(tick=1))

    def handler(req, state):
        state.server_tick += 5
        if req.WhichOneof('cmd') == 'wait' and req.wait.ticks == 99:
            state.chamber_complete = True
            state.exit_signal_mask = 32
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=5), state

    transport.macro_handler = handler
    bendy = Bendy(transport, save_dir=tmp_path / 'saves')
    backend = FakeChatBackend(
        [
            'Thinking out loud with no code block yet.',
            ModelReply(
                text='```bendycode\nbendy.look(90)\n```',
                thinking='look around first',
                usage={'input': 100, 'output': 20},
            ),
            '```bendycode\nbendy.wait(99)\n```',
        ]
    )

    traj_path = tmp_path / 'run.trajectory'
    result = run_episode(
        bendy,
        backend,
        map_name='chamber_01',
        max_turns=5,
        trajectory_path=traj_path,
        embed_frames_b64=True,
    )
    assert result.stop_reason == 'SOLVED'
    assert result.turns == 2
    assert result.ledger.total_turns == 2
    assert result.ledger.total_actions == 2

    # First backend call carried SKILL.md system prompt and initial PNG frame.
    init_text, init_imgs, sys_prompt = backend.received[0]
    assert sys_prompt is not None and 'name: bendy' in sys_prompt
    assert 'Episode started' in init_text
    assert len(init_imgs) == 1 and init_imgs[0][0] == 'initial'

    # Second call was a nudge after the missing bendycode reply.
    assert 'No ```bendycode``` block' in backend.received[1][0]

    # Third call fed TurnReport + final PNG frame back to the model.
    assert 'Turn 1 | stop=COMPLETED' in backend.received[2][0]
    assert len(backend.received[2][1]) == 1

    # Verify JSONL trajectory log structure.
    records = [
        json.loads(line) for line in traj_path.read_text(encoding='utf-8').splitlines()
    ]
    types = [r['type'] for r in records]
    assert types == ['header', 'nudge', 'turn', 'turn', 'summary']
    assert records[0]['map_name'] == 'chamber_01'
    assert records[2]['thinking'] == 'look around first'
    assert records[2]['final_frame_b64']
    assert records[-1]['stop_reason'] == 'SOLVED'


def test_driver_no_code_and_turn_limit(tmp_path):
    """Driver stops cleanly on NO_CODE after nudges and TURN_LIMIT on budget."""
    t1 = MockTransport(make_state(tick=1))
    b1 = Bendy(t1)
    backend_no_code = FakeChatBackend(['no code 1', 'still no code', 'nope'])
    res1 = run_episode(
        b1, backend_no_code, max_turns=5, max_nudges_per_turn=2, skill_prompt='test'
    )
    assert res1.stop_reason == 'NO_CODE'
    assert res1.turns == 0

    t2 = MockTransport(make_state(tick=1))
    b2 = Bendy(t2)
    backend_cap = FakeChatBackend(
        ['```bendycode\nbendy.wait(1)\n```', '```bendycode\nbendy.wait(1)\n```']
    )
    res2 = run_episode(b2, backend_cap, max_turns=2, skill_prompt='test')
    assert res2.stop_reason == 'TURN_LIMIT'
    assert res2.turns == 2


def test_portable_skill_md_and_claude_symlink():
    """Verify SKILL.md content and .claude/skills/bendy relative symlink."""
    repo_root = Path(__file__).resolve().parents[2]
    skill_md = repo_root / '.agents' / 'skills' / 'bendy' / 'SKILL.md'
    symlink = repo_root / '.claude' / 'skills' / 'bendy'

    assert skill_md == DEFAULT_SKILL_PATH
    assert skill_md.is_file()
    assert symlink.is_symlink()
    assert os.readlink(symlink) == '../../.agents/skills/bendy'
    assert (symlink / 'SKILL.md').resolve() == skill_md.resolve()

    text = load_skill_prompt()
    assert text.startswith('---\nname: bendy\n')
    assert 'obs_ckpt' in text
    assert 'out_of_fov' in text
    assert 'bendy.physics.jump_speed' in text
    assert '300 u/s' not in text
    assert 'np.arctan2' in text
    assert 'M @ np.append' in text
    assert 'M[:3, :3]' in text


def test_start_episode_skip_peti_airlock(tmp_path):
    """Pure-physics PeTI airlock clear detects worldportal jump and bills 0 ledger."""
    door = make_ent(
        3,
        1,
        cls='prop_testchamber_door',
        name='@entrance_door',
        pos=(192, -13, 256),
        mark=3,
    )
    transport = MockTransport(
        make_state(tick=1, pos=(-1904.0, 2800.0, 16.0), yaw=90.0, entities=[door])
    )
    walk_calls = 0

    def raw_handler(msg: pb.AgentMessage, state: pb.GameState):
        nonlocal walk_calls
        state.server_tick += msg.action.num_ticks
        if msg.action.key_forward:
            walk_calls += 1
            if walk_calls == 2:
                state.position.x = 96.0
                state.position.y = -464.0
                state.position.z = 256.0
        out = pb.GameState()
        out.CopyFrom(state)
        return pb.EnvironmentMessage(state=out, success=True)

    def macro_handler(req: pb.MacroRequest, state: pb.GameState):
        if req.WhichOneof('cmd') == 'goto':
            state.position.x = req.goto.target.x
            state.position.y = req.goto.target.y
            state.position.z = req.goto.target.z
        out = pb.GameState()
        out.CopyFrom(state)
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=20), out

    transport.raw_handler = raw_handler
    transport.macro_handler = macro_handler
    bendy = Bendy(transport, save_dir=tmp_path / 'saves')
    snap = bendy.start_episode('workshop/test', copy_pixels=True, auto_save_start=True)

    assert snap.me.pos[0] == pytest.approx(192.0)
    assert snap.me.pos[1] == pytest.approx(107.0, abs=1.0)
    assert bendy.ledger.total_actions == 0
    assert bendy.ledger.total_ticks == 0
    assert any(c.name == 'save_state' and c.args[1] == 'start' for c in transport.calls)
    assert any(
        c.name == 'step_macro' and c.args[0].WhichOneof('cmd') == 'goto'
        for c in transport.calls
    )
