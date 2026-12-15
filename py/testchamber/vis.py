"""Render a TestChamber JSONL .trajectory into an interactive HTML report.

Usage:
    PYTHONPATH=py uv run python -m testchamber.vis /tmp/eval/episode.trajectory
    PYTHONPATH=py uv run python -m testchamber.vis episode.trajectory --format png
"""

import argparse
import base64
import html
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from PIL import Image

_NUM = r'([+-]?\d+(?:\.\d+)?)'
_VEC3 = rf'\({_NUM},\s*{_NUM},\s*{_NUM}\)'

_PLAYER_INIT_RE = re.compile(rf'pos={_VEC3}')
_ENT_INIT_RE = re.compile(
    rf'^\s*\[(\d+)\]\s+(\S+)(?:\s+"([^"]*)")?\s+pos={_VEC3}.*?state=(\{{.*\}})'
)
_PANEL_INIT_RE = re.compile(rf'^\s*S(\d+)\s+(\S+)\s+center={_VEC3}\s+n={_VEC3}')
_BEAM_INIT_RE = re.compile(rf'^beam\[(\d+)\]\s+origin={_VEC3}.*?end={_VEC3}')

_MOVE_RE = re.compile(rf'^player moved {_VEC3}\s*->\s*{_VEC3}')
_ENT_ADD_RE = re.compile(
    rf'^\+\s+entity\s+\[(\d+)\]\s+(\S+)(?:\s+"([^"]*)")?\s+@{_VEC3}\s*(\{{.*\}})??'
)
_ENT_MOVED_RE = re.compile(rf'^~\s+\[(\d+)\]\s+(\S+)\s+moved\s+{_VEC3}\s*->\s*{_VEC3}')
_ENT_STATE_RE = re.compile(r'^~\s+\[(\d+)\]\s+(\S+):\s+(\w+):\s+(\S+)->(\S+)')
_PORTAL_SET_RE = re.compile(rf'^portal\.(blue|orange):\s+active=(\w+).*?@{_VEC3}')
_PORTAL_MOVE_RE = re.compile(
    rf'^portal\.(blue|orange)\s+moved\s+{_VEC3}\s*->\s*{_VEC3}'
)
_PORTAL_OFF_RE = re.compile(r'^portal\.(blue|orange):\s+inactive')
_BEAM_END_RE = re.compile(rf'^~\s+beam\[(\d+)\]\s+endpoint\s+{_VEC3}\s*->\s*{_VEC3}')
_PANEL_ADD_RE = re.compile(rf'^\+\s+panel\s+S(\d+)\s+(\S+)\s+center={_VEC3}')
_PANELS_SEEN_RE = re.compile(r'^panels newly seen:\s*\[([^\]]+)\]')

_SWEEP_METHODS = frozenset({'look_at', 'raycast'})

_ASSETS_DIR = Path(__file__).resolve().parent / 'assets'
_CSS = (_ASSETS_DIR / 'vis.css').read_text(encoding='utf-8')
_JS = (_ASSETS_DIR / 'vis.js').read_text(encoding='utf-8')


def _esc(s: Any) -> str:
    return html.escape(str(s), quote=True)


def _encode_frame(png_bytes: bytes, fmt: str) -> str:
    """Encode PNG bytes into a data URI (WebP q=88 by default for compact HTML)."""
    if fmt == 'webp':
        try:
            with Image.open(io.BytesIO(png_bytes)) as img:
                buf = io.BytesIO()
                img.save(buf, format='WEBP', quality=88, method=4)
                b64 = base64.b64encode(buf.getvalue()).decode('ascii')
                return f'data:image/webp;base64,{b64}'
        except Exception:
            pass
    b64 = base64.b64encode(png_bytes).decode('ascii')
    return f'data:image/png;base64,{b64}'


def _collect_turn_frames(
    rec: dict[str, Any], frames_dir: Path | None, fmt: str
) -> list[tuple[str, str]]:
    """Return list of (label, data_uri) for a turn record."""
    out: list[tuple[str, str]] = []
    for c in rec.get('ckpts', []):
        b64 = c.get('frame_b64')
        if b64:
            out.append(
                (c.get('label') or 'ckpt', _encode_frame(base64.b64decode(b64), fmt))
            )
    if rec.get('final_frame_b64'):
        out.append(
            ('final', _encode_frame(base64.b64decode(rec['final_frame_b64']), fmt))
        )
    if out or frames_dir is None or not frames_dir.is_dir():
        return out
    turn = int(rec.get('turn', 0))
    for path in sorted(frames_dir.glob(f't{turn:02d}_*.png')):
        stem = path.stem.split('_', 2)[-1]
        out.append((stem, _encode_frame(path.read_bytes(), fmt)))
    return out


