"""Render a TestChamber JSONL .trajectory into a self-contained HTML report.

Usage:
    PYTHONPATH=py uv run python -m testchamber.vis /tmp/eval/episode.trajectory
"""

import argparse
import base64
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

_ENT_RE = re.compile(
    r'^\s*\[(\d+)\]\s+(\S+)(?:\s+"([^"]*)")?\s+pos=\(([^,]+),([^,]+),([^)]+)\)'
)
_BEAM_RE = re.compile(
    r'^beam\[(\d+)\]\s+origin=\(([^,]+),([^,]+),[^)]+\).*?end=\(([^,]+),([^,]+),[^)]+\)'
)
_POS_RE = re.compile(r'pos=\(([^,]+),([^,]+),[^)]+\)')
_MOVE_RE = re.compile(
    r'^player moved \(([^,]+),([^,]+),[^)]+\) -> \(([^,]+),([^,]+),[^)]+\)'
)

_CSS = """
:root { --bg:#0d1117; --card:#161b22; --border:#30363d; --fg:#e6edf3;
  --muted:#8b949e; --ok:#3fb950; --err:#f85149; --accent:#58a6ff; --warn:#d29922; }
* { box-sizing:border-box; }
body { margin:0; padding:24px; background:var(--bg); color:var(--fg);
  font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }
.wrap { max-width:1280px; margin:0 auto; }
h1 { margin:0 0 8px; font-size:22px; }
.sub { color:var(--muted); margin-bottom:18px; font-family:monospace; font-size:13px; }
.stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(130px,1fr));
  gap:10px; margin-bottom:20px; }
.stat { background:var(--card); border:1px solid var(--border); border-radius:8px;
  padding:10px 14px; }
.stat .k { color:var(--muted); font-size:11px; text-transform:uppercase; }
.stat .v { font-size:18px; font-weight:700; margin-top:2px; }
.badge { display:inline-block; padding:2px 8px; border-radius:12px; font-size:12px;
  font-weight:700; font-family:monospace; }
.badge.ok { background:rgba(63,185,80,.18); color:var(--ok); }
.badge.err { background:rgba(248,81,73,.18); color:var(--err); }
.badge.mid { background:rgba(88,166,255,.18); color:var(--accent); }
.card { background:var(--card); border:1px solid var(--border); border-radius:10px;
  padding:16px 18px; margin-bottom:18px; }
.card-hdr { display:flex; flex-wrap:wrap; align-items:center; gap:10px;
  justify-content:space-between; border-bottom:1px solid var(--border);
  padding-bottom:10px; margin-bottom:12px; }
.meta { color:var(--muted); font-family:monospace; font-size:12px; }
pre { background:#0b0f14; border:1px solid var(--border); border-radius:6px;
  padding:12px; overflow:auto; font-size:12.5px; line-height:1.45; margin:8px 0 12px; }
details { margin:8px 0 12px; }
summary { cursor:pointer; color:var(--accent); font-weight:600; }
table { width:100%; border-collapse:collapse; font-family:monospace; font-size:12px;
  margin:8px 0 12px; }
th, td { text-align:left; padding:5px 8px; border-bottom:1px solid var(--border); }
th { color:var(--muted); font-weight:600; }
.frames { display:grid; grid-template-columns:repeat(auto-fill,minmax(300px,1fr));
  gap:12px; margin-top:10px; }
.frame { background:#0b0f14; border:1px solid var(--border); border-radius:8px;
  overflow:hidden; }
.frame img { width:100%; display:block; }
.frame .cap { padding:6px 10px; font-family:monospace; font-size:12px;
  color:var(--muted); }
.map-wrap { display:flex; flex-wrap:wrap; gap:18px; align-items:flex-start; }
svg.topdown { background:#0b0f14; border:1px solid var(--border); border-radius:8px;
  max-width:100%; height:auto; }
"""


def _esc(s: Any) -> str:
    return html.escape(str(s), quote=True)


