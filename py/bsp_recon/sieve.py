"""Fast in-memory BSP recon sieve for curating clean single-player PeTI maps.

Usage:
    # 1. Scan downloaded .bsp files in parallel -> compact recon.jsonl (~1 KB/map)
    uv run python py/bsp_recon/sieve.py scan artifacts/workshop/bsps \
        --catalog artifacts/workshop/catalog.jsonl \
        --out artifacts/workshop/recon.jsonl

    # 2. Print candidate shortlists (Easy, No Elements, Medium, Hard-Tricky, Hard-Large)
    uv run python py/bsp_recon/sieve.py report artifacts/workshop/recon.jsonl
"""

import argparse
import collections
import json
import os
import re
import struct
import sys
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures import as_completed
from pathlib import Path
from typing import Any

# Lumps read raw by src/Features/Harness/BspFilePanelSource.cpp.
_PANEL_LUMPS = (0, 1, 2, 3, 6, 7, 12, 13, 14, 43, 44)

_AIRLOCK_WORLD_PORTALS = frozenset(
    {
        '@entrance_portal_chamber_side',
        '@entrance_portal_elevator_side',
        '@exit_portal_chamber_side',
        '@exit_portal_elevator_side',
    }
)

_SCAFFOLD_FIZZLER_SUFFIXES = ('-fizz', '-fizz_invis', '-dn_fizz', '-lift_fizzler')

_BENIGN_NUT_EXACT = frozenset(
    {
        'scripts/vscripts/bee_map_info.nut',
        'scripts/vscripts/bee2/auto_run.nut',
        'scripts/vscripts/bee2/change_models.nut',
        'scripts/vscripts/bee2/cube_setmodel.nut',
        'scripts/vscripts/bee2/enlarge_portal_button.nut',
        'scripts/vscripts/bee2/mon_camera.nut',
        'scripts/vscripts/bee2/mon_camera_args.nut',
        'scripts/vscripts/bee2/mon_las_spark.nut',
        'scripts/vscripts/bee2/p1_camera.nut',
        'scripts/vscripts/bee2/ref_cube_laser.nut',
        'scripts/vscripts/bee2/timer_sound.nut',
        'scripts/vscripts/bee2/video_splitter_rand.nut',
        'scripts/vscripts/bee2/video_splitter_specific.nut',
        'scripts/vscripts/videos/video_splitter.nut',
    }
)
_BENIGN_NUT_PREFIXES = (
    'scripts/vscripts/bee2/piston/',
    'scripts/vscripts/choreo/',
    'scripts/vscripts/transitions/',
)

_UNSUPPORTED_CLASSES = frozenset(
    {
        'prop_combine_ball',
        'point_energy_ball_launcher',
        'prop_exploding_futbol',
    }
)

_FLOOR_BTN_CLASSES = frozenset(
    {
        'prop_floor_button',
        'prop_floor_cube_button',
        'prop_floor_ball_button',
        'prop_under_floor_button',
    }
)

_NON_PORTAL_MAT_PREFIXES = (
    'tools/',
    'glass/',
    'plastic/plasticwall',
    'metal/grate',
    'metal/metalgrate',
    'effects/',
    'nature/',
    'skybox/',
    'lights/',
    'dev/',
    'concrete/observation',
    'anim_wp/',
    'signage/',
    'bee2/fizz_sides',
    'bee2/squarebeams',
)

_PIST_RE = re.compile(r'pist\d+$')
_CUBEMAP_PREFIX_RE = re.compile(r'^maps/[^/]+/')


def _normalize_mat(mat: str) -> str:
    return _CUBEMAP_PREFIX_RE.sub('', mat.lower().replace('\\', '/'))


def _is_benign_nut(name: str) -> bool:
    low = name.lower().replace('\\', '/')
    return low in _BENIGN_NUT_EXACT or low.startswith(_BENIGN_NUT_PREFIXES)


def _is_leaf_mover_name(name: str) -> bool:
    if not name:
        return False
    if any(
        tok in name
        for tok in ('elevator_door', 'lift_door', 'lower_clip', 'collision_stairs')
    ):
        return False
    return (
        name.endswith('lift_platform')
        or name.endswith('track_lift_movelinear')
        or bool(_PIST_RE.search(name))
    )


