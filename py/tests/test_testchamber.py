"""Focused pure-Python unit tests for runner sandbox, driver loop, and DIED_ROLLBACK."""

import json
import os
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from p2harness import harness_pb2 as pb
from testchamber import DEFAULT_SKILL_PATH
from testchamber import Bendy
from testchamber import ModelReply
from testchamber import extract_bendycode
from testchamber import load_skill_prompt
from testchamber import run_episode
from testchamber import run_turn


class _StubTransport:
    """Minimal gRPC transport stub for pure-Python runner and driver tests."""

    def __init__(self, macro_fn: Any = None):
        self.macro_fn = macro_fn
        self.calls: list[str] = []
        self.saved_states: dict[str, pb.GameState] = {}
        self.loaded_tags: list[str] = []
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

    def save_state(self, save_dir: str, tag: str) -> pb.SaveResponse:
        self.calls.append('save_state')
        snap = pb.GameState()
        snap.CopyFrom(self.state)
        self.saved_states[tag] = snap
        return pb.SaveResponse(ok=True, path=f'{save_dir}/{tag}.p2sav')

    def load_state(
        self, save_dir: str, tag: str, *, copy_pixels: bool = False
    ) -> pb.LoadResponse:
        self.calls.append('load_state')
        self.loaded_tags.append(tag)
        if tag in self.saved_states:
            self.state = pb.GameState()
            self.state.CopyFrom(self.saved_states[tag])
        return pb.LoadResponse(ok=True, state=self.state)

    def get_shm_pixels(self) -> np.ndarray:
        return self._frame

    def raycast(
        self, yaw: float, pitch: float, *, ignore_transparent: bool = False
    ) -> pb.RaycastResponse:
        del yaw, pitch, ignore_transparent
        return pb.RaycastResponse(hit=True, dist=100.0, portalable=True)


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

    r_disabled = run_turn(_make_bendy(), 'bendy.give_up("trapped")\n')
    assert r_disabled.stop_reason == 'ACTION_ERROR'
    assert 'GIVE_UP_DISABLED' in r_disabled.error_detail

    b_allow = Bendy(_StubTransport(), allow_give_up=True)
    b_allow.start_episode('m1', auto_save_start=False, skip_airlock=False)
    r_give = run_turn(b_allow, 'bendy.give_up("trapped")\n')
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
                events=(
                    {'kind': 'thought', 'step': 1, 'text': 'scan first'},
                    {
                        'kind': 'tool_call',
                        'name': 'write_file',
                        'args': {'path': 'notes.md'},
                    },
                    {
                        'kind': 'tool_result',
                        'name': 'write_file',
                        'result': 'ok',
                        'error': '',
                    },
                ),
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
    assert backend.received[0][2] and backend.received[0][2].startswith(
        '# TestChamber (`bendy`) Skill'
    )
    assert 'No ```bendycode``` block' in backend.received[1][0]

    records = [json.loads(line) for line in traj.read_text().splitlines()]
    assert [r['type'] for r in records] == [
        'header',
        'nudge',
        'turn',
        'turn',
        'summary',
    ]
    assert records[0]['system_prompt'].startswith('# TestChamber (`bendy`) Skill')
    assert records[2]['thinking'] == 'scan first'
    assert records[2]['prompt_text']
    assert records[2]['sdk_events'][1]['name'] == 'write_file'

    from testchamber import vis

    html = vis.render_html(traj)
    assert 'System Prompt' in html
    assert 'Prompt Sent to Model' in html
    assert 'SDK Tool Calls (1)' in html
    assert 'write_file' in html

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
    assert skill_md.read_text(encoding='utf-8').startswith('---\nname: bendy\n')
    assert load_skill_prompt().startswith('# TestChamber (`bendy`) Skill')