def _parse_state_kv(raw: str | None) -> dict[str, str]:
    """Extract simple key: value string pairs from a Python dict repr."""
    if not raw:
        return {}
    return dict(re.findall(r"'(\w+)':\s*([^,}]+)", raw))


def _build_timeline_data(
    header: dict[str, Any],
    turns: list[dict[str, Any]],
    turn_frames: list[list[tuple[str, int]]],
    frame_uris: list[str],
) -> dict[str, Any]:
    """Reconstruct per-turn spatial snapshots (player, entities, portals, beams)."""
    summary = header.get('initial_summary', '')
    entities: dict[int, dict[str, Any]] = {}
    panels: dict[int, dict[str, Any]] = {}
    beams: dict[int, dict[str, float]] = {}
    portals: dict[str, dict[str, float] | None] = {'blue': None, 'orange': None}

    cur_pos = [0.0, 0.0, 0.0]
    first_line = summary.splitlines()[0] if summary else ''
    pm = _PLAYER_INIT_RE.search(first_line)
    if pm:
        cur_pos = [float(pm.group(1)), float(pm.group(2)), float(pm.group(3))]

    for line in summary.splitlines():
        em = _ENT_INIT_RE.match(line)
        if em:
            mark, cls, name = int(em.group(1)), em.group(2), em.group(3) or ''
            if 'airlock' in name:
                continue
            entities[mark] = {
                'mark': mark,
                'cls': cls,
                'name': name,
                'x': float(em.group(4)),
                'y': float(em.group(5)),
                'z': float(em.group(6)),
                'state': _parse_state_kv(em.group(7)),
            }
            continue
        pnm = _PANEL_INIT_RE.match(line)
        if pnm:
            pid = int(pnm.group(1))
            panels[pid] = {
                'id': pid,
                'kind': pnm.group(2),
                'x': float(pnm.group(3)),
                'y': float(pnm.group(4)),
                'z': float(pnm.group(5)),
            }
            continue
        bm = _BEAM_INIT_RE.match(line)
        if bm:
            bid = int(bm.group(1))
            beams[bid] = {
                'id': bid,
                'x0': float(bm.group(2)),
                'y0': float(bm.group(3)),
                'x1': float(bm.group(5)),
                'y1': float(bm.group(6)),
            }

    # Pick up newly discovered panel coordinates if printed in stdout (egocentric).
    panel_stdout_re = re.compile(
        rf'\((\d+),\s*\'(wall|floor|ceiling|angled)\',\s*'
        rf'\[{_NUM},\s*{_NUM},\s*{_NUM}\]'
    )

    def _snapshot(
        stop: str, frames: list[tuple[str, int]], meta: str
    ) -> dict[str, Any]:
        return {
            'stop': stop,
            'entities': [{**e, 'state': dict(e['state'])} for e in entities.values()],
            'panels': list(panels.values()),
            'beams': [dict(b) for b in beams.values()],
            'portals': {
                k: dict(v) if v is not None else None for k, v in portals.items()
            },
            'frames': [{'label': lbl, 'fid': fid} for lbl, fid in frames],
            'meta': meta,
        }

    path: list[dict[str, float]] = [{'x': cur_pos[0], 'y': cur_pos[1], 'z': cur_pos[2]}]
    snapshots: list[dict[str, Any]] = [_snapshot('INIT', [], summary.strip())]

    for t, t_frames in zip(turns, turn_frames, strict=True):
        diff = t.get('state_diff', '') or ''
        for line in diff.splitlines():
            mm = _MOVE_RE.match(line)
            if mm:
                cur_pos = [float(mm.group(4)), float(mm.group(5)), float(mm.group(6))]
                continue
            ea = _ENT_ADD_RE.match(line)
            if ea:
                mark, cls, name = int(ea.group(1)), ea.group(2), ea.group(3) or ''
                if 'airlock' not in name:
                    entities[mark] = {
                        'mark': mark,
                        'cls': cls,
                        'name': name,
                        'x': float(ea.group(4)),
                        'y': float(ea.group(5)),
                        'z': float(ea.group(6)),
                        'state': _parse_state_kv(ea.group(7)),
                    }
                continue
            emv = _ENT_MOVED_RE.match(line)
            if emv:
                mark = int(emv.group(1))
                if mark in entities:
                    entities[mark]['x'] = float(emv.group(6))
                    entities[mark]['y'] = float(emv.group(7))
                    entities[mark]['z'] = float(emv.group(8))
                continue
            est = _ENT_STATE_RE.match(line)
            if est:
                mark = int(est.group(1))
                if mark in entities:
                    entities[mark]['state'][est.group(3)] = est.group(5)
                continue
            ps = _PORTAL_SET_RE.match(line)
            if ps:
                color = ps.group(1)
                if ps.group(2) == 'True':
                    portals[color] = {
                        'x': float(ps.group(3)),
                        'y': float(ps.group(4)),
                        'z': float(ps.group(5)),
                    }
                else:
                    portals[color] = None
                continue
            pmv = _PORTAL_MOVE_RE.match(line)
            if pmv:
                portals[pmv.group(1)] = {
                    'x': float(pmv.group(5)),
                    'y': float(pmv.group(6)),
                    'z': float(pmv.group(7)),
                }
                continue
            poff = _PORTAL_OFF_RE.match(line)
            if poff:
                portals[poff.group(1)] = None
                continue
            be = _BEAM_END_RE.match(line)
            if be:
                bid = int(be.group(1))
                if bid in beams:
                    beams[bid]['x1'] = float(be.group(5))
                    beams[bid]['y1'] = float(be.group(6))
                continue
            pa = _PANEL_ADD_RE.match(line)
            if pa:
                pid = int(pa.group(1))
                panels[pid] = {
                    'id': pid,
                    'kind': pa.group(2),
                    'x': float(pa.group(3)),
                    'y': float(pa.group(4)),
                    'z': float(pa.group(5)),
                }
                continue
            pns = _PANELS_SEEN_RE.match(line)
            if pns:
                for m in panel_stdout_re.finditer(t.get('stdout', '') or ''):
                    pid = int(m.group(1))
                    if pid not in panels:
                        panels[pid] = {
                            'id': pid,
                            'kind': m.group(2),
                            'x': float(m.group(3)),
                            'y': float(m.group(4)),
                            'z': float(m.group(5)),
                        }

        path.append({'x': cur_pos[0], 'y': cur_pos[1], 'z': cur_pos[2]})
        meta_parts = [diff.strip()] if diff.strip() else []
        if t.get('error_detail'):
            meta_parts.insert(0, f'ERROR: {t["error_detail"]}')
        snapshots.append(
            _snapshot(t.get('stop_reason', ''), t_frames, '\n'.join(meta_parts))
        )

    xs: list[float] = [p['x'] for p in path]
    ys: list[float] = [p['y'] for p in path]
    zs: list[float] = [p['z'] for p in path]
    for s in snapshots:
        for e in s['entities']:
            xs.append(e['x'])
            ys.append(e['y'])
        for pn in s['panels']:
            xs.append(pn['x'])
            ys.append(pn['y'])
        for pt in s['portals'].values():
            if pt is not None:
                xs.append(pt['x'])
                ys.append(pt['y'])

    pad = 96.0
    bounds = {
        'minX': (min(xs) if xs else 0.0) - pad,
        'maxX': (max(xs) if xs else 100.0) + pad,
        'minY': (min(ys) if ys else 0.0) - pad,
        'maxY': (max(ys) if ys else 100.0) + pad,
        'minZ': min(zs) if zs else 0.0,
        'maxZ': max(zs) if zs else 256.0,
    }
    return {
        'bounds': bounds,
        'path': path,
        'snapshots': snapshots,
        'frames': frame_uris,
    }