def has_compressed_panel_lumps(bsp_path: Path) -> tuple[int, bool]:
    """Read BSP header and return (version, has_compressed_panel_lumps)."""
    with bsp_path.open('rb') as fh:
        hdr = fh.read(8 + 64 * 16)
    if len(hdr) < 8 + 64 * 16 or hdr[:4] != b'VBSP':
        return 0, True
    version = struct.unpack_from('<i', hdr, 4)[0]
    for idx in _PANEL_LUMPS:
        _, _, _, fourcc = struct.unpack_from('<4i', hdr, 8 + idx * 16)
        if fourcc != 0:
            return version, True
    return version, False


def _parse_origin(raw: str) -> tuple[float, float, float] | None:
    parts = raw.split()
    if len(parts) != 3:
        return None
    try:
        return float(parts[0]), float(parts[1]), float(parts[2])
    except ValueError:
        return None


def analyze_bsp(bsp_path: Path) -> dict[str, Any]:
    """Extract compact PeTI compatibility, element, and complexity stats in memory."""
    from srctools.bsp import BSP
    from srctools.bsp import SurfFlags

    map_id = bsp_path.stem
    version, compressed = has_compressed_panel_lumps(bsp_path)
    if version == 0:
        return {
            'id': map_id,
            'path': str(bsp_path),
            'parse_ok': False,
            'error': 'bad_hdr',
        }

    try:
        bsp = BSP(str(bsp_path))
        ents = list(bsp.ents.entities)
    except Exception as exc:  # noqa: BLE001
        return {
            'id': map_id,
            'path': str(bsp_path),
            'parse_ok': False,
            'error': str(exc),
        }

    cls_counts: collections.Counter[str] = collections.Counter()
    fizzler_names: set[str] = set()
    sprayer_names: set[str] = set()
    unsupported: collections.Counter[str] = collections.Counter()
    coords: list[tuple[float, float, float]] = []

    entrance_doors = exit_doors = exit_airlock_doors = end_relays = 0
    non_airlock_portals = movers = max_and_arity = io_edges = 0
    has_portalgun = False

    for ent in ents:
        cls = ent['classname']
        name = ent['targetname']
        cls_counts[cls] += 1
        io_edges += len(ent.outputs)

        if cls == 'prop_testchamber_door':
            if name == '@entrance_door':
                entrance_doors += 1
            elif name == '@exit_door':
                exit_doors += 1
            elif name == '@exit_airlock_door':
                exit_airlock_doors += 1
        elif cls == 'logic_relay' and name == '@relay_pti_level_end':
            end_relays += 1
        elif cls == 'linked_portal_door' and name not in _AIRLOCK_WORLD_PORTALS:
            non_airlock_portals += 1
        elif cls in ('weapon_portalgun', 'upgrade_portalgun'):
            has_portalgun = True
        elif cls == 'trigger_portal_cleanser':
            if name != '@exit_elevator_cleanser' and not name.endswith(
                _SCAFFOLD_FIZZLER_SUFFIXES
            ):
                fizzler_names.add(name or f'_anon_{len(fizzler_names)}')
        elif cls == 'info_paint_sprayer':
            if 'pre_paint_sprayer' not in name:
                sprayer_names.add(name or f'_anon_{len(sprayer_names)}')
        elif cls == 'func_movelinear' and _is_leaf_mover_name(name):
            movers += 1
        elif cls == 'math_counter':
            try:
                max_and_arity = max(max_and_arity, int(float(ent['max'] or 0)))
            except ValueError:
                pass
        elif cls in _UNSUPPORTED_CLASSES:
            unsupported[cls] += 1

        if (
            cls
            in (
                'prop_weighted_cube',
                'prop_monster_box',
                'prop_button',
                'env_portal_laser',
                'point_laser_target',
                'prop_tractor_beam',
                'prop_wall_projector',
                'trigger_catapult',
                'npc_portal_turret_floor',
            )
            or cls in _FLOOR_BTN_CLASSES
        ):
            pt = _parse_origin(ent['origin'])
            if pt is not None:
                coords.append(pt)

    try:
        nut_files = sorted(
            n for n in bsp.pakfile.namelist() if n.lower().endswith('.nut')
        )
    except Exception:  # noqa: BLE001
        nut_files = []
    custom_nuts = [n for n in nut_files if not _is_benign_nut(n)]
    has_inject_nut = any('vscripts/inject/' in n.lower() for n in nut_files)

    white_faces = other_portal_faces = 0
    try:
        for face in bsp.faces:
            ti = face.texinfo
            if ti.flags & SurfFlags.NOPORTAL:
                continue
            mat = _normalize_mat(ti.mat)
            if 'white' in mat and 'tile' in mat:
                white_faces += 1
            elif not mat.startswith(_NON_PORTAL_MAT_PREFIXES):
                other_portal_faces += 1
    except Exception:  # noqa: BLE001
        pass

    elems = {
        'cubes': cls_counts['prop_weighted_cube'] + cls_counts['prop_monster_box'],
        'floor_buttons': sum(cls_counts[c] for c in _FLOOR_BTN_CLASSES),
        'pedestal_buttons': cls_counts['prop_button'],
        'lasers': cls_counts['env_portal_laser'],
        'catchers': cls_counts['point_laser_target'],
        'fizzlers': len(fizzler_names),
        'funnels': cls_counts['prop_tractor_beam'],
        'bridges': cls_counts['prop_wall_projector'],
        'faith_plates': cls_counts['trigger_catapult'],
        'turrets': cls_counts['npc_portal_turret_floor'],
        'movers': movers,
        'gels': len(sprayer_names) + (1 if cls_counts['paint_sphere'] > 0 else 0),
    }
    distinct_mechanics = sum(1 for v in elems.values() if v > 0)
    total_puzzle_ents = sum(elems.values())

    if coords:
        xs, ys, zs = zip(*coords, strict=True)
        delta_z = round(max(zs) - min(zs), 1)
        span_xy = round(max(max(xs) - min(xs), max(ys) - min(ys)), 1)
    else:
        delta_z = span_xy = 0.0

    style = (
        'clean'
        if white_faces > 0 and white_faces >= other_portal_faces
        else 'old_or_custom'
        if (white_faces + other_portal_faces) > 0
        else 'no_portalable'
    )
    clean_peti = (
        not compressed
        and cls_counts['info_coop_spawn'] == 0
        and entrance_doors == 1
        and exit_doors == 1
        and end_relays == 1
        and not custom_nuts
        and non_airlock_portals == 0
        and not unsupported
    )
    return {
        'id': map_id,
        'path': str(bsp_path),
        'parse_ok': True,
        'bsp_version': version,
        'compressed_lumps': compressed,
        'entity_count': len(ents),
        'io_edge_count': io_edges,
        'info_coop_spawn': cls_counts['info_coop_spawn'],
        'entrance_doors': entrance_doors,
        'exit_doors': exit_doors,
        'exit_airlock_doors': exit_airlock_doors,
        'relay_pti_level_end': end_relays,
        'has_portalgun': has_portalgun,
        'non_airlock_world_portals': non_airlock_portals,
        'nut_files': nut_files,
        'custom_nut_files': custom_nuts,
        'has_inject_nut': has_inject_nut,
        'unsupported_ents': dict(unsupported),
        'white_tile_faces': white_faces,
        'other_portalable_faces': other_portal_faces,
        'style': style,
        'elements': elems,
        'distinct_mechanics': distinct_mechanics,
        'total_puzzle_ents': total_puzzle_ents,
        'no_elements': total_puzzle_ents == 0
        and (white_faces + other_portal_faces) > 0,
        'delta_z': delta_z,
        'span_xy': span_xy,
        'max_and_arity': max_and_arity,
        'clean_peti': clean_peti,
    }


