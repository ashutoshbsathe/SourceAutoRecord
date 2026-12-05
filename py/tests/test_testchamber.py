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
from testchamber import WorldView
from testchamber import extract_bendycode
from testchamber import load_skill_prompt
from testchamber import run_episode
from testchamber import run_turn
from testchamber import semantic_diff
from testchamber.smoke import resolve_gate_names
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
    """Smoke CLI resolves g5 explicitly and includes g5 in all."""
    assert resolve_gate_names('g5') == ['g5']
    assert 'g5' in resolve_gate_names('all')
