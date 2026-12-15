"""Aggregate TestChamber batch sweep scorecards and side-by-side ablations.

Usage:
    PYTHONPATH=py uv run python -m testchamber.scorecard runs/sweep_a
    PYTHONPATH=py uv run python -m testchamber.scorecard runs/sweep_a runs/sweep_b
"""

import argparse
import json
import math
import statistics
import sys
from collections import Counter
from collections import defaultdict
from pathlib import Path
from typing import Any


def pass_at_k(n: int, c: int, k: int) -> float | None:
    """Compute the unbiased HumanEval pass@k estimator for n trials with c solves."""
    if n < k or k <= 0:
        return None
    if n - c < k:
        return 1.0
    return 1.0 - math.comb(n - c, k) / math.comb(n, k)


def _trajectory_stats(traj_path: Path) -> dict[str, Any]:
    """Extract token breakdown, rollback split, and ActionError counts from JSONL."""
    prompt_toks = cached_toks = think_toks = total_toks = 0
    errors: Counter[str] = Counter()
    if not traj_path.is_file():
        return {
            'prompt_tokens': 0,
            'cached_tokens': 0,
            'thinking_tokens': 0,
            'total_tokens': 0,
            'errors': errors,
        }
    for line in traj_path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        if rec.get('type') != 'turn':
            continue
        u = rec.get('usage', {})
        prompt_toks += int(u.get('prompt_tokens', 0))
        cached_toks += int(u.get('cached_tokens', 0))
        think_toks += int(u.get('thinking_tokens', 0))
        total_toks += int(u.get('total_tokens', 0))
        for act in rec.get('trace', []):
            if not act.get('ok'):
                errors[f'{act.get("method", "?")}:{act.get("code", "FAIL")}'] += 1
    return {
        'prompt_tokens': prompt_toks,
        'cached_tokens': cached_toks,
        'thinking_tokens': think_toks,
        'total_tokens': total_toks,
        'errors': errors,
    }


def load_sweep(run_dir: Path) -> dict[str, Any]:
    """Load manifest, completed episode results, and trajectory stats for a sweep."""
    manifest_path = run_dir / 'manifest.json'
    manifest = (
        json.loads(manifest_path.read_text(encoding='utf-8'))
        if manifest_path.is_file()
        else {}
    )
    ep_root = run_dir / 'episodes'
    done: list[dict[str, Any]] = []
    infra_errors = 0
    errors: Counter[str] = Counter()

    if ep_root.is_dir():
        for res_path in sorted(ep_root.glob('*/result.json')):
            rec = json.loads(res_path.read_text(encoding='utf-8'))
            if rec.get('status') != 'done':
                infra_errors += 1
                continue
            tstats = _trajectory_stats(res_path.parent / 'episode.trajectory')
            errors.update(tstats['errors'])
            rec['_tokens'] = tstats
            done.append(rec)

    by_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in done:
        by_map[rec['id']].append(rec)

    ordered_ids = [m['id'] for m in manifest.get('maps', []) if m['id'] in by_map]
    for mid in sorted(by_map):
        if mid not in ordered_ids:
            ordered_ids.append(mid)

    return {
        'name': run_dir.name,
        'path': str(run_dir),
        'manifest': manifest,
        'episodes': done,
        'by_map': by_map,
        'ordered_ids': ordered_ids,
        'infra_errors': infra_errors,
        'errors': errors,
    }


def _mean_pass_at_k(
    by_map: dict[str, list[dict[str, Any]]], map_ids: list[str], k: int
) -> float | None:
    vals = [
        v
        for mid in map_ids
        for v in (
            pass_at_k(
                len(by_map[mid]),
                sum(1 for e in by_map[mid] if e['stop_reason'] == 'SOLVED'),
                k,
            ),
        )
        if v is not None
    ]
    return statistics.mean(vals) if vals else None


def _fmt_pct(v: float | None) -> str:
    return '-' if v is None else f'{100.0 * v:.1f}%'


def _fmt_med(vals: list[float | int], suffix: str = '') -> str:
    if not vals:
        return '-'
    m = statistics.median(vals)
    return f'{m:.0f}{suffix}' if m >= 10 else f'{m:.1f}{suffix}'


def summarize_group(
    by_map: dict[str, list[dict[str, Any]]], map_ids: list[str]
) -> dict[str, Any]:
    """Compute pass@k and efficiency metrics across a subset of maps."""
    eps = [e for mid in map_ids for e in by_map[mid]]
    solved = [e for e in eps if e['stop_reason'] == 'SOLVED']
    prompt = sum(e['_tokens']['prompt_tokens'] for e in eps)
    cached = sum(e['_tokens']['cached_tokens'] for e in eps)
    stops = Counter(e['stop_reason'] for e in eps)
    return {
        'maps': len(map_ids),
        'solved_eps': len(solved),
        'total_eps': len(eps),
        'pass1': _mean_pass_at_k(by_map, map_ids, 1),
        'pass2': _mean_pass_at_k(by_map, map_ids, 2),
        'pass4': _mean_pass_at_k(by_map, map_ids, 4),
        'med_turns': statistics.median([e['turns'] for e in eps]) if eps else 0.0,
        'med_ticks': (
            statistics.median([e['ledger']['total_ticks'] for e in eps]) if eps else 0.0
        ),
        'med_tokens': (
            statistics.median([e['total_tokens'] for e in eps]) if eps else 0.0
        ),
        'med_rollbacks': (
            statistics.median([e['ledger']['rollbacks_used'] for e in eps])
            if eps
            else 0.0
        ),
        'cache_pct': (100.0 * cached / prompt) if prompt else 0.0,
        'stops': dict(stops.most_common()),
    }