def count_mechanic_families(elements: dict[str, int]) -> int:
    """Count distinct PeTI mechanic families (excluding the stock exit fizzler)."""
    return (
        int(elements.get('cubes', 0) > 0)
        + int(
            elements.get('floor_buttons', 0) + elements.get('pedestal_buttons', 0) > 0
        )
        + int(elements.get('lasers', 0) + elements.get('catchers', 0) > 0)
        + int(elements.get('fizzlers', 0) > 1)
        + int(elements.get('funnels', 0) > 0)
        + int(elements.get('bridges', 0) > 0)
        + int(elements.get('faith_plates', 0) > 0)
        + int(elements.get('turrets', 0) > 0)
        + int(elements.get('movers', 0) > 0)
        + int(elements.get('gels', 0) > 0)
    )


def classify_bucket(rec: dict[str, Any]) -> str:
    """Assign a curation bucket to a clean PeTI map record."""
    if not rec.get('clean_peti'):
        return 'rejected'
    elems = rec.get('elements') or {}
    adj_tot = max(0, rec.get('total_puzzle_ents', 0) - min(1, elems.get('fizzlers', 0)))
    has_portal = (
        rec.get('white_tile_faces', 0) + rec.get('other_portalable_faces', 0)
    ) > 0
    if rec.get('no_elements') or (adj_tot == 0 and has_portal):
        return 'No-Elements'
    fams = count_mechanic_families(elems) if elems else rec.get('distinct_mechanics', 0)
    ec = rec.get('entity_count', 0)
    dz = rec.get('delta_z', 0.0)
    if fams <= 3 and adj_tot <= 8 and ec <= 700:
        return 'Easy'
    if ec >= 1000 or adj_tot >= 20 or fams >= 7:
        return 'Hard-Large'
    if fams >= 6 or adj_tot >= 14 or dz >= 950:
        return 'Hard-Tricky'
    return 'Medium'


