"""Generate standalone Portal 2 / SAR .cfg movie scripts for Win11 ReShade+OBS (1440p60) & Linux startmovie.

Usage:
  python scripts/manifold_movie/generate_cfgs.py
  python scripts/manifold_movie/generate_cfgs.py --build-zip /path/to/compare_1637458453 --out /path/to/manifold_win11_demos.zip
"""

from __future__ import annotations

import argparse
import shutil
import zipfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
CFG_DIR = SCRIPT_DIR / 'cfg'
CFG_DIR.mkdir(parents=True, exist_ok=True)

MAP_FULL = 'workshop/1844783705330262589/1637458453'
EP_REL = 'episodes/workshop_1844783705330262589_1637458453__t0/demos'

# Clean, live-viewable AND post-keyable Bendy colors:
#   NEON  -> Blazing crimson red (matches aistudio.google.com/models/neon; post-shader adds slate-grey core + red glow)
#   OPUS  -> Official Anthropic terracotta orange (#D97757)
#   ASTRA -> Cosmic violet (looks great live in ReShade AND keys cleanly inside 3D bbox for scrolling starfield/nebula)
BENDY_COLORS = {
    'neon': 'FF1E2D',
    'opus': 'D97757',
    'astra': '9B30FF',
}

DEMO_FILES = {
    'mf_neon_seg1.dem': ('agy_gemini-4-neon_medium', 'seg01_start_20261225T095521Z.dem', 'NEON'),
    'mf_neon_seg2.dem': ('agy_gemini-4-neon_medium', 'seg02_load_caught_cube15_20261225T100558Z.dem', 'NEON'),
    'mf_neon_seg3.dem': ('agy_gemini-4-neon_medium', 'seg03_load_caught_cube15_20261225T101536Z.dem', 'NEON'),
    'mf_opus_seg1.dem': ('claude_opus-5-6_medium', 'seg01_start_20261225T095540Z.dem', 'OPUS'),
    'mf_opus_seg2.dem': ('claude_opus-5-6_medium', 'seg02_load_c_20261225T100331Z.dem', 'OPUS'),
    'mf_opus_seg3.dem': ('claude_opus-5-6_medium', 'seg03_rollback_h_20261225T100418Z.dem', 'OPUS'),
    'mf_astra_seg1.dem': ('codex_gpt-6.3-astra_medium', 'seg01_start_20261225T095557Z.dem', 'ASTRA'),
}

GLOBAL_SHOTS = [
    {
        'name': 'mf_global_act1_start',
        'alias': 'mf_test_global_start',
        'cam_pos': (640.0, 1730.0, 390.0),
        'cam_ang': (14.0, -48.0, 0.0),
        'cam_fov': 95.0,
        'spectator_pos': (720.0, 1650.0, 340.0),
        'ghosts': [
            (0, 'neon', 'mf_neon_seg1.dem', 0),
            (1, 'opus', 'mf_opus_seg1.dem', 0),
            (2, 'astra', 'mf_astra_seg1.dem', 0),
        ],
    },
    {
        'name': 'mf_global_act2_atrium',
        'cam_pos': (820.0, 1280.0, 520.0),
        'cam_ang': (24.0, -68.0, 0.0),
        'cam_fov': 96.0,
        'spectator_pos': (820.0, 1280.0, 480.0),
        'ghosts': [
            (0, 'neon', 'mf_neon_seg1.dem', -1800),
            (1, 'opus', 'mf_opus_seg1.dem', -1200),
            (2, 'astra', 'mf_astra_seg1.dem', -1200),
        ],
    },
    {
        'name': 'mf_global_act2b_cliff',
        'cam_pos': (820.0, 1280.0, 520.0),
        'cam_ang': (24.0, -68.0, 0.0),
        'cam_fov': 96.0,
        'spectator_pos': (820.0, 1280.0, 480.0),
        'ghosts': [
            (0, 'neon', 'mf_neon_seg1.dem', -4150),
            (1, 'neon', 'mf_neon_seg2.dem', 1045),
            (2, 'opus', 'mf_opus_seg2.dem', -150),
            (3, 'opus', 'mf_opus_seg3.dem', 650),
            (4, 'astra', 'mf_astra_seg1.dem', -5600),
        ],
    },
    {
        'name': 'mf_global_act3_divergent',
        'cam_pos': (1020.0, 1167.0, 576.0),
        'cam_ang': (18.0, -88.0, 0.0),
        'cam_fov': 98.0,
        'spectator_pos': (1020.0, 1167.0, 530.0),
        'ghosts': [
            (0, 'neon', 'mf_neon_seg2.dem', -700),
            (1, 'opus', 'mf_opus_seg3.dem', -2100),
            (2, 'astra', 'mf_astra_seg1.dem', -7000),
        ],
    },
    {
        'name': 'mf_global_act4_finale',
        'cam_pos': (1020.0, 1167.0, 576.0),
        'cam_ang': (26.0, 108.0, 0.0),
        'cam_fov': 96.0,
        'spectator_pos': (832.0, 1600.0, 360.0),
        'ghosts': [
            (0, 'neon', 'mf_neon_seg3.dem', 200),
            (1, 'opus', 'mf_opus_seg3.dem', -7150),
            (2, 'astra', 'mf_astra_seg1.dem', -10200),
        ],
    },
]


