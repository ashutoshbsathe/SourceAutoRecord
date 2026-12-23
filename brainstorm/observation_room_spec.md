# Test Chambers & Observation Room — Outside-In Platform & v0 Spec

> **Status:** Locked v0 Engineering Spec — Step 2B Plugin Core Implemented (Linux build & State unit tests passing; ready for live Steam smoke-test before Step 2C).
> **Locked Architecture & Protocol Decisions:**
> - **4-Repo Producer/Consumer Topology:** `testchambers/SourceAutoRecord` (C++ plugin producer) → consumed symmetrically by `testchambers/ObservationRoom` (Portal 2 mod) and `testchambers/TestChamber` (Python AI evaluation toolkit) + `testchambers/testchambers.github.io` (one unified static site).
> - **Submission Pipeline:** **Primary:** `$0/mo` Cloudflare Worker (~80 LOC) + R2 silent background auto-upload (`libcurl` raw binary body + crash-safe retry). **Fallback:** Always-saved local `submissions/<pid>/` + Lobby `[O]` open folder & manual drop link (Dropbox File Request / Google Drive) if offline or blocked by a corporate firewall.
> - **Time Cap `τ`:** **`30 min` (`1800s`)** primary cap, voluntary give-up allowed after ~5 min (always right-censored at `1800s`), dual preregistered **`solve@20m` + `solve@30m`** active `.dem` reporting.
> - **Suite Geometry:** Current live-verified `benchmarks/suite_v1.json` (`13/13 PASS` on Portal 2 build `10256`) — **`1 Gate (c00)` + `11 Scored (5+6 blocks)` + `1 Unscored Bonus (#13)`**.

---

## 1. Outside-In UX First: The Three Users of `Test Chambers`

Everything in the `testchambers` org is designed around **three personas** served through **one unified website** (`testchambers.github.io`) backed by a clean producer/consumer code split:

```mermaid
flowchart TD
    SITE["testchambers.github.io<br/>(One Unified Static Site & Shared CSS)"]

    SITE -->|"/ObservationRoom"| U1["User 1: Human Player<br/>(Windows / Linux, Zero Git/Python)"]
    U1 --> H1["1-click Download ObservationRoom-vX.Y.Z.zip<br/>(from testchambers/ObservationRoom Releases)"]
    H1 --> H2["Extract to sourcemods/ObservationRoom/<br/>Restart Steam -> Click Play"]
    H2 --> H3["30s onboarding -> Play c00..c12 -> 2-key check-in -> Submit"]

    SITE -->|"/TestChamber"| U2["User 2: AI Researcher<br/>(Linux + Python + bendycode)"]
    U2 --> A1["git clone testchambers/TestChamber<br/>(Pure Python + benchmarks/, zero C++ bloat)"]
    A1 --> A2["uv sync && uv run testchamber setup<br/>(auto-fetches pinned sar_harness.so + Workshop BSPs)"]
    A2 --> A3["uv run testchamber eval + scorecard"]

    SITE -->|"/contributing"| U3["User 3: Engine Contributor<br/>(C++ / Source Engine / SAR)"]
    U3 --> SAR["testchambers/SourceAutoRecord<br/>(C++ Plugin Producer ONLY)"]
    SAR -->|"publishes observation_room.dll/.so"| MOD["testchambers/ObservationRoom<br/>(Portal 2 Mod Consumer)"]
    SAR -->|"publishes sar_harness.so"| TC["testchambers/TestChamber<br/>(Python AI Toolkit Consumer)"]

    SITE -->|"/leaderboard"| LB["Humans vs. Frontier VLMs<br/>(Static leaderboard.json)"]
```

### 1.1 User 1 — Human Test Subject (*"Observation Room"*)

