"""Concise textual formatters for WorldSnapshot summaries and obs_ckpt targets."""

from collections.abc import Iterable
from typing import Any

import numpy as np

from .diff import semantic_diff
from .world import Beam
from .world import Bridge
from .world import Entity
from .world import EntityCollection
from .world import Funnel
from .world import Panel
from .world import PanelCollection
from .world import Portal
from .world import WorldSnapshot


def fmt_vec(v: np.ndarray) -> str:
    """Format a 3D vector concisely."""
    return f'({v[0]:.1f},{v[1]:.1f},{v[2]:.1f})'


def format_entity(snap: WorldSnapshot, ent: Entity) -> str:
    """Format an entity using its freshest live state from snap if available."""
    live = snap.entities.get(ent.mark, ent)
    tag = f' "{live.name}"' if live.name else ''
    return (
        f'[{live.mark}] {live.cls}{tag} pos={fmt_vec(live.pos)} '
        f'vis={live.visible} seen={live.seen} state={live.state}'
    )


def format_panel(snap: WorldSnapshot, panel: Panel) -> str:
    """Format a panel using its freshest live state from snap if available."""
    live = snap.panels.get(panel.id, panel)
    return (
        f'S{live.id} {live.kind} center={fmt_vec(live.center)} '
        f'n={fmt_vec(live.normal)} vis={live.visible} seen={live.seen}'
    )


def format_beam(snap: WorldSnapshot, beam: Beam) -> str:
    """Format a beam using its freshest live state from snap if available."""
    live = next(
        (
            b
            for b in snap.beams
            if b.emitter_mark == beam.emitter_mark and b.segment == beam.segment
        ),
        beam,
    )
    src = f' src={live.source}' if live.segment > 0 else ''
    return (
        f'beam[{live.emitter_mark}]{src} origin={fmt_vec(live.origin)} '
        f'fwd={fmt_vec(live.forward)} end={fmt_vec(live.endpoint)} '
        f'len={live.length:.1f}u vis={live.visible}'
    )


def format_funnel(snap: WorldSnapshot, funnel: Funnel) -> str:
    """Format an excursion funnel segment using its freshest live state."""
    live = next(
        (
            f
            for f in snap.funnels
            if f.emitter_mark == funnel.emitter_mark and f.segment == funnel.segment
        ),
        funnel,
    )
    return (
        f'funnel[{live.emitter_mark}.{live.segment}] src={live.source} '
        f'origin={fmt_vec(live.origin)} end={fmt_vec(live.endpoint)} '
        f'speed={live.speed:.0f} len={live.length:.1f}u vis={live.visible}'
    )


def format_bridge(snap: WorldSnapshot, bridge: Bridge) -> str:
    """Format a hard light bridge quad using its freshest live state."""
    live = next(
        (
            br
            for br in snap.bridges
            if br.emitter_mark == bridge.emitter_mark and br.segment == bridge.segment
        ),
        bridge,
    )
    return (
        f'bridge[{live.emitter_mark}.{live.segment}] {live.kind} '
        f'src={live.source} center={fmt_vec(live.center)} '
        f'n={fmt_vec(live.normal)} vis={live.visible}'
    )


def format_portals(snap: WorldSnapshot) -> str:
    """Format blue and orange portal slots."""
    parts = []
    for color in ('blue', 'orange'):
        p = snap.portals[color]
        if not p.active:
            parts.append(f'portal.{color}: inactive')
        else:
            parts.append(
                f'portal.{color}: center={fmt_vec(p.center)} '
                f'n={fmt_vec(p.normal)} linked={p.linked} '
                f'M={"yes" if p.M is not None else "no"}'
            )
    return '\n'.join(parts)