def _render_token_chart_svg(turns: list[dict[str, Any]]) -> str:
    """Build a stacked bar SVG of cached, uncached prompt, and thinking tokens."""
    if not turns:
        return ''
    w, h = 580.0, 175.0
    pad_l, pad_r, pad_t, pad_b = 46.0, 12.0, 14.0, 26.0
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b

    totals = [int(t.get('usage', {}).get('total_tokens', 0)) for t in turns]
    max_tok = max(1, max(totals))
    n = len(turns)
    step = plot_w / max(1, n)
    bar_w = max(4.0, min(22.0, step * 0.72))

    parts = [f'<svg class="chart-svg" viewBox="0 0 {int(w)} {int(h)}">']
    for frac in (0.25, 0.5, 0.75, 1.0):
        y = pad_t + plot_h * (1.0 - frac)
        lbl = f'{int(max_tok * frac / 1000)}k'
        parts.append(
            f'<line x1="{pad_l}" y1="{y:.1f}" x2="{w - pad_r}" y2="{y:.1f}" '
            'stroke="#1d2738" stroke-width="1"/>'
            f'<text x="{pad_l - 5}" y="{y + 3:.1f}" text-anchor="end" '
            f'fill="#7b8ba1" font-size="9.5" font-family="monospace">{lbl}</text>'
        )

    for i, t in enumerate(turns):
        u = t.get('usage', {})
        cached = int(u.get('cached_tokens', 0))
        prompt = int(u.get('prompt_tokens', 0))
        uncached = max(0, prompt - cached)
        think = int(u.get('thinking_tokens', 0))
        x = pad_l + i * step + (step - bar_w) * 0.5

        y_cur = pad_t + plot_h
        for val, col in (
            (cached, '#2a4d7a'),
            (uncached, '#58a6ff'),
            (think, '#c084fc'),
        ):
            bh = (val / max_tok) * plot_h
            if bh > 0.3:
                y_cur -= bh
                parts.append(
                    f'<rect x="{x:.1f}" y="{y_cur:.1f}" width="{bar_w:.1f}" '
                    f'height="{bh:.1f}" fill="{col}">'
                    f'<title>T{t["turn"]:02d}: total={totals[i]:,} '
                    f'(cached={cached:,}, new_in={uncached:,}, think={think:,})'
                    '</title></rect>'
                )
        if n <= 15 or i % 2 == 0 or i == n - 1:
            parts.append(
                f'<text x="{x + bar_w * 0.5:.1f}" y="{h - 8:.1f}" '
                'text-anchor="middle" fill="#8b9bb0" font-size="9" '
                f'font-family="monospace">{t["turn"]}</text>'
            )

    parts.append('</svg>')
    return '\n'.join(parts)