def _collect_turn_frames(
    rec: dict[str, Any], frames_dir: Path | None
) -> list[tuple[str, str]]:
    """Return list of (label, base64_png) for a turn record."""
    out: list[tuple[str, str]] = []
    for c in rec.get('ckpts', []):
        b64 = c.get('frame_b64')
        if b64:
            out.append((c.get('label') or 'ckpt', b64))
    if rec.get('final_frame_b64'):
        out.append(('final', rec['final_frame_b64']))
    if out or frames_dir is None or not frames_dir.is_dir():
        return out
    turn = int(rec.get('turn', 0))
    for path in sorted(frames_dir.glob(f't{turn:02d}_*.png')):
        stem = path.stem.split('_', 2)[-1]
        out.append((stem, base64.b64encode(path.read_bytes()).decode('ascii')))
    return out


def _render_topdown_svg(header: dict[str, Any], turns: list[dict[str, Any]]) -> str:
    """Build a 2D top-down SVG of initial entities, beams, and player path."""
    summary = header.get('initial_summary', '')
    ents: list[tuple[int, str, float, float]] = []
    beams: list[tuple[int, float, float, float, float]] = []
    path_pts: list[tuple[float, float]] = []

    m0 = _POS_RE.search(summary.splitlines()[0] if summary else '')
    if m0:
        path_pts.append((float(m0.group(1)), float(m0.group(2))))

    for line in summary.splitlines():
        em = _ENT_RE.match(line)
        if em:
            mark, cls, name = int(em.group(1)), em.group(2), em.group(3) or ''
            if 'airlock' in name:
                continue
            ents.append((mark, cls, float(em.group(4)), float(em.group(5))))
        bm = _BEAM_RE.match(line)
        if bm:
            beams.append(
                (
                    int(bm.group(1)),
                    float(bm.group(2)),
                    float(bm.group(3)),
                    float(bm.group(4)),
                    float(bm.group(5)),
                )
            )

    for t in turns:
        for line in t.get('state_diff', '').splitlines():
            mm = _MOVE_RE.match(line)
            if mm:
                if not path_pts:
                    path_pts.append((float(mm.group(1)), float(mm.group(2))))
                path_pts.append((float(mm.group(3)), float(mm.group(4))))

    xs = [x for _, _, x, _ in ents] + [x for x, _ in path_pts]
    ys = [y for _, _, _, y in ents] + [y for _, y in path_pts]
    if not xs or not ys:
        return ''
    pad = 80.0
    min_x, max_x = min(xs) - pad, max(xs) + pad
    min_y, max_y = min(ys) - pad, max(ys) + pad
    w, h = 540.0, 420.0
    span_x = max(1.0, max_x - min_x)
    span_y = max(1.0, max_y - min_y)
    scale = min((w - 40.0) / span_x, (h - 40.0) / span_y)

    def sx(x: float) -> float:
        return 20.0 + (x - min_x) * scale

    def sy(y: float) -> float:
        return h - 20.0 - (y - min_y) * scale

    parts = [f'<svg class="topdown" width="{int(w)}" height="{int(h)}">']
    for bid, x0, y0, x1, y1 in beams:
        parts.append(
            f'<line x1="{sx(x0):.1f}" y1="{sy(y0):.1f}" '
            f'x2="{sx(x1):.1f}" y2="{sy(y1):.1f}" '
            'stroke="#ff5577" stroke-width="2.5" '
            'stroke-dasharray="6,4" opacity="0.85"/>'
        )
    if len(path_pts) >= 2:
        pts_attr = ' '.join(f'{sx(x):.1f},{sy(y):.1f}' for x, y in path_pts)
        parts.append(
            f'<polyline points="{pts_attr}" fill="none" '
            'stroke="#58a6ff" stroke-width="2.5"/>'
        )
    for idx, (x, y) in enumerate(path_pts):
        color = '#3fb950' if idx == len(path_pts) - 1 else '#58a6ff'
        parts.append(
            f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="5" fill="{color}"/>'
            f'<text x="{sx(x) + 7:.1f}" y="{sy(y) - 5:.1f}" '
            f'fill="{color}" font-size="11" font-family="monospace">T{idx}</text>'
        )
    colors = {
        'prop_weighted_cube': '#f0c674',
        'prop_floor_button': '#3fb950',
        'point_laser_target': '#d2a8ff',
        'env_portal_laser': '#ff7b72',
        'prop_testchamber_door': '#79c0ff',
        'trigger_portal_cleanser': '#56d4dd',
    }
    for mark, cls, x, y in ents:
        c = colors.get(cls, '#8b949e')
        parts.append(
            f'<rect x="{sx(x) - 6:.1f}" y="{sy(y) - 6:.1f}" width="12" height="12" '
            f'rx="2" fill="{c}" opacity="0.9"/>'
            f'<text x="{sx(x) + 8:.1f}" y="{sy(y) + 4:.1f}" '
            f'fill="{c}" font-size="11" font-family="monospace">[{mark}]</text>'
        )
    parts.append('</svg>')
    return '\n'.join(parts)


