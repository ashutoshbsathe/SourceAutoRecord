"""Run an Antigravity SDK coding agent on a live Portal 2 TestChamber episode.

Usage:
    # 3-second API/SDK auth check (no Portal 2 launch)
    PYTHONPATH=py uv run python -m testchamber.eval --check-auth

    # Full live chamber solve (launches Portal 2 via game_launcher)
    PYTHONPATH=py uv run python -m testchamber.eval --out-dir /tmp/eval_dual_role
"""

import argparse
import sys
from pathlib import Path

from game_launcher import DEFAULT_GAME_ARGS
from game_launcher import DEFAULT_GAMESCOPE_ARGS
from game_launcher import GameInstance
from game_launcher import get_instance_specific_args
from p2harness import P2Harness

from .agy_backend import AntigravityBackend
from .bendy import Bendy
from .driver import ModelReply
from .driver import run_episode
from .runner import TurnReport
from .smoke import DEFAULT_DUAL_ROLE_MAP
from .smoke import wait_for_handshake
from .world import PhysicsConstants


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


def _run_auth_check(args: argparse.Namespace) -> int:
    with AntigravityBackend(
        model=args.model or None,
        thinking_level=args.thinking,
        scratchpad_note=False,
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

    out_dir = Path(args.out_dir).resolve()
    frames_dir = out_dir / 'frames'
    saves_dir = out_dir / 'saves'
    frames_dir.mkdir(parents=True, exist_ok=True)
    saves_dir.mkdir(parents=True, exist_ok=True)

    should_launch = not args.attach and not args.address
    address = args.address or f'localhost:{50000 + args.instance}'
    instance: GameInstance | None = None
    total_tokens = 0

    def on_turn(report: TurnReport, reply: ModelReply) -> None:
        nonlocal total_tokens
        toks = reply.usage.get('total_tokens', 0)
        total_tokens += toks
        for idx, (label, png) in enumerate(report.frames()):
            safe = ''.join(c if c.isalnum() or c in '-_' else '_' for c in label)
            (frames_dir / f't{report.turn:02d}_{idx}_{safe}.png').write_bytes(png)
        print(
            f'  [turn {report.turn:02d}] stop={report.stop_reason} '
            f'actions={report.ledger.total_actions} '
            f'ticks={report.ledger.total_ticks} '
            f'rollbacks={report.ledger.rollbacks_used} '
            f'tokens={toks} (cum={total_tokens})'
        )
        if report.error_detail:
            print(f'           detail: {report.error_detail}')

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
            bendy = Bendy(
                harness,
                save_dir=saves_dir,
                max_rollbacks=args.max_rollbacks,
                physics=phys,
            )
            with AntigravityBackend(
                work_dir=out_dir / 'agent',
                model=args.model or None,
                thinking_level=args.thinking,
                compaction_threshold=args.compaction_threshold or None,
            ) as backend:
                print(
                    f'Starting episode: map={args.map} obs_mode={args.obs_mode} '
                    f'max_turns={args.max_turns}'
                )
                result = run_episode(
                    bendy,
                    backend,
                    map_name=args.map,
                    obs_mode=args.obs_mode,
                    max_turns=args.max_turns,
                    trajectory_path=out_dir / 'episode.trajectory',
                    on_turn=on_turn,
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