def _turn_milestones(t: dict[str, Any]) -> tuple[list[str], bool]:
    """Return compact milestone icons and whether the turn had key state changes."""
    icons: list[str] = []
    tr = t.get('trace', [])
    diff = t.get('state_diff', '') or ''
    stop = t.get('stop_reason', '')

    if stop == 'SOLVED':
        icons.append('✓')
    elif stop not in ('COMPLETED',):
        icons.append('×')
    if any(a.get('method') == 'shoot' for a in tr):
        icons.append('◎')
    if any(a.get('method') in ('grab', 'place', 'press') for a in tr):
        icons.append('■')
    if sum(1 for a in tr if a.get('method') == 'raycast') >= 4:
        icons.append('⌖')
    if any(a.get('method') in ('save', 'load', 'auto_rollback') for a in tr):
        icons.append('⤺')
    if any(ev.get('kind') == 'tool_call' for ev in t.get('sdk_events', [])):
        icons.append('⚙')

    is_key = bool(
        stop != 'COMPLETED'
        or 'portal.' in diff
        or 'active:' in diff
        or 'powered:' in diff
        or 'pressed:' in diff
        or 'open:' in diff
        or 'held:' in diff
        or '+ entity' in diff
    )
    return icons, is_key


def _render_trace_table(turn_num: int, trace: list[dict[str, Any]]) -> str:
    """Render an action trace table with consecutive raycast/look sweeps collapsed."""
    if not trace:
        return ''
    rows: list[str] = []
    i = 0
    sweep_idx = 0
    while i < len(trace):
        if trace[i].get('method') in _SWEEP_METHODS:
            j = i
            while j < len(trace) and trace[j].get('method') in _SWEEP_METHODS:
                j += 1
            if j - i >= 4:
                sweep_idx += 1
                chunk = trace[i:j]
                cnt = Counter(a.get('method', '') for a in chunk)
                ticks = sum(int(a.get('ticks', 0)) for a in chunk)
                summary = ', '.join(f'{k}×{v}' for k, v in cnt.most_common())
                sid = f'sw-{turn_num}-{sweep_idx}'
                rows.append(
                    f'<tr class="sweep" data-target="{sid}">'
                    f'<td colspan="3">▸ raycast sweep ({_esc(summary)}) '
                    f'— click to expand {len(chunk)} calls</td>'
                    f'<td>{ticks}</td><td>collapsed</td></tr>'
                )
                sub_rows = ''.join(
                    f'<tr><td>{_esc(a.get("method"))}</td>'
                    f'<td>{_esc(a.get("args"))}</td>'
                    f'<td>{"OK" if a.get("ok") else _esc(a.get("code"))}</td>'
                    f'<td>{a.get("ticks", 0)}</td>'
                    f'<td>{_esc(a.get("detail"))}</td></tr>'
                    for a in chunk
                )
                rows.append(
                    f'<tr id="{sid}" style="display:none"><td colspan="5">'
                    f'<table><tbody>{sub_rows}</tbody></table></td></tr>'
                )
                i = j
                continue

        a = trace[i]
        ok = bool(a.get('ok'))
        cls = '' if ok else ' class="fail"'
        ok_s = 'OK' if ok else _esc(a.get('code', 'FAIL'))
        rows.append(
            f'<tr{cls}><td>{_esc(a.get("method"))}</td>'
            f'<td>{_esc(a.get("args"))}</td>'
            f'<td>{ok_s}</td>'
            f'<td>{a.get("ticks", 0)}</td>'
            f'<td>{_esc(a.get("detail"))}</td></tr>'
        )
        i += 1

    return (
        '<table><thead><tr><th>Method</th><th>Args</th><th>Code</th>'
        '<th>Ticks</th><th>Detail</th></tr></thead><tbody>'
        + ''.join(rows)
        + '</tbody></table>'
    )