def _write(path: Path, lines: list[str]) -> None:
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def generate_all_cfgs() -> list[Path]:
    written: list[Path] = []

    # 1. Max-quality Portal 2 visual settings (shared across all shots)
    p_gfx = CFG_DIR / 'mf_max_graphics.cfg'
    _write(p_gfx, [
        '// Max native Portal 2 visual fidelity (1440p ready, works with ReShade + OBS)',
        'sv_cheats 1',
        'sar_harness_annotate 0',
        'sar_harness_goto_debug 0',
        'sar_cheat_hud 0',
        'cl_drawhud 0',
        'closecaption 0',
        'cc_subtitles 0',
        'r_drawparticles 1',
        'mat_picmip -1',
        'mat_forceaniso 16',
        'mat_antialias 8',
        'mat_aaquality 2',
        'mat_hdr_level 2',
        'mat_bloom_scalefactor_scalar 1.35',
        'r_shadowrendertotexture 1',
        'r_flashlightdepthtexture 1',
        'r_WaterDrawReflection 1',
        'r_WaterDrawRefraction 1',
        'mat_specular 1',
        'mat_bumpmap 1',
        'r_lod 0',
        'volume 0.8',
    ])
    written.append(p_gfx)

    # 2. Thumbnail Hero Shot (ngeruma-style low-angle Dutch tilt looking UP toward purple Exit Box!)
    p_thumb = CFG_DIR / 'mf_thumb_hero.cfg'
    p_thumb_r = CFG_DIR / 'mf_thumb_hero_r.cfg'
    _write(p_thumb_r, [
        'hideconsole',
        'noclip',
        'setpos 960 920 340',
        'ent_fire !player addoutput "rendermode 10"',
        'r_portalsopenall 1',
        'ent_fire @relay_lights_on trigger',
        'ent_fire @relay_spawn_on_entrance trigger',
        'ent_fire doorentry0-entrance_door_areaportal open',
        'ent_fire doorentry0-entrance_door_areaportal_2 open',
        'sar_cam_drive 0',
        'sar_cam_control 1',
        '// Low-angle wide Dutch tilt looking up from Button [5] -> Purple Glass Exit Box',
        'sar_cam_setpos 960 980 282',
        'sar_cam_setang -22 -90 4',
        'sar_cam_setfov 104',
        'echo [MANIFOLD] Thumbnail CAM H locked! Take screenshot or adjust slightly.',
    ])
    _write(p_thumb, [
        'exec mf_max_graphics',
        'r_drawviewmodel 0',
        'god; notarget',
        'svar_set _mf_done 0',
        'svar_set _mf_wu 110',
        'sar_function _mf_wu_next seq nop _mf_wu_step',
        'sar_function _mf_go exec mf_thumb_hero_r',
        'sar_function _mf_wu_step "svar_sub _mf_wu 1; cond ?_mf_wu=0 _mf_go; cond !?_mf_wu=0 _mf_wu_next"',
        'sar_function _mf_on_map "svar_set _mf_done 1; hideconsole; exec mf_max_graphics; r_drawviewmodel 0; god; notarget; ent_fire @relay_lights_on trigger; seq nop _mf_wu_step"',
        f'sar_on_load "cond map={MAP_FULL}&!?_mf_done=1 _mf_on_map"',
        f'map {MAP_FULL}',
    ])
    written.extend([p_thumb, p_thumb_r])

    # 3. Act 0 Mysterious Opening & Chamber Flythrough (smooth sar_cam_path cubic spline!)
    #    14-second sweeping camera: Low-angle CAM H crane-up -> glides over chasm -> rises into purple Exit Box!
    p_fly = CFG_DIR / 'mf_test_hook_flythrough.cfg'
    p_fly_r = CFG_DIR / 'mf_test_hook_flythrough_r.cfg'
    _write(p_fly_r, [
        'hideconsole',
        'noclip',
        'setpos 960 920 420',
        'ent_fire !player addoutput "rendermode 10"',
        'r_portalsopenall 1',
        'ent_fire @relay_lights_on trigger',
        'ent_fire @relay_spawn_on_entrance trigger',
        'ent_fire doorentry0-entrance_door_areaportal open',
        'ent_fire doorentry0-entrance_door_areaportal_2 open',
        'sar_cam_drive 0',
        'sar_cam_path_remkfs',
        'sar_cam_path_interp 1',
        'sar_cam_path_sync_to_demo 0',
        '// 0.0s -> 4.0s: Low-angle ngeruma-style crane up from Button [5] toward Purple Exit Box',
        'sar_cam_path_setkf 0    960 990 282   -22 -90 4   104',
        'sar_cam_path_setkf 240  960 950 380   -10 -90 2   100',
        '// 4.0s -> 9.0s: Sweeps back over goo chasm revealing Starting Platform + Far Platform + Laser',
        'sar_cam_path_setkf 420  760 1320 510   20 -64 0    96',
        'sar_cam_path_setkf 600  680 1640 420   16 -52 0    95',
        '// 9.0s -> 14.0s: Glides smoothly forward and rises straight up to frame the Purple Exit Box',
        'sar_cam_path_setkf 780  960 1120 570   12 -88 0    96',
        'sar_cam_path_setkf 960  960 720 615     6 -90 0    92',
        'sar_cam_control 2',
        'sar_cam_path_start',
        'echo [MANIFOLD] Act 0 16s cubic-spline flythrough PLAYING! Record with OBS at 1440p60.',
    ])
    _write(p_fly, [
        'exec mf_max_graphics',
        'r_drawviewmodel 0',
        'god; notarget',
        'svar_set _mf_done 0',
        'svar_set _mf_wu 110',
        'sar_function _mf_wu_next seq nop _mf_wu_step',
        'sar_function _mf_go exec mf_test_hook_flythrough_r',
        'sar_function _mf_wu_step "svar_sub _mf_wu 1; cond ?_mf_wu=0 _mf_go; cond !?_mf_wu=0 _mf_wu_next"',
        'sar_function _mf_on_map "svar_set _mf_done 1; hideconsole; exec mf_max_graphics; r_drawviewmodel 0; god; notarget; ent_fire @relay_lights_on trigger; seq nop _mf_wu_step"',
        f'sar_on_load "cond map={MAP_FULL}&!?_mf_done=1 _mf_on_map"',
        f'map {MAP_FULL}',
    ])
    written.extend([p_fly, p_fly_r])

    # 4. All 5 Global Multi-Ghost Bendy Stadium Cams (100% locked camera, visible props, zero Chell!)
    for spec in GLOBAL_SHOTS:
        name = spec['name']
        cx, cy, cz = spec['cam_pos']
        ap, ay, ar = spec['cam_ang']
        fov = spec['cam_fov']
        sx, sy, sz = spec['spectator_pos']

        g_lines: list[str] = [
            'ghost_delete_all',
            'ghost_type 4',
            'ghost_opacity 255',
            'ghost_shading 0',
            'ghost_proximity_fade 0',
            'ghost_show_names 0',
            'ghost_draw_through_walls 0',
            'ghost_show_advancement 0',
        ]
        for gid, m, dfile, off in spec['ghosts']:
            g_lines.append(f'ghost_set_demo {dfile} {gid}')
            g_lines.append(f'ghost_demo_color {BENDY_COLORS[m]} {gid}')
            if off != 0:
                g_lines.append(f'ghost_offset {off} {gid}')

        p_beg = CFG_DIR / f'{name}_b.cfg'
        p_rec = CFG_DIR / f'{name}_r.cfg'
        p_main = CFG_DIR / f'{name}.cfg'

        _write(p_beg, [
            'svar_set _mf_done 1',
            'hideconsole',
            'exec mf_max_graphics',
            'r_drawviewmodel 0',
            'god; notarget',
            'ent_fire @relay_lights_on trigger',
            *g_lines,
            'seq nop _mf_wu_step',
        ])
        _write(p_rec, [
            'hideconsole',
            'noclip',
            f'setpos {sx} {sy} {sz}',
            'ent_fire !player addoutput "rendermode 10"',
            'r_portalsopenall 1',
            'ent_fire @relay_lights_on trigger',
            'ent_fire @relay_spawn_on_entrance trigger',
            'ent_fire doorentry0-entrance_door_areaportal open',
            'ent_fire doorentry0-entrance_door_areaportal_2 open',
            'sar_cam_drive 0',
            'sar_cam_control 1',
            f'sar_cam_setpos {cx} {cy} {cz}',
            f'sar_cam_setang {ap} {ay} {ar}',
            f'sar_cam_setfov {fov}',
            'ghost_start',
            f'echo [MANIFOLD] {name} RUNNING (sar_cam_drive 0 locked, all props lit).',
        ])
        _write(p_main, [
            'exec mf_max_graphics',
            'r_drawviewmodel 0',
            'svar_set _mf_done 0',
            'svar_set _mf_wu 110',
            'sar_function _mf_wu_next seq nop _mf_wu_step',
            f'sar_function _mf_go exec {name}_r',
            'sar_function _mf_wu_step "svar_sub _mf_wu 1; cond ?_mf_wu=0 _mf_go; cond !?_mf_wu=0 _mf_wu_next"',
            f'sar_on_load "cond map={MAP_FULL}&!?_mf_done=1 exec {name}_b"',
            f'map {MAP_FULL}',
        ])
        written.extend([p_beg, p_rec, p_main])

        if 'alias' in spec:
            p_alias = CFG_DIR / f"{spec['alias']}.cfg"
            _write(p_alias, [f'exec {name}'])
            written.append(p_alias)

    # 5. All 7 Egocentric 1440p60 Playdemo Scripts + Quick Neon T23 Liftoff Test Alias!
    for dfile in DEMO_FILES:
        stem = dfile.replace('mf_', '').replace('.dem', '')  # e.g. neon_seg1
        p_ego = CFG_DIR / f'mf_ego_{stem}.cfg'
        _write(p_ego, [
            'exec mf_max_graphics',
            'sar_demo_remove_broken 0',
            'r_drawviewmodel 1',
            'host_framerate 0',
            'hideconsole',
            f'sar_on_demo_start "exec mf_max_graphics; r_drawviewmodel 1; hideconsole"',
            f'playdemo {dfile}',
        ])
        written.append(p_ego)

    # Quick Win11 Test #3: Jump straight to Neon T23 Piston [1] Liftoff (tick 380 -> 788)!
    p_ego_test = CFG_DIR / 'mf_test_ego_neon_liftoff.cfg'
    _write(p_ego_test, [
        'exec mf_max_graphics',
        'sar_demo_remove_broken 0',
        'r_drawviewmodel 1',
        'host_framerate 0',
        'hideconsole',
        'sar_on_demo_start "exec mf_max_graphics; r_drawviewmodel 1; hideconsole; demo_gototick 380"',
        'playdemo mf_neon_seg2.dem',
    ])
    written.append(p_ego_test)

    print(f'Generated {len(written)} .cfg scripts in {CFG_DIR}')
    return written