def format_single_report(sweep: dict[str, Any]) -> str:
    """Render a markdown scorecard for one batch sweep."""
    by_map = sweep['by_map']
    ids = sweep['ordered_ids']
    overall = summarize_group(by_map, ids)

    lines = [
        f'# Scorecard: `{sweep["name"]}`',
        (
            f'Episodes: **{overall["solved_eps"]}/{overall["total_eps"]} solved** '
            f'across {overall["maps"]} maps '
            f'(infra_errors={sweep["infra_errors"]})'
        ),
        '',
        '| Group | Maps | Solved | pass@1 | pass@2 | pass@4 | Med Turns '
        '| Med Ticks | Med Tokens | Cache | Stops |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|',
    ]

    def _row(label: str, g: dict[str, Any]) -> str:
        stops_s = ', '.join(f'{k}:{v}' for k, v in g['stops'].items())
        return (
            f'| {label} | {g["maps"]} | {g["solved_eps"]}/{g["total_eps"]} '
            f'| {_fmt_pct(g["pass1"])} | {_fmt_pct(g["pass2"])} '
            f'| {_fmt_pct(g["pass4"])} | {g["med_turns"]:.1f} '
            f'| {g["med_ticks"]:.0f} | {g["med_tokens"] / 1000:.0f}k '
            f'| {g["cache_pct"]:.0f}% | {stops_s} |'
        )

    lines.append(_row('**Overall**', overall))
    tiers: dict[str, list[str]] = defaultdict(list)
    for mid in ids:
        tier = by_map[mid][0].get('tier') or ''
        if tier:
            tiers[tier].append(mid)
    for tier, tids in tiers.items():
        lines.append(_row(tier, summarize_group(by_map, tids)))

    lines.extend(
        [
            '',
            '| Map | Tier | c/n | pass@1 | pass@4 | Med Turns | Med Ticks '
            '| Med Tok | Rollbacks | Stops |',
            '|---|---|---:|---:|---:|---:|---:|---:|---:|---|',
        ]
    )
    for mid in ids:
        eps = by_map[mid]
        n = len(eps)
        c = sum(1 for e in eps if e['stop_reason'] == 'SOLVED')
        tier = eps[0].get('tier') or '-'
        stops = ', '.join(
            f'{k}:{v}' for k, v in Counter(e['stop_reason'] for e in eps).most_common()
        )
        lines.append(
            f'| `{mid}` | {tier} | {c}/{n} | {_fmt_pct(pass_at_k(n, c, 1))} '
            f'| {_fmt_pct(pass_at_k(n, c, 4))} '
            f'| {_fmt_med([e["turns"] for e in eps])} '
            f'| {_fmt_med([e["ledger"]["total_ticks"] for e in eps])} '
            f'| {_fmt_med([e["total_tokens"] / 1000 for e in eps], "k")} '
            f'| {_fmt_med([e["ledger"]["rollbacks_used"] for e in eps])} '
            f'| {stops} |'
        )

    if sweep['errors']:
        top = ', '.join(f'`{k}`×{v}' for k, v in sweep['errors'].most_common(8))
        lines.extend(['', f'Top ActionErrors: {top}'])
    return '\n'.join(lines)


def format_compare_report(sweeps: list[dict[str, Any]]) -> str:
    """Render a side-by-side markdown comparison table across multiple sweeps."""
    lines = [
        '# Sweep Comparison',
        '',
        '| Sweep | Maps | Solved | pass@1 | pass@2 | pass@4 | Med Turns '
        '| Med Ticks | Med Tok | Cache | Infra Err |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|',
    ]
    all_ids: list[str] = []
    for sw in sweeps:
        g = summarize_group(sw['by_map'], sw['ordered_ids'])
        lines.append(
            f'| `{sw["name"]}` | {g["maps"]} | {g["solved_eps"]}/{g["total_eps"]} '
            f'| {_fmt_pct(g["pass1"])} | {_fmt_pct(g["pass2"])} '
            f'| {_fmt_pct(g["pass4"])} | {g["med_turns"]:.1f} '
            f'| {g["med_ticks"]:.0f} | {g["med_tokens"] / 1000:.0f}k '
            f'| {g["cache_pct"]:.0f}% | {sw["infra_errors"]} |'
        )
        for mid in sw['ordered_ids']:
            if mid not in all_ids:
                all_ids.append(mid)

    hdr = ' | '.join(f'`{sw["name"]}`' for sw in sweeps)
    sep = '|'.join(['---:'] * len(sweeps))
    lines.extend(['', f'| Map | {hdr} |', f'|---|{sep}|'])
    for mid in all_ids:
        cells = []
        for sw in sweeps:
            eps = sw['by_map'].get(mid, [])
            if not eps:
                cells.append('-')
            else:
                c = sum(1 for e in eps if e['stop_reason'] == 'SOLVED')
                cells.append(f'{c}/{len(eps)}')
        lines.append(f'| `{mid}` | ' + ' | '.join(cells) + ' |')
    return '\n'.join(lines)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for printing single or comparative sweep scorecards."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('run_dirs', nargs='+', type=Path, help='one or more sweep dirs')
    ap.add_argument('--json-out', type=Path, default=None, help='optional JSON dump')
    args = ap.parse_args(argv)

    sweeps = [load_sweep(d.resolve()) for d in args.run_dirs]
    if len(sweeps) == 1:
        print(format_single_report(sweeps[0]))
    else:
        print(format_compare_report(sweeps))

    if args.json_out is not None:
        payload = [
            {
                'name': sw['name'],
                'overall': summarize_group(sw['by_map'], sw['ordered_ids']),
                'infra_errors': sw['infra_errors'],
                'top_errors': dict(sw['errors'].most_common(12)),
            }
            for sw in sweeps
        ]
        args.json_out.write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main())