def _thinking_preview(thinking: str) -> str:
    """Return a clean one-line heading/preview of a turn's thinking block."""
    for line in thinking.splitlines():
        s = line.strip().strip('*# ').strip()
        if s:
            return s[:110] + ('…' if len(s) > 110 else '')
    return ''


def _render_sdk_events(events: list[dict[str, Any]]) -> str:
    """Render chronological AGY SDK brain events when tool calls occurred."""
    tool_calls = [ev for ev in events if ev.get('kind') == 'tool_call']
    if not tool_calls:
        return ''
    parts: list[str] = []
    for ev in events:
        kind = ev.get('kind', '')
        if kind == 'thought':
            txt = str(ev.get('text', '')).strip()
            if txt:
                prev = _esc(_thinking_preview(txt))
                parts.append(
                    f'<details><summary>Thought'
                    f'<span class="think-prev">{prev}</span></summary>'
                    f'<pre>{_esc(txt)}</pre></details>'
                )
        elif kind == 'tool_call':
            args_s = json.dumps(ev.get('args', {}), ensure_ascii=False, indent=2)
            parts.append(
                f'<details open><summary>Tool Call: {_esc(ev.get("name", ""))}'
                f'</summary><pre>{_esc(args_s)}</pre></details>'
            )
        elif kind == 'tool_result':
            err = ev.get('error') or ev.get('exception')
            badge = (
                '<span class="badge err">ERR</span>'
                if err
                else '<span class="badge ok">OK</span>'
            )
            body = err if err else ev.get('result', '')
            parts.append(
                f'<details><summary>Tool Result: {_esc(ev.get("name", ""))} '
                f'{badge}</summary><pre>{_esc(body)}</pre></details>'
            )
    names = ', '.join(str(tc.get('name', '?')) for tc in tool_calls)
    return (
        f'<details class="tool-box"><summary>SDK Tool Calls ({len(tool_calls)}): '
        f'<span class="think-prev">{_esc(names)}</span></summary>'
        + ''.join(parts)
        + '</details>'
    )