def test_prompt_hygiene_delta_ckpt_and_sweep_folding() -> None:
    """Bare obs_ckpt emits compact pose+delta and sweeps fold in to_prompt_text."""
    bendy = _make_bendy()
    rep = run_turn(
        bendy,
        (
            'bendy.obs_ckpt(label="c1")\n'
            'for _ in range(5):\n'
            '    bendy.look_at([10, 0, 0])\n'
            '    bendy.raycast(0.0, 0.0)\n'
            'bendy.obs_ckpt(label="c2")\n'
        ),
    )
    assert rep.stop_reason == 'COMPLETED'
    assert 'entities:' not in rep.ckpts[0].text
    assert 'entities:' not in rep.ckpts[1].text
    prompt = rep.to_prompt_text()
    assert '[sweep]' in prompt and '10 OK' in prompt


def test_died_auto_rollback_and_ironman(tmp_path: Path) -> None:
    """Death auto-restores latest checkpoint when rollbacks remain, else terminates."""

    def _kill_on_move(
        req: pb.MacroRequest, state: pb.GameState
    ) -> tuple[pb.MacroResult, pb.GameState]:
        nxt = pb.GameState()
        nxt.CopyFrom(state)
        nxt.server_tick += 1
        if req.WhichOneof('cmd') == 'move':
            nxt.health = 0
            return (
                pb.MacroResult(
                    ok=False, code=pb.CANCELLED, detail='player died', ticks_elapsed=2
                ),
                nxt,
            )
        if req.WhichOneof('cmd') == 'wait' and req.wait.ticks == 99:
            nxt.chamber_complete = True
            nxt.exit_signal_mask = 32
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=1), nxt

    # 1. Rollback budget remaining: restores 'pre_jump', survives, solves next turn.
    stub = _StubTransport(macro_fn=_kill_on_move)
    bendy = Bendy(stub, save_dir=tmp_path / 's1', max_rollbacks=2)
    backend = _ScriptedBackend(
        [
            "```bendycode\nbendy.save('pre_jump')\n"
            "try:\n    bendy.move('forward', 10)\n"
            'except ActionError:\n    pass\nbendy.wait(1)\n```',
            '```bendycode\nbendy.wait(99)\n```',
        ]
    )
    ep = run_episode(bendy, backend, map_name='test_map', max_turns=4)
    assert ep.stop_reason == 'SOLVED'
    assert ep.turns == 2
    assert ep.reports[0].stop_reason == 'DIED_ROLLBACK'
    assert not ep.reports[0].is_terminal
    assert "'pre_jump'" in ep.reports[0].error_detail
    assert stub.loaded_tags == ['pre_jump']
    assert ep.ledger.rollbacks_used == 1
    assert bendy.me.health == 100

    # 2. Ironman (max_rollbacks=0): terminates immediately on DIED without loading.
    stub_iron = _StubTransport(macro_fn=_kill_on_move)
    bendy_iron = Bendy(stub_iron, save_dir=tmp_path / 's2', max_rollbacks=0)
    bendy_iron.start_episode('test_map')
    rep_iron = run_turn(bendy_iron, "bendy.move('forward', 10)")
    assert rep_iron.stop_reason == 'DIED'
    assert rep_iron.is_terminal
    assert stub_iron.loaded_tags == []

    # 3. Exhausted budget: second death terminates with DIED.
    stub_cap = _StubTransport(macro_fn=_kill_on_move)
    bendy_cap = Bendy(stub_cap, save_dir=tmp_path / 's3', max_rollbacks=1)
    bendy_cap.start_episode('test_map')
    rep1 = run_turn(bendy_cap, "bendy.move('forward', 10)")
    assert rep1.stop_reason == 'DIED_ROLLBACK'
    assert stub_cap.loaded_tags == ['start']
    rep2 = run_turn(bendy_cap, "bendy.move('forward', 10)")
    assert rep2.stop_reason == 'DIED'
    assert rep2.is_terminal
    assert bendy_cap.ledger.rollbacks_used == 1


