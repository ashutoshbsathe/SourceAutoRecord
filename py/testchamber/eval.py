"""Run an Antigravity SDK coding agent on a live Portal 2 TestChamber episode.

Usage:
    # 3-second API/SDK auth check (no Portal 2 launch)
    PYTHONPATH=py uv run python -m testchamber.eval --check-auth

    # Full live chamber solve (launches Portal 2 via game_launcher)
    PYTHONPATH=py uv run python -m testchamber.eval --out-dir /tmp/eval_dual_role
"""

import argparse
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from game_launcher import DEFAULT_GAME_ARGS
from game_launcher import DEFAULT_GAMESCOPE_ARGS
from game_launcher import STEAM_ROOT
from game_launcher import GameInstance
from game_launcher import get_instance_specific_args
from p2harness import P2Harness

from .agy_backend import AntigravityBackend
from .bendy import Bendy
from .driver import EpisodeResult
from .driver import ModelReply
from .driver import run_episode
from .runner import DEFAULT_MAX_ACTIONS_PER_TURN
from .runner import DEFAULT_TURN_TIMEOUT_S
from .runner import TurnReport
from .smoke import DEFAULT_DUAL_ROLE_MAP
from .smoke import wait_for_handshake
from .world import PhysicsConstants


@dataclass(frozen=True)
class EvalConfig:
    """Episode settings shared by single-run eval and parallel batch sweeps."""

    map_name: str = DEFAULT_DUAL_ROLE_MAP
    obs_mode: str = 'global'
    max_turns: int = 20
    max_rollbacks: int = 5
    model: str = ''
    thinking: str = 'low'
    compaction_threshold: int = 600_000
    allow_give_up: bool = False
    turn_timeout_s: float | None = DEFAULT_TURN_TIMEOUT_S
    max_actions_per_turn: int | None = DEFAULT_MAX_ACTIONS_PER_TURN
    api_timeout_s: float | None = 300.0
    record_demo: bool = False

    @classmethod
    def from_args(
        cls, args: argparse.Namespace, *, map_name: str | None = None
    ) -> 'EvalConfig':
        """Build an EvalConfig from parsed CLI arguments."""
        return cls(
            map_name=map_name if map_name is not None else args.map,
            obs_mode=args.obs_mode,
            max_turns=args.max_turns,
            max_rollbacks=args.max_rollbacks,
            model=args.model,
            thinking=args.thinking,
            compaction_threshold=args.compaction_threshold,
            allow_give_up=bool(args.allow_give_up),
            turn_timeout_s=args.turn_timeout if args.turn_timeout > 0 else None,
            max_actions_per_turn=(
                args.max_actions_per_turn if args.max_actions_per_turn > 0 else None
            ),
            api_timeout_s=args.api_timeout if args.api_timeout > 0 else None,
            record_demo=bool(args.record_demo),
        )