- **Profile:** Windows 10/11 (or Linux) gamer / friend / family member who owns Portal 2 on Steam. Zero Python, zero git, zero GitHub literacy, zero console commands.
- **Target End-to-End UX (<2 min setup, never has to navigate a GitHub file tree):**
  1. Visits **`testchambers.github.io/ObservationRoom`** → sees a 3-step visual guide and one big **"Download Observation Room (v0.1.0)"** button (direct link to the release zip published by `testchambers/ObservationRoom`).
  2. Extracts `ObservationRoom/` into `<Steam>\steamapps\sourcemods\` and restarts Steam. **Observation Room** appears natively in their Steam Library.
  3. Clicks **Play** in Steam. No launch options, no PowerShell SmartScreen prompts, no touching `portal2/cfg/autoexec.cfg`. Existing mouse sensitivity, keybinds, and video settings carry over automatically.
  4. **First boot (~30s):** Keyboard-only main-menu card (`[1/2/3]`): consent (+ optional auto-read of Steam Portal 2 hours), experience/FPS/input covariates, and a 1-screen Portal 2 Mechanics Quick Refresher.
  5. **Playing:** Presses `[ENTER]` to launch `Chamber 0` (Warmup Gate) → Part 1 (5 or 6 blinded chambers) → clean *"Part 1 Complete — take a break or continue"* checkpoint → Part 2 → optional `#13` Bonus.
     - No distracting countdown HUD in-chamber; gentle toast at `T - 2m` and `T = 30m`.
     - `[F9]` opens a clean Pause / Give-Up modal anytime.
     - Entering the exit elevator automatically finishes the chamber after ~1.5s, flushes the `.dem`, returns cleanly to the Main Menu (zero dark-elevator hang, zero `portal2.exe` restart!), and asks **2 keypresses** (seen before? + difficulty 1–5; +1 blocker keypress if unsolved).
  6. **Submission:** Silent background auto-upload after every chamber via `libcurl` → Cloudflare Worker + R2 (crash-safe retry on next boot). Local `submissions/<pid>/` is always persisted as an offline fallback (`[O]` opens the folder + manual drop page only if auto-upload is blocked/offline).
  7. **Uninstall:** Delete `sourcemods/ObservationRoom/`. Vanilla Portal 2 is 100% untouched.

### 1.2 User 2 — AI Researcher / Model Benchmarker (*"Test Chambers / `bendycode`"*)

- **Profile:** ML researcher or engineer on Linux (with Steam + Portal 2 installed) who wants to evaluate a frontier VLM or custom agent using our `bendycode` Python DSL and compare against the human baseline.
- **Target End-to-End UX (~3 commands, zero C++ bloat, zero 32-bit gRPC compiling!):**
  1. Visits **`testchambers.github.io/TestChamber`** (or goes straight to **`github.com/testchambers/TestChamber`**).
  2. Clones a **tiny, pure-Python repo** (zero `lib/ffmpeg`, zero `lib/SFML`, zero Visual Studio `.sln`, zero C++ source):
     ```bash
     git clone https://github.com/testchambers/TestChamber
     cd TestChamber && uv sync
     uv run testchamber setup --suite suite_v1
     ```
     - `setup` fetches the **pinned prebuilt Linux `sar_harness.so`** from `testchambers/SourceAutoRecord` GitHub Releases (verifying SHA-256!) and downloads the verified Workshop BSPs via `py/bsp_recon/workshop.py`.
     - *(Bonus isolation: installing the AI harness into `sourcemods/TestChambers/` keeps vanilla `portal2/` 100% untouched even if the researcher also plays Portal 2 or Observation Room.)*
  3. Runs their model against `benchmarks/suite_v1.json` (or Track B) using `bendycode`:
     ```bash
     uv run testchamber eval --suite benchmarks/suite_v1.json --mode egocentric --model <provider/model>
     uv run testchamber scorecard runs/<sweep>
     ```
  4. Gets paper-grade tables: separate `Gate (c00)` column, scored `pass@1`/`pass@2` with map-cluster bootstrap 95% CIs, solved-only median turns, `infra_errors`, and direct comparison to the human `casual`/`veteran` curves.

### 1.3 User 3 — Engine / Backend Contributor (*"SourceAutoRecord"*)

- **Profile:** Systems / C++ / Source Engine contributor working on Portal 2 build `10256+` offsets, `src/Features/Harness/` (32-bit gRPC), or `src/Features/ObservationRoom/` (in-game HUD, `.dem` lifecycle, SteamAPI).
- **Target UX:** Works purely inside **`github.com/testchambers/SourceAutoRecord`** (clean fork of `p2sr/SourceAutoRecord` — zero mod assets, zero Python SDK, zero benchmark curation). One upstream merge keeps both plugins current; one CI workflow builds and publishes raw plugin binaries (`observation_room.{dll,so}` and `sar_harness.so`) consumed downstream by `ObservationRoom` and `TestChamber`.

---

## 2. Locked 4-Repo Producer/Consumer Architecture (`p2sr/smsm` Pattern)

`SourceAutoRecord` is strictly the **C++ plugin producer** (just `.so`/`.dll` binaries + `SHA256SUMS.txt`). Mod packaging does **not** belong inside SAR, and Python benchmark tooling does **not** belong inside SAR. Both `ObservationRoom` and `TestChamber` are peer **consumer repos** that pull pinned binaries from `SourceAutoRecord` Releases over plain HTTPS with SHA-256 verification (**zero cross-repo PAT tokens needed!**):

