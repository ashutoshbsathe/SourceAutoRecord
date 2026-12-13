"""Focused pure-Python unit tests for runner sandbox, driver loop, and SKILL.md."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from p2harness import harness_pb2 as pb
from testchamber import DEFAULT_SKILL_PATH
from testchamber import Bendy
from testchamber import ModelReply
from testchamber import RaycastHit
from testchamber import WorldSnapshot
from testchamber import WorldView
from testchamber import extract_bendycode
from testchamber import load_skill_prompt
from testchamber import run_episode
from testchamber import run_turn
from testchamber import semantic_diff
from testchamber.bendy import _move_stop
from testchamber.smoke import resolve_gate_names
from testchamber.world import _PAINT_POWERS
from testchamber.world import Beam
from testchamber.world import Bridge
from testchamber.world import Funnel
from testchamber.world import _project_state


class _StubTransport:
    """Minimal gRPC transport stub for pure-Python runner and driver tests."""

    def __init__(self, macro_fn: Any = None, raycast_fn: Any = None):
        self.macro_fn = macro_fn
        self.raycast_fn = raycast_fn
        self.calls: list[str] = []
        self.raycast_calls: list[tuple[float, float, bool]] = []
        self.state = pb.GameState(
            server_tick=1,
            health=100,
            position=pb.Vector3(x=0.0, y=0.0, z=0.0),
            eye_pos=pb.Vector3(x=0.0, y=0.0, z=64.0),
            entity_snapshot=pb.EntitySnapshot(is_full_snapshot=True),
        )
        self._frame = np.zeros((8, 8, 3), dtype=np.uint8)

    def handshake(self) -> pb.HandshakeResponse:
        return pb.HandshakeResponse(
            physics=pb.PhysicsConstants(
                tickrate=60.0,
                gravity=600.0,
                walk_speed=175.0,
                jump_speed=160.0,
                player_eye_z=64.0,
                grab_range=96.0,
            )
        )

    def start_agent_loop(self) -> None:
        return None

    def step_agent_loop(self, msg: pb.AgentMessage) -> pb.StepEnvelope:
        return pb.StepEnvelope(success=True, state=self.state)

    def reset(self, map_name: str = '', **kwargs: Any) -> pb.ResetResponse:
        self.calls.append('reset')
        return pb.ResetResponse(success=True, initial_state=self.state)

    def observe(self, *, copy_pixels: bool = False) -> pb.GameState:
        self.calls.append('observe')
        return self.state

    def step_macro(
        self, req: pb.MacroRequest, *, copy_pixels: bool = False
    ) -> tuple[pb.MacroResult, pb.GameState]:
        self.calls.append('step_macro')
        if self.macro_fn is not None:
            res, self.state = self.macro_fn(req, self.state)
            return res, self.state
        self.state.server_tick += 1
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=1), self.state

    def raycast(
        self, yaw: float, pitch: float, *, ignore_transparent: bool = False
    ) -> Any:
        self.calls.append('raycast')
        self.raycast_calls.append((yaw, pitch, ignore_transparent))
        if self.raycast_fn is not None:
            return self.raycast_fn(yaw, pitch, ignore_transparent)
        return pb.RaycastResponse(hit=True, dist=64.0)

    def save_state(self, save_dir: str, tag: str) -> pb.SaveResponse:
        self.calls.append('save_state')
        return pb.SaveResponse(ok=True, path=f'{save_dir}/{tag}.p2sav')

    def load_state(
        self, save_dir: str, tag: str, *, copy_pixels: bool = False
    ) -> pb.LoadResponse:
        self.calls.append('load_state')
        return pb.LoadResponse(ok=True, state=self.state)

    def get_shm_pixels(self) -> np.ndarray:
        return self._frame


class _ScriptedBackend:
    """Scripted ChatBackend for testing driver.run_episode control flow."""

    def __init__(self, replies: list[ModelReply | str]):
        self._replies = list(replies)
        self.received: list[tuple[str, list[tuple[str, bytes]], str | None]] = []

    def send(
        self,
        text: str,
        images: Any = (),
        *,
        system: str | None = None,
    ) -> ModelReply | str:
        self.received.append((text, list(images), system))
        return self._replies.pop(0)


def _make_bendy(macro_fn: Any = None, save_dir: Path | None = None) -> Bendy:
    bendy = Bendy(_StubTransport(macro_fn), save_dir=save_dir)
    bendy.start_episode('m1', auto_save_start=save_dir is not None, skip_airlock=False)
    return bendy


def test_extract_bendycode_blocks() -> None:
    """Extract fenced bendycode blocks and ignore other fence languages."""
    reply = (
        '```python\nignored = 1\n```\n'
        '```bendycode\nbendy.look(0)\n```\n'
        '```bendycode\nbendy.wait(1)\n```'
    )
    assert extract_bendycode(reply) == ['bendy.look(0)\n', 'bendy.wait(1)\n']
    assert extract_bendycode('no code here') == []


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
def test_runner_sandbox_blocks_escapes(evil_script: str) -> None:
    """Unsafe imports, builtins, dunders, and private attribute escapes fail fast."""
    report = run_turn(_make_bendy(), evil_script)
    assert report.stop_reason == 'SCRIPT_ERROR'
    assert report.returned_early is True
    assert report.stopped_at_line == 1
    assert report.final_frame_png is not None


def test_runner_safe_imports_and_action_error() -> None:
    """numpy/math imports work; ActionError is catchable or reports exact line."""

    def handler(req: pb.MacroRequest, state: pb.GameState):
        if req.WhichOneof('cmd') == 'goto':
            return pb.MacroResult(ok=False, code=pb.NO_ROUTE, detail='pit'), state
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=2), state

    bendy = _make_bendy(handler)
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

    r2 = run_turn(bendy, 'x = 1\ny = 2\nbendy.goto([10, 0, 0])\n')
    assert r2.stop_reason == 'ACTION_ERROR'
    assert r2.stopped_at_line == 3
    assert 'NO_ROUTE' in r2.error_detail


def test_runner_abort_uncatchable_even_by_bare_except(tmp_path: Path) -> None:
    """SOLVED/GIVE_UP aborts cannot be swallowed by bare except or issue extra RPCs."""

    def solve(req: pb.MacroRequest, state: pb.GameState):
        state.chamber_complete = True
        state.exit_signal_mask = 32
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=1), state

    stub = _StubTransport(solve)
    bendy = Bendy(stub, save_dir=tmp_path)
    bendy.start_episode('m1', auto_save_start=False, skip_airlock=False)
    calls_before = len(stub.calls)

    r = run_turn(
        bendy,
        ('try:\n    bendy.wait(1)\nexcept:\n    bendy.move("forward", 10)\n'),
    )
    assert r.stop_reason == 'SOLVED'
    assert r.is_terminal is True
    assert stub.calls[calls_before:] == ['step_macro', 'observe']

    r_give = run_turn(_make_bendy(), 'bendy.give_up("trapped")\n')
    assert r_give.stop_reason == 'GIVE_UP'
    assert r_give.error_detail == 'trapped'


def test_runner_load_limit_and_zero_blind_turn(tmp_path: Path) -> None:
    """Enforce max_loads_per_script=1 and zero-blind-turn auto-frame."""
    bendy = _make_bendy(save_dir=tmp_path)
    r_loads = run_turn(bendy, 'bendy.load("start")\nbendy.load("start")\n')
    assert r_loads.stop_reason == 'ACTION_ERROR'
    assert r_loads.stopped_at_line == 2
    assert 'LOAD_LIMIT_PER_SCRIPT' in r_loads.error_detail

    r_stale = run_turn(bendy, 'bendy.obs_ckpt(label="mid")\nbendy.wait(2)\n')
    assert [lbl for lbl, _ in r_stale.frames()] == ['mid', 'final']

    r_fresh = run_turn(bendy, 'bendy.wait(2)\nbendy.obs_ckpt(label="end")\n')
    assert [lbl for lbl, _ in r_fresh.frames()] == ['end']


def test_driver_nudge_solve_limits_and_jsonl(tmp_path: Path) -> None:
    """Driver injects SKILL.md + PNG, nudges missing code, enforces caps, logs JSONL."""

    def handler(req: pb.MacroRequest, state: pb.GameState):
        if req.WhichOneof('cmd') == 'wait' and req.wait.ticks == 99:
            state.chamber_complete = True
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=1), state

    bendy = Bendy(_StubTransport(handler), save_dir=tmp_path / 'saves')
    backend = _ScriptedBackend(
        [
            'Thinking with no code yet.',
            ModelReply(
                text='```bendycode\nbendy.look(90)\n```',
                thinking='scan first',
                usage={'input': 10, 'output': 5},
            ),
            '```bendycode\nbendy.wait(99)\n```',
        ]
    )
    traj = tmp_path / 'run.trajectory'
    res = run_episode(
        bendy, backend, map_name='chamber_01', max_turns=5, trajectory_path=traj
    )
    assert res.stop_reason == 'SOLVED'
    assert res.turns == 2
    assert backend.received[0][2] and 'name: bendy' in backend.received[0][2]
    assert 'No ```bendycode``` block' in backend.received[1][0]

    records = [json.loads(line) for line in traj.read_text().splitlines()]
    assert [r['type'] for r in records] == [
        'header',
        'nudge',
        'turn',
        'turn',
        'summary',
    ]
    assert records[2]['thinking'] == 'scan first'

    res_no_code = run_episode(
        Bendy(_StubTransport()),
        _ScriptedBackend(['a', 'b', 'c']),
        max_turns=3,
        max_nudges_per_turn=2,
        skill_prompt='test',
    )
    assert res_no_code.stop_reason == 'NO_CODE'

    res_cap = run_episode(
        Bendy(_StubTransport()),
        _ScriptedBackend(['```bendycode\nbendy.wait(1)\n```'] * 2),
        max_turns=2,
        skill_prompt='test',
    )
    assert res_cap.stop_reason == 'TURN_LIMIT'


def test_portable_skill_md_and_claude_symlink() -> None:
    """Verify SKILL.md exists and .claude/skills/bendy symlink resolves cleanly."""
    repo_root = Path(__file__).resolve().parents[2]
    skill_md = repo_root / '.agents' / 'skills' / 'bendy' / 'SKILL.md'
    symlink = repo_root / '.claude' / 'skills' / 'bendy'
    assert skill_md == DEFAULT_SKILL_PATH and skill_md.is_file()
    assert symlink.is_symlink()
    assert os.readlink(symlink) == '../../.agents/skills/bendy'
    assert load_skill_prompt().startswith('---\nname: bendy\n')


@pytest.mark.parametrize(
    ('kind', 'expected'),
    [
        (0, 'unknown'),
        (1, 'portalable'),
        (2, 'noportal'),
        (3, 'glass'),
        (4, 'grating'),
        (5, 'goo'),
        (6, 'fizzler'),
        (7, 'entity'),
        (8, 'bridge'),
        (9, 'portal_gel'),
        (99, 'unknown'),
    ],
)
def test_raycast_surface_kind_mapping(kind: int, expected: str) -> None:
    """Map every SurfaceKind enum value (0..9) and unknown fallback cleanly."""
    resp = SimpleNamespace(
        hit=True,
        pos=pb.Vector3(x=10.0, y=20.0, z=30.0),
        normal=pb.Vector3(x=0.0, y=0.0, z=1.0),
        dist=128.0,
        portalable=expected in ('portalable', 'portal_gel'),
        hit_mark=0,
        out_of_fov=False,
        surface_kind=kind,
    )
    hit = RaycastHit.from_proto(resp)
    assert hit.surface == expected
    assert hit.hit is True
    assert hit.dist == 128.0


def test_bendy_raycast_forwards_ignore_transparent() -> None:
    """Bendy.raycast forwards ignore_transparent and decodes surface into trace."""

    def fake_rc(yaw: float, pitch: float, ignore_transparent: bool) -> Any:
        return SimpleNamespace(
            hit=True,
            pos=pb.Vector3(x=1.0, y=2.0, z=3.0),
            normal=pb.Vector3(x=-1.0, y=0.0, z=0.0),
            dist=320.0 if ignore_transparent else 96.0,
            portalable=ignore_transparent,
            hit_mark=0,
            out_of_fov=False,
            surface_kind=1 if ignore_transparent else 4,
        )

    stub = _StubTransport(raycast_fn=fake_rc)
    bendy = Bendy(stub)
    bendy.start_episode('m1', auto_save_start=False, skip_airlock=False)
    bendy.begin_turn()

    h1 = bendy.raycast(45.0, -5.0)
    h2 = bendy.raycast(45.0, -5.0, ignore_transparent=True)

    assert stub.raycast_calls == [(45.0, -5.0, False), (45.0, -5.0, True)]
    assert h1.surface == 'grating' and h1.portalable is False
    assert h2.surface == 'portalable' and h2.portalable is True
    assert 'surface=grating' in bendy.turn_trace[0].detail
    assert 'ignore_transparent=True' not in bendy.turn_trace[0].args
    assert 'surface=portalable' in bendy.turn_trace[1].detail
    assert 'ignore_transparent=True' in bendy.turn_trace[1].args

    if hasattr(pb, 'SURFACE_PORTAL_GEL'):
        req = pb.RaycastRequest(yaw=10.0, pitch=0.0, ignore_transparent=True)
        assert req.ignore_transparent is True
        proto_resp = pb.RaycastResponse(
            hit=True, dist=40.0, portalable=True, surface_kind=pb.SURFACE_PORTAL_GEL
        )
        assert RaycastHit.from_proto(proto_resp).surface == 'portal_gel'


def test_project_state_doors_monster_box_and_floor_buttons() -> None:
    """Decode state for chamber doors, monster boxes, and all floor button variants."""
    assert _project_state('prop_testchamber_door', {}) == {'open': False}
    assert _project_state('prop_testchamber_door', {'m_bIsOpen': False}) == {
        'open': False
    }
    assert _project_state('prop_testchamber_door', {'m_bIsOpen': True}) == {
        'open': True
    }

    assert _project_state('prop_monster_box', {}) == {
        'cube_type': 'frankenturret',
        'on_button': False,
        'is_box': False,
    }
    assert _project_state(
        'prop_monster_box', {'m_bForcedAsBox': True, 'm_bIsABox': True}
    ) == {
        'cube_type': 'frankenturret',
        'on_button': True,
        'is_box': True,
    }

    for cls in (
        'prop_floor_cube_button',
        'prop_floor_ball_button',
        'prop_under_floor_button',
    ):
        assert _project_state(cls, {}) == {'pressed': False}
        assert _project_state(cls, {'m_bButtonState': False}) == {'pressed': False}
        assert _project_state(cls, {'m_bButtonState': True}) == {'pressed': True}

    wv = WorldView()
    s1 = wv.observe(
        pb.GameState(
            server_tick=10,
            health=100,
            entity_snapshot=pb.EntitySnapshot(
                is_full_snapshot=True,
                entities=[
                    pb.EntityState(
                        entity_index=5,
                        serial_number=1,
                        mark=2,
                        class_name='prop_testchamber_door',
                        target_name='chdr37-door',
                        visible=True,
                        seen=True,
                        fields=[pb.EntityField(name='m_bIsOpen', bool_val=False)],
                    )
                ],
            ),
        )
    )
    s2 = wv.observe(
        pb.GameState(
            server_tick=20,
            health=100,
            entity_snapshot=pb.EntitySnapshot(
                is_full_snapshot=False,
                entities=[
                    pb.EntityState(
                        entity_index=5,
                        serial_number=1,
                        mark=2,
                        class_name='prop_testchamber_door',
                        target_name='chdr37-door',
                        visible=True,
                        seen=True,
                        fields=[pb.EntityField(name='m_bIsOpen', bool_val=True)],
                    )
                ],
            ),
        )
    )
    assert s1.entities[2].state == {'open': False}
    assert s2.entities[2].state == {'open': True}
    assert 'open: False->True' in semantic_diff(s1, s2)


def test_smoke_resolve_gate_names_includes_g5() -> None:
    """Smoke CLI resolves g5-g8 explicitly and includes all of them in all."""
    assert resolve_gate_names('g5') == ['g5']
    assert resolve_gate_names('g6') == ['g6']
    assert resolve_gate_names('g7') == ['g7']
    assert resolve_gate_names('g8') == ['g8']
    all_gates = resolve_gate_names('all')
    assert all(g in all_gates for g in ('g5', 'g6', 'g7', 'g8'))


def test_funnel_geometry_and_polarity() -> None:
    """Funnel computes length, axis, reversed polarity, flow_dir, and at(t)."""
    orig = np.array((0.0, 0.0, 100.0), dtype=np.float32)
    end = np.array((0.0, 400.0, 100.0), dtype=np.float32)
    f_push = Funnel(
        emitter_mark=7,
        segment=0,
        source='emitter',
        origin=orig,
        endpoint=end,
        speed=250.0,
        visible=True,
        seen=True,
    )
    assert f_push.length == pytest.approx(400.0)
    assert np.allclose(f_push.axis, (0.0, 1.0, 0.0))
    assert f_push.reversed is False
    assert np.allclose(f_push.flow_dir, (0.0, 1.0, 0.0))
    assert np.allclose(f_push.at(0.5), (0.0, 200.0, 100.0))

    f_pull = Funnel(
        emitter_mark=7,
        segment=1,
        source='orange',
        origin=orig,
        endpoint=end,
        speed=-250.0,
        visible=True,
        seen=True,
    )
    assert f_pull.reversed is True
    assert np.allclose(f_pull.axis, (0.0, 1.0, 0.0))
    assert np.allclose(f_pull.flow_dir, (0.0, -1.0, 0.0))


def test_bridge_quad_geometry_and_kinds() -> None:
    """Bridge derives center, normal, floor/wall/angled kind, and uv round-trip."""
    floor_corners = np.array(
        [
            (0.0, -32.0, 528.0),
            (896.0, -32.0, 528.0),
            (896.0, 32.0, 528.0),
            (0.0, 32.0, 528.0),
        ],
        dtype=np.float32,
    )
    b_floor = Bridge(
        emitter_mark=4,
        segment=0,
        source='emitter',
        corners=floor_corners,
        visible=True,
        seen=True,
    )
    assert np.allclose(b_floor.center, (448.0, 0.0, 528.0))
    assert np.allclose(b_floor.normal, (0.0, 0.0, 1.0))
    assert b_floor.kind == 'floor'
    pt = b_floor.uv(0.25, 0.75)
    assert np.allclose(pt, (224.0, 16.0, 528.0))
    u, v = b_floor.world_to_uv(pt)
    assert u == pytest.approx(0.25, abs=1e-4)
    assert v == pytest.approx(0.75, abs=1e-4)

    b_flip = Bridge(
        emitter_mark=4,
        segment=1,
        source='blue',
        corners=floor_corners[::-1].copy(),
        visible=True,
        seen=True,
    )
    assert b_flip.kind == 'floor'

    wall_corners = np.array(
        [
            (240.0, 672.0, 512.0),
            (240.0, 672.0, 0.0),
            (240.0, 736.0, 0.0),
            (240.0, 736.0, 512.0),
        ],
        dtype=np.float32,
    )
    b_wall = Bridge(
        emitter_mark=5,
        segment=0,
        source='emitter',
        corners=wall_corners,
        visible=True,
        seen=True,
    )
    assert b_wall.kind == 'wall'

    angled_corners = np.array(
        [
            (0.0, 0.0, 0.0),
            (100.0, 0.0, 100.0),
            (100.0, 64.0, 100.0),
            (0.0, 64.0, 0.0),
        ],
        dtype=np.float32,
    )
    b_angled = Bridge(
        emitter_mark=6,
        segment=0,
        source='emitter',
        corners=angled_corners,
        visible=True,
        seen=True,
    )
    assert b_angled.kind == 'angled'


def test_project_state_funnel_and_bridge_projectors() -> None:
    """Decode state for prop_tractor_beam and prop_wall_projector."""
    assert _project_state('prop_tractor_beam', {}) == {
        'active': False,
        'reversed': False,
        'speed': 0.0,
    }
    assert _project_state(
        'prop_tractor_beam', {'m_bEnabled': True, 'm_flLinearForce': 250.0}
    ) == {'active': True, 'reversed': False, 'speed': 250.0}
    assert _project_state(
        'prop_tractor_beam', {'m_bEnabled': True, 'm_flLinearForce': -250.0}
    ) == {'active': True, 'reversed': True, 'speed': -250.0}

    assert _project_state('prop_wall_projector', {}) == {'active': False}
    assert _project_state('prop_wall_projector', {'m_bEnabled': True}) == {
        'active': True
    }


def test_worldview_continuous_fields_diff_and_bendy_helpers() -> None:
    """Observe funnels/bridges/beams/in_funnel, diff changes, resolve points/ckpts."""

    def _state(
        tick: int,
        *,
        in_funnel: bool,
        funnel_speed: float,
        bridge_shift: float,
        extra_beam: bool,
    ) -> Any:
        beams = [
            SimpleNamespace(
                emitter_mark=9,
                visible=True,
                seen=True,
                origin=pb.Vector3(x=0.0, y=0.0, z=64.0),
                forward=pb.Vector3(x=1.0, y=0.0, z=0.0),
                endpoint=pb.Vector3(x=500.0, y=0.0, z=64.0),
                segment=0,
                source=0,
            )
        ]
        if extra_beam:
            beams.append(
                SimpleNamespace(
                    emitter_mark=9,
                    visible=True,
                    seen=True,
                    origin=pb.Vector3(x=500.0, y=0.0, z=64.0),
                    forward=pb.Vector3(x=0.0, y=1.0, z=0.0),
                    endpoint=pb.Vector3(x=500.0, y=300.0, z=64.0),
                    segment=1,
                    source=3,
                )
            )
        funnels = [
            SimpleNamespace(
                emitter_mark=11,
                segment=0,
                source=0,
                visible=True,
                seen=True,
                origin=pb.Vector3(x=100.0, y=100.0, z=200.0),
                endpoint=pb.Vector3(x=100.0, y=500.0, z=200.0),
                speed=funnel_speed,
            )
        ]
        bridges = [
            SimpleNamespace(
                emitter_mark=12,
                segment=0,
                source=2,
                visible=True,
                seen=True,
                corners=[
                    pb.Vector3(x=0.0 + bridge_shift, y=-32.0, z=300.0),
                    pb.Vector3(x=200.0 + bridge_shift, y=-32.0, z=300.0),
                    pb.Vector3(x=200.0 + bridge_shift, y=32.0, z=300.0),
                    pb.Vector3(x=0.0 + bridge_shift, y=32.0, z=300.0),
                ],
            )
        ]
        return SimpleNamespace(
            server_tick=tick,
            position=pb.Vector3(x=0.0, y=0.0, z=0.0),
            velocity=pb.Vector3(x=0.0, y=0.0, z=0.0),
            camera=pb.Vector3(x=0.0, y=0.0, z=0.0),
            health=100,
            is_crouching=False,
            held_mark=0,
            in_funnel=in_funnel,
            chamber_complete=False,
            exit_signal_mask=0,
            entity_snapshot=pb.EntitySnapshot(is_full_snapshot=True),
            surface_marks=[],
            blue_portal=pb.PortalInfo(),
            orange_portal=pb.PortalInfo(),
            eye_pos=pb.Vector3(x=0.0, y=0.0, z=64.0),
            HasField=lambda name: name == 'eye_pos',
            beams=beams,
            funnels=funnels,
            bridges=bridges,
        )

    wv = WorldView()
    s1 = wv.observe(
        _state(
            1, in_funnel=False, funnel_speed=250.0, bridge_shift=0.0, extra_beam=False
        )
    )
    s2 = wv.observe(
        _state(
            2, in_funnel=True, funnel_speed=-250.0, bridge_shift=128.0, extra_beam=True
        )
    )

    assert s1.me.in_funnel is False and s2.me.in_funnel is True
    assert s2.beams[0].segment == 0 and s2.beams[0].source == 'emitter'
    assert s2.beams[1].segment == 1 and s2.beams[1].source == 'cube'
    assert len(s2.funnels) == 1 and s2.funnels[0].reversed is True
    assert len(s2.bridges) == 1 and s2.bridges[0].source == 'orange'

    diff = semantic_diff(s1, s2)
    assert 'in_funnel: False -> True' in diff
    assert '+ beam[9.1(cube)]' in diff
    assert '~ funnel[11] speed 250 -> -250' in diff
    assert '~ bridge[12.0(orange)] center' in diff

    # Unresolved emitter_mark=0 segments at distinct origins never collide in diff.
    b0_a = Beam(
        emitter_mark=0,
        origin=np.array((0.0, 0.0, 0.0), dtype=np.float32),
        forward=np.array((1.0, 0.0, 0.0), dtype=np.float32),
        endpoint=np.array((100.0, 0.0, 0.0), dtype=np.float32),
        visible=True,
        seen=True,
        segment=1,
        source='blue',
    )
    b0_b = Beam(
        emitter_mark=0,
        origin=np.array((500.0, 0.0, 0.0), dtype=np.float32),
        forward=np.array((1.0, 0.0, 0.0), dtype=np.float32),
        endpoint=np.array((600.0, 0.0, 0.0), dtype=np.float32),
        visible=True,
        seen=True,
        segment=1,
        source='orange',
    )
    empty_snap = WorldSnapshot(
        tick=1,
        me=s1.me,
        entities=s1.entities,
        panels=s1.panels,
        portals=s1.portals,
        beams=(),
        solved=False,
        exit_signal_mask=0,
    )
    two_unres = WorldSnapshot(
        tick=2,
        me=s1.me,
        entities=s1.entities,
        panels=s1.panels,
        portals=s1.portals,
        beams=(b0_a, b0_b),
        solved=False,
        exit_signal_mask=0,
    )
    unres_diff = semantic_diff(empty_snap, two_unres)
    assert '+ beam[0.1(blue)]' in unres_diff and '+ beam[0.1(orange)]' in unres_diff

    bendy = _make_bendy()
    bendy._ingest(
        _state(
            3, in_funnel=True, funnel_speed=250.0, bridge_shift=0.0, extra_beam=False
        )
    )
    assert len(bendy.funnels) == 1 and len(bendy.bridges) == 1
    assert np.allclose(bendy._resolve_point(bendy.funnels[0]), (100.0, 300.0, 200.0))
    assert np.allclose(bendy._resolve_point(bendy.bridges[0]), (100.0, 0.0, 300.0))

    bendy.begin_turn()
    ck_f = bendy.obs_ckpt('funnels', frame=False)
    ck_b = bendy.obs_ckpt('bridges', frame=False)
    ck_one = bendy.obs_ckpt([bendy.funnels[0], bendy.bridges[0]], frame=False)
    assert 'funnel[11.0]' in ck_f.text
    assert 'bridge[12.0]' in ck_b.text
    assert 'funnel[11.0]' in ck_one.text and 'bridge[12.0]' in ck_one.text
    assert 'in_funnel=True' in bendy.scene_summary()

    if hasattr(pb, 'FunnelInfo') and hasattr(pb, 'BridgeInfo'):
        gs = pb.GameState(
            server_tick=4,
            health=100,
            in_funnel=True,
            entity_snapshot=pb.EntitySnapshot(is_full_snapshot=True),
            funnels=[
                pb.FunnelInfo(
                    emitter_mark=3,
                    segment=1,
                    source=pb.SOURCE_PORTAL_BLUE,
                    visible=True,
                    seen=True,
                    origin=pb.Vector3(x=0.0, y=0.0, z=0.0),
                    endpoint=pb.Vector3(x=100.0, y=0.0, z=0.0),
                    speed=-250.0,
                )
            ],
            bridges=[
                pb.BridgeInfo(
                    emitter_mark=4,
                    segment=0,
                    source=pb.SOURCE_EMITTER,
                    visible=True,
                    seen=True,
                    corners=[
                        pb.Vector3(x=0.0, y=-32.0, z=10.0),
                        pb.Vector3(x=100.0, y=-32.0, z=10.0),
                        pb.Vector3(x=100.0, y=32.0, z=10.0),
                        pb.Vector3(x=0.0, y=32.0, z=10.0),
                    ],
                )
            ],
        )
        snap = WorldView().observe(gs)
        assert snap.me.in_funnel is True
        assert snap.funnels[0].source == 'blue' and snap.funnels[0].reversed is True
        assert snap.bridges[0].source == 'emitter' and snap.bridges[0].kind == 'floor'


def test_project_state_catapult_turret_and_movelinear() -> None:
    """Decode state for trigger_catapult, npc_portal_turret_floor, func_movelinear."""
    cat_tgt = _project_state(
        'trigger_catapult',
        {
            'm_bDisabled': False,
            'launch_target_pos': np.array((0.0, 704.0, 448.0), dtype=np.float32),
            'm_flPlayerVelocity': 853.1,
            'm_flPhysicsVelocity': 953.3,
            'm_vecLaunchAngles': np.array((-45.0, 90.0, 0.0), dtype=np.float32),
        },
    )
    assert cat_tgt['active'] is True
    assert np.allclose(cat_tgt['launch_target'], (0.0, 704.0, 448.0))
    assert cat_tgt['player_speed'] == pytest.approx(853.1)
    assert cat_tgt['physics_speed'] == pytest.approx(953.3)
    assert np.linalg.norm(cat_tgt['launch_dir']) == pytest.approx(1.0, abs=1e-5)
    assert np.allclose(
        cat_tgt['launch_dir'], (0.0, np.sqrt(0.5), np.sqrt(0.5)), atol=1e-5
    )

    cat_dis = _project_state(
        'trigger_catapult',
        {
            'm_bDisabled': True,
            'm_flPlayerVelocity': 500.0,
            'm_vecLaunchAngles': (-90.0, 0.0, 0.0),
        },
    )
    assert cat_dis['active'] is False
    assert cat_dis['launch_target'] is None
    assert np.allclose(cat_dis['launch_dir'], (0.0, 0.0, 1.0), atol=1e-5)

    t_up = _project_state(
        'npc_portal_turret_floor',
        {
            'm_lifeState': 0,
            'm_bEnabled': True,
            'm_bLaserOn': True,
            'm_bSelfDestructing': False,
        },
        angles=np.array((-0.3, -102.8, -0.1), dtype=np.float32),
    )
    assert t_up == {'alive': True, 'enabled': True, 'tipped': False, 'laser_on': True}

    t_tipped = _project_state(
        'npc_portal_turret_floor',
        {
            'm_lifeState': 2,
            'm_bEnabled': True,
            'm_bLaserOn': True,
            'm_bSelfDestructing': False,
        },
        angles=np.array((-20.7, 72.5, 97.9), dtype=np.float32),
    )
    assert t_tipped == {
        'alive': False,
        'enabled': True,
        'tipped': True,
        'laser_on': False,
    }

    t_sd = _project_state(
        'npc_portal_turret_floor',
        {
            'm_lifeState': 0,
            'm_bEnabled': True,
            'm_bLaserOn': True,
            'm_bSelfDestructing': True,
        },
        angles=np.array((0.0, 0.0, 0.0), dtype=np.float32),
    )
    assert t_sd == {'alive': False, 'enabled': True, 'tipped': False, 'laser_on': False}

    pist_fields = {
        'world_pos1': np.array((1216.0, 704.0, -64.0), dtype=np.float32),
        'world_pos2': np.array((1216.0, 704.0, 320.0), dtype=np.float32),
        'm_vecPosition1': np.array((0.0, 0.0, 0.0), dtype=np.float32),
        'm_vecPosition2': np.array((0.0, 0.0, 128.0), dtype=np.float32),
        'm_flSpeed': 150.0,
        'm_movementType': 0,
    }
    mv_start = _project_state(
        'func_movelinear',
        pist_fields,
        pos=np.array((1216.0, 704.0, -64.0), dtype=np.float32),
        vel=np.zeros(3, dtype=np.float32),
    )
    assert np.allclose(mv_start['start_pos'], (1216.0, 704.0, -64.0))
    assert np.allclose(mv_start['end_pos'], (1216.0, 704.0, 320.0))
    assert mv_start['speed'] == pytest.approx(150.0)
    assert mv_start['moving'] is False and mv_start['phase'] == 'start'

    mv_end = _project_state(
        'func_movelinear',
        pist_fields,
        pos=np.array((1216.0, 704.0, 320.0), dtype=np.float32),
        vel=np.zeros(3, dtype=np.float32),
    )
    assert mv_end['moving'] is False and mv_end['phase'] == 'end'

    mv_to_end = _project_state(
        'func_movelinear',
        {**pist_fields, 'm_movementType': 1},
        pos=np.array((1216.0, 704.0, 100.0), dtype=np.float32),
        vel=np.array((0.0, 0.0, 150.0), dtype=np.float32),
    )
    assert mv_to_end['moving'] is True and mv_to_end['phase'] == 'to_end'

    mv_to_start = _project_state(
        'func_movelinear',
        {**pist_fields, 'm_movementType': 1},
        pos=np.array((1216.0, 704.0, 100.0), dtype=np.float32),
        vel=np.array((0.0, 0.0, -150.0), dtype=np.float32),
    )
    assert mv_to_start['moving'] is True and mv_to_start['phase'] == 'to_start'


def test_worldview_diff_and_where_with_array_entity_state() -> None:
    """WorldView, EntityCollection.where, and semantic_diff handle ndarray states."""
    wv = WorldView()
    s1 = wv.observe(
        pb.GameState(
            server_tick=1,
            health=100,
            entity_snapshot=pb.EntitySnapshot(
                is_full_snapshot=True,
                entities=[
                    pb.EntityState(
                        entity_index=20,
                        serial_number=1,
                        mark=5,
                        class_name='func_movelinear',
                        target_name='raillift59-track_lift_movelinear',
                        position=pb.Vector3(x=1856.0, y=1472.0, z=60.0),
                        velocity=pb.Vector3(x=0.0, y=0.0, z=0.0),
                        visible=True,
                        seen=True,
                        fields=[
                            pb.EntityField(
                                name='world_pos1',
                                vec3_val=pb.Vector3(x=1856.0, y=1472.0, z=60.0),
                            ),
                            pb.EntityField(
                                name='world_pos2',
                                vec3_val=pb.Vector3(x=2752.0, y=1472.0, z=60.0),
                            ),
                            pb.EntityField(name='m_flSpeed', float_val=100.0),
                            pb.EntityField(name='m_movementType', int_val=0),
                        ],
                    )
                ],
            ),
        )
    )
    s2 = wv.observe(
        pb.GameState(
            server_tick=2,
            health=100,
            entity_snapshot=pb.EntitySnapshot(
                is_full_snapshot=False,
                entities=[
                    pb.EntityState(
                        entity_index=20,
                        serial_number=1,
                        mark=5,
                        class_name='func_movelinear',
                        target_name='raillift59-track_lift_movelinear',
                        position=pb.Vector3(x=1972.0, y=1472.0, z=60.0),
                        velocity=pb.Vector3(x=100.0, y=0.0, z=0.0),
                        visible=True,
                        seen=True,
                        fields=[pb.EntityField(name='m_movementType', int_val=1)],
                    )
                ],
            ),
        )
    )
    assert len(s1.entities.where('func_movelinear', phase='start')) == 1
    assert len(s2.entities.where('func_movelinear', moving=True, phase='to_end')) == 1
    assert (
        len(
            s2.entities.where(
                'func_movelinear',
                start_pos=np.array((1856.0, 1472.0, 60.0), dtype=np.float32),
            )
        )
        == 1
    )
    diff = semantic_diff(s1, s2)
    assert 'moving: False->True' in diff
    assert 'phase: start->to_end' in diff


def test_project_state_paint_sprayer_and_painted_cube() -> None:
    """Paint sprayers decode active/paint_type and painted cubes add paint_type."""
    for raw_type, expected in (
        (0, 'bounce'),
        (2, 'speed'),
        (3, 'portal'),
        (4, 'cleanse'),
        (99, 'cleanse'),
    ):
        st = _project_state(
            'info_paint_sprayer',
            {'m_bActive': raw_type == 0, 'm_PaintPowerType': raw_type},
        )
        assert st == {'active': raw_type == 0, 'paint_type': expected}
    assert _project_state('info_paint_sprayer', {}) == {
        'active': False,
        'paint_type': 'cleanse',
    }

    unpainted = _project_state(
        'prop_weighted_cube',
        {'m_nCubeType': 0, 'm_bActivated': False, 'm_nCurrentPaintedType': 4},
    )
    assert unpainted == {'cube_type': 'standard', 'on_button': False}
    assert 'paint_type' not in unpainted

    for raw_type, expected in ((0, 'bounce'), (2, 'speed'), (3, 'portal')):
        painted = _project_state(
            'prop_weighted_cube',
            {'m_nCubeType': 2, 'm_bActivated': True, 'm_nCurrentPaintedType': raw_type},
        )
        assert painted == {
            'cube_type': 'reflective',
            'on_button': True,
            'paint_type': expected,
        }


def test_player_view_paint_power_and_on_ground() -> None:
    """WorldView and semantic_diff expose paint_power and on_ground cleanly."""
    assert _PAINT_POWERS == {0: None, 1: 'bounce', 2: 'speed', 3: 'portal'}
    wv = WorldView()
    for raw, expected in ((0, None), (1, 'bounce'), (2, 'speed'), (3, 'portal')):
        snap = wv.observe(
            pb.GameState(
                server_tick=raw + 1,
                health=100,
                paint_power=raw,
                on_ground=(raw % 2 == 0),
                entity_snapshot=pb.EntitySnapshot(is_full_snapshot=True),
            )
        )
        assert snap.me.paint_power == expected
        assert snap.me.on_ground is (raw % 2 == 0)
    s_a = wv.observe(
        pb.GameState(
            server_tick=10,
            health=100,
            paint_power=2,
            on_ground=True,
            entity_snapshot=pb.EntitySnapshot(is_full_snapshot=True),
        )
    )
    s_b = wv.observe(
        pb.GameState(
            server_tick=11,
            health=100,
            paint_power=0,
            on_ground=False,
            entity_snapshot=pb.EntitySnapshot(is_full_snapshot=True),
        )
    )
    diff = semantic_diff(s_a, s_b)
    assert 'paint_power: speed -> None' in diff
    assert 'on_ground: True -> False' in diff


def test_move_stop_on_validation_and_forwarding() -> None:
    """Move stop_on validates modes, raises on bad input, and forwards to MoveCmd."""
    assert _move_stop(None) == 0
    assert _move_stop('airborne') == 1
    assert _move_stop('edge_jump') == 2
    assert _move_stop('EDGE_JUMP') == 2
    assert _move_stop('landed') == 3
    for val in (0, 1, 2, 3):
        assert _move_stop(val) == val
    for bad in ('invalid', '', 4, -1, True, False):
        with pytest.raises(ValueError, match='stop_on'):
            _move_stop(bad)  # type: ignore[arg-type]

    seen_reqs: list[pb.MacroRequest] = []

    def _capture(
        req: pb.MacroRequest, state: pb.GameState
    ) -> tuple[pb.MacroResult, pb.GameState]:
        seen_reqs.append(req)
        return (
            pb.MacroResult(ok=True, code=pb.OK, detail='ok', ticks_elapsed=1),
            state,
        )

    bendy = Bendy(_StubTransport(macro_fn=_capture))
    bendy.start_episode('test_map', auto_save_start=False)
    with pytest.raises(ValueError, match='stop_on'):
        bendy.move('forward', 10, stop_on='bogus')
    assert not seen_reqs

    for mode, expected_enum in (
        (None, pb.MOVE_STOP_NONE),
        ('airborne', pb.MOVE_STOP_AIRBORNE),
        ('edge_jump', pb.MOVE_STOP_EDGE_JUMP),
        ('landed', pb.MOVE_STOP_LANDED),
    ):
        bendy.move('forward', 120, stop_on=mode)
        assert seen_reqs[-1].move.stop_on == expected_enum
    assert "stop_on='landed'" in bendy._turn_trace[-1].args