def test_driver_runs_last_nonempty_block_and_catches_death_reload(
    tmp_path: Path,
) -> None:
    """Self-corrected replies run only the last non-empty block; tick rewind -> RB."""
    # 1. Self-corrected duplicate bendycode blocks: run ONLY the final non-empty one.
    stub = _StubTransport()
    bendy = Bendy(stub, save_dir=tmp_path / 's1')
    reply = (
        '```bendycode\nprint("stale_first")\nbendy.wait(1)\n```\n'
        '```bendycode\n\n```\n'
        'Wait, rewrite cleanly:\n'
        '```bendycode\nprint("final_clean")\nbendy.wait(1)\n```'
    )
    ep = run_episode(
        bendy,
        _ScriptedBackend([reply]),
        map_name='m1',
        max_turns=1,
        skill_prompt='test',
    )
    assert ep.reports[0].stdout.strip() == 'final_clean'
    assert len(ep.reports[0].trace) == 1

    # 2. Involuntary tick drop (engine death reload) triggers DIED_ROLLBACK.
    def _reload_on_move(
        req: pb.MacroRequest, state: pb.GameState
    ) -> tuple[pb.MacroResult, pb.GameState]:
        nxt = pb.GameState()
        nxt.CopyFrom(state)
        if req.WhichOneof('cmd') == 'move':
            nxt.server_tick = 10
        else:
            nxt.server_tick += 500
        return pb.MacroResult(ok=True, code=pb.OK, ticks_elapsed=1), nxt

    stub2 = _StubTransport(macro_fn=_reload_on_move)
    stub2.state.server_tick = 1000
    b2 = Bendy(stub2, save_dir=tmp_path / 's2', max_rollbacks=1)
    b2.start_episode('m1')
    rep = run_turn(b2, "bendy.move('forward', 10)")
    assert rep.stop_reason == 'DIED_ROLLBACK'
    assert 'engine reloaded on death' in rep.error_detail
    assert stub2.loaded_tags == ['start']

    # 3. Descriptive KeyError on 0-indexed panel lookup.
    with pytest.raises(KeyError, match='valid 1-based ids'):
        _ = b2.panels[0]


def test_turn_action_limit_and_wall_clock_timeout() -> None:
    """Enforce per-turn action cap (uncatchable) and SIGALRM turn wall-clock timeout."""
    bendy = _make_bendy()
    r_act = run_turn(
        bendy,
        (
            'while True:\n'
            '    try:\n'
            '        bendy.wait(1)\n'
            '    except ActionError:\n'
            '        pass\n'
        ),
        max_actions_per_turn=5,
    )
    assert r_act.stop_reason == 'TURN_ACTION_LIMIT'
    assert not r_act.is_terminal
    assert len(r_act.trace) == 5

    r_ray = run_turn(
        bendy,
        'while True:\n    bendy.raycast(0.0, 0.0)\n',
        max_actions_per_turn=4,
    )
    assert r_ray.stop_reason == 'TURN_ACTION_LIMIT'
    assert len(r_ray.trace) == 4

    r_to = run_turn(bendy, 'while True:\n    pass\n', turn_timeout_s=0.05)
    assert r_to.stop_reason == 'TURN_TIMEOUT'
    assert not r_to.is_terminal
    assert '0.05s' in r_to.error_detail


def test_agy_backend_api_timeout_cancels_conversation(tmp_path: Path) -> None:
    """AntigravityBackend cancels stalled API calls and raises TimeoutError."""
    import asyncio

    from testchamber.agy_backend import AntigravityBackend

    cancelled = False

    class _FakeConv:
        async def cancel(self) -> None:
            nonlocal cancelled
            cancelled = True

    class _SlowAgent:
        conversation = _FakeConv()

        async def chat(self, _prompt: Any) -> Any:
            await asyncio.sleep(1.0)
            raise AssertionError('unreachable')

        async def __aexit__(self, *_exc: object) -> None:
            return None

    with AntigravityBackend(work_dir=tmp_path, api_timeout_s=0.05) as backend:
        backend._agent = _SlowAgent()  # type: ignore[assignment]
        with pytest.raises(TimeoutError, match='timed out'):
            backend.send('hello')
    assert cancelled is True


