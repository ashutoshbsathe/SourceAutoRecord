"""Interactive Python REPL pre-bound with bendy and numpy."""

import argparse
import code
import math
import os
import sys
from typing import Any

import numpy as np
from p2harness import P2Harness

from .bendy import ActionError
from .bendy import Bendy

try:
    import readline
except ImportError:  # pragma: no cover
    readline = None

HISTFILE = os.path.expanduser('~/.bendy_repl_history')


def build_namespace(bendy: Bendy) -> dict[str, Any]:
    """Return the pre-bound REPL local namespace."""
    return {
        'bendy': bendy,
        'np': np,
        'math': math,
        'ActionError': ActionError,
    }


def format_banner(bendy: Bendy, address: str = '') -> str:
    """Build a concise startup banner describing the connected chamber."""
    snap = bendy.world
    loc = f' ({address})' if address else ''
    return (
        f'TestChamber bendy REPL{loc}\n'
        f'  tick={snap.tick}  pos=({snap.me.pos[0]:.1f}, {snap.me.pos[1]:.1f}, '
        f'{snap.me.pos[2]:.1f})  entities={len(snap.entities)}  '
        f'panels={len(snap.panels)}\n'
        '  Pre-bound: bendy, np, math, ActionError'
    )


def run_repl(bendy: Bendy, *, address: str = '') -> None:
    """Launch an interactive Python console bound to bendy and numpy."""
    if readline is not None:
        try:
            readline.read_history_file(HISTFILE)
        except OSError:
            pass
    console = code.InteractiveConsole(locals=build_namespace(bendy))
    try:
        console.interact(banner=format_banner(bendy, address=address), exitmsg='')
    finally:
        if readline is not None:
            try:
                readline.write_history_file(HISTFILE)
            except OSError:
                pass


def main(argv: list[str] | None = None) -> int:
    """Connect to a running P2Harness instance and enter the bendy REPL."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--address',
        default='',
        help='gRPC address (overrides --instance, e.g. localhost:50000)',
    )
    parser.add_argument(
        '--instance',
        type=int,
        default=0,
        help='harness instance N -> localhost:(50000 + N)',
    )
    parser.add_argument(
        '--map',
        default='',
        help='reset into this map on connect (omit to attach to current state)',
    )
    parser.add_argument(
        '--obs-mode',
        choices=('global', 'egocentric'),
        default='global',
        help='observation visibility mode when resetting',
    )
    parser.add_argument(
        '--save-dir',
        default='',
        help='directory for .p2sav savestates',
    )
    args = parser.parse_args(argv)

    address = args.address or f'localhost:{50000 + args.instance}'
    harness = P2Harness(address=address)
    try:
        bendy = Bendy(harness, save_dir=args.save_dir or None)
        if args.map:
            bendy.start_episode(args.map, obs_mode=args.obs_mode)
        else:
            bendy.sync()
            harness.start_agent_loop()
        run_repl(bendy, address=address)
    finally:
        harness.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
