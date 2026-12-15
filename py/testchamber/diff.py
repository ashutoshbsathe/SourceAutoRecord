"""Semantic state-diff generator between two immutable WorldSnapshots."""

from typing import Any

import numpy as np

from .world import WorldSnapshot
from .world import _state_val_eq


def _fmt_xyz(vec: np.ndarray) -> str:
    return f'({vec[0]:.0f},{vec[1]:.0f},{vec[2]:.0f})'


def _fmt_state_val(v: Any) -> str:
    if isinstance(v, np.ndarray) and v.shape == (3,):
        return _fmt_xyz(v)
    return str(v)


def _field_key(
    emitter_mark: int, segment: int, anchor: np.ndarray
) -> tuple[int, int, int, int, int]:
    if emitter_mark > 0:
        return (emitter_mark, segment, 0, 0, 0)
    qx, qy, qz = (int(round(float(v) / 8.0)) for v in anchor)
    return (0, segment, qx, qy, qz)


def _field_label(emitter_mark: int, segment: int, source: str) -> str:
    if segment == 0 and source == 'emitter':
        return str(emitter_mark)
    return f'{emitter_mark}.{segment}({source})'


def semantic_diff(before: WorldSnapshot | None, after: WorldSnapshot) -> str:
    """Produce a compact human-readable diff between two WorldSnapshots."""
    if before is None:
        return (
            f'initial tick={after.tick} pos={_fmt_xyz(after.me.pos)} '
            f'entities={len(after.entities)} panels={len(after.panels)}'
        )

    lines: list[str] = []
    p_move = float(np.linalg.norm(after.me.pos - before.me.pos))
    if p_move > 4.0:
        lines.append(
            f'player moved {_fmt_xyz(before.me.pos)} -> {_fmt_xyz(after.me.pos)} '
            f'({p_move:.0f}u)'
        )
    if before.me.held_mark != after.me.held_mark:
        lines.append(f'held: {before.me.held_mark} -> {after.me.held_mark}')
    if before.me.health != after.me.health:
        lines.append(f'health: {before.me.health} -> {after.me.health}')
    if before.me.in_funnel != after.me.in_funnel:
        lines.append(f'in_funnel: {before.me.in_funnel} -> {after.me.in_funnel}')
    if before.me.paint_power != after.me.paint_power:
        lines.append(f'paint_power: {before.me.paint_power} -> {after.me.paint_power}')
    if before.me.on_ground != after.me.on_ground:
        lines.append(f'on_ground: {before.me.on_ground} -> {after.me.on_ground}')

    before_marks = {e.mark: e for e in before.entities}
    after_marks = {e.mark: e for e in after.entities}

    for mark in sorted(after_marks.keys() - before_marks.keys()):
        e = after_marks[mark]
        tag = f' "{e.name}"' if e.name else ''
        lines.append(f'+ entity [{mark}] {e.cls}{tag} @{_fmt_xyz(e.pos)} {e.state}')

    for mark in sorted(before_marks.keys() - after_marks.keys()):
        e = before_marks[mark]
        lines.append(f'- entity [{mark}] {e.cls}')

    for mark in sorted(before_marks.keys() & after_marks.keys()):
        b, a = before_marks[mark], after_marks[mark]
        changed = {
            k: (b.state.get(k), a.state.get(k))
            for k in sorted(set(b.state) | set(a.state))
            if not _state_val_eq(b.state.get(k), a.state.get(k))
        }
        if changed:
            changes = ', '.join(
                f'{k}: {_fmt_state_val(ov)}->{_fmt_state_val(nv)}'
                for k, (ov, nv) in changed.items()
            )
            lines.append(f'~ [{mark}] {a.cls}: {changes}')
        delta = float(np.linalg.norm(a.pos - b.pos))
        if delta > 8.0:
            lines.append(
                f'~ [{mark}] {a.cls} moved {_fmt_xyz(b.pos)} -> {_fmt_xyz(a.pos)}'
            )
        if not b.seen and a.seen:
            lines.append(f'~ [{mark}] {a.cls} newly seen')

    for p in after.panels:
        if p.seen and (before.panels.get(p.id) is None or not before.panels[p.id].seen):
            lines.append(
                f'+ panel S{p.id} {p.kind} center={_fmt_xyz(p.center)} '
                f'n=({p.normal[0]:.1f},{p.normal[1]:.1f},{p.normal[2]:.1f})'
            )

    for color in ('blue', 'orange'):
        bp = before.portals[color]
        ap = after.portals[color]
        if bp.active != ap.active or bp.linked != ap.linked:
            lines.append(
                f'portal.{color}: active={ap.active} linked={ap.linked} '
                f'@{_fmt_xyz(ap.center)}'
            )
        elif ap.active and float(np.linalg.norm(ap.center - bp.center)) > 4.0:
            lines.append(
                f'portal.{color} moved {_fmt_xyz(bp.center)} -> {_fmt_xyz(ap.center)}'
            )

    b_beams = {_field_key(b.emitter_mark, b.segment, b.origin): b for b in before.beams}
    a_beams = {_field_key(b.emitter_mark, b.segment, b.origin): b for b in after.beams}
    for key in sorted(a_beams.keys() - b_beams.keys()):
        b = a_beams[key]
        lbl = _field_label(b.emitter_mark, b.segment, b.source)
        lines.append(f'+ beam[{lbl}] -> {_fmt_xyz(b.endpoint)} ({b.length:.0f}u)')
    for key in sorted(b_beams.keys() - a_beams.keys()):
        b = b_beams[key]
        lbl = _field_label(b.emitter_mark, b.segment, b.source)
        lines.append(f'- beam[{lbl}]')
    for key in sorted(b_beams.keys() & a_beams.keys()):
        bb, ab = b_beams[key], a_beams[key]
        if float(np.linalg.norm(ab.endpoint - bb.endpoint)) > 8.0:
            lbl = _field_label(ab.emitter_mark, ab.segment, ab.source)
            lines.append(
                f'~ beam[{lbl}] endpoint {_fmt_xyz(bb.endpoint)} -> '
                f'{_fmt_xyz(ab.endpoint)}'
            )

    b_funnels = {
        _field_key(f.emitter_mark, f.segment, f.origin): f for f in before.funnels
    }
    a_funnels = {
        _field_key(f.emitter_mark, f.segment, f.origin): f for f in after.funnels
    }
    for key in sorted(a_funnels.keys() - b_funnels.keys()):
        f = a_funnels[key]
        lbl = _field_label(f.emitter_mark, f.segment, f.source)
        lines.append(
            f'+ funnel[{lbl}] speed={f.speed:.0f} -> '
            f'{_fmt_xyz(f.endpoint)} ({f.length:.0f}u)'
        )
    for key in sorted(b_funnels.keys() - a_funnels.keys()):
        f = b_funnels[key]
        lbl = _field_label(f.emitter_mark, f.segment, f.source)
        lines.append(f'- funnel[{lbl}]')
    for key in sorted(b_funnels.keys() & a_funnels.keys()):
        bf, af = b_funnels[key], a_funnels[key]
        lbl = _field_label(af.emitter_mark, af.segment, af.source)
        if bf.reversed != af.reversed or abs(af.speed - bf.speed) > 1.0:
            lines.append(f'~ funnel[{lbl}] speed {bf.speed:.0f} -> {af.speed:.0f}')
        if float(np.linalg.norm(af.endpoint - bf.endpoint)) > 8.0:
            lines.append(
                f'~ funnel[{lbl}] endpoint {_fmt_xyz(bf.endpoint)} -> '
                f'{_fmt_xyz(af.endpoint)}'
            )

    b_bridges = {
        _field_key(br.emitter_mark, br.segment, br.center): br for br in before.bridges
    }
    a_bridges = {
        _field_key(br.emitter_mark, br.segment, br.center): br for br in after.bridges
    }
    for key in sorted(a_bridges.keys() - b_bridges.keys()):
        br = a_bridges[key]
        lbl = _field_label(br.emitter_mark, br.segment, br.source)
        lines.append(f'+ bridge[{lbl}] {br.kind} @{_fmt_xyz(br.center)}')
    for key in sorted(b_bridges.keys() - a_bridges.keys()):
        br = b_bridges[key]
        lbl = _field_label(br.emitter_mark, br.segment, br.source)
        lines.append(f'- bridge[{lbl}]')
    for key in sorted(b_bridges.keys() & a_bridges.keys()):
        bbr, abr = b_bridges[key], a_bridges[key]
        if float(np.linalg.norm(abr.center - bbr.center)) > 8.0:
            lbl = _field_label(abr.emitter_mark, abr.segment, abr.source)
            lines.append(
                f'~ bridge[{lbl}] center {_fmt_xyz(bbr.center)} -> '
                f'{_fmt_xyz(abr.center)}'
            )

    if not before.solved and after.solved:
        lines.append('SOLVED!')

    return '\n'.join(lines) if lines else '(no state change)'