def patch_demo_bytes(src: Path, client_name: str, map_name: str) -> bytes:
    buf = bytearray(src.read_bytes())
    buf[276 : 276 + 260] = client_name.encode('ascii')[:259].ljust(260, b'\x00')
    buf[536 : 536 + 260] = map_name.encode('ascii')[:259].ljust(260, b'\x00')
    return bytes(buf)


def build_win11_zip(run_dir: Path, bsp_path: Path | None, out_zip: Path) -> None:
    cfgs = generate_all_cfgs()
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        # 1. All 7 patched .dem files at root (unzip straight into Portal 2/portal2/)
        for dst_name, (mdir, orig_dem, cname) in DEMO_FILES.items():
            src = run_dir / mdir / EP_REL / orig_dem
            if not src.exists():
                raise FileNotFoundError(f'Missing demo: {src}')
            zf.writestr(dst_name, patch_demo_bytes(src, cname, MAP_FULL))
            print(f'  + {dst_name} (patched client={cname}, map={MAP_FULL})')
        # 2. All .cfg scripts in cfg/
        for c in cfgs:
            zf.write(c, f'cfg/{c.name}')
        # 3. ReShade preset in reshade/
        preset = SCRIPT_DIR / 'reshade' / 'Manifold_Aperture_Bling.ini'
        if preset.exists():
            zf.write(preset, f'reshade/{preset.name}')
        # 4. Workshop BSP map so Win11 doesn't even have to wait for Steam Workshop download!
        if bsp_path and bsp_path.exists():
            zf.write(bsp_path, f'maps/{MAP_FULL}.bsp')
            print(f'  + maps/{MAP_FULL}.bsp ({bsp_path.stat().st_size // 1024} KB)')
    print(f'BUILT WIN11 ZIP -> {out_zip} ({out_zip.stat().st_size / (1024 * 1024):.1f} MB)')


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--build-zip', type=Path, default=None, help='Path to compare_1637458453 run dir')
    ap.add_argument('--bsp', type=Path, default=None, help='Optional path to 1637458453.bsp to include in zip')
    ap.add_argument('--out', type=Path, default=None, help='Output zip path')
    args = ap.parse_args()

    if args.build_zip:
        out = args.out or (args.build_zip / 'manifold_win11_demos.zip')
        build_win11_zip(args.build_zip, args.bsp, out)
    else:
        generate_all_cfgs()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