def render_html(
    traj_path: Path,
    *,
    frames_dir: Path | None = None,
    scratch_dir: Path | None = None,
    image_format: str = 'webp',
) -> str:
    """Render a JSONL trajectory file into a self-contained interactive HTML report."""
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

    frame_uris: list[str] = []
    turn_frames: list[list[tuple[str, int]]] = []
    for t in turns:
        refs: list[tuple[str, int]] = []
        for lbl, uri in _collect_turn_frames(t, frames_dir, image_format):
            fid = len(frame_uris)
            frame_uris.append(uri)
            refs.append((lbl, fid))
        turn_frames.append(refs)
    timeline = _build_timeline_data(header, turns, turn_frames, frame_uris)

    stop = summary.get('stop_reason', 'UNKNOWN')
    ledger = summary.get('ledger', {})
    tickrate = float(header.get('physics', {}).get('tickrate') or 60.0)
    tot_ticks = int(ledger.get('total_ticks', 0))
    tot_tokens = sum(int(t.get('usage', {}).get('total_tokens', 0)) for t in turns)
    prompt_tokens = sum(int(t.get('usage', {}).get('prompt_tokens', 0)) for t in turns)
    think_tokens = sum(int(t.get('usage', {}).get('thinking_tokens', 0)) for t in turns)
    cached_tokens = sum(int(t.get('usage', {}).get('cached_tokens', 0)) for t in turns)
    cache_pct = (100.0 * cached_tokens / prompt_tokens) if prompt_tokens else 0.0
    badge_cls = 'ok' if stop == 'SOLVED' else 'err'

    method_counts: Counter[str] = Counter()
    err_counts: Counter[str] = Counter()
    for t in turns:
        for a in t.get('trace', []):
            m = str(a.get('method', ''))
            method_counts[m] += 1
            if not a.get('ok'):
                err_counts[f'{m}:{a.get("code", "FAIL")}'] += 1

    action_pills = ''.join(
        f'<span class="pill">{_esc(m)} <strong>{c}</strong></span>'
        for m, c in method_counts.most_common()
    )
    err_pills = ''.join(
        f'<span class="pill err">{_esc(k)} <strong>×{c}</strong></span>'
        for k, c in err_counts.most_common()
    )

    rail_chips = ['<button class="tchip" data-turn="0">T00</button>']
    turn_cards: list[str] = []
    default_open_think = len(turns) <= 6

    for t, t_frames in zip(turns, turn_frames, strict=True):
        tnum = int(t.get('turn', 0))
        tstop = str(t.get('stop_reason', ''))
        tcls = (
            'ok'
            if tstop == 'SOLVED'
            else 'mid'
            if tstop == 'COMPLETED'
            else 'warn'
            if tstop == 'DIED_ROLLBACK'
            else 'err'
        )
        icons, is_key = _turn_milestones(t)
        icon_s = f'<span>{"".join(icons)}</span>' if icons else ''
        rail_chips.append(
            f'<button class="tchip {tcls}" data-turn="{tnum}" '
            f'title="Turn {tnum:02d}: {_esc(tstop)}">T{tnum:02d}{icon_s}</button>'
        )

        usage = t.get('usage', {})
        t_led = t.get('ledger', {})
        err_line = ''
        if t.get('error_detail'):
            ln = f' (line {t["stopped_at_line"]})' if t.get('stopped_at_line') else ''
            err_line = (
                f'<div class="err-banner">{_esc(tstop)}{ln}: '
                f'{_esc(t["error_detail"])}</div>'
            )

        trace_tbl = _render_trace_table(tnum, t.get('trace', []))
        frames_html = ''
        if t_frames:
            items = ''.join(
                f'<div class="frame" data-fid="{fid}" '
                f'data-cap="T{tnum:02d} · {_esc(lbl)}">'
                f'<img data-fid="{fid}" alt="{_esc(lbl)}" loading="lazy"/>'
                f'<div class="cap">{_esc(lbl)}</div></div>'
                for lbl, fid in t_frames
            )
            frames_html = f'<div class="frames-grid">{items}</div>'

        prompt_text = t.get('prompt_text', '') or ''
        prompt_block = ''
        if prompt_text:
            prompt_block = (
                f'<details class="prompt-box"><summary>'
                f'Prompt Sent to Model ({len(prompt_text):,} chars)</summary>'
                f'<pre>{_esc(prompt_text)}</pre></details>'
            )

        sdk_events = t.get('sdk_events', []) or []
        tools_block = _render_sdk_events(sdk_events)
        has_tools = (
            '1' if any(ev.get('kind') == 'tool_call' for ev in sdk_events) else '0'
        )

        thinking = t.get('thinking', '') or ''
        thinking_block = ''
        if thinking:
            prev = _esc(_thinking_preview(thinking))
            open_attr = ' open' if default_open_think else ''
            thinking_block = (
                f'<details class="think-box"{open_attr}><summary>'
                f'Thinking ({int(usage.get("thinking_tokens", 0)):,} tok)'
                f'<span class="think-prev">{prev}</span></summary>'
                f'<pre>{_esc(thinking)}</pre></details>'
            )

        stdout_block = (
            '<details><summary>Stdout</summary>'
            f'<pre>{_esc(t.get("stdout", ""))}</pre></details>'
            if t.get('stdout')
            else ''
        )
        diff_block = (
            '<details open><summary>State Diff</summary>'
            f'<pre>{_esc(t.get("state_diff", ""))}</pre></details>'
            if t.get('state_diff')
            else ''
        )
        code_block = (
            '<details open><summary>bendycode</summary>'
            f'<pre>{_esc(t.get("code", ""))}</pre></details>'
        )

        has_err = '1' if tstop not in ('COMPLETED', 'SOLVED') else '0'
        key_flag = '1' if is_key else '0'
        turn_cards.append(
            f'<div class="card" id="turn-{tnum}" data-turn="{tnum}" '
            f'data-err="{has_err}" data-key="{key_flag}" data-tools="{has_tools}">'
            f'<div class="card-hdr">'
            f'<div><strong>Turn {tnum:02d}</strong> '
            f'<span class="badge {tcls}">{_esc(tstop)}</span></div>'
            f'<div class="meta">acts={len(t.get("trace", []))} '
            f'(cum={t_led.get("total_actions", 0)}) · '
            f'ticks={t_led.get("total_ticks", 0)} · '
            f'rollbacks={t_led.get("rollbacks_used", 0)} · '
            f'tokens={int(usage.get("total_tokens", 0)):,} '
            f'(think={int(usage.get("thinking_tokens", 0)):,}, '
            f'cached={int(usage.get("cached_tokens", 0)):,})</div></div>'
            f'{err_line}{prompt_block}{tools_block}{thinking_block}{code_block}'
            f'{trace_tbl}{stdout_block}{diff_block}{frames_html}</div>'
        )

    sys_prompt = header.get('system_prompt', '') or ''
    sys_prompt_html = (
        '<div class="panel" style="margin-bottom:14px">'
        f'<details><summary>System Prompt ({len(sys_prompt):,} chars)</summary>'
        f'<pre>{_esc(sys_prompt)}</pre></details></div>'
        if sys_prompt
        else ''
    )

    scratch_html = ''
    if scratch_dir is not None and scratch_dir.is_dir():
        notes = []
        for p in sorted(scratch_dir.glob('*')):
            if p.is_file():
                body = p.read_text(encoding='utf-8', errors='replace')
                notes.append(f'<strong>{_esc(p.name)}</strong><pre>{_esc(body)}</pre>')
        if notes:
            scratch_html = (
                '<div class="panel" style="margin-bottom:14px">'
                '<h3>Agent Scratchpad</h3>' + ''.join(notes) + '</div>'
            )

    token_chart = _render_token_chart_svg(turns)
    data_json = json.dumps(timeline, separators=(',', ':')).replace('</', '<\\/')

    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<title>TestChamber: {_esc(header.get("map_name", ""))}</title>'
        f'<style>{_CSS}</style></head><body><div class="wrap">'
        f'<h1>TestChamber Trajectory <span class="badge {badge_cls}">'
        f'{_esc(stop)}</span></h1>'
        f'<div class="sub">map={_esc(header.get("map_name", ""))} · '
        f'obs_mode={_esc(header.get("obs_mode", ""))} · '
        f'max_turns={header.get("max_turns", "")} · '
        f'max_rollbacks={header.get("max_rollbacks", "")} · '
        f'source={_esc(traj_path.name)}</div>'
        '<div class="kpis">'
        f'<div class="kpi"><div class="k">Turns</div>'
        f'<div class="v">{summary.get("turns", len(turns))}</div>'
        f'<div class="s">cap {header.get("max_turns", "?")}</div></div>'
        f'<div class="kpi"><div class="k">Actions</div>'
        f'<div class="v">{ledger.get("total_actions", 0):,}</div>'
        f'<div class="s">{sum(len(f) for f in turn_frames)} frames</div></div>'
        f'<div class="kpi"><div class="k">Engine Ticks</div>'
        f'<div class="v">{tot_ticks:,}</div>'
        f'<div class="s">~{tot_ticks / tickrate:.1f}s in-game</div></div>'
        f'<div class="kpi"><div class="k">Rollbacks</div>'
        f'<div class="v">{ledger.get("rollbacks_used", 0)}</div>'
        f'<div class="s">budget {ledger.get("max_rollbacks", "?")}</div></div>'
        f'<div class="kpi"><div class="k">Total Tokens</div>'
        f'<div class="v">{tot_tokens:,}</div>'
        f'<div class="s">{cache_pct:.1f}% prompt cached</div></div>'
        f'<div class="kpi"><div class="k">Thinking Tokens</div>'
        f'<div class="v">{think_tokens:,}</div>'
        f'<div class="s">{(100.0 * think_tokens / max(1, tot_tokens)):.1f}% of total'
        '</div></div>'
        '</div>'
        f'<div class="pills">{action_pills}{err_pills}</div>'
        '<div class="rail-wrap">'
        '<h3>Timeline Rail (click to scrub · ←/→ or j/k to step · ◎ portal · '
        '■ manip · ⌖ raycast sweep · ⤺ save/load · ⚙ tool call · × error)</h3>'
        f'<div class="rail">{"".join(rail_chips)}</div></div>'
        '<div class="dash">'
        '<div class="panel">'
        '<h3>Interactive Spatial Map (Z-Elevation Path · Live Portals · Entities)</h3>'
        '<div class="scrub-bar">'
        '<button class="btn" id="play-btn">Play</button>'
        f'<input id="turn-slider" type="range" min="0" max="{len(turns)}" '
        f'value="{len(turns)}"/>'
        '<span class="meta" id="turn-label"></span></div>'
        '<svg id="map-svg" class="map-svg" viewBox="0 0 620 460"></svg>'
        '<div class="legend">'
        '<span><i class="dot" style="background:#f59e0b"></i>low Z</span>'
        '<span><i class="dot" style="background:#38bdf8"></i>high Z</span>'
        '<span><i class="dot" style="background:#f0c674"></i>cube</span>'
        '<span><i class="dot" style="background:#3fb950"></i>button</span>'
        '<span><i class="dot" style="background:#ff7b72"></i>laser</span>'
        '<span><i class="dot" style="background:#c084fc"></i>catcher</span>'
        '<span><i class="dot" style="background:#39d0d8"></i>fizzler</span>'
        '<span><i class="dot" style="background:#38a6ff"></i>Pb</span>'
        '<span><i class="dot" style="background:#ff8c38"></i>Po</span>'
        '<span><i class="dot" style="background:#d0dae6"></i>panel</span>'
        '</div></div>'
        '<div class="panel">'
        '<h3>Token &amp; Thinking Curve per Turn</h3>'
        f'{token_chart}'
        '<div class="legend" style="margin-bottom:12px">'
        '<span><i class="dot" style="background:#2a4d7a"></i>cached prompt</span>'
        '<span><i class="dot" style="background:#58a6ff"></i>new input</span>'
        '<span><i class="dot" style="background:#c084fc"></i>thinking</span></div>'
        '<h3>Selected Turn View &amp; Diff</h3>'
        '<div id="stage-frames" class="stage-frames"></div>'
        '<div id="stage-meta" class="stage-meta"></div>'
        '</div></div>'
        f'{sys_prompt_html}{scratch_html}'
        '<div class="toolbar">'
        '<button class="btn on" data-filter="all">All Turns</button>'
        '<button class="btn" data-filter="key">Key State Changes</button>'
        '<button class="btn" data-filter="err">Errors Only</button>'
        '<button class="btn" data-filter="tools">Tool Calls</button>'
        '<button class="btn" id="toggle-think">Expand All Thinking</button>'
        '<button class="btn" id="toggle-prompts">Expand All Prompts</button>'
        '</div>' + '\n'.join(turn_cards) + '</div>'
        '<div id="lightbox" class="lightbox">'
        '<img id="lb-img" alt="zoomed frame"/><div id="lb-cap" class="lb-cap"></div>'
        '</div>'
        f'<script>window.__TC_DATA__={data_json};</script>'
        f'<script>{_JS}</script></body></html>\n'
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entry point to render a .trajectory file to interactive HTML."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trajectory', type=Path, help='input JSONL .trajectory file')
    parser.add_argument('-o', '--output', type=Path, default=None, help='output .html')
    parser.add_argument('--frames-dir', type=Path, default=None, help='frames dir')
    parser.add_argument('--scratch-dir', type=Path, default=None, help='scratch dir')
    parser.add_argument(
        '--format',
        choices=('webp', 'png'),
        default='webp',
        help='embedded screenshot encoding (default: webp for compact HTML)',
    )
    args = parser.parse_args(argv)

    out_path = args.output or args.trajectory.with_suffix('.trajectory.html')
    html_text = render_html(
        args.trajectory,
        frames_dir=args.frames_dir,
        scratch_dir=args.scratch_dir,
        image_format=args.format,
    )
    out_path.write_text(html_text, encoding='utf-8')
    print(f'Wrote {out_path} ({len(html_text):,} bytes)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