| Repo | Role & Audience | Contents | Releases / Output |
|---|---|---|---|
| **`testchambers/SourceAutoRecord`** | **C++ Plugin Producer** (User 3 — behind the veil) | Pure fork of `p2sr/SourceAutoRecord` + `src/Features/Harness/` (`#ifdef OR_BUILD_HARNESS`) + `src/Features/ObservationRoom/` (`#ifdef OR_BUILD_OBSERVATION_ROOM`). Zero mod files, zero Python. | GitHub Releases publish raw plugin binaries + `SHA256SUMS.txt`:<br/>• `observation_room.dll` (Win x86)<br/>• `observation_room.so` (Lin 32-bit)<br/>• `sar_harness.so` (Lin 32-bit gRPC) |
| **`testchambers/ObservationRoom`** | **Portal 2 Mod Consumer** (Human mod packaging & maintainer repo) | Pure Portal 2 mod: `gameinfo.txt`, `addons/observation_room.vdf`, `manifest.json`, author-original `maps/c00.bsp`, custom mod assets/logo, pinned `plugin_release.json` (tag + SHA-256), `scripts/package_mod.py` (downloads pinned `.dll`/`.so` from `SourceAutoRecord` Release + zips cleanly), optional `worker/` (~80 LOC Cloudflare Worker if Option B). | GitHub Releases publish ready-to-extract **`ObservationRoom-vX.Y.Z.zip`** (public Workshop mode; private beta zips assembled locally with blinded `c01..c12.bsp` via same script). |
| **`testchambers/TestChamber`** | **Python AI Toolkit Consumer** (User 2 — AI Researchers) | Pure Python + JSON: `py/bendy/`, `py/testchamber/`, `py/p2harness/`, `py/bsp_recon/`, `py/observation_room/` (`.dem` parser + PII scrubber), `benchmarks/suite_v1.json`, `SKILL.md`, pinned `harness_release.json` (tag + SHA-256). | `uv` / PyPI-ready Python toolkit; `testchamber setup` pulls pinned `sar_harness.so` from `SourceAutoRecord` Release. |
| **`testchambers/testchambers.github.io`** | **Unified Static Website** (Front door for all 3 personas) | Single HTML/CSS/JS repo (zero 4-repo CSS duplication) serving:<br/>• `/` — Overview + doorways<br/>• `/ObservationRoom` — 3-step human install + direct download link to `ObservationRoom` Release zip<br/>• `/TestChamber` — AI `bendycode` quickstart + docs<br/>• `/leaderboard` — Static `leaderboard.json`<br/>• `/contributing` — C++ contributor guide (`SourceAutoRecord`) | GitHub Pages at `https://testchambers.github.io` |

### Key Pull-Model Benefit (Zero Cross-Repo CI Friction)
- **Consumer pulls from producer (never producer pushing to consumer):** Neither `ObservationRoom` nor `TestChamber` needs cross-repo secrets/PATs. Each consumer commits a 5-line lockfile (`plugin_release.json` / `harness_release.json`) pinning a `SourceAutoRecord` release tag + SHA-256 checksums, and pulls the binary over public HTTPS.
- **Clean phasing:**
  - **Step 2 (Now — Human Beta):** Add `src/Features/ObservationRoom/` + dual-target `Makefile`/`CI.yml` in `SourceAutoRecord` (cuts `plugin-v0.1.0`), create the clean `testchambers/ObservationRoom` mod repo + `testchambers/testchambers.github.io`, and ship `ObservationRoom-v0.1.0.zip`.
  - **Step 3 (Pre-Public AI Release):** Extract `py/` + `benchmarks/` out of `SourceAutoRecord` into pure-Python `testchambers/TestChamber` pinned to `SourceAutoRecord` Releases, leaving `SourceAutoRecord` 100% C++.

---

## 3. Locked Protocol Parameters (`suite_v1`)

