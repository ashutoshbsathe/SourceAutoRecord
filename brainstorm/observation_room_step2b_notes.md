# Step 2B Design Decisions & Engine Notes (Observation Room)

> **Scope:** Private engineering record (`SourceAutoRecord/brainstorm/` — stays in personal `SourceAutoRecord`, excluded from org export). Captures every architectural decision, tradeoff, and SAR engine nuance uncovered during Step 2B before moving into Step 2C.

---

## 1. Naming & Prefix Alignment (`oc_` -> `or_` / `ObsRoom`)

- **Why we switched:** `oc_` / `OC-` was a holdover from an earlier working name (*"Observation Chamber"*). Before shipping any Cloudflare Worker, R2 bucket keys, or volunteer data, we swept everything cleanly to match **Observation Room**:
  - Build macros: `OR_BUILD_OBSERVATION_ROOM`, `OR_BUILD_HARNESS` (in `Makefile`, `src/SourceAutoRecord.vcxproj`, `SAR.cpp`, `Server.cpp`, `Engine.cpp`, `Plugin.hpp`, `PortalPlacement.cpp`)
  - Deferred load command: `or_deferred_load`
  - Participant IDs & state: `OR-<8 uppercase hex>`, `submissions/<pid>/or_state.json`, salted hash prefix `"or-v0:"`, toast tag `"or"`
  - Console commands (also targeted by native `.res` menus): `or_play`, `or_pause_later`, `or_give_up`, `or_skip_bonus`, `or_open_folder`, `or_status`
  - Cloudflare Worker wire headers (Step 2C): `X-OR-Participant`, `X-OR-Kind`, `X-OR-Chamber`, `X-OR-Attempt`, `X-OR-Segment`, `X-OR-Sha256`
  - **C++ namespace:** `namespace ObsRoom` (lowercase `or` is a reserved C++ alternative operator token for `||`, so `namespace or` is illegal C++).

---

## 2. Demo Isolation & `.dem` vs `.hdem` Decision

### 2.1 Zero Pollution of Vanilla `portal2/demos/`
- Verified in `src/Modules/EngineDemoRecorder.cpp:53,350`: `engine->GetGameDirectory()` resolves to the active sourcemod directory (`<Steam>/steamapps/sourcemods/ObservationRoom`), **not** `portal2/`.
- `sar_record_prefix "demos/"` writes live recordings strictly into `sourcemods/ObservationRoom/demos/<pid>_<order:02d>_<chamber>_a<attempt>[_<seg>].dem`.
- On attempt finalize / crash recovery, closed segments are **hardlinked** (copy fallback) into `submissions/<pid>/<chamber>_a<attempt>_s<seg>.dem` alongside `<chamber>_a<attempt>.json`, `attempts.jsonl`, `participant.json`, and `or_state.json`. This keeps `demos/` untouched as raw ground truth while making `submissions/<pid>/` 100% self-contained with exact R2 keys for both auto-upload and offline `[O]` fallback.

### 2.2 Why `.dem` Alone Is Sufficient (No `.hdem` Sidecar in Observation Room)
- Checked repository state: `HdemRecorder` was already removed in `dd51168d` (only `HdemFormat.hpp` field-type enums remain for `EntitySnapshotter` inside `Harness/`).
- What Portal 2 Protocol 4 `.dem` + SAR custom data **already captures losslessly**:
  1. **`0x05 UserCmd` every tick** (`DemoParser.cpp:236`): exact `forwardmove`, `sidemove`, `viewangles`, `mousedx/y`, and `buttons` (`IN_ATTACK`, `IN_ATTACK2`, `IN_USE`, `IN_JUMP`, `IN_DUCK`, WASD) — 100% sufficient for pixel-to-action SFT trajectories.
  2. **Full networked world state (`Packet`):** deterministically replayable offline on Linux (`playdemo` at `fps_max 0`) to render RGB frames at any resolution/FOV AND read `IClientEntityList` poses for all PVS entities (player, cubes, portals, buttons, lasers, funnels, turrets).
  3. **SAR `0x08` custom data:** `0x03`/`0x04` server entity inputs (deterministic solve proof), `0x05` portals, `0x08` pauses, `0x0B` UTC stamps, `0x02` initial cvars (`sv_cheats` audit), `0x01` timescale, `0xFE` Ed25519 signature.
