"""Fast zero-LLM live-boot probe for verifying every map in a benchmark suite.

Usage:
    PYTHONPATH=py uv run python -m testchamber.probe benchmarks/suite_v1.json
"""

import argparse
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from .batch import load_map_entries
from .bendy import Bendy
from .session import open_harness_session


def probe_suite(
    entries: list[dict[str, Any]],
    *,
    instance_id: int = 0,
    timeout: float = 180.0,
    frames_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Boot one Portal 2 instance and verify airlock entry + observe() on each map."""
    if frames_dir is not None:
        frames_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix='p2probe_') as tmp:
        saves_dir = Path(tmp)
        with open_harness_session(instance_id=instance_id, timeout=timeout) as (
            harness,
            physics,
            _,
        ):
            for idx, entry in enumerate(entries, 1):
                mid = str(entry['id'])
                title = str(entry.get('title') or mid)
                tier = str(entry.get('tier') or '?')
                t0 = time.monotonic()
                rec: dict[str, Any] = {
                    'id': mid,
                    'title': title,
                    'tier': tier,
                    'map': entry['map'],
                    'ok': False,
                }
                try:
                    bendy = Bendy(
                        harness,
                        save_dir=saves_dir / mid,
                        max_rollbacks=0,
                        physics=physics,
                    )
                    snap = bendy.start_episode(
                        map_name=entry['map'],
                        obs_mode='global',
                        copy_pixels=True,
                        auto_save_start=False,
                    )
                    png = bendy.capture_frame_png()
                    n_panels = len(snap.panels)
                    n_ents = len(snap.entities)
                    has_exit = snap.entities.by_name('@exit_door') is not None
                    has_frame = bool(png)
                    if frames_dir is not None and png:
                        (frames_dir / f'{idx:02d}_{mid}.png').write_bytes(png)
                    rec.update(
                        {
                            'ok': has_frame and has_exit,
                            'panels': n_panels,
                            'entities': n_ents,
                            'has_exit': has_exit,
                            'pos': [round(float(x), 1) for x in snap.me.pos],
                            'elapsed_s': round(time.monotonic() - t0, 1),
                        }
                    )
                except Exception as exc:  # noqa: BLE001
                    rec['error'] = str(exc)
                    rec['elapsed_s'] = round(time.monotonic() - t0, 1)

                tag = 'PASS' if rec['ok'] else 'FAIL'
                detail = (
                    f'panels={rec["panels"]:2d} ents={rec["entities"]:2d} '
                    f'exit={rec["has_exit"]} pos={rec["pos"]}'
                    if 'panels' in rec
                    else f'ERR: {rec.get("error", "unknown")}'
                )
                print(
                    f'[{idx:02d}/{len(entries):02d}] {tag} | {tier:11s} | '
                    f'{title:34s} | {rec["elapsed_s"]:4.1f}s | {detail}',
                    flush=True,
                )
                results.append(rec)
    return results


def build_parser() -> argparse.ArgumentParser:
    """Build CLI parser for live suite boot verification."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('suite', help='Path to suite JSON (e.g. benchmarks/suite_v1.json)')
    ap.add_argument('--instance-id', type=int, default=0)
    ap.add_argument('--timeout', type=float, default=180.0)
    ap.add_argument(
        '--frames-dir',
        type=Path,
        default=Path('runs/probe_v1'),
        help='Directory to save each map initial annotated frame PNG',
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    """Run live-boot probe over all maps in a suite manifest."""
    args = build_parser().parse_args(argv)
    entries = load_map_entries(args.suite)
    if not entries:
        print(f'No maps found in {args.suite}', file=sys.stderr)
        return 1
    results = probe_suite(
        entries,
        instance_id=args.instance_id,
        timeout=args.timeout,
        frames_dir=args.frames_dir,
    )
    passed = sum(1 for r in results if r['ok'])
    print(
        f'\nProbe summary: {passed}/{len(results)} PASS (frames -> {args.frames_dir})'
    )
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