def format_pose_line(snap: WorldSnapshot) -> str:
    """Build a 1-line player pose/status header for checkpoints and summaries."""
    me = snap.me
    extra = ''
    if me.in_funnel:
        extra += ' in_funnel=True'
    if me.paint_power is not None:
        extra += f' paint={me.paint_power}'
    if not me.on_ground:
        extra += ' on_ground=False'
    return (
        f'tick={snap.tick} pos={fmt_vec(me.pos)} eye={fmt_vec(me.eye_pos)} '
        f'yaw={me.yaw:.1f} pitch={me.pitch:.1f} health={me.health} '
        f'held={me.held_mark}{extra}'
    )


def format_scene_summary(snap: WorldSnapshot) -> str:
    """Build a full textual summary for episode init and obs_ckpt('full')."""
    lines = [format_pose_line(snap)]
    if snap.entities:
        lines.append('entities:')
        for ent in snap.entities:
            lines.append('  ' + format_entity(snap, ent))
    else:
        lines.append('entities: none')
    if snap.panels:
        vis_cnt = sum(1 for p in snap.panels if p.visible)
        lines.append(f'panels ({vis_cnt}/{len(snap.panels)} visible):')
        for panel in snap.panels:
            lines.append('  ' + format_panel(snap, panel))
    else:
        lines.append('panels: none')
    lines.append(format_portals(snap))
    if snap.beams:
        lines.append('\n'.join(format_beam(snap, b) for b in snap.beams))
    if snap.funnels:
        lines.append('\n'.join(format_funnel(snap, f) for f in snap.funnels))
    if snap.bridges:
        lines.append('\n'.join(format_bridge(snap, br) for br in snap.bridges))
    return '\n'.join(lines)


def format_ckpt_thing(
    snap: WorldSnapshot,
    last_diff_snap: WorldSnapshot | None,
    thing: Any,
) -> tuple[str, bool]:
    """Format an obs_ckpt target, returning (text, consumed_diff)."""
    if thing is None:
        pose = format_pose_line(snap)
        diff = semantic_diff(last_diff_snap, snap)
        if diff and diff != '(no state change)':
            return f'{pose}\n{diff}', True
        return pose, True
    if isinstance(thing, str):
        key = thing.strip().lower()
        if key == 'full':
            return format_scene_summary(snap), False
        if key == 'diff':
            return semantic_diff(last_diff_snap, snap), True
        if key == 'portals':
            return format_portals(snap), False
        if key == 'beams':
            return (
                '\n'.join(format_beam(snap, b) for b in snap.beams)
                if snap.beams
                else 'beams: none'
            ), False
        if key == 'funnels':
            return (
                '\n'.join(format_funnel(snap, f) for f in snap.funnels)
                if snap.funnels
                else 'funnels: none'
            ), False
        if key == 'bridges':
            return (
                '\n'.join(format_bridge(snap, br) for br in snap.bridges)
                if snap.bridges
                else 'bridges: none'
            ), False
        return thing, False
    if isinstance(thing, Entity):
        return format_entity(snap, thing), False
    if isinstance(thing, Panel):
        return format_panel(snap, thing), False
    if isinstance(thing, Beam):
        return format_beam(snap, thing), False
    if isinstance(thing, Funnel):
        return format_funnel(snap, thing), False
    if isinstance(thing, Bridge):
        return format_bridge(snap, thing), False
    if isinstance(thing, Portal):
        return (
            f'portal active={thing.active} linked={thing.linked} '
            f'center={fmt_vec(thing.center)} n={fmt_vec(thing.normal)}'
        ), False
    if isinstance(thing, (EntityCollection, PanelCollection)) or (
        isinstance(thing, Iterable)
        and not isinstance(thing, (bytes, bytearray, np.ndarray))
    ):
        parts: list[str] = []
        consumed = False
        cur_diff = last_diff_snap
        for item in thing:
            txt, used = format_ckpt_thing(snap, cur_diff, item)
            parts.append(txt)
            if used:
                consumed = True
                cur_diff = snap
        return '\n'.join(parts), consumed
    return str(thing), False