def add_eval_args(parser: argparse.ArgumentParser) -> None:
    """Attach episode configuration flags shared by eval.py and batch.py."""
    parser.add_argument(
        '--obs-mode',
        choices=('global', 'egocentric'),
        default='global',
        help='observation mode passed to Bendy.start_episode',
    )
    parser.add_argument(
        '--max-turns',
        type=int,
        default=20,
        help='maximum agent turns per episode',
    )
    parser.add_argument(
        '--max-rollbacks',
        type=int,
        default=5,
        help='savestate rollback budget (0 = Ironman)',
    )
    parser.add_argument(
        '--model',
        default='',
        help='optional Gemini model override (blank = Antigravity SDK default)',
    )
    parser.add_argument(
        '--thinking',
        choices=('none', 'minimal', 'low', 'medium', 'high', 'extra_high'),
        default='low',
        help='thinking level passed to LocalAgentConfig.eval() (default: low)',
    )
    parser.add_argument(
        '--compaction-threshold',
        type=int,
        default=600_000,
        help='token threshold for compaction (default: 600000; 0 = SDK default)',
    )
    parser.add_argument(
        '--allow-give-up',
        action='store_true',
        help='allow bendy.give_up() to terminate episodes (disabled by default)',
    )
    parser.add_argument(
        '--turn-timeout',
        type=float,
        default=DEFAULT_TURN_TIMEOUT_S,
        help='per-turn bendycode wall-clock limit in seconds (0 = unlimited)',
    )
    parser.add_argument(
        '--max-actions-per-turn',
        type=int,
        default=DEFAULT_MAX_ACTIONS_PER_TURN,
        help='per-turn action call cap (0 = unlimited)',
    )
    parser.add_argument(
        '--api-timeout',
        type=float,
        default=300.0,
        help='per-turn LLM API timeout in seconds (0 = unlimited)',
    )
    parser.add_argument(
        '--record-demo',
        action='store_true',
        help='record native Portal 2 .dem files into <out-dir>/demos/',
    )


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for testchamber.eval."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        '--map',
        default=DEFAULT_DUAL_ROLE_MAP,
        help='Portal 2 map or Workshop path to solve',
    )
    add_eval_args(parser)
    parser.add_argument(
        '--out-dir',
        default='testchamber_eval_out',
        help='output directory for trajectory, frames, saves, and agent scratchpad',
    )
    parser.add_argument(
        '--address',
        default='',
        help='connect to an existing gRPC server (implies --attach)',
    )
    parser.add_argument(
        '--attach',
        action='store_true',
        help='attach to an already-running Portal 2 instance',
    )
    parser.add_argument(
        '--instance',
        type=int,
        default=0,
        help='instance index N -> gRPC port 50000 + N',
    )
    parser.add_argument(
        '--timeout',
        type=float,
        default=180.0,
        help='Portal 2 boot wait timeout in seconds',
    )
    parser.add_argument(
        '--check-auth',
        action='store_true',
        help='run a 1-turn Antigravity SDK auth check without launching Portal 2',
    )
    return parser


def _git_sha() -> str:
    try:
        out = subprocess.check_output(
            ['git', 'rev-parse', '--short', 'HEAD'],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2.0,
        )
        return out.strip()
    except Exception:
        return ''


def _portal2_game_dir() -> Path:
    return Path(os.path.expanduser(STEAM_ROOT)) / 'steamapps/common/Portal 2/portal2'


def _collect_demos(prefix: str, dest_dir: Path) -> list[str]:
    game_dir = _portal2_game_dir()
    if not game_dir.is_dir():
        return []
    moved: list[str] = []
    for src in sorted(game_dir.glob(f'{prefix}*.dem')):
        dest_dir.mkdir(parents=True, exist_ok=True)
        dst = dest_dir / src.name.replace(f'{prefix}', 'demo', 1)
        shutil.move(str(src), str(dst))
        moved.append(dst.name)
    return moved