def render_html(
    traj_path: Path,
    *,
    frames_dir: Path | None = None,
    scratch_dir: Path | None = None,
) -> str:
    """Render a JSONL trajectory file into a self-contained HTML string."""
    records = [
        json.loads(line)
        for line in traj_path.read_text(encoding='utf-8').splitlines()
        if line.strip()
    ]
    header = next((r for r in records if r.get('type') == 'header'), {})
    summary = next((r for r in records if r.get('type') == 'summary'), {})
    turns = [r for r in records if r.get('type') == 'turn']

    if frames_dir is None:
        cand = traj_path.parent / 'frames'
        if cand.is_dir():
            frames_dir = cand
    if scratch_dir is None:
        cand = traj_path.parent / 'agent' / 'scratch'
        if cand.is_dir():
            scratch_dir = cand

    stop = summary.get('stop_reason', 'UNKNOWN')
    ledger = summary.get('ledger', {})
    tot_tokens = sum(t.get('usage', {}).get('total_tokens', 0) for t in turns)
    think_tokens = sum(t.get('usage', {}).get('thinking_tokens', 0) for t in turns)
    cached_tokens = sum(t.get('usage', {}).get('cached_tokens', 0) for t in turns)
    badge_cls = 'ok' if stop == 'SOLVED' else 'err'

    svg = _render_topdown_svg(header, turns)
    scratch_html = ''
    if scratch_dir is not None and scratch_dir.is_dir():
        notes = []
        for p in sorted(scratch_dir.glob('*')):
            if p.is_file():
                body = p.read_text(encoding='utf-8', errors='replace')
                notes.append(f'<strong>{_esc(p.name)}</strong><pre>{_esc(body)}</pre>')
        if notes:
            scratch_html = (
                '<div class="card"><h3>Agent Scratchpad</h3>'
                + ''.join(notes)
                + '</div>'
            )

    turn_cards: list[str] = []
    for t in turns:
        tnum = t.get('turn', 0)
        tstop = t.get('stop_reason', '')
        tcls = 'ok' if tstop in ('SOLVED', 'COMPLETED') else 'err'
        usage = t.get('usage', {})
        t_led = t.get('ledger', {})
        err_line = ''
        if t.get('error_detail'):
            ln = f' (line {t["stopped_at_line"]})' if t.get('stopped_at_line') else ''
            err_line = (
                '<div style="color:var(--err);font-family:monospace;'
                'margin-bottom:8px">'
                f'{_esc(tstop)}{ln}: {_esc(t["error_detail"])}</div>'
            )

        rows = []
        for a in t.get('trace', []):
            ok_s = 'OK' if a.get('ok') else _esc(a.get('code', 'FAIL'))
            rows.append(
                f'<tr><td>{_esc(a.get("method"))}</td>'
                f'<td>{_esc(a.get("args"))}</td>'
                f'<td>{ok_s}</td>'
                f'<td>{a.get("ticks", 0)}</td>'
                f'<td>{_esc(a.get("detail"))}</td></tr>'
            )
        trace_tbl = (
            '<table><thead><tr><th>Method</th><th>Args</th><th>Code</th>'
            '<th>Ticks</th><th>Detail</th></tr></thead><tbody>'
            + ''.join(rows)
            + '</tbody></table>'
            if rows
            else ''
        )

        frames_html = ''
        t_frames = _collect_turn_frames(t, frames_dir)
        if t_frames:
            items = ''.join(
                f'<div class="frame">'
                f'<img src="data:image/png;base64,{b64}" alt="{_esc(lbl)}"/>'
                f'<div class="cap">{_esc(lbl)}</div></div>'
                for lbl, b64 in t_frames
            )
            frames_html = f'<div class="frames">{items}</div>'

        thinking_block = (
            f'<details open><summary>Thinking ({usage.get("thinking_tokens", 0)} tok)'
            f'</summary><pre>{_esc(t.get("thinking", ""))}</pre></details>'
            if t.get('thinking')
            else ''
        )
        stdout_block = (
            f'<details><summary>Stdout</summary>'
            f'<pre>{_esc(t.get("stdout", ""))}</pre></details>'
            if t.get('stdout')
            else ''
        )
        diff_block = (
            f'<details open><summary>State Diff</summary>'
            f'<pre>{_esc(t.get("state_diff", ""))}</pre></details>'
            if t.get('state_diff')
            else ''
        )

        turn_cards.append(
            f'<div class="card">'
            f'<div class="card-hdr">'
            f'<div><strong>Turn {tnum:02d}</strong> '
            f'<span class="badge {tcls}">{_esc(tstop)}</span></div>'
            f'<div class="meta">actions={t_led.get("total_actions", 0)} '
            f'ticks={t_led.get("total_ticks", 0)} '
            f'rollbacks={t_led.get("rollbacks_used", 0)} | '
            f'tokens={usage.get("total_tokens", 0):,} '
            f'(think={usage.get("thinking_tokens", 0):,}, '
            f'cached={usage.get("cached_tokens", 0):,})</div></div>'
            f'{err_line}{thinking_block}'
            f'<strong>bendycode</strong><pre>{_esc(t.get("code", ""))}</pre>'
            f'{trace_tbl}{stdout_block}{diff_block}{frames_html}</div>'
        )

    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<title>TestChamber Trajectory: {_esc(header.get("map_name", ""))}</title>'
        f'<style>{_CSS}</style></head><body><div class="wrap">'
        f'<h1>TestChamber Trajectory <span class="badge {badge_cls}">'
        f'{_esc(stop)}</span></h1>'
        f'<div class="sub">map={_esc(header.get("map_name", ""))} | '
        f'obs_mode={_esc(header.get("obs_mode", ""))} | '
        f'source={_esc(traj_path.name)}</div>'
        '<div class="stats">'
        f'<div class="stat"><div class="k">Turns</div>'
        f'<div class="v">{summary.get("turns", len(turns))}</div></div>'
        f'<div class="stat"><div class="k">Actions</div>'
        f'<div class="v">{ledger.get("total_actions", 0)}</div></div>'
        f'<div class="stat"><div class="k">Engine Ticks</div>'
        f'<div class="v">{ledger.get("total_ticks", 0)}</div></div>'
        f'<div class="stat"><div class="k">Rollbacks</div>'
        f'<div class="v">{ledger.get("rollbacks_used", 0)}</div></div>'
        f'<div class="stat"><div class="k">Total Tokens</div>'
        f'<div class="v">{tot_tokens:,}</div></div>'
        f'<div class="stat"><div class="k">Thinking Tokens</div>'
        f'<div class="v">{think_tokens:,}</div></div>'
        f'<div class="stat"><div class="k">Cached Tokens</div>'
        f'<div class="v">{cached_tokens:,}</div></div>'
        '</div>'
        '<div class="card"><div class="map-wrap">'
        f'<div><h3>Top-Down Path &amp; Initial Geometry</h3>{svg}</div>'
        f'<div style="flex:1;min-width:280px"><h3>Initial Observation</h3>'
        f'<pre>{_esc(header.get("initial_summary", ""))}</pre></div>'
        f'</div></div>{scratch_html}' + '\n'.join(turn_cards) + '</div></body></html>\n'
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entry point to render a .trajectory file to HTML."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trajectory', type=Path, help='input JSONL .trajectory file')
    parser.add_argument('-o', '--output', type=Path, default=None, help='output .html')
    parser.add_argument('--frames-dir', type=Path, default=None, help='frames dir')
    parser.add_argument('--scratch-dir', type=Path, default=None, help='scratch dir')
    args = parser.parse_args(argv)

    out_path = args.output or args.trajectory.with_suffix('.trajectory.html')
    html_text = render_html(
        args.trajectory, frames_dir=args.frames_dir, scratch_dir=args.scratch_dir
    )
    out_path.write_text(html_text, encoding='utf-8')
    print(f'Wrote {out_path} ({len(html_text):,} bytes)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