def scan_dir(
    bsp_dir: Path,
    out_path: Path,
    *,
    catalog_path: Path | None = None,
    jobs: int = 0,
) -> list[dict[str, Any]]:
    """Scan all .bsp files under bsp_dir using ProcessPoolExecutor -> recon JSONL."""
    meta: dict[str, dict[str, Any]] = {}
    if catalog_path is not None and catalog_path.is_file():
        for line in catalog_path.read_text(encoding='utf-8').splitlines():
            if line.strip():
                it = json.loads(line)
                meta[str(it.get('publishedfileid', ''))] = it

    bsps = sorted(bsp_dir.rglob('*.bsp'))
    workers = jobs if jobs > 0 else min(12, os.cpu_count() or 4)
    records: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(analyze_bsp, p) for p in bsps]
        for idx, fut in enumerate(as_completed(futs), 1):
            rec = fut.result()
            if rec['id'] in meta:
                it = meta[rec['id']]
                rec['workshop'] = {
                    'title': it.get('title', ''),
                    'creator': it.get('creator', ''),
                    'votes_up': it.get('votes_up', 0),
                    'score': it.get('score', 0.0),
                    'subscriptions': it.get('subscriptions', 0),
                    'lifetime_playtime': it.get('lifetime_playtime', 0),
                    'time_created': it.get('time_created', 0),
                }
            rec['bucket'] = classify_bucket(rec)
            records.append(rec)
            if idx % 25 == 0 or idx == len(futs):
                print(
                    f'  scanned {idx}/{len(futs)} bsps...', file=sys.stderr, flush=True
                )

    records.sort(key=lambda r: r['id'])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open('w', encoding='utf-8') as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
    clean = sum(1 for r in records if r.get('clean_peti'))
    print(f'Wrote {len(records)} recon records ({clean} clean PeTI) to {out_path}')
    return records


def scan_local_workshop(
    steam_root: Path,
    out_path: Path,
    *,
    jobs: int = 0,
    api_key: str | None = None,
) -> list[dict[str, Any]]:
    """Scan locally downloaded Portal 2 subscribed Workshop BSPs into recon JSONL."""
    try:
        from .workshop import fetch_details
        from .workshop import read_steam_ugc_history
    except ImportError:
        from workshop import fetch_details
        from workshop import read_steam_ugc_history

    subscribed, _ = read_steam_ugc_history(steam_root)
    if not subscribed:
        print(f'No 620_subscriptions.vdf entries found under {steam_root}')
        return []
    ws_dir = steam_root / 'steamapps/common/Portal 2/portal2/maps/workshop'
    local_by_handle: dict[str, Path] = {}
    if ws_dir.is_dir():
        for bsp in sorted(ws_dir.glob('*/*.bsp')):
            if bsp.parent.name != 'sieve':
                local_by_handle[bsp.parent.name] = bsp

    details = fetch_details(list(subscribed), api_key=api_key)
    matched: list[tuple[dict[str, Any], Path]] = []
    for it in details:
        hc = it.get('hcontent_file', '')
        bsp = local_by_handle.get(hc)
        if bsp is not None:
            matched.append((it, bsp))

    workers = jobs if jobs > 0 else min(12, os.cpu_count() or 4)
    records: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        fut_to_meta = {pool.submit(analyze_bsp, bsp): (it, bsp) for it, bsp in matched}
        for idx, fut in enumerate(as_completed(fut_to_meta), 1):
            it, bsp = fut_to_meta[fut]
            rec = fut.result()
            hc = it['hcontent_file']
            rec['id'] = it['publishedfileid']
            rec['hcontent_file'] = hc
            rec['map_cmd'] = f'workshop/{hc}/{bsp.stem}'
            rec['workshop'] = {
                'title': it.get('title', ''),
                'creator': it.get('creator', ''),
                'votes_up': it.get('votes_up', 0),
                'score': it.get('score', 0.0),
                'subscriptions': it.get('subscriptions', 0),
                'lifetime_playtime': it.get('lifetime_playtime', 0),
                'time_created': it.get('time_created', 0),
            }
            rec['bucket'] = classify_bucket(rec)
            records.append(rec)
            if idx % 25 == 0 or idx == len(fut_to_meta):
                print(
                    f'  scanned {idx}/{len(fut_to_meta)} local bsps...',
                    file=sys.stderr,
                    flush=True,
                )

    records.sort(key=lambda r: r['id'])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open('w', encoding='utf-8') as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
    clean = sum(1 for r in records if r.get('clean_peti'))
    print(
        f'Wrote {len(records)} local recon records ({clean} clean PeTI) to {out_path}'
    )
    return records