def run_single_episode(
    harness: P2Harness,
    physics: PhysicsConstants,
    out_dir: Path,
    cfg: EvalConfig,
    *,
    instance_id: int = 0,
    quiet: bool = False,
) -> tuple[EpisodeResult, int]:
    """Run one complete TestChamber episode on an already-connected P2Harness."""
    out_dir = out_dir.resolve()
    frames_dir = out_dir / 'frames'
    saves_dir = out_dir / 'saves'
    frames_dir.mkdir(parents=True, exist_ok=True)
    saves_dir.mkdir(parents=True, exist_ok=True)

    total_tokens = 0

    def on_turn(report: TurnReport, reply: ModelReply) -> None:
        nonlocal total_tokens
        toks = reply.usage.get('total_tokens', 0)
        total_tokens += toks
        for idx, (label, png) in enumerate(report.frames()):
            safe = ''.join(c if c.isalnum() or c in '-_' else '_' for c in label)
            (frames_dir / f't{report.turn:02d}_{idx}_{safe}.png').write_bytes(png)
        if not quiet:
            print(
                f'  [turn {report.turn:02d}] stop={report.stop_reason} '
                f'actions={report.ledger.total_actions} '
                f'ticks={report.ledger.total_ticks} '
                f'rollbacks={report.ledger.rollbacks_used} '
                f'tokens={toks} (cum={total_tokens})'
            )
            if report.error_detail:
                print(f'           detail: {report.error_detail}')

    bendy = Bendy(
        harness,
        save_dir=saves_dir,
        max_rollbacks=cfg.max_rollbacks,
        allow_give_up=cfg.allow_give_up,
        physics=physics,
    )
    bendy.start_episode(map_name=cfg.map_name, obs_mode=cfg.obs_mode, copy_pixels=True)

    demo_prefix = f'_p2h_demo_{instance_id}_{os.getpid()}' if cfg.record_demo else ''
    if demo_prefix:
        harness.execute_command(
            f'sar_record_prefix ""; record {demo_prefix}', timeout=10.0
        )

    meta = {
        'model': cfg.model,
        'thinking': cfg.thinking,
        'git_sha': _git_sha(),
        'allow_give_up': cfg.allow_give_up,
        'record_demo': cfg.record_demo,
    }
    try:
        with AntigravityBackend(
            work_dir=out_dir / 'agent',
            model=cfg.model or None,
            thinking_level=cfg.thinking,
            compaction_threshold=cfg.compaction_threshold or None,
            api_timeout_s=cfg.api_timeout_s,
        ) as backend:
            if not quiet:
                print(
                    f'Starting episode: map={cfg.map_name} obs_mode={cfg.obs_mode} '
                    f'max_turns={cfg.max_turns}'
                )
            result = run_episode(
                bendy,
                backend,
                map_name=cfg.map_name,
                obs_mode=cfg.obs_mode,
                max_turns=cfg.max_turns,
                max_actions_per_turn=cfg.max_actions_per_turn,
                turn_timeout_s=cfg.turn_timeout_s,
                trajectory_path=out_dir / 'episode.trajectory',
                start_episode=False,
                meta=meta,
                on_turn=on_turn,
            )
    finally:
        if demo_prefix:
            try:
                harness.execute_command('stop', timeout=10.0)
            except Exception:
                pass
            _collect_demos(demo_prefix, out_dir / 'demos')

    return result, total_tokens


def _run_auth_check(args: argparse.Namespace) -> int:
    with AntigravityBackend(
        model=args.model or None,
        thinking_level=args.thinking,
        scratchpad_note=False,
        api_timeout_s=args.api_timeout if args.api_timeout > 0 else None,
    ) as backend:
        reply = backend.send(
            'Reply with exactly: OK',
            system='You are running an authentication sanity check.',
        )
    print(f'Auth check reply: {reply.text.strip()!r}')
    print(f'Usage: {reply.usage}')
    return 0 if reply.text.strip() else 1


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for running an Antigravity agent on a chamber."""
    args = build_parser().parse_args(argv)
    if args.check_auth:
        return _run_auth_check(args)

    cfg = EvalConfig.from_args(args)
    out_dir = Path(args.out_dir).resolve()
    should_launch = not args.attach and not args.address
    address = args.address or f'localhost:{50000 + args.instance}'
    instance: GameInstance | None = None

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
            result, total_tokens = run_single_episode(
                harness, phys, out_dir, cfg, instance_id=args.instance
            )
        finally:
            harness.close()
    finally:
        if instance is not None:
            print('Tearing down game instance ...')
            instance.stop()

    print(
        f'\nResult: {result.stop_reason} in {result.turns} turns '
        f'(actions={result.ledger.total_actions}, ticks={result.ledger.total_ticks}, '
        f'rollbacks={result.ledger.rollbacks_used}, tokens={total_tokens})\n'
        f'Artifacts: {out_dir}/'
    )
    return 0 if result.stop_reason == 'SOLVED' else 1


if __name__ == '__main__':
    sys.exit(main())
