# Manifold Movie Scripts — Win11 1440p60 + ReShade Quick Test Pack

Standalone Portal 2 / SAR movie `.cfg` scripts + ReShade preset for shooting **"Neon, Opus and Astra play 'Manifold' by @MikeAstro"** at `2560x1440 @ 60fps`.

## Quick 5-Minute Win11 Setup

1. **Unzip `manifold_win11_demos.zip`** directly into your `Portal 2\portal2\` directory. This stages:
   - All 7 patched `.dem` files (`mf_neon_seg1..3.dem`, `mf_opus_seg1..3.dem`, `mf_astra_seg1.dem`) with `mapName = workshop/1844783705330262589/1637458453` and scrubbed client names (`NEON`, `OPUS`, `ASTRA`).
   - All `.cfg` scripts into `portal2\cfg\`.
   - `maps\workshop\1844783705330262589\1637458453.bsp` (so you don't even have to wait for Workshop sync).
   - `reshade\Manifold_Aperture_Bling.ini`.
2. **Install ReShade (optional for bling test):**
   - Run the ReShade installer → select `Portal 2\portal2.exe` → pick **Direct3D 9** (default Windows Portal 2) or **Vulkan** (if using `-vulkan`).
   - Install **SweetFX** (`CAS`, `Curves`), **qUINT by Marty McFly** (`qUINT_mxao.fx`), and **MagicBloom** (`MagicBloom.fx`).
   - Press `Home` in-game and select `portal2\reshade\Manifold_Aperture_Bling.ini`.
   - *(Tip: in ReShade's **Add-ons → Generic Depth** tab, tick the active depth buffer so `MXAO` corner shadows lock onto the chamber walls!)*
3. **Set 1440p on a 1080p display:**
   - Either enable **NVIDIA DSR → 1.78x (2560x1440)** in NVIDIA Control Panel, OR pass `-windowed -noborder -w 2560 -h 1440 -novid -console` in Portal 2 launch options.
   - Set **OBS Studio** Canvas & Output to `2560x1440 @ 60fps`, Encoder `NVIDIA NVENC H.264`, Rate Control `CQP 16`, Game Capture (check *Capture third-party overlays* so ReShade is captured!).
4. **Load SAR in console:** `plugin_load sar`

## The 3 Quick Test Shots (Try These First!)

Hit **Record** in OBS, then run any of these in the Portal 2 console:

| Console Command | What It Tests |
|---|---|
| `exec mf_test_hook_flythrough` | **Act 0 Opening & Flythrough (`sar_cam_path` cubic spline, ~16s):** Starts on the `ngeruma`-style low-angle Dutch-tilt hero shot looking up from Button `[5]` toward the purple glass exit box, then glides across the whole chamber. |
| `exec mf_test_global_start` | **Global Multi-Ghost Stadium Cam (`CAM A`):** All 3 Bendies (**Red Neon**, **Anthropic Orange Opus**, **Cosmic Violet Astra**) launching together, camera locked (`sar_cam_drive 0`), invisible spectator (`rendermode 10`), all buttons/pedestal/relay/piston lit. |
| `exec mf_test_ego_neon_liftoff` | **Egocentric 1440p60 (`playdemo`):** Jumps straight to Neon T23 (`tick 380`) — watch Neon park Cube 15 on Button `[5]`, step onto Piston `[1]`, re-power the laser to dissolve Cube 15, and ride up into the purple exit box! |

### Thumbnail Still
- `exec mf_thumb_hero` — Locks `CAM H` (`fov 104`, `roll +4`, low-angle looking up toward purple Exit Box) for framing the YouTube thumbnail.

## Full Clip Suite (Once You Like the ReShade Look)

- **Global Multi-Ghost Cams:** `mf_global_act1_start`, `mf_global_act2_atrium`, `mf_global_act2b_cliff`, `mf_global_act3_divergent`, `mf_global_act4_finale`
- **Egocentric 1440p60 POVs:** `mf_ego_neon_seg1..3`, `mf_ego_opus_seg1..3`, `mf_ego_astra_seg1`
- **Regenerating scripts:** `python scripts/manifold_movie/generate_cfgs.py`

> **Why OBS instead of `startmovie`?** Both Portal 2's `startmovie` and SAR's `sar_render_start` call `ReadScreenPixels` *before* DX9 `Present()` / Vulkan `vkQueuePresentKHR`, so neither sees ReShade. Since Portal 2 runs at 300+ FPS on an RTX 3060 even at 1440p + ReShade, live OBS NVENC 60fps captures ReShade + stereo audio cleanly with zero frame drops.