def format_report(records: list[dict[str, Any]], *, top_n: int = 12) -> str:
    """Format candidate shortlist tables grouped by curation bucket."""
    by_bucket: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for r in records:
        by_bucket[classify_bucket(r)].append(r)

    clean = sum(1 for r in records if r.get('clean_peti'))
    lines = [
        f'# BSP Recon Sieve ({clean}/{len(records)} clean PeTI)',
        '',
        'Buckets: '
        + ', '.join(
            f'{b}={len(by_bucket[b])}'
            for b in (
                'Easy',
                'No-Elements',
                'Medium',
                'Hard-Tricky',
                'Hard-Large',
                'rejected',
            )
        ),
    ]

    for bucket in ('Easy', 'No-Elements', 'Medium', 'Hard-Tricky', 'Hard-Large'):
        items = by_bucket[bucket]
        if not items:
            continue
        items.sort(
            key=lambda r: (
                float(r.get('workshop', {}).get('score', 0.0)),
                int(r.get('workshop', {}).get('votes_up', 0)),
            ),
            reverse=True,
        )
        lines.extend(
            [
                '',
                f'## {bucket} (showing {min(top_n, len(items))}/{len(items)})',
                '| ID | Title | Score | Votes | Style | Mech | Ents | ΔZ '
                '| Active Elements |',
                '|---|---|---:|---:|---|---:|---:|---:|---|',
            ]
        )
        for r in items[:top_n]:
            ws = r.get('workshop', {})
            title = (ws.get('title') or r['id'])[:36].replace('|', '/')
            elems = (
                ', '.join(f'{k}:{v}' for k, v in r.get('elements', {}).items() if v > 0)
                or 'none'
            )
            lines.append(
                f'| `{r["id"]}` | {title} | {ws.get("score", 0.0):.3f} '
                f'| {ws.get("votes_up", 0):,} | {r.get("style", "?")} '
                f'| {r.get("distinct_mechanics", 0)} | {r.get("entity_count", 0)} '
                f'| {r.get("delta_z", 0):.0f} | {elems} |'
            )
    return '\n'.join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Build CLI parser for BSP recon scanning and shortlist reporting."""
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='cmd', required=True)

    s = sub.add_parser('scan', help='scan .bsp files in parallel to compact JSONL')
    s.add_argument('bsp_dir', type=Path)
    s.add_argument('--catalog', type=Path, default=None)
    s.add_argument('--out', type=Path, default=Path('artifacts/workshop/recon.jsonl'))
    s.add_argument('--jobs', type=int, default=0)

    sl = sub.add_parser(
        'scan-local',
        help='scan locally subscribed Portal 2 Workshop BSPs to compact JSONL',
    )
    sl.add_argument(
        '--steam-root',
        type=Path,
        default=Path(os.path.expanduser(os.environ.get('STEAM_ROOT', '~/.steam/root'))),
    )
    sl.add_argument(
        '--out', type=Path, default=Path('artifacts/workshop/local_recon.jsonl')
    )
    sl.add_argument('--jobs', type=int, default=0)

    r = sub.add_parser(
        'report', help='print candidate shortlist tables from recon JSONL'
    )
    r.add_argument('recon', type=Path)
    r.add_argument('--top', type=int, default=12)
    return ap


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for BSP recon scanning and curation reporting."""
    args = build_parser().parse_args(argv)
    if args.cmd == 'scan':
        scan_dir(args.bsp_dir, args.out, catalog_path=args.catalog, jobs=args.jobs)
    elif args.cmd == 'scan-local':
        scan_local_workshop(args.steam_root, args.out, jobs=args.jobs)
    else:
        recs = [
            json.loads(line)
            for line in args.recon.read_text(encoding='utf-8').splitlines()
            if line.strip()
        ]
        print(format_report(recs, top_n=args.top))
    return 0


if __name__ == '__main__':
    sys.exit(main())