- **Why we declined adding `.hdem`:** Re-implementing a cross-platform Windows+Linux `HdemRecorder`, verifying Windows x86 server SendTables, crash-syncing two parallel binary streams, and doubling upload payload (~10–30 MB/chamber pushing against the 25 MB Worker cap / R2 free tier) only buys offline access to server-only / out-of-PVS entity fields — which an egocentric VLM / pixel-action SFT agent doesn't even see.

---

## 3. Native Portal 2 UI Direction (`p2sr/smsm` Pattern) vs `Overlay.cpp`

- **Goal:** Make the mod feel as native to Portal 2 as possible (Valve fonts, hover sounds, mouse/controller support, native `OPTIONS` / `QUIT`).
- **How Portal 2 overrides menus:** Loose plain-text `.res` files under `ObservationRoom/resource/ui/basemodui/` (`mainmenu_new.res`, `ingamemenu.res`) + `resource/ObservationRoom_english.txt` override VPKs identically on Linux and Windows — no VPKEdit or Windows dev machine required (stock `.res` templates can be extracted directly from local `Portal 2/portal2/pak01_dir.vpk` on Linux). Save the Windows 11 machine for Step 2E `observation_room.dll` soak-testing and Microsoft Defender WDSI submission.
- **Clean split between native `.res` and `Overlay.cpp`:**
  - **Step 2B (done now):** All actions go through `or_*` console commands (`or_play`, `or_pause_later`, `or_give_up`, `or_skip_bonus`, `or_open_folder`) so native `BaseModHybridButton` entries (`"command" "engine or_play"`) and keyboard shortcuts share one state machine. `Overlay.cpp` anchors the Lobby card on the **right side** so it pairs cleanly with native left-side menu buttons, while rendering dynamic stateful cards static `.res` cannot express (30s onboarding, Part 1->2 break, 2–3 key check-in, `[F9]` / `<5m` give-up confirm modal).
  - **Step 2C (mod packaging repo):** Extract & customize `mainmenu_new.res` (hide `SINGLE PLAYER` / `CO-OP` / `COMMUNITY TEST CHAMBERS`, expose `PLAY NEXT CHAMBER`, `SUBMISSIONS FOLDER`, native `OPTIONS`, native `QUIT`) and `ingamemenu.res` (`PAUSE FOR LATER`, `GIVE UP`), which also permanently eliminates any native GameUI `ENTER` collision.

---

## 4. Settings Inheritance & Map Staging Phasing

- **Keybinds & mouse sensitivity (`config.cfg` — implemented in Step 2B):** One-time read-only inherit on first boot from `<SteamUserData>/<account>/620/remote/cfg/config.cfg` (fallback `portal2/cfg/config.cfg`), stripping `exec autoexec*`, `sar_*`, and `plugin_load`, written atomically to `ObservationRoom/cfg/config.cfg` and executed once (`exec config.cfg`).
- **Resolution & video (`video.txt` — implemented in Step 2B):** Fixes the Step 2A stretched 4:3 issue (where `update/cfg/video.txt` from headless `gamescope` tests shadowed `portal2/cfg/video.txt`). One-time read-only inherit from `<SteamUserData>/<account>/620/local/cfg/video.txt` (fallback `portal2/cfg/video.txt`) -> `ObservationRoom/cfg/video.txt`, applying `mat_setvideomode <w> <h> <windowed>` once on boot #1 only if the current screen size differs.
- **Map suite auto-download (`ISteamUGC::DownloadItem` / HTTP — deferred to Step 2C / post-beta):** Private paper beta ships blinded `c00..c12.bsp` inside the private zip (zero Workshop IDs exposed, 100% offline). Public post-paper release can bundle only author-original `c00.bsp` and auto-download `c01..c12` with SHA-256 verification once `Uploader.cpp` / async networking is wired. Step 2B already checks `fileSystem->MapExists()` before launching and surfaces a clean Lobby error if a `.bsp` is missing.
- **Dev testing helper:** `ObservationRoom/manifest.json` (tracked) is strictly blinded (`c00..c12`); gitignored `ObservationRoom/manifest.dev.json` adds `map_overrides` pointing `c00..c12` at the local `workshop/...` paths from `suite_v1.json`, auto-picked by `ObservationRoom/install.sh` for local Steam testing.