| Parameter | Locked Value |
|---|---|
| **Suite** | `benchmarks/suite_v1.json` (`13/13 PASS` live on Portal 2 build `10256`) |
| **Structure** | **1 Competence Gate** (`c00` *Dual-Role Laser*, `3750451721`) + **11 Scored Chambers** (`c01..c11`, `5 + 6` tier-balanced counterbalanced blocks) + **1 Unscored Bonus** (`c12` *Reliquiae #11*, `2057494469`) |
| **Scored Block Partition** | **Block A (5):** `c01` (*Reiteration*, Easy), `c03` (*Gate*, Med), `c04` (*No Elements 01*, Med), `c07` (*Azorae's Pinpoint*, Hard-Tricky), `c10` (*Reliquiae #1*, Hard-Large).<br/>**Block B (6):** `c02` (*Some Logic Required*, Easy), `c05` (*No Elements 03*, Med), `c06` (*Simplified*, Med), `c08` (*Azorae's Stride*, Hard-Tricky), `c09` (*Paradigm*, Hard-Tricky), `c11` (*Reliquiae #4*, Hard-Large). *(Separates all sibling series: No Elements 01/03, Azorae Pinpoint/Stride, Reliquiae #1/#4.)* |
| **Time Cap `τ`** | **`30 min` (`1800s`)** uniform cap; voluntary give-up allowed after ~5 min (always right-censored at `1800s` in KM/RMST); dual preregistered **`solve@20m` (`1200s`) + `solve@30m` (`1800s`)** active `.dem` reporting. |
| **Stratification** | Core headline cohort: `casual` + `veteran` (`N ≥ 12`, target `16–18`); `novice` (`<2h` or failed `c00`) reported separately in appendix. |

---

## 4. `sourcemods/ObservationRoom/` Mod Packaging (User 1)

### 4.1 Directory Layout

Installed at `<SteamPath>/steamapps/sourcemods/ObservationRoom/` (Windows) or `~/.local/share/Steam/steamapps/sourcemods/ObservationRoom/` (Linux):

```text
sourcemods/ObservationRoom/
├── gameinfo.txt                  # Mounts mod first + vanilla portal2 + portal2/bin
├── manifest.json                 # Suite config (blinded in beta; Workshop IDs in public)
├── observation_room.dll          # Windows x86 release plugin (CI build, zero gRPC)
├── observation_room.so           # Linux 32-bit release plugin (CI build, zero gRPC)
├── addons/
│   └── observation_room.vdf      # Native build 10256+ auto-load (zero autoexec mutation)
├── maps/
│   └── c00.bsp .. c12.bsp        # Private beta ONLY (never committed to public git; c00 author-original)
├── cfg/                          # Runtime Source config (inherits portal2 read-only on first boot)
├── demos/                        # Runtime recorded .dem segments
└── submissions/                  # Runtime per-participant sidecars & exportable bundle
```

### 4.2 Exact `gameinfo.txt` & `addons/observation_room.vdf`

`gameinfo.txt`:
```vdf
"GameInfo"
{
	game        "Observation Room"
	title       "OBSERVATION ROOM"
	GameData    "portal2.fgd"
	gamelogo    1

	SupportsDX8 0
	SupportsXbox360 0

	FileSystem
	{
		SteamAppId      620
		ToolsAppId      211
		SearchPaths
		{
			Game        |gameinfo_path|.
			Game        "|gameinfo_path|../../common/Portal 2/update"
			Game        "|gameinfo_path|../../common/Portal 2/portal2_dlc2"
			Game        "|gameinfo_path|../../common/Portal 2/portal2_dlc1"
			Game        "|gameinfo_path|../../common/Portal 2/portal2"
			Game        portal2_dlc2
			Game        portal2_dlc1
			Game        portal2
		}
	}
}
```

`addons/observation_room.vdf` (matching upstream `docs/web/sar.vdf` + build `10256` `DeferLoad()`):
```vdf
"plugin"{"file" "observation_room"}
```

- **Zero vanilla `portal2/` mutations (verified live on Portal 2 build `10256`):**
  - Portal 2 only auto-loads `MOD/addons/*.vdf` (so `portal2/addons/sar.vdf` and `ObservationRoom` coexist cleanly; the `SAR::Load()` double-SAR guard stays as defense-in-depth).
  - Ship a blank `ObservationRoom/cfg/autoexec.cfg` so a speedrunner's `portal2/cfg/autoexec.cfg` (or RL harness autoexec) never bleeds into the study mod.
  - Because Portal 2 stores Steam Cloud binds in `Steam/userdata/<id>/620/remote/cfg/config.cfg` (not `portal2/cfg/`), Step 2B performs a one-time read-only inherit of `config.cfg` (stripping `exec autoexec`) via `ISteamUser::GetUserDataFolder()` on first boot so existing mouse sensitivity and keybinds carry over.
  - On Linux, Source lowercases the full path when writing `maps/soundcache/_master.cache` (triggering a ~133s rebuild on case-sensitive filesystems if absent); pre-seeding `maps/soundcache/_master.cache` from `portal2_dlc2` avoids the stall.
- **Map delivery split (and first-boot auto-download):**
  - **Private Beta (Paper Human Study):** Bundle blinded `maps/c00.bsp..c12.bsp` inside the private release zip; `manifest.json` has zero Workshop IDs, titles, or tiers.
  - **Public Post-Paper Release / First-Boot Auto-Download (to explore in Step 2C/public release):** Bundle only author-original `c00.bsp` (`3750451721`) in git so `ObservationRoom.zip` stays ~2 MB and 100% copyright-clean; on first launch, detect missing chambers and auto-download them in-game with a `"Downloading chambers (k/13)..."` overlay via `ISteamUGC::DownloadItem` (or fallback `workshop.py`) with SHA-256 verification.

---

## 5. Thin C++ Plugin (`src/Features/ObservationRoom/`)

All custom C++ lives strictly inside `src/Features/ObservationRoom/` (~750 LOC across 4 cohesive modules) plus ~15 LOC of guarded wiring in `SAR.cpp`, `Server.cpp`, `SteamAPI.cpp`, and `Game.cpp`:

| File | Responsibility | Target LOC |
|---|---|---|
| `State.hpp/.cpp` | Atomic `or_state.json`, `participant_id` (`OR-XXXXXXXX`), consented `localconfig.vdf` playtime parser, `config.cfg` + `video.txt` first-boot inherit, counterbalanced `5+6` schedule, cumulative timers, `pending_uploads` queue | ~220 |
| `Overlay.hpp/.cpp` | `ObservationRoomHud : public Hud` (`Surface.hpp` + `Toasts.cpp`), rising-edge `InputSystem::IsKeyDown` state machine for onboarding, lobby, `[F9]` modal, and post-chamber check-in | ~230 |
| `Uploader.hpp/.cpp` | Background `libcurl` worker (`AutoSubmit.cpp` pattern), raw binary upload + `X-OR-*` headers + SHA-256 + backoff retry + `[O]` offline folder/link fallback | ~160 |
| `ObservationRoom.hpp/.cpp` | Feature wiring, `Server::AcceptInput` `@relay_pti_level_end.Trigger` hook, `.dem` start/stop lifecycle, `SAR_UNLOAD` flush | ~150 |

### 5.1 Minimal Upstream Touchpoints (~15 LOC)

1. **`src/Modules/SteamAPI.cpp:36-43` (bug fix):** Resolve `SteamAPI_SteamUser_v021` *before* the `if (!g_timeline) return false;` early exit so `steam->SteamUser` works on Linux and older Steam clients.
2. **`src/Modules/Server.cpp:593` (`AcceptInput` hook):** Inside `#ifdef OR_BUILD_OBSERVATION_ROOM`, call `ObservationRoom::OnEntityInput(entName, className, inputName, parameter.ToString());` right beside `SpeedrunTimer::TestInputRules(...)`.
3. **`src/SAR.cpp`:** `#ifdef OR_BUILD_HARNESS` guards `Harness`; `#ifdef OR_BUILD_OBSERVATION_ROOM` registers `ObservationRoom`, sets `SAR_PLUGIN_SIGNATURE = "ObservationRoom"`, `or_deferred_load`, and runs the double-SAR guard.
4. **`src/Game.cpp:80`:** Add `|| Utils::ICompare(modDir, "observationroom")` fallback.

### 5.2 Idempotent State Machine (`submissions/<pid>/or_state.json`)

Written atomically (`write .tmp` + `std::filesystem::rename`) on every state transition and every 30s during active play, using SAR's bundled `Utils/json11.hpp`:
- **Pseudonymous `participant_id`:** `OR-<8 hex>` generated once on first boot (+ optional locally salted `sha256("or-v0:" + SteamID64)` via `ISteamUser::GetSteamID()` for dedup; raw `SteamID64` is never saved or transmitted).
- **Consented AppID `620` playtime lookup (read-only):** Only if participant accepts on Onboarding Screen 1: uses `ISteamUser::GetUserDataFolder()` (`src/Utils/SDK/Other.hpp:218`) → `../../config/localconfig.vdf` (with `HKCU\Software\Valve\Steam\SteamPath` / `~/.local/share/Steam` fallback) and reads `"apps" -> "620" -> "Playtime"` (minutes → hours to `0.1h`).
- **Counterbalanced schedule:** `c00` fixed first; parity of `participant_id` chooses `Block A → Block B` vs. `Block B → Block A`; deterministic shuffle within each block; `#13` bonus (`c12`) offered optionally after Part 2.
- **Cumulative active ticks & wall-clock timers:** Tracked across pauses/crashes/reloads; never reset on death or `restart_level`.
- **Crash recovery:** On next boot, any non-null `active_attempt` is finalized as `outcome: "crashed"`, its `demos/<stem>*.dem` segments (including `playbackTicks == 0` crash demos!) are discovered and recorded in `attempts.jsonl`, and `current_index` stays on that chamber with remaining time budget intact.

### 5.3 Keyboard-Driven `Surface.hpp` + `Toasts.cpp` UI

Zero ImGui, zero DX9/GL hooks. One `ObservationRoomHud : public Hud(HudType_Menu | HudType_InGame | HudType_Paused, false)` using `surface->DrawRect` / `surface->DrawTxt` and rising-edge `inputSystem->IsKeyDown` polling (`1–5`, `ENTER`, `F9`, `O`, `Q`, `ESC`):

1. **Onboarding (Main Menu, first boot, ~30s):** 4 compact `[1/2/3]` cards — Consent + optional VDF playtime read → P2 experience & FPS familiarity → Input device → 1-screen Portal 2 Mechanics Quick Refresher (synced with frozen `SKILL.md`).
2. **Lobby (Main Menu):** Progress (`Gate` / `Part 1` / `Part 2` / `Bonus`), live sync status (`All synced` / `Uploading N...` / `Offline — press [O] to submit manually`), `[ENTER]` Play Next Chamber, `[Q]` Quit.
3. **In-Chamber Playing:** Hidden timer; `toastHud.AddToast("or", ...)` at `T - 2m` and `T = 30m` (never force-quits); `[F9]` opens pause modal (`setpause`: `[1]` Resume, `[2]` Pause for Later, `[3]` Give Up — with 1-key confirmation if active time `< 5m`).
4. **Auto-Triggered Post-Chamber Check-In:** Direct hook on `@relay_pti_level_end.Trigger` → `Scheduler::InHostTicks(90, ...)` (~1.5s elevator door close) → `engine->demorecorder->Stop()` (`0x07` + `0xFE` flush) → `sar_record_at -1` → `disconnect` to Main Menu (eliminates `-nosteam` dark-elevator hang & inter-chamber restarts!) → **2 keypresses** on solve (`seen_before`, `difficulty_1_to_5`), **3 keypresses** on give-up/time-cap (`+ primary_blocker`).

### 5.4 Clean `.dem` Recording Lifecycle

Set before every `map <code>`:
```text
sv_cheats 0
sar_record_prefix "demos/"
sar_record_mkdir 1
sar_demo_overwrite_bak 1
sar_autorecord 1
sar_record_at_increment 0
sar_record_at 0
sar_record_at_demo_name "<pid>_<order:02d>_<chamber>_a<attempt>"
sar_on_exit "stop"
map <chamber_code>
```

---

## 6. Locked Submission Pipeline (`$0/mo` Cloudflare Worker + R2 + Local Fallback)

### 6.1 Primary: Silent Auto-Upload (~80 LOC Cloudflare Worker + R2, `$0/mo` Free Tier)

- **Why Cloudflare Worker + R2 (and NOT embedded Google Drive creds):**
  - **Cost:** `$0.00/mo` on Cloudflare's free tier (10 GB R2 storage/mo, 1M Class A writes/mo, 100k Worker req/day, `$0` egress — 20 volunteers × 13 chambers × ~15 MB ≈ 3–4 GB, well inside free limits; requires a card on file to unlock R2).
  - **Security:** Never embed Google OAuth refresh tokens or Service Account private keys inside a distributed `.dll` (trivial to extract via `strings`, and DLLs get scanned by VirusTotal/Defender WDSI). A Worker holds R2 bindings server-side and exposes only a narrow, write-only, rotatable `COHORT_TOKEN` to the client.
  - **Memory safety (raw binary > `multipart/form-data`):** Cloudflare Workers Free caps RAM at 128 MB; `request.formData()` on a 25 MB upload spikes RAM to ~50–75 MB. Sending **1 file per request** as raw binary body + headers stays lean and simplifies `Uploader.cpp`.

#### Wire Contract (`POST /api/v1/upload` + `GET /api/v1/health`)

| Header | Required | Validation Rule |
|---|---|---|
| `Authorization` | Yes | `Bearer <COHORT_TOKEN>` (constant-time compare against Worker secret `env.COHORT_TOKEN`) |
| `X-OR-Participant` | Yes | `^OR-[0-9A-F]{8}$` (strict regex blocks R2 key traversal) |
| `X-OR-Kind` | Yes | `dem` \| `attempt` \| `participant` |
| `X-OR-Chamber` | If `dem`/`attempt` | `^c[01][0-9]$` |
| `X-OR-Attempt` | If `dem`/`attempt` | `^[1-9][0-9]?$` |
| `X-OR-Segment` | If `dem` | `^[1-9][0-9]?$` |
| `X-OR-Sha256` | Yes | `^[0-9a-f]{64}$` (verified against `crypto.subtle.digest("SHA-256", buf)`) |
| `Content-Length` | Yes | `dem`: `1073 <= len <= 26214400` (25 MB); `attempt`/`participant`: `2 <= len <= 65536` (64 KB) |

- **Server-side checks:**
  1. **Rate limit:** 1 free Cloudflare WAF Rate Limiting rule on `/api/v1/upload` (`30 req / 60s per IP` → `429`).
  2. **Magic / JSON check:** `dem` first 8 bytes must equal `HL2DEMO\0` (`48 4C 32 44 45 4D 4F 00`); `attempt`/`participant` must `JSON.parse()` cleanly and match `X-OR-Participant`.
  3. **Idempotent R2 keys (zero DB):**
     - `submissions/<pid>/participant.json`
     - `submissions/<pid>/<chamber>_a<attempt>.json`
     - `submissions/<pid>/<chamber>_a<attempt>_s<segment>.dem`
  4. **Response:** `200 {"ok": true, "key": "<r2_key>", "bytes": <n>, "sha256": "<hex>"}`.
- **Client retry (`Uploader.cpp`):** Reuses `AutoSubmit.cpp` worker-thread pattern (`CURLOPT_TIMEOUT = 120`). `200` removes item from `pending_uploads`; `5xx`/`429`/network error retries with backoff (`2s, 8s, 30s`) and automatically retries again on next game boot; `400`/`401`/`413` logs error and drops.

### 6.2 Offline / Firewall Fallback (Always-On Local Bundle + `[O]` Manual Drop)

Every `.dem`, `participant.json`, and `attempts.jsonl` is **always** written locally to `submissions/<pid>/` before upload is attempted. If a tester plays offline or hits a strict corporate firewall (e.g., pending uploads remain after backoff), the Lobby displays:
`Offline / Upload paused (N files pending) — Press [O] to open folder & manual upload page`
Pressing `[O]` invokes `ShellExecuteA` (Windows) / `xdg-open` (Linux) on both `submissions/<pid>/` and the optional `fallback_drop_url` in `manifest.json` (e.g., a zero-login Dropbox File Request or Google Drive link). Zero data loss even with zero internet.

---

## 7. Offline `.dem` Parser (~150 LOC Pure Python `struct`) + 4-Vector PII Scrubber

Lives in `py/observation_room/dem_parser.py` (moves with `py/` + `benchmarks/` into `testchambers/TestChamber` in Step 3; zero external dependencies; byte-accurate mirror of `DemoParser.cpp`, `EngineDemoRecorder.cpp`, `Server.cpp`, `TimescaleDetect.cpp`, `Checksum.cpp`):

- **Crash-safe streaming:** Parses 1072-byte Source Protocol 4 header (`<8sii260s260s260s260sfiii`), ignores `header.playbackTicks`, streams packets until `0x07` Stop or EOF, catching truncated crash tails cleanly (`truncated_crash_demo = True`).
- **Extracted signals:**
  - `0x03`/`0x04` entity inputs → deterministic solve proof (`@relay_pti_level_end.Trigger`, `@transition_from_map.Trigger`, `ReadyForTransition`, `ChangeLevel`) + `solve_tick`.
  - `dem_active_s` stitched across segments ordered by `(0x0B UTC, attempt, segment)`, trimming at `solve_tick` (removes post-solve elevator ticks).
  - `0x05` portals `(tick, slot, color, x, y, z)`, `0x02` initial cvars (`sv_cheats` audit), `0x01` timescale drift (`>10%` over 30 ticks), `0x0B` UTC stamps, `0x07` + trailing `0xFE` Ed25519 clean-close check.
- **Reconciliation rules:**
  - `dem_solved` overrides self-report; dual preregistered **`solved_at_20m` (`<= 1200s`)** and **`solved_at_30m` (`<= 1800s`)**.
  - Voluntary give-ups always right-censored at `1800s` in KM / RMST (`early_give_up` logged separately if `active_s < 300s`).
  - `pause_overhead_s = cum_wall_s - dem_active_s - 10 * num_launches`; flag `pause_anomaly = pause_overhead_s > 120s`.
- **4-vector PII scrubber (verified against C++ source):**
  1. `header.clientName` (bytes `276..536`)
  2. SAR `0x02` initial cvar `"name"`
  3. SAR `0x0C` file checksum absolute paths (`Checksum.cpp:530`)
  4. SAR `0x11` VPK internal checksum absolute `vpkPath` (`Checksum.cpp:540`)
  - Mandatory post-scrub byte scan asserting zero `C:/Users/`, `C:\Users\`, `/home/`, `/Users/`, or original `clientName` matches. Raw `.dem`s stay private; public artifacts ship anonymized JSONL + metrics (verifying `0xFE` signatures on raw `.dem`s first).

---

## 8. `testchambers.github.io` Unified Static Site & Microsoft Defender Hygiene

- **One static repo serving clean sub-routes** (plain HTML/CSS + ~100 LOC vanilla JS reading static `data/leaderboard.json` generated offline by `scorecard.py` + `dem_parser.py` — zero 4-repo Pages fragmentation):
  - **`/` (Landing):** Conservative upper-bound framing + 3 clean doorways (**Observation Room**, **TestChamber**, **Leaderboard**) + contributor link.
  - **`/ObservationRoom` (Human Players):** 1-click **"Download Observation Room"** button (direct link to `testchambers/ObservationRoom` GitHub Release zip), 3-step `sourcemods` install guide, 1-page Mechanics Quick Refresher (synced with frozen `SKILL.md`), privacy FAQ. Humans never have to navigate a GitHub repo.
  - **`/TestChamber` (AI Researchers):** `bendycode` DSL overview + 3-command setup (`git clone testchambers/TestChamber` → `uv sync` → `uv run testchamber setup` → `eval` + `scorecard`).
  - **`/leaderboard`:** Static `data/leaderboard.json` table — dedicated `Gate (c00)` column, scored `pass@1`/`pass@2` + map-cluster bootstrap 95% CIs + solved-only median turns + `infra_errors`, alongside human `casual`/`veteran` `solve@20m`, `solve@30m`, KM median, and `RMST(30m)`.
  - **`/contributing` (or direct link to `github.com/testchambers/SourceAutoRecord`):** C++ engine build guide (`make harness`, `make observation-room`, MSBuild Windows x86, upstream SAR merges).
- **Microsoft Defender false-positive hygiene:**
  - Freeze immutable release tag (`v0.1.0`) from GitHub Actions `build-win` in `SourceAutoRecord` before cohort rollout.
  - Submit `observation_room.dll` + SHA-256 to `https://www.microsoft.com/en-us/wdsi/filesubmission` (*Software developer → Incorrectly detected as malware*) 24–48h before volunteer #1 downloads.
  - Publish `SHA256SUMS.txt` on the GitHub Release page.

---

## 9. Chunked Implementation Plan (Post-Alignment)

1. **Step 2A — Dual-Target C++ Producer Wiring (`SourceAutoRecord`):** Add `#ifdef OR_BUILD_HARNESS` / `OR_BUILD_OBSERVATION_ROOM` guards (`SAR.cpp`, `Server.cpp`, `SteamAPI.cpp`, `Game.cpp`), dual `Makefile` targets (`make harness` + `make observation-room`), and clean `CI.yml` publishing raw plugin binaries (`observation_room.dll`, `observation_room.so`, `sar_harness.so` + `SHA256SUMS.txt`). Verify both targets build cleanly and `observation_room.so` loads natively on Linux Portal 2 build `10256`.
2. **Step 2B — Plugin Core (`src/Features/ObservationRoom/` in `SourceAutoRecord`):** `or_state.json`, consented `localconfig.vdf` lookup, `config.cfg` + `video.txt` first-boot inherit, counterbalanced `5+6` scheduler, keyboard `Surface.hpp` UI + `or_*` commands for native `.res` menus, `@relay_pti_level_end.Trigger` hook, `.dem` lifecycle. (Full discussion & engine notes in `brainstorm/observation_room_step2b_notes.md`.)
3. **Step 2C — Mod Packaging Repo (`testchambers/ObservationRoom`) + Cloudflare Worker:** Create `testchambers/ObservationRoom` (`gameinfo.txt`, `addons/observation_room.vdf`, `manifest.json`, author-original `c00.bsp`, `plugin_release.json`, `scripts/package_mod.py` pulling pinned `.dll`/`.so` by SHA-256) + deploy the ~80-LOC `$0/mo` Cloudflare Worker + R2 bucket + wire `Uploader.cpp` (with `[O]` local fallback).
4. **Step 2D — Offline `.dem` Parser (~150 LOC) + Tests:** `py/observation_room/dem_parser.py` + 4-vector PII scrubber + unit tests on live build `10256` demos.
5. **Step 2E — `testchambers.github.io` + Windows 10/11 Soak & Defender Submission:** Unified multi-route static site (`/ObservationRoom`, `/TestChamber`, `/leaderboard`, `/contributing`), 13-map Windows smoke-test, Microsoft WDSI DLL submission, freeze `v0.1.0`.
6. **Step 3 — Extract Pure-Python `testchambers/TestChamber` Repo (Pre-Public AI Release):** Split `py/` + `benchmarks/` cleanly out of `SourceAutoRecord` into `testchambers/TestChamber`, pinned to `SourceAutoRecord` Releases by SHA-256 so AI evaluators never clone C++ SAR and `SourceAutoRecord` stays 100% pure C++.