def test_batch_loader_resume_and_scorecard_pass_at_k(tmp_path: Path) -> None:
    """Test batch map loading/resume checks and scorecard pass@k + comparison tables."""
    from testchamber import batch
    from testchamber import scorecard

    assert scorecard.pass_at_k(4, 0, 1) == 0.0
    assert scorecard.pass_at_k(4, 1, 1) == pytest.approx(0.25)
    assert scorecard.pass_at_k(4, 1, 2) == pytest.approx(0.5)
    assert scorecard.pass_at_k(4, 1, 4) == 1.0
    assert scorecard.pass_at_k(2, 1, 4) is None

    suite = tmp_path / 'suite.json'
    suite.write_text(
        json.dumps(
            {
                'maps': [
                    {'id': 'easy_1', 'map': 'workshop/1/a', 'tier': 'Easy'},
                    {'id': 'hard_1', 'map': 'workshop/2/b', 'tier': 'Hard-Tricky'},
                ]
            }
        ),
        encoding='utf-8',
    )
    entries = batch.load_map_entries(str(suite))
    assert [e['id'] for e in entries] == ['easy_1', 'hard_1']
    assert len(batch.load_map_entries('workshop/1/a, workshop/2/b')) == 2

    def _write_sweep(name: str, hard_solves: int) -> Path:
        run_dir = tmp_path / name
        (run_dir / 'manifest.json').parent.mkdir(parents=True, exist_ok=True)
        (run_dir / 'manifest.json').write_text(
            json.dumps({'maps': entries, 'k': 4}), encoding='utf-8'
        )
        for mid, tier, solves in (
            ('easy_1', 'Easy', 4),
            ('hard_1', 'Hard-Tricky', hard_solves),
        ):
            for t in range(4):
                ep = run_dir / 'episodes' / f'{mid}__t{t}'
                ep.mkdir(parents=True, exist_ok=True)
                solved = t < solves
                (ep / 'result.json').write_text(
                    json.dumps(
                        {
                            'status': 'done',
                            'map': mid,
                            'id': mid,
                            'tier': tier,
                            'trial': t,
                            'stop_reason': 'SOLVED' if solved else 'TURN_LIMIT',
                            'turns': 3 if solved else 20,
                            'total_tokens': 50_000,
                            'ledger': {
                                'total_actions': 10,
                                'total_ticks': 600,
                                'rollbacks_used': 0,
                            },
                        }
                    ),
                    encoding='utf-8',
                )
                (ep / 'episode.trajectory').write_text(
                    json.dumps(
                        {
                            'type': 'turn',
                            'usage': {
                                'prompt_tokens': 40_000,
                                'cached_tokens': 30_000,
                                'total_tokens': 50_000,
                            },
                            'trace': [
                                {'method': 'goto', 'ok': False, 'code': 'NO_ROUTE'}
                            ],
                        }
                    )
                    + '\n',
                    encoding='utf-8',
                )
        err_ep = run_dir / 'episodes' / 'broken__t0'
        err_ep.mkdir(parents=True, exist_ok=True)
        (err_ep / 'result.json').write_text(
            json.dumps({'status': 'infra_error', 'error': 'boom'}), encoding='utf-8'
        )
        assert batch.is_job_done(run_dir / 'episodes' / 'easy_1__t0') is True
        assert batch.is_job_done(err_ep) is False
        return run_dir

    sw_a = scorecard.load_sweep(_write_sweep('run_low', hard_solves=1))
    sw_b = scorecard.load_sweep(_write_sweep('run_high', hard_solves=3))
    single_md = scorecard.format_single_report(sw_a)
    assert '5/8 solved' in single_md
    assert 'infra_errors=1' in single_md
    assert 'goto:NO_ROUTE' in single_md
    cmp_md = scorecard.format_compare_report([sw_a, sw_b])
    assert '`run_low`' in cmp_md and '`run_high`' in cmp_md
    assert '| `hard_1` | 1/4 | 3/4 |' in cmp_md