---

## 5. Verified SAR Engine Gotchas Handled in Step 2B

1. **`sar_record_at 0` + `sar_autorecord 1` reload behavior (`EngineDemoRecorder.cpp`):** `Session::Start()` resets `engine->hasRecorded = false` on every death/autosave reload while `sar_autorecord 1` already keeps recording into `<stem>_2.dem`, `<stem>_3.dem`. Clearing `sar_record_at -1` right after `isRecordingDemo` becomes `true` for segment 1 eliminates `"Already recording."` spam and any `_bak.dem` clobber risk while preserving multi-segment `_2`/`_3` recording.
2. **Init ordering (`SAR.cpp`):** `AddFeature<ObservationRoom>()` runs before `modules->InitAll()`, so all filesystem/Steam/manifest boot runs in `ON_INIT`, and console commands (`exec config.cfg`, `mat_setvideomode`, `sar_toast_tag_set_*`) defer via `Scheduler::InHostTicks(1, ...)` so `demorecorder->Init()` and `cheats->Init()` are complete.
3. **`ObservationRoomHud` lifetime (`VGui.cpp`):** Declared as a static global (`ObservationRoomHud observationRoomHud;`, matching `toastHud`) so `VGui::Init()` captures it cleanly across `DeferLoad()` with zero dangling pointers on unload.
4. **Native ESC coexistence:** `Overlay.cpp` gates key polling on `engine->IsGameFocused() && !engine->ConsoleVisible()`, ignores in-game keys when `vgui->IsUIVisible()`, and auto-dismisses the `[F9]` modal if the player opens the native ESC menu.
5. **Unload ordering:** `ON_EVENT_P(SAR_UNLOAD, -10)` runs *after* `EngineDemoRecorder`'s priority-0 `SAR_UNLOAD` stops and checksums any open `.dem`, then atomically flushes `or_state.json`.
6. **Crash-safe check-in:** `pending_checkin` is persisted in `or_state.json` right after `demorecorder->Stop()` and segment staging, so even a crash during the 2-key post-chamber check-in resumes cleanly at check-in on next boot with all `.dem` files already staged.
7. **`ISteamUser::GetSteamID()` 32-bit `sret` ABI bug (live-caught in Step 2B):** Upstream SAR's `Other.hpp:214` declared `virtual uint64_t GetSteamID() = 0;` (never called upstream), whereas Valve's `ISteamUser::GetSteamID()` returns a `CSteamID` class by value (hidden `sret` pointer + callee `ret $4` on i386 SysV ABI). Calling the vtable slot directly segfaulted inside `steamclient.so`. Fixed cleanly by resolving Valve's official flat C exports `SteamAPI_ISteamUser_GetSteamID` and `SteamAPI_ISteamUser_GetUserDataFolder` in `SteamAPI.{hpp,cpp}` — 100% ABI-safe across both Linux GCC and Windows MSVC.
8. **First-boot `config.cfg` / `video.txt` timing:** Portal 2 writes a default `cfg/config.cfg` before `or_deferred_load` runs, so first-boot inheritance must gate strictly on `!config_inherited` / `!video_inherited` in `or_state.json` (not `!fs::exists(dst)`).
