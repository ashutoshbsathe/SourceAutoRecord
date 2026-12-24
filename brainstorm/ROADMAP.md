# ROADMAP — START HERE

**The single source of truth for project state, milestones, and decisions.** The other
docs hold the detailed design; this file is the index + tracker over them. If something
here disagrees with a detail doc, fix one of them — don't let them drift.

---

## What this is

A **frozen-LLM/VLM reasoning benchmark on Portal 2**. We hand an *untrained* model a clean
percept (the chamber, visually annotated + a structured entity list) and reliable actuators
(macro verbs like `go_to mark=N`), and measure whether it can solve chambers. The thesis:
**when perception + actuation are handed to the model for free, is the bottleneck reasoning
or perception — and when it fails, which one?** Macros draw the line at *local (engine) vs
global (model)*, so a reasoning gap is cleanly separable from a locomotion gap. Methodological
cover: Demaine et al. 2018 (cube+button+door alone is PSPACE-complete).

---

## Top of mind (2026-12-24) — AI EVAL PROTOCOL, MULTI-PROVIDER HARNESSES & PRE-SWEEP CHECKLIST

**Plan while the `ObservationRoom` human study accumulates submissions slowly (`6` participants / `15` `.dem`s synced in R2 as of 2026-12-24):** run a low-cost **4-system `egocentric` holiday teaser** (`gemini-4-neon` pilot first → `gemini-4-carbon` + `claude-opus-5-6` + `gpt-6.3-astra`, all at `medium` thinking/effort, `k=1` × 13 maps = 52 episodes, `10 min` active inference cap, `~$80–$135`) to motivate internal GDM sponsorship for full `k ≥ 4` (`30 min`) sweeps — see full spec in **[`holiday_teaser_plan.md`](holiday_teaser_plan.md)**.

- **1. Immediate Pilot (Antigravity / Gemini, already wired & green):**
  - Run a small `k=1` or `k=2` pilot (`gemini-4-hydrogen`, then `gemini-4-carbon` / `gemini-4-neon`) across `suite_v1.json` (`c00` Gate + 11 scored `c01`–`c11` + `c12` Bonus) to shake out map bugs, `SKILL.md` blind spots (e.g. `c05` portal funneling), and realistic turn/wall-clock ranges before spending paid OpenAI/Anthropic credits on runs that a prompt tweak would invalidate.
  - Confirm primary `--obs-mode` track (`egocentric` vs `global` — note `eval.py` currently defaults to `global`).
- **2. Small Pre-Sweep Fixes in `TestChamber` (do before formal `k=4` sweeps):**
  - **Per-turn wall-clock logging (`testchamber/driver.py`):** log `elapsed_wall_s`, `llm_time_s`, and `exec_time_s` on every `turn` record in `episode.trajectory` (currently only total `wall_time_s` is written in `summary`). Everything else (`prompt_text`, `raw_reply`, `thinking`, `sdk_events`, `usage`, `code`, `trace`, `ckpts`, `ledger`, `stop_reason`, plus `result.json` `status`/`infra_error`) is already persisted, enabling full retroactive analysis.
  - **Time + turn + cost budgeting (`driver.py` / `eval.py`):** raise `max_turns` high enough not to artificially clip solving models (e.g. `100`, removing arbitrary `bendycode`-specific turn ceilings) and add a hard episode wall-clock cap (`--max-wall-time`) plus an optional token/USD safety circuit breaker. Start the Antigravity pilot at **`30min` (`1800s`)** matching humans; only bump formal sweeps to `60min` (`3600s`) if pilot trajectories show genuine late-stage progress rather than dead loops — and always slice headline human-vs-AI comparisons at **`@20m` and `@30m`** (treating `@60m` strictly as an extended-budget curve) alongside deterministic curves (solve rate vs. turns, tokens/USD, in-game ticks). Also decide whether `max_rollbacks=5` stays or relaxes alongside higher turn limits.
  - **`.dem` stop-flush fix (`testchamber/session.py`):** port the 2-line raw `WaitCmd(4)` flush after `stop` in `demo_recording()` so `--record-demo` sweeps flush non-zero tick headers before teardown.
- **3. Multi-Provider Strategy (Gemini / Claude / OpenAI):**
  - Verified `google-antigravity` SDK (`google.antigravity.models`) only routes `GeminiAPIEndpoint` / `VertexEndpoint` natively; Claude & OpenAI need their own `ChatBackend` adapters (`openai` / `anthropic` are not yet in `TestChamber/pyproject.toml` or `.env`).
  - **Chosen framing — out-of-the-box frontier agent systems:** evaluate each lab's native coding-agent harness with default settings (varying only `model` and `thinking` level) — Antigravity SDK (`Gemini`), Claude Agent SDK / Claude Code (`Claude`), Codex SDK/CLI (`OpenAI`) — and **label leaderboard rows honestly as `System (Model + Harness)`**. This also makes the benchmark cleanly extensible to future realtime vision/motor harnesses evaluated on the exact same `suite_v1.json` chambers.
  - **Mandatory guardrails & compaction check for native harnesses:** enforce the same anti-cheat sandbox as `agy_backend.py` (isolated empty `scratch/` workspace, shell/`run_command` denied, no access to `.bsp`/harness source/web), verify reliable multi-PNG per-turn delivery (`obs_ckpt` + auto final frame) plus usage/thinking capture, and rely on each harness's native auto-compaction — **but run one 30-turn multimodal PNG stress test per harness** beforehand to verify accumulated frames do not trigger hard per-request image-count or payload `400` errors before token compaction fires.
  - **Billing / OpenRouter tradeoff:** OpenRouter is clean for a single unified chat or neutral scratchpad harness (1 credit card; pin `allow_fallbacks: false`), but fragile for native vendor harnesses (compaction, Responses API reasoning items, beta headers). Use direct provider API keys for native harnesses; optionally keep a thin neutral OpenRouter backend as an ablation to separate harness vs. model gain.
- **4. Safely Deferred Until Publication (post-hoc over saved trajectories):**
  - Patch `TestChamber/testchamber/scorecard.py` per [`publishing_and_eval_hygiene.md`](publishing_and_eval_hygiene.md) (exclude Gate `c00` + Bonus `c12` from headline `pass@k`, map-level cluster bootstrap 95% CIs, solved-only medians + survival curves, `infra_errors` worst-case bounds, failure-mode taxonomy).

---

## Top of mind (2026-12-24) — OBSERVATION ROOM PRE-PUBLIC ROLLOUT HYGIENE (POST-BETA CLEANUP)

**Keep beta `v0.1.3` zip frozen while Windows works; clear every local-hack / cross-OS packaging wart below before public rollout:**

- **Kill all install-time hacks that mask broken release zips:**
  - Remove the `ObservationRoom/install.sh` split-drive `sed` rewrite (`|gameinfo_path|../../common/Portal 2` → hardcoded `$PORTAL2_DIR`), which silently hid that the shipped zip's `gameinfo.txt` crashes on split-drive Linux Steam libraries (`Unable to load manifest file 'scripts/game_sounds_manifest.txt'` due to Valve's `launcher.so` `bin/linux32` single-directory strip leaving `baseDir = <Portal 2>/bin`).
  - Verified live on split-drive Linux and folded `Game ../update`, `Game ../portal2_dlc2`, `Game ../portal2_dlc1`, `Game ../portal2` into tracked `ObservationRoom/gameinfo.txt` so split-drive Linux + Windows both work out-of-the-box from raw zips; still need to remove the `install.sh` `sed` hack and cut a clean release zip.
  - **Pre-public gate:** always test the actual packaged release `.zip` verbatim (no `install.sh` intervention) on both Windows and split-drive Linux before tagging a public release.
- **Packaging & archive hygiene (Windows-built zips):**
  - Normalize LF line endings for `gameinfo.txt`, `addons/observation_room.vdf`, `cfg/*`, `resource/*` inside the packager (`scripts/package_mod.py`).
  - Preserve POSIX `0755` executable mode on `observation_room.so` inside zip metadata regardless of build OS.
- **Reconcile & audit Windows `v0.1.3` beta fixes:**
  - Review and clean up the ad-hoc Windows agent hotfixes and commit history from the `0.1.3` beta sprint across `ObservationRoom` / `SourceAutoRecord` before cutting public release binaries.

---

## Top of mind (2026-12-17) — PHASE-3 SUITE_V1 CURATED (12 MAPS), PORTABLE HOME-PC BRING-UP & PROBE READY

Scoped Phase 3 into a clean two-track benchmark: **(Track A)** a curated **12-map human-grounded suite** ([`benchmarks/suite_v1.json`](../benchmarks/suite_v1.json)) paired with blind human `.dem` baselines (stock upstream SAR `sar_autorecord 1` under a fixed per-map time cap, reporting both `solve rate` and `median solve time`), and **(Track B)** open community collections (e.g. *Demon Arisen*, *Azorae*, *Mikeastro*) runnable out-of-the-box with `batch.py` for broader model sweeps. Milestones 1–3 are shipped and modularized:

- **Harness Polish & Safety Guards:**
  - `SKILL.md`: fixed turret-drop pitch guidance (level/slightly up, matching `Context.cpp:193`) + verified-solvable policy.
  - `give_up()` disabled by default (`--allow-give-up` off → raises catchable `ActionError('GIVE_UP_DISABLED')`, removed from nudge prompt, declares solvable in initial prompt).
  - Hard timeouts & caps: `--turn-timeout 300` (`SIGALRM` → `TURN_TIMEOUT`), `--max-actions-per-turn 2048` (`TURN_ACTION_LIMIT`), `--api-timeout 300` (`asyncio.wait_for` + `conversation.cancel()`), gRPC timeouts on `reset(60s)` / `observe(30s)`.
  - Optional `--record-demo` (default **off**): native Source `record`/`stop` moving `.dem` segments into `<ep_dir>/demos/` (zero pause bloat since `SetAdvancing` zeros `host_frametime`).
- **Parallel Batch Runner, Scorecard & Live-Boot Probe:**
  - `py/testchamber/batch.py`: `spawn`-isolated pool of persistent `GameInstance` workers (`--workers 2..8 --k 4`), staggered boot, `SIGTERM` teardown, process recycling, atomic `result.json` resume (100% pause/resume-safe across sessions/machines), `.p2sav` pruning.
  - `py/testchamber/scorecard.py`: unbiased `pass@1`/`pass@2`/`pass@4` + per-map `c/n`, tier rollups, efficiency/token/cache/rollback stats, top `ActionError`s, and side-by-side multi-sweep comparison.
  - `py/testchamber/probe.py`: fast zero-LLM live-boot verifier (`PYTHONPATH=py uv run python -m testchamber.probe benchmarks/suite_v1.json`) — boots all 12 maps, clears arrival airlocks, checks panels/`@exit_door`, and saves initial annotated frames to `runs/probe_v1/`.
- **Modularization Pass (Pass A Python `b1bffdcb` + Pass B C++ `55486635`):**
  - **Python (`py/testchamber/`):** extracted `session.py`, `airlock.py`, `scene_fmt.py`, `diff.py`, and `assets/vis.{css,js}` (`bendy.py` `1421 → 1120`, `world.py` `1199 → 1015`, `vis.py` `1281 → 837`, `eval.py` `383 → 318`, `batch.py` `382 → 344`).
  - **C++ (`src/Features/Harness/`):** split `Portal2HarnessImpl.cpp` (`1282 → 408`) into `ObserveBuilder.cpp` + `HarnessRaycast.{hpp,cpp}` (+ `IsHarnessOffMainThread` in `HarnessThread.hpp`), and `PuzzleAnnotate.cpp` (`959 → 415`) into `SeenTracker.{hpp,cpp}` + `FieldCollector.cpp`.
  - *Remaining optional refactor backlog:* `smoke.py` (2,520 LOC — low churn since Phase 2 is closed).
- **Workshop Sieve, Playtester & Curated Suite (`py/bsp_recon/`, `benchmarks/`):**
  - `workshop.py`: cursor-paginates Workshop metadata (`QueryFiles/v1`), fetches explicit IDs (`GetDetails/v1`), parses local Steam `620_subscriptions.vdf`/`consumed.vdf`, downloads raw `VBSP` maps (954 top-1k `.bsp`s), and provides `download-suite benchmarks/suite_v1.json` for zero-Steam-login portable BSP installation.
  - `sieve.py`: multicore in-memory `srctools` recon over both Workshop dumps (`505 clean_peti`) and local subscribed BSPs (`scan-local`: 277 local → `139 clean_peti`, **606 total clean maps**), with calibrated mechanic-family bucketing and cubemap-stripped style detection.
  - `playtest.py` + `assets/playtest.html`: local HTTP playtest launcher (`127.0.0.1:8765`) prioritizing played/upvoted history (`My Played` / `Shortlist` / `All Clean`), harness-cvar reset + default-on SAR `.dem` autorecord, feedback store, and `batch.py`-compatible suite export.
  - **Curated [`benchmarks/suite_v1.json`](../benchmarks/suite_v1.json) (12 maps; 48 playtest reviews + 13 `maybe` backups in [`benchmarks/playtest_reviews.json`](../benchmarks/playtest_reviews.json)):**
    - **Easy (3):** `3750451721` *Dual-Role Laser (`testchamber_002`, author-original zero-contamination anchor)*, `885607481` *Reiteration*, `68466161` *Some Logic Required*.
    - **Medium (4):** `68457918` *Gate*, `129438766` *No Elements 01: Intro*, `129438874` *No Elements 03: Build*, `68459208` *Simplified*.
    - **Hard-Tricky (3):** `103109678` *Azorae's Pinpoint*, `1860304337` *Paradigm* (Demon Arisen), `2057494469` *Reliquiae #11*.
    - **Hard-Large (2):** `1985844780` *Reliquiae #1*, `2004870001` *Reliquiae #4*.
    - *Note:* earlier `portal2/playtest_demos/` were partial curation playtests and discarded — human baselines must come from fresh blind runs.
- **Home Linux PC Bring-Up (zero `/opt/p2-grpc32` rebuild needed):**
  1. `sar.so` (39 MB) is statically linked against gRPC/protobuf (only needs standard 32-bit `libc`/`libstdc++`). Copy `sar.so` → `$STEAM_ROOT/steamapps/common/Portal 2/portal2/sar.so`, `src/Features/Harness/autoexec.cfg` → `.../portal2/cfg/autoexec.cfg`, and `.env` (`STEAM_ROOT`, `STEAM_API_KEY`, `GEMINI_API_KEY`) → repo root.
  2. `git checkout yeeh && git pull && uv sync` (ensure `Portal 2` + `gamescope` installed).
  3. Install all 12 suite `.bsp`s cleanly: `uv run python py/bsp_recon/workshop.py download-suite benchmarks/suite_v1.json`.
  4. Verify all 12 maps live (~60s, zero LLM cost): `PYTHONPATH=py uv run python -m testchamber.probe benchmarks/suite_v1.json`.
  5. Run modest-PC-safe resumable sweeps (`--workers 2` or `4`, since API latency is ~95% of wall time and paused Portal 2 uses ~0% CPU):
     `PYTHONPATH=py uv run python -m testchamber.batch --maps benchmarks/suite_v1.json --k 4 --workers 2 --obs-mode egocentric --run-dir runs/suite_v1_ego_low`
     and inspect results with `PYTHONPATH=py uv run python -m testchamber.scorecard runs/suite_v1_ego_low`.
- **Verification:** `make -j$(nproc) && ./install.sh` (**0 warnings** in `Harness/`), `ruff check` & `ruff format --check` clean (29 files), `pytest -v py/tests` **30/30 passed**, live `batch.py` (`4/4` episodes `infra_errors=0`, `2/2` Dual-Role solves, `0` premature `give_up` on `--thinking low`, `--record-demo` verified), live 954-map + 277-local Workshop sieve & `playtest.py` verified, and full live Portal 2 **`smoke.py --gate all` 8/8 PASS (0 skipped)**.
- **NEXT (on home PC / after probe):**
  1. Run `testchamber.probe benchmarks/suite_v1.json` and inspect `runs/probe_v1/` — specifically verify **`Reliquiae #11`** custom Hammer materials (`white=8`, `realworldtextures/walls/deepcharcoal=24`) against `BspFilePanelSource.cpp`'s `IsWhiteTile`, and decide whether to keep/swap any map from the 13 `maybe` backups in `benchmarks/playtest_reviews.json`.
  2. Decide whether to add a 1-liner on **portal funneling** to `.agents/skills/bendy/SKILL.md` (flagged during *No Elements 03: Build*) or leave it for pure physics discovery.
  3. Collect blind human `.dem` baselines (friends via stock SAR `sar_autorecord 1` under a fixed 30–45 min/map cap) and run full `batch.py` + `scorecard.py` baseline & ablation sweeps (`egocentric` vs `global`, `rollbacks=0` vs `5`, `thinking=low` vs `high`).

---

## Top of mind (2026-12-15) — PHASE-2 LIVE VLM ERGONOMICS VERIFIED (17 RUNS), READY FOR PHASE 3

All stock PeTI puzzle mechanics are now **live-VLM verified in `obs_mode=egocentric`** across 17 runs on 16 unseen maps, closing Phase 2 with zero remaining C++ harness blockers:

- **Harness & Observability Polish (`e5c51969`..`16d92bdc` + default `--thinking low`):**
  - Rebuilt single-file HTML Trajectory Inspector (`py/testchamber/vis.py`: WebP q=88, deduplicated frame pool, interactive Z-colored SVG map + scrubber, token chart, full brain observability: System Prompt, Prompt Sent to Model, chronological `sdk_events` with thoughts & tool calls).
  - Fixed `OBS_EGOCENTRIC`-only `NavSkeleton` empty-flood bug via 8-neighbor LOS seed fallback (`src/Features/Harness/NavSkeleton.cpp`) — **0 `goto:NO_ROUTE`** across all 17 subsequent live runs.
  - Landed 4 live-pilot bug fixes (`16d92bdc`): `driver.py` executes only the last non-empty `bendycode` fence (`blocks[-1]`); `PropManipulation.cpp` runs `FindPlayerStandoff` (skipping the held prop) before `FreeGrab()` so blocked seats preserve grip; `bendy.py` catches silent death autosave reloads via `_last_server_tick`; `world.py` raises descriptive 1-based panel/entity `KeyError`; `agy_backend.py` caps empty-output retries (`ModelOutputRetryConfig(max_retries=5)`) and defaults `--thinking low`.
  - Prompt hygiene: delta-default `obs_ckpt()`, rich `+ panel S<id>` diffs, sweep folding, YAML frontmatter strip, `600k` compaction threshold, `SKILL.md` delta preference.
  - Saved clean Azorae's Stride egocentric trace + evergreen deepdive: [`noteworthy_trajectories/testchamber_azorae_ego_20261214_deepdive.md`](../noteworthy_trajectories/testchamber_azorae_ego_20261214_deepdive.md) (`.trajectory` + `.trajectory.html`).
- **Live VLM Element Coverage (egocentric, zero scripted cheating):**
  - **Proven live:** portals (`shoot` + `traverse`), cubes/spheres, floor/cube/ball/pedestal buttons, fizzlers, lasers, savestates & `DIED_ROLLBACK`, **hard light bridges** (11 hits), **faith plates** (13 hits, 4-plate aerial chains), **excursion funnels** (10 rides + 15 ops + caught falling blue gel), **white conversion gel** (`portal_gel` raycast + shoot + traverse), **`edge_jump`/`landed` reflex** (4/4 hits incl. while carrying a cube), **moving pistons** (`func_movelinear` + `place()` on top, `drift=0.4–0.5u`), and **live turret flank + grab + tip-kill** (`alive: True -> False`).
  - **Two minor notes parked for Phase 3 prompt/skill polish (no C++ bugs):**
    1. `SKILL.md` turret tip note says *"looking down"*, whereas Source refuses `+use` drop at steep downward pitch (`Context.cpp:193`); adjust when tuning Phase-3 prompt/skill.
    2. Under `--thinking low`, models hit `bendy.give_up()` prematurely (6/6 runs vs 1/9 on `high`); decide eval `give_up()` prompt policy for Phase 3 runs.
- **Verification:** `sar.so` rebuilt/installed (`0` warnings in `Harness/`), `ruff check` & `ruff format --check` clean, `pytest -v py/tests` **21/21 passed**, live Portal 2 `smoke.py --gate all` **8/8 PASS** (re-verified `g2,g7` after `16d92bdc`).
- **NEXT (Phase 3 — Workshop Scale-Up & Benchmark Science):**
  1. **Scrape Portal 2 Steam Workshop at scale** — target top ~10,000 maps via Steam Web API / `IPublishedFileService` + download + offline BSP recon/metadata pipeline.
  2. **Curate & stratify the benchmark suite** — clean single-player PeTI maps (auto-filter co-op `info_coop_spawn`, broken non-PeTI airlocks, custom VScript gimmicks, and contamination) across difficulty/mechanic tiers (T1/T2/T3).
  3. **Minimal resumable parallel batch eval runner + scorecard** over `GameInstance` (`instance_id=0..K-1`, `K=9` proven) for pass@k, token/tick efficiency, ablations (`global` vs `egocentric`, rollback budget, thinking level), and failure-mode taxonomy.

---

## Top of mind (2026-12-14) — PRE-PILOT CODEBASE DETOX (−5.1K LOC) & RECOVERABLE `DIED_ROLLBACK`

Before running the Phase-2 VLM pilot, we trimmed the repo down to a clean, minimal eval harness and fixed hazard-death rollback semantics:

- **Explicit Scope Cut — RL / `.hdem` / Demo-Render Pipeline Retired from Eval Harness (−~5,100 LOC):** The Phase-0 RL training stack (`py/rl/`, `py/train_rl_challenge.py`, `py/rl_challenge_env.py`, `py/vis/`), `.hdem` sidecar recording/reading (`HdemReader`/`HdemRecorder`, `py/hdem_*.py`), and demo-to-rollout rendering (`RolloutRecorder`, `RenderDemo` RPC, `py/render_demos.py`) plus unused unary `Act` RPC and the 3 leftover SAR demo hooks (`Client.cpp`, `EngineDemoRecorder.cpp`, `EngineDemoPlayer.cpp`) are removed from `yeeh`, and `pyproject.toml` is stripped to minimal eval deps. **RL / imitation work is intentionally scoped out of this minimal eval tool** — the complete Phase-0 RL + `.hdem` stack remains intact in git history at commit `a1e77163` when we revisit RL later.
- **`MacroExecutor.cpp` Split into Cohesive `Macros/` Domain Files:** The 2,230-LOC monolith is split cleanly into `MacroExecutor.cpp` (39-LOC dispatcher) + `src/Features/Harness/Macros/{Context.{hpp,cpp}, Movement.cpp, PropManipulation.cpp, Portal.cpp}` with zero behavioral changes.
- **Recoverable `DIED_ROLLBACK` Semantics (`bendy.py`, `runner.py`, `SKILL.md`):** On hazard death (`health <= 0`), if `max_rollbacks > 0` and rollback budget remains, `Bendy` now auto-restores the most recent saved checkpoint (fallback `'start'`), charges 1 rollback, captures a fresh restored frame, and halts the current turn cleanly via non-terminal `DIED_ROLLBACK` (uncatchable by `except ActionError:`). `max_rollbacks=0` (Ironman) or exhausted budget stays terminal `DIED`.
- **vPhysics Entity Velocity Fix (`EntitySnapshotter.cpp`) & G7 Rolling-Sphere Hygiene (`smoke.py`):** `ReadMode::AbsVelocity` now falls back to `IPhysicsObject::GetVelocity` (`Offsets::GetVelocity`) on `SOLID_VPHYSICS` entities when `abs_velocity()` is zero (previously cubes/spheres/turrets reported `[0, 0, 0]` while falling/bouncing/rolling), and `_wait_cube_settle` + G7 sphere grab check real displacement + re-close on rolling spheres.
- **Verification (2026-12-14):** `make proto && make -j$(nproc) && ./install.sh` clean (**0 warnings** in `Harness/`), `uv run ruff check` & `ruff format --check py/` clean, `pytest -v py/tests` **19/19 passed** (pruned to 353-LOC sandbox/driver/rollback core), live Portal 2 **`py/testchamber/smoke.py --gate all` 8/8 PASS (0 skipped)**.
- **NEXT:** 7-chamber Phase-2 VLM pilot (`eval.py`, incl. Azorae's Stride in `obs_mode=egocentric`) to calibrate `SKILL.md` and failure modes before scaling over Workshop maps.

---

## Top of mind (2026-12-13) — TESTCHAMBER (`bendy`) PHASE 2 SHIPPED & VERIFIED IN-GAME (8/8 GATES PASS)

Full stock PeTI + BEEmod puzzle-element coverage from **[testchamber_phase2_elements_design.md](testchamber_phase2_elements_design.md)** + **[gate0_phase2_recon.md](gate0_phase2_recon.md)** is shipped across Gate 0 + CL1–CL4 on branch `yeeh` (preserving the locked **8 typed `MacroRequest` primitives**, zero hardcoded offsets, and full `obs_mode=egocentric` + `.p2sav` hygiene) and **verified end-to-end in live Portal 2**:

- **Gate 0 (`6cf27a83`):** Live in-game recon (`G0.1`–`G0.6`) across canonical Workshop + story maps locking every field name and branch verdict, plus 2 `EntitySnapshotter` fixes (1-byte SendTable bool bleed, lazy multi-map schema rebuild).
- **CL1 (`74760d3d`) — Foundation & Enriched `Raycast` + G5:** `SurfaceKind` 0..9 + `RaycastRequest.ignore_transparent` (`SURFACE_BRIDGE`, `SURFACE_PORTAL_GEL`, active fizzler OBB intersection, grating `CONTENTS_PLAYERCLIP` guard), `prop_testchamber_door.m_bIsOpen` + `airlock_door` suppression, 3 floor button variants (`cube`/`ball`/`under_floor`) + `prop_monster_box`, cube-only `MarkTable` birth suppression, split fizzler dedup + unioned AABB/visibility, dogleg PeTI airlock entry fix, and live **G5**.
- **CL2 (`0ada9598`) — Continuous Fields & Momentum Fixes + G6:** Unified `FieldSource` provenance across `BeamInfo`/`FunnelInfo`/`BridgeInfo`, `GameState.{funnels, bridges, in_funnel}`, `SeenState.{seen_funnels, seen_bridges}`, analytic `CameraFrustum` replacing stale pre-load `PointToScreen`, laser `prop_laser_relay`/`projected_wall_entity` skips, `NavSkeleton` assert->guard, momentum & funnel motor fixes (`NOT_GROUND`, airborne/launch no-zero/no-settle, high-speed reach, `HandleUse` airborne settle), and live **G6**.
- **CL3 (`957521e0`) — Faith Plates, Turrets & Movers + G7:** `trigger_catapult` noise filter + resolved `launch_target_pos` (incl. unnamed Hammer plates), `npc_portal_turret_floor` curated status + physical `up_z < 0.5` tipped check, strict PeTI+BEEmod `func_movelinear` leaf allowlist + `m_hMoveParent` parent-chain world bounds, moving-goal `standSupportKey` + moving-support `PlaceHeldProp`, and live **G7**.
- **CL4 (`3bc27058`) — Gels, Proprioception & `MoveStop` Reflex + G8:** `info_paint_sprayer` dedup + `@pre_paint_sprayer` suppression, `prop_weighted_cube.m_nCurrentPaintedType`, `Offsets::GetPaintPower` + `m_cachedPaintPowerChoiceResults` `GameState.{paint_power, on_ground}`, `MoveCmd.stop_on` (`MoveStop` reflex: `airborne`/`edge_jump`/`landed` with player-hull `groundTr`/`probeTr` + `MASK_WATER` lip probe), `SKILL.md` updates, and live **G8**.
- **Verification (2026-12-13):** `make proto && ./install.sh` clean (**0 warnings** in `src/Features/Harness/`), `ruff check` & `ruff format --check` clean (13 files), offline `pytest -v py/tests` **41/41 passed**, live Portal 2 **`py/testchamber/smoke.py --gate all` 8/8 gates PASS (0 skipped)**:
  - **G1 (25.1s):** `PhysicsConstants` (`tickrate=60`), `M` (`center_err=0.00u`, `normal_err=0.000`), FOV raycast, frame-sync, `OBS_EGOCENTRIC` (`6->6/9`).
  - **G2 (36.1s):** all 8 typed commands + `ActionError` fail-fast.
  - **G3 (29.3s):** 2× `.p2sav` round-trip (`max 1093ms`), `held_mark=10` + portals restored, Valve `SAVE/` clean.
  - **G4 (29.2s):** dual-role laser solve (`btn=3`, `recv=8`, `lat=0.0u`, `yaw=0.0`) + Azorae `M @ p` (`0.00u` err).
  - **G5 (69.1s):** `fiz21` dedup (`z=386u`, `fizzler@183u->noportal@1149u`), `chdr37` open `False->True` + ego `.p2sav` (`1032ms`), `glass@80u->portalable@467u`, `grating@773u->noportal@850u`, `goo@544u`.
  - **G6 (92.5s):** light bridge raycast/portal clone/walk/place + ego `.p2sav` (`979ms`), excursion funnel polarity flip + portal clone + `in_funnel`/`NOT_GROUND` + ego `.p2sav` (`1125ms`).
  - **G7 (106.3s):** `fp17` launch (`914 u/s`), `pl89` parent-chained piston (`384u`), `bt15` cube button, `raillift59` ride/place + ego `.p2sav` (`1069ms`), `above_01` unnamed plates + `under_btn`, turret grab+tip (`alive=False`), `ball_btn=True`.
  - **G8 (61.9s):** `1522174181` sprayers 6→3 + painted cube (`speed`) + `paint_power='speed'` + blue-gel `bounce_jump` (`12t`) + ego `.p2sav` (`1072ms`), `1437124440` PeTI 27.9° stairs grounded (`z=134`) vs retracted sheer-ledge `edge_jump` (`10t->land=32t`), `sp_a3_end` white gel (`portal_gel@140u` → blue active).
- **NEXT:** Live VLM eval runs across Phase-2 PeTI elements (funnels, bridges, faith plates, turrets, movers, gels, `obs_mode=egocentric`) + tiered Workshop benchmark suite and batch eval runner.

---

## Top of mind (2026-11-29) — TESTCHAMBER (`bendy`) CL1–CL8 SHIPPED & VERIFIED IN-GAME (4/4 GATES PASS)

**The 29-CL `PointExpr` protobuf AST (`verb_grammar_genie_design.md`) is retired.** Replaced by
**[testchamber_bendy_design.md](testchamber_bendy_design.md)** + **[testchamber_impl_plan.md](testchamber_impl_plan.md)**:
a clean-slate breaking redesign named **TestChamber** with Python actor handle **`bendy`**,
fully implemented across CL1–CL8 on branch `yeeh` and **verified end-to-end in live Portal 2**:

- **C++ Harness (`src/Features/Harness/`):** `verbs/` + string lexer + mega-verbs + 19 recon commands + `g_heldEntityKey` deleted; `harness.proto` collapsed onto **8 typed `MacroRequest` primitives** + `PhysicsConstants` + `OBS_GLOBAL`/`OBS_EGOCENTRIC` + FOV-gated `Raycast` + `PortalInfo.matrix_this_to_linked` (`M`) + `BeamInfo` + 4-corner dynamic panels; pre-overlay `SeenTracker` (`PuzzleAnnotate.cpp`); live step-up `NavSkeleton.cpp`; beam-avoiding standoff + post-button-settle yaw re-snap (`MacroExecutor.cpp`); atomic single-file `.p2sav` `HarnessSaveState` with `save_async 0` sync flush + `LOAD_WARMUP_TICKS = 3` (`SaveState.cpp`).
- **Python SDK & Runner (`py/testchamber/`):** NumPy `WorldView` (`world.py`), stateful `Bendy` with monotonic ledger / `obs_ckpt` / pure-physics PeTI airlock entry (`bendy.py`), sandboxed `bendycode` executor (`runner.py`), pluggable `ChatBackend` driver + `.trajectory` logger (`driver.py`), interactive REPL (`repl.py`), portable skill `.agents/skills/bendy/SKILL.md` (`.claude/skills/bendy` symlink), and `py/testchamber/smoke.py` replacing `py/agentloop_smoke.py`.
- **Verification (2026-11-29):** `make -j$(nproc)` clean (0 warnings in Harness), `ruff check` clean, offline `pytest -v py/tests` **42/42 passed**, live Portal 2 **`py/testchamber/smoke.py` 4/4 gates PASS (0 skipped)**:
  - **G1 (19.7s):** `PhysicsConstants`, OBBs/panels/beams, `M` (`center_err=0.00u`, `normal_err=0.000`), FOV raycast, frame-sync, `OBS_EGOCENTRIC` gating.
  - **G2 (29.1s):** all 8 typed commands + `ActionError` fail-fast.
  - **G3 (24.2s):** 2× `.p2sav` round-trip (`max 1037ms`), held cube + portals restored, Valve `SAVE/` clean.
  - **G4 (23.8s):** dual-role laser NumPy solve (`btn=7 pressed, recv=12 powered, lat=0.0u, yaw=0.0`) + Azorae portal `M @ p` (`0.00u` err).
- **UPDATE (2026-11-30) — ANTIGRAVITY SDK BACKEND + FIRST LIVE `bendy` SOLVE (`64dd9e32`, `662fa099`):**
  - Deleted legacy `py/llm_eval/`, `py/run_eval.py`, `py/testchamber_session.py`, `py/p2harness/entities.py` (`a198244b`, −1,443 LOC) and trimmed bloated mock tests.
  - Shipped `py/testchamber/agy_backend.py` (Google Antigravity SDK `ChatBackend`, `LocalAgentConfig.eval()`, isolated scratchpad workspace), `py/testchamber/eval.py` live CLI, and `py/testchamber/vis.py` HTML trajectory viewer.
  - **First live solve:** Dual-Role Laser Cube (`workshop/17093866141393312246/1782237070`) **`SOLVED` in 4 turns** (28 actions, 1,659 ticks / ~27.6 s, **0 rollbacks**, 114.3k total tokens, 61.5% cache hit). Zero-shot visual antline/sign decoding + NumPy `atan2` & beam-intersection geometry + 331-thinking-token recovery from Turn 3 `OUT_OF_REACH`. Deepdive + HTML trace: [`noteworthy_trajectories/testchamber_dual_role_20261130_deepdive.md`](../noteworthy_trajectories/testchamber_dual_role_20261130_deepdive.md).
  - Post-trace hygiene landed: `SKILL.md` `goto(target.pos)` no-double-standoff note + `SESSION_START` caption suppression (`closecaption 0`, `cc_subtitles 0`).
- **NEXT:** Phase-2 full stock PeTI element support (excursion funnels, hard light bridges, faith plates, turrets, gels, pistons/platforms, goo, multi-bounce laser polylines — keeping the same 8 typed C++ primitives), live stress-tests on Azorae's Stride + `obs_mode=egocentric`, then the tiered Workshop PeTI eval suite + batch eval runner.

---

## Top of mind (2026-07-06) — FLOOD PRIMITIVE SHIPPED: NavSkeleton F1–F4, old surface graph deleted

**The "what is a floor" question is answered, shipped, and verified in-game.** The recon
([nav_floor_primitive_recon.md](nav_floor_primitive_recon.md)) settled it: **a seeded runtime
hull-trace flood IS the primitive** — the same `MASK_PLAYERSOLID` query the player's movement
code issues — with BSP floor faces demoted to a seed list. Two facts forced it: the PeTI stair
ramp is an invisible all-TOOLSINVISIBLE `func_door` with **zero** render faces (present in 80/278
local workshop eval maps), and no static BSP attribute encodes floor-vs-ledge — floor-ness is a
reachability property (Valve's own `.nav` is structurally blind here: generation traces through
`func_door` and its mask skips playerclip). In-game probes closed every unknown: 1.2–1.8 µs/trace
→ synchronous flood 20–180 ms/chamber; ramp solid at normal.z 0.884; deploy gate =
`m_toggle_state` (datamap-only, 1 = deployed); retracted stairs leave a FLAT walkable floor —
deploy toggles a *connector*, not a hole.

**Shipped `06c0809f…a0424d56`:** trace recon probes (`trace_bench` / `trace_down` /
`dump_fields <name>`) → **F1** flood core (32u lattice, dual climb cap 18u flat / 34u slope,
slope support-offset lift — review caught startsolid-on-any-slope pre-commit, the same defect
that made `CanStand` stair-blind; goo-above-floor rejection) → **F2** cell-carpet lens
(`sar_harness_nav_draw_cells`) → **F3** cluster graph (union-find flat levels + connector runs,
typed directed edges) → **F4** "delete *": Surface graph / `CanStand` / old visualizer gone,
one system remains. Verified on azorae stride — stairs carpeted (screenshot in
`noteworthy_trajectories/`). Legacy GoToPlanner/MarchTo intentionally alive until P5's swap.

**Shipped 2026-07-07:** nit sweep (narrow-axis chain-merge, Ready()-latch, dead code,
nbr assert) + **P3 gates**, reframed — the flood traces live pose so a Gate is annotation
{mover, z, button}, not a plan-time filter; flood-per-plan freshness; 1-hop button parse
(`EnumerateIoLinks`). Verified on azorae stride (retract → connector + gated edges vanish).
Detail: [goto_radical_rewrite.md](goto_radical_rewrite.md) §0.

**Shipped 2026-07-08:** **P4 planner** — flat single-source Dijkstra over flood cells
(two-level cluster A* dropped by design; clusters = annotation), two-tier goal resolve
with mandatory projection reasons (new `BELOW_REACH`), `sar_harness_nav_plan <x y z|mark>`
+ ghost-path overlay. Verified in-game (stair descent routes, tower → projection+reason).

**Shipped 2026-07-08 (BUILT, in-game verify pending):** **P5** flood follower `FollowTo`
+ DELETE of the whole old stack (GoToPlanner/MarchTo/VFH/RouteAround, −850 LOC) + new
terminal codes SUCCESS/REACHED_PROJECTION/NO_ROUTE/STUCK. 4-lens adversarial review: 5
confirmed findings, all fixed (terminal-stop unconditional; grabbable-standoff inflation
deleted + `kGoToReach`=32 so a follow-up grab lands; P6 grammar sync folded in). A second
focused round caught 2 more: **a P4 `Plan` goal-selection bug** (SUCCESS picked cheapest-to-
reach, not closest-to-target → `standPos` parked ~64u short of the target for *every* caller)
now fixed to match the projection branch (walk ends beside its target — re-verify `nav_plan`);
+ a `moved_dist` NO_PLAYER guard. Held-cube flood skip PUNTED (accepted detour). `go_to
<cube/button>` returns SUCCESS (stops beside the solid); REACHED_PROJECTION is reserved for
genuinely unreachable targets (high ledge / severed gap).

**NEXT:** in-game verify (azorae stride + a cube-grab chamber) + one `agentloop_smoke` run
→ commit → **laser-verb gravity honesty** (interpose/redirect teleport-snaps must leave the
cube under live gravity — the vphysics-sleep freeze lets a mid-air cube reach any point and
POWERED-while-frozen is fake, see [azorae_stride_postmortem.md](azorae_stride_postmortem.md))
→ azorae stride acceptance rerun. Detail + resume point:
[goto_radical_rewrite.md](goto_radical_rewrite.md) §0.

---

## Top of mind (2026-07-04) — drop_into PARKED; pivot to a GEMINI-EVAL PUSH on the shipped tools

**Decision (2026-07-04): `drop_into` is BUILT but PARKED.** Both arms (self floor-entry +
held-object drop) landed on `yeeh` — compiles, `percept_grammar_smoke` 8/8, adversarial static
review clean (every correctness/concurrency scare refuted by the skeptics). But it would slow
the eval push, so it stays in-tree, unpushed, **in-game verify not run**. `jump_into` was NOT
touched. Detail: [jump_into_design.md](jump_into_design.md) (§drop_into, marked BUILT).

**The fork it forced — `pass_through` momentum (applied, one risk open).** The drop_into "family
invariant" (portal verbs never zero velocity) required deleting `pass_through`'s `m_vecVelocity=0`
(that zero was added in `45ff8ec6` to stop residual velocity derailing a follow-up verb). The
invariant is re-scoped so it's coherent: **never-zero-velocity is universal; freeze-mid-flight,
no-settle applies only to the fling verbs** (jump_into/drop_into); pass_through arrives grounded
and settles (friction bleeds walk-speed). ⚠️ **Unverified:** removing the zero may re-surface the
`place_portal`-after-`pass_through` drift quirk — watch for it in the eval; fallback = restore the
zero (1 line). See [[drop-into-parked-passthrough-fork]] in memory.

**NOW — prep the shipped tools (`place_portal`/`pass_through`/`jump_into`) for a gemini-agent run
on a couple of maps.** First blocker = **fizzler legibility** (the model gets confused): (1) the
percept carries **no fizzler on/off** (`trigger_portal_cleanser.m_bDisabled` isn't in
`kCuratedStatusFields` and `_project_state` doesn't project it), and (2) a **deactivated fizzler's
annotation box persists** (no state gate in `PuzzleAnnotate` draw). Fix = curate `m_bDisabled` +
project `active` + skip the box when disabled (mark stays in the table → stable number on
re-power). In flight 2026-07-04.

---

## Top of mind (2026-06-30) — PORTALS SHIPPED: place_portal works; next frontier = portal-aware traversal

`place_portal(color, surface)` is **shipped end-to-end and verified in-game** — with `sar_harness_annotate 1`,
panels render `S1…S27` and `place_portal blue S1` drops a portal on the named panel. Full detail + resume note
→ **[portal_place_verb_plan.md](portal_place_verb_plan.md)**. Two layers landed this session:

- **Surface enumerator — in-engine BSP-FILE parse, NO sidecar** (Track B, B0–B8). `BspFilePanelSource` reads the
  running map's `.bsp` via `FindFileSomewhere` → a v21 lump reader → the `cluster_panels` port → `PanelDesc`,
  **zero new deps** (lumps uncompressed; LZMA confirmed unneeded), mark-for-mark identical to the offline sidecar
  (now DELETED; `artifacts/panels` kept, unused). **Trace enumeration REJECTED** (`worldSurfaceIndex` is not a
  per-face id — 3 distinct over 1000+ hits; single-point sweep coverage poor); engine-memory `model_t` RE also
  rejected (per-build offset rot).
- **The verb (A7–A13).** panels → `GameState.surface_marks` → `S`-mark percept → grammar → `MacroExecutor::
  PlacePortal` (prime gun → `TraceFirePortal` preview → `portal_place` commit → settle → `m_bActivated`) →
  on-screen panel labels. Codes PLACED|NOT_PORTALABLE|CANT_FIT|OVERLAP|FIZZLED|NO_LOS|NO_GUN|BAD_MARK.

**NEXT FRONTIER — portal-aware traversal + verb-suite integration (think next session).** `place_portal` is
*inert for getting anywhere* until the rest of the suite understands portals:
- **⭐ `go_to` through portals** — the parked **R5 / fork-B "GoToPlanner portal-edge"** workstream. The A\* planner
  is flat + portal-blind, so a placed blue↔orange pair isn't yet a traversal edge. THE big one: placing a portal
  only pays off when the agent can route through it. (The engine already walks the player through an open mouth on
  a naive march, so the design Q is intended-traverse vs blunder-through — `llm_percept_act_grammar.md` §4.)
  **R5 recon RAN 2026-07-01** (`sar_harness_portal_reachability_test` on `sp_a2_laser_over_goo`) — **both halves
  confirmed:** the flat planner reads the far side of an open pair as a **disconnected component** (SEVERED,
  symmetric, pristine WALKABLE goal, dz=0, under the cap), and the **engine teleports the player through on
  mouth-contact** (getpos before/after = a clean portal transit — same z/pitch/roll, yaw flipped ~180°). Upshot:
  `go_to` can't smuggle a solve (won't route across a severance) but *can* be derailed if its local VFH path
  grazes an open mouth. **Decision now teed, not recon-blocked:** build the `GoToPlanner` portal edge (fork-B —
  the model places portals, the engine routes through them; a defensive "avoid open mouths" guard rides along) vs
  keep portals `launch`-only. **fork-B (A\*-portal-edge) DROPPED 2026-07-01** — user: routing a path *through*
  the portal is pointless; portals are a first-class Portal 2 mechanic that must interlock with **flings +
  lasers**, not a nav edge. `portal_traversal_edge_design.md` is superseded (kept for its R5-derived substrate
  notes). R5 recon detail: `portal_verb_recon_design.md` §5.3.
- **⭐ UNIFIED PORTAL GRAMMAR RETHINK (2026-07-01) — the live workstream.** 28-agent brainstorm →
  **[portal_unified_grammar_options_dossier.md](portal_unified_grammar_options_dossier.md)** (6 interlocking axes:
  pass_through · flings · fractional-`(u,v)` · laser×portal · portal-naming · percept — all one transform
  `M`=`m_matrixThisToLinked`). **User rulings:** laser verb stays **DUMB** (aim at the mouth, model reasons the
  exit — no pull-back solver) · fractional `(u,v)` on **ALL panels** (gravity-anchored frame) · **SPINE-ONLY**
  this session (defer momentum behind the DIED-terminal) · **fling family reopened** (INTO-portal vs FROM-mark;
  one `launch(via)` rejected). **Traversal/drop family FINAL:** `pass_through(portal)` (walk-self into a
  foot-reachable mouth) · `drop_into(portal, object=None)` (drop self OR a held object into a GROUND portal; no
  `fall_into` verb; throw-into-wall out of scope) · `launch(via=@plate|@gel)` (FROM, deferred). **Laser = FREE**
  once portals are named marks (`redirect_to`/`interpose`/`aim_at` accept `@portal`, no code); only the
  through-portal *seat* (poly-line `interpose`) is gated on the P0 recon. **NEXT = spine build:** (B) portal
  naming + percept → (C) `pass_through(color)` → `drop_into` → (A) fractional-`(u,v)`. Zero new offsets. Key
  subst: engine laser is portal-native (`m_bPowered` confirms through the pair FREE); our `ComputeBeamSegment`
  is portal-blind.
- **SPINE BUILD PROGRESS (2026-07-01, branch `yeeh`).** ✅ **B — portal naming + percept SHIPPED + VERIFIED**
  (`68b00d74`): portals excluded from generic marks, drawn `Pb`/`Po`; `GameState.blue_portal`/`orange_portal`
  via the `ReadPortal` helper; Python `_portal_dict`; `agentloop_smoke check_portal_percept`. ✅ **C —
  `pass_through(color)` SHIPPED + VERIFIED in-game** (`2f77374f`): march to mouth → push in → engine transits →
  confirm emergence at the partner. ✅ **STRING-MARK TARGETING SHIPPED + VERIFIED in-game** (`c3053955`) — landed
  as a **clean unified-target model**, not a bolted-on field: `MacroRequest`'s four reference fields
  (`mark`/`target_mark`/`surface_mark` + the aborted `string target`) collapse to **`target` + `aim`**, both
  flat percept-label strings (`"<n>"` entity · `"S<n>"` panel · `"Pb"/"Po"` portal — the on-screen Set-of-Marks
  tokens). One `ClassifyTarget` parse feeds `ResolveTarget` (→ world center, any kind, for `aim_at`/`go_to`) and
  `RequireEntityMark` (entity-only gate → `WRONG_TARGET` on a panel/portal). Every verb migrated; `place_portal`
  takes an `Sn` target, `pass_through` takes `Pb`/`Po` (color-word alias removed). Grammar unified onto
  `target`/`aim` with kind-aware validation; smoke `aim_target` added. User picked flat-string over a structured
  `oneof` (mirrors the perceptual token; zero classify-before-send). **RESUME QUEUE, priority order:**
  1. **⭐ Residual-velocity quirk (NEXT)** — after `pass_through` the player keeps emerged velocity
     (`SetMoveFramebulk(0,0)` clears input, not `m_vecVelocity`), so a following `place_portal` "moves me
     forward". Mirror `GoTo`'s velocity-kill at `pass_through`'s stop. Quick.
  2. **D — `drop_into(portal, object=None)`** (object-drop + player self-drop into a ground portal).
  3. **A — fractional `(u,v)` placement** (gravity-anchored frame, all panels).
- **SPINE BUILD PROGRESS (2026-07-02, branch `yeeh`).** ✅ **velocity-kill + `jump_into` SHIPPED** (`45ff8ec6`):
  `move`/`pass_through` end in a clean stop (kill `m_vecVelocity`, not just input); `jump_into <Pb|Po>` jumps a
  FLOOR portal, the funnel pulls you in, and FREEZE mid-flight with momentum intact for the model to reason about
  (`wait N` resumes) — same-z verified; ledge/portal-below is the money case (more funnel margin). The recon's
  `go_to`-approach was wrong for same-z (kills speed → shallow down-aim → no funnel); a **gentle forward** that
  arcs to the mouth works. Miss → `NOT_ALIGNED` reports `closest/peak/ended` so the failing knob is readable.
  Design + P0 funnel recon: [jump_into_design.md](jump_into_design.md). ✅ **fractional `(u,v)` SHIPPED** (this
  commit): `place_portal <color> Sn@u,v` (`u,v∈[0,1]`, `(0.5,0.5)`=center, omit=center) aims at a point on the
  panel; `PanelDesc` now keeps the true `corners[4]` (was discarding them for a lossy AABB), bilerp resolve,
  correct for tilted panels; proto-free, flows to `aim_at`/`go_to` too. Arbitrary off-center portals verified
  in-game — but the **in-game `(u,v)` axis orientation is not legible** (needs a temp grid overlay). **⚠️
  inclined panels get NO S-mark**: `sar_harness_bsp_geo_dump` shows all 27 panels cardinal; PeTI angled panels are
  entity/prop geometry, NOT static `LUMP_FACES` world faces → a separate feature, not a filter tweak. Full
  finding + design: [uv_targeting_and_panels.md](uv_targeting_and_panels.md). ✅ **`(u,v)` grid overlay
  SHIPPED (2026-07-03):** `sar_harness_annotate_uv 1` — faint quarter-fraction grid + `0,0`/`1,0`/`0,1`
  corner labels through the verb's own `ResolvePanelPoint` bilerp (overlay can't disagree with the aim).
  ✅ **Angled-panel recon DONE (2026-07-03):** they're `func_brush` `*_panel_top` slabs whose white-tile
  faces ARE in `LUMP_FACES` but **origin-relative** (brush-entity local coords) — exactly what the
  origin-junk filter drops; pose comes from the parent `arm_4panel.mdl` prop at runtime. **Fix shape
  locked: runtime entity pose × BSP bmodel faces** (one new `LUMP_MODELS` read, zero offsets); the open
  design cost is a **dynamic SurfaceMarkTable** (deploy/retract refresh + name-keyed marks). Detail:
  [uv_targeting_and_panels.md](uv_targeting_and_panels.md). **RESUME QUEUE (2026-07-03), priority:**
  1. ✅ **Ledge fling end-to-end VERIFIED (2026-07-03)** — floor portal near an edge via `Sn@u,v` →
     `jump_into` → the money fling, freeze mid-flight. The `(u,v)`+grid unlock paid off.
  2. **D — `drop_into`** — design WRITTEN 2026-07-03, awaiting review →
     [jump_into_design.md](jump_into_design.md) §drop_into. Both dossier arms: gentle SELF
     floor-entry (no jump → less height/exit velocity than `jump_into`; entry is the ONLY
     difference) + HELD-object drop (`drop_into Pb [mark]`, mark rides `aim`); zero proto
     changes. **Family invariant articulated there: portal verbs end AT the transit — the
     tick-gate is the pause, momentum never touched.** D1 also removes `pass_through`'s
     velocity-zeroing (violates the invariant).
  2b. ✅ **Respawn-stable marks SHIPPED + VERIFIED (2026-07-03)** — the infinite-dropper mark churn.
     Final design (four iterations, each user-caught or tracer-diagnosed): **event-driven dropper
     suppression** — the template's `FireUser4` ping tags the tube cube unmarked (not an
     affordance); the release chain's `FireUser1` ping to the cube itself releases it; 768u
     stuck-insurance backstop — plus name-keyed mark inheritance + 2.5 s corpse grace. One number
     per dropper cube forever; tube spares invisible; genuine coexistence stays distinct.
     `sar_harness_mark_debug` = the tracer. Smoke `check_respawn_marks` written (catch scenario
     included); in-game run pending.
     → [mark_identity_respawns.md](mark_identity_respawns.md)
  3. **Dynamic-panel build** — design LOCKED 2026-07-03 in
     [dynamic_panel_enumeration.md](dynamic_panel_enumeration.md) (class-agnostic: ALL brush-entity
     bmodels with a portalable white-tile face, posed live per frame — covers both angled-panel
     templates + flip panels; corpus-censused 217+76+60 across 278 maps). **P1+P2+P3 SHIPPED +
     VERIFIED in-game 2026-07-03** (gates closed; 32 panels; S28 deploy/retract round-trip poses
     live; grid drapes tilted panels; panel outline boxes removed — grid is the visual extent).
     **P4 VERIFIED** (`place_portal Sn@u,v` lands on a deployed angled panel, zero verb changes).
     **P5 VALIDATED** (flip panels ride the pipeline on `workshop/1805355826134795545/1615598981`;
     black `apN` + unnamed brushes correctly unmarked). Smoke `check_dynamic_panels` written;
     in-game run pending.
- **`aim_at` at a panel/portal — DONE** (folded into the unified target model above). `look` stays relative
  (yaw/pitch), by design — it takes no target.
- **portal × cube/laser/button composition** — how the shipped element verbs interact with portals in a real
  chamber (eval-driven). Then a **portal eval chamber** (the M3 analogue of first/laser light).

Verb polish remaining: **A15** (`agentloop_smoke` round-trip) · **A16** (ergonomics). Deferred: `where`
sub-panel anchor · `func_brush` submodels.

---

## Top of mind (2026-06-29) — PORTAL R1 RESOLVED: pure ship-right, build the surface enumerator

The portal L0 recon ran on `sp_a2_triple_laser` (`sar_harness_portal_probe` + `_fire_spike`) and the
**mechanical verb is proven**: `TraceFirePortal` preview → `portal_place` commit places a portal that
settles, activates, and auto-links — **R0/R2/R3/R4 all closed**, ZERO requested↔placed drift, both colors.
Findings + verb-build lessons → **[portal_verb_recon_design.md §7](portal_verb_recon_design.md)**. The
load-bearing ones: confirm on a *later* tick (the same-frame readback reads `(0,0,0)`/inactive); gate the
percept on **`m_bActivated==true`** (drops the gun's 2 inactive `(0,0,0)` ghost portals and retires the
laser-postmortem ghost-portal noise); `placed_pos=finalPos` is exact; `used_helper=(ePlacementResult==1)`,
NOT the always-true `placementHelper` bool. The run also vindicated dropping the `TraceFirePortal`-unbound
guard (it binds + returns clean on build 9568).

**R1 RESOLVED — PURE SHIP-RIGHT.** The census (`py/bsp_recon/cluster_panels.py` over 270 maps) returned
**M = 0.678** (68% of portalable panels are multi-tile) + helpers too sparse to enumerate (~5.5/map vs ~21
panels/map) + the enumerator doesn't pre-exist (`PlacementScanner` enumerates *placements* not *surfaces*;
`MarkTable` is entity-only). Decision: build the named-panel verb **`place_portal(color, surface, where)`**
with a **world-brush surface enumerator** — no `aim_ray_reticle` (its hand-aim `look`-loop reintroduces the
reasoning-vs-actuation confound; reticle already leaks `finalPos`). The runtime half shipped
(`sar_harness_portal_surface_census`) and the offline clusterer exists. **NEXT = build the enumerator** (the
single hardest deferred percept): per-plane coplanar/128u clustering → stable non-entity surface marks →
on-screen panel labels (reuse the annotate legibility path) → the `place_portal` verb. `where` defaults to
CENTER; re-census M on the in-scope v0 subset when sizing its vocabulary. R5 traversal stays parked
(launch-only). Decision detail: [portal_verb_recon_design.md §5](portal_verb_recon_design.md).

**UPDATE 2026-06-30 — enumerator SPINE shipped (A1–A6).** Sidecar emit (`cluster_panels.py --emit`) + load
(`SidecarPanelSource` via json11) + `SurfaceMarkTable` + session-start wire + `sar_harness_panels_dump`,
verified in-game (27 + 5 panels, origin-junk filtered). The `IPanelSource` seam makes the runtime walk a
source swap. **NEXT (resume): Arc A A7–A12** (percept → grammar → the `place_portal` verb) **+ Track B B0
recon (prioritized** — `sar_harness_bsp_face_probe`, trace-based route first**).** Full phased plan + resume
note: [portal_place_verb_plan.md](portal_place_verb_plan.md).

---

## Top of mind (2026-06-27) — DUAL-ROLE CUBE EVAL RAN: model is strong, a harness HELD-FLAG P0 surfaced

The M3 **dual-role cube eval** ran on `workshop/17093866141393312246/1782237070` and gave us a clean
controlled pair on the SAME chamber + grammar + model (gemini-3.5-flash): a **19-step SOLVE**
(`dual_role_cube.trajectory`) and a **50-step BUDGET non-solve** (`weird_teleport_dual_role_cube.trajectory`).
The good run is proof the model is strong — it derived the dual-role trick from coordinates (*"same
x-coordinate! Bingo"*) and ran `release→SEATED`, `redirect_to`→POWERED, `interpose`→POWERED, SOLVED, 0
rejects. A 22-agent blameless adversarial post-mortem (4 lenses + per-finding skeptic refutation; overturned
3 first-pass overclaims) → **[dual_role_cube_postmortem.md](dual_role_cube_postmortem.md)**.

**Root cause of the non-solve = ONE model strategy miss, amplified by a harness bug into a doom loop.** The
model never used `redirect_to` on the seated cube (0× in 50 steps) and reached for `pick_up 14` off the
button instead. That tripped the **P0**: `pick_up` confirms a grab **positionally** (`moved>8u`,
[MacroExecutor.cpp:1857](../src/Features/Harness/MacroExecutor.cpp)), and a button-seated laser-pinned cube
barely moves when grabbed → **GRAB_FAILED ×3 even though the engine attached it** ("pick_up failing when the
cube was on the button"). The harness then thinks hands are empty (`g_heldEntityKey=0`) while the cube is
engine-held → the next `go_to` **drags it ~440u off the button** ("teleport fuckery"), killing the press.

**The fix (P0, highest ROI, ~½ day) — read the engine held flag, DUMP the Python guess.** The authoritative
`m_hAttachedObject` is already read in `DropHeld` ([:586](../src/Features/Harness/MacroExecutor.cpp)); there is
**no prop-side cube held-bool** (the player owns the handle). Plumb it once: `m_hAttachedObject` →
`markTable.GetMark` → `int32 held_mark` on `GameState` → Python reads `state.held_mark` and **`_update_held`
([testchamber_session.py:131](../py/testchamber_session.py)) gets deleted**. The SAME read replaces the
`moved>8` grab-confirm. One field kills (a) the false-negative, (b) the orphan-attachment drag, and (c) the
Python-side held guess simultaneously.

**NEXT (post-mortem §6, cheap→structural):** ① ship the held-flag fix (SAR proto+C++ first, then Python;
add a `held_mark` round-trip to `agentloop_smoke`). ② recon-confirm the drag mechanism (per-tick
`m_hAttachedObject` dump — the one honest uncertainty: engine-carried vs physics-punted). ③ interpose
down-trace fix (pass the emitter to `DownTraceRest` so a near-emitter seat stops snapping onto the housing at
z≈83). ④ design call: add `on_beam` to cube percept / soften the "interpose first" grammar prior (validate on
a 2nd dual-role map — overfit risk). ⑤ structural: navmesh dead-pocket escape (defer behind ③).

**SHIPPED + the chamber now SOLVES CLEAN (2026-06-27).** All harness P0s fixed and verified in macro_repl,
then end-to-end: `robust_dual_role_cube.trajectory` is now a **16-step SOLVED, 0 rejected, ZERO failure codes**
run (down from 30→50 steps and 3.2M→0.34M tokens) — and at step 13 the model fires **`redirect_to 14` on the
cube while it sits on the button** (the dual-role move it kept missing). Commits on `yeeh`:
- ① held-flag fix — `3ce28193` (expose `GameState.held_mark`), `3359240b` (grab-confirm via `m_hAttachedObject`),
  `a990cd5f` (delete the Python `_update_held` guess), `bba2be85` (`agentloop_smoke` round-trip).
- Bug A release flakiness — `0e3fc7ae` (clear-air `FreeGrab` fallback + honest `STILL_HELD` + restore `g_heldEntityKey`).
- ③ interpose reachability — `162fa231`, but as TWO different root causes than ③ predicted: **(a) beam self-block**
  (the player standing in their own beam shortened the trace → seat snapped onto the housing; skip player+cube in
  the beam trace) and **(b) a capped-A\* reachability gate stricter than the uncapped VFH carry** (`go_to` reaches
  what the gate rejected — dropped the pre-gate, the carry is now the authority). interpose no longer returns
  NOT_REACHABLE (truly-unreachable → `BLOCKED`).
- ② recon-confirm drag mechanism: **moot** (the held-flag fix removed the drag entirely). ⑤ dead-pocket: **mostly
  moot** (it was caused by interpose's bad standoff, now fixed). Resolution writeup: postmortem §7.

**④ on_beam / grammar tweak — CONFIRMED UNNECESSARY (3/3 solves post-fix).** The model solves dual-role
*reliably* without any percept/grammar change, so the earlier weird/old-robust strategy misses were
harness-derailment + stochasticity, not a legibility wall. Not actioning ④ — it would overfit to one chamber.

**NEXT — dual-role chamber is DONE: harness P0s shipped, solve rate measured 3/3 verb-only. Onto the M3
frontiers (from 06-24, now unblocked):** **portals** (highest ceiling, the one missing core mechanic — STARTING
HERE) · the measured benchmark suite (157 in-scope PeTI chambers censused) · the I/O causal graph.

---

## Top of mind (2026-06-26) — LASER VERBS SHIPPED; a chamber SOLVED verb-only

The laser verb family is **shipped end-to-end and a full PeTI laser chamber was SOLVED verb-only**
(`go_to`/`pick_up`/`release`/`interpose`/`redirect_to` — no raw geometry from the driver), confirmed via
**macro_repl + agentloop_smoke 13/13**. This closes workstream **A** ("build the laser verbs") from 06-24.

**What shipped** (commits `866ff50f` + `278c51cc` on yeeh, UNPUSHED) — a robustness chain that took the
verbs from "intermittently broken" to "solves a chamber":
- **`interpose`** (held cube → beam): carry (go_to backend) → free the +use grab via a clear-air view sweep
  (`FreeGrab` — a steep-down drop wedges the cube into the floor, +use won't release) → displace the player
  off the seat scanning **perpendicular to the beam, rejecting on-beam bearings** (else the displaced player
  occludes the beam) → re-seat + confirm. `ON_BEAM`/`NOT_INTERCEPTING`/`NO_FLOOR`/`NOT_REACHABLE`.
- **`redirect_to`** (orient atom): **reach-gated** (`OUT_OF_REACH` if not next to the cube — no
  across-the-room teleport-rotate); rotate +X→target in place, confirm `m_bPowered`.
- **`release`** (place-on-button) hardened: displace on **proximity** (not just dead-on-seat); honest
  `NOT_SEATED` when no standoff fits; `SEATED` requires the cube still on-seat at dwell end (drift gate).
- **`go_to`** nav upgrade (enables the dual-role cube-on-button): skip obstacles whose footprint OVERLAPS
  the target (reach a cube seated on a button) + a **pushable-target arrival standoff** (stop beside a cube,
  don't bulldoze it; grabbable-gated so a button keeps a close approach for `release`) + zero player velocity
  on arrival (no coast-wedge).

The **dual-role cube** (one cube presses a button on the beam AND redirects it) solves as an EMERGENT
composition (`go_to cube → redirect_to relay`), no named dual-role verb — exactly the intended design.

**NEXT — the verbs + percept are ready, so the bottleneck is no longer SAR.** Highest-value first:
1. **⭐ "Laser light" — run the FROZEN-LLM eval on the laser chamber.** macro_repl proved the human
   baseline; the actual science is whether an *untrained* model reasons through laser redirection. Wire the
   laser chamber into the ReAct driver and run — the **M3 analogue of first/third light**. This is where the
   reasoning-vs-perception signal for lasers comes from; everything below is gated on what it reveals (e.g.
   does the model compose `go_to`+`redirect_to` on `OUT_OF_REACH`, or one-shot `power_with`?).
2. **Laser increments (as the eval exposes gaps):** dual-role `at=@button` placement (interpose a cube
   directly onto a button on the beam) · `IN_HAZARD` (point-contents goo check — `NO_FLOOR` misses slime) ·
   `power_with` one-shot vs `interpose`+`redirect_to` decompose ablation · multi-emitter incoming-independence.
3. **The bigger M3 frontiers (independent of lasers, per 06-24):** portals (highest ceiling, the missing
   mechanic) · the measured benchmark suite · the I/O causal graph.

Docs: [laser_redirect_verb_design.md](laser_redirect_verb_design.md) (handoff updated). Robustness lives in
`src/Features/Harness/MacroExecutor.cpp` + `GoToPlanner.cpp`; smoke in `py/agentloop_smoke.py`.

**UPDATE (2026-06-26) — laser-light eval RAN & SOLVED, but surfaced a P0.** `laser_and_button` solved
verb-only by gemini-3.5-flash (48 steps); the puzzle core (steps 5–16) is clean and impressive. BUT ~75%
of steps were entrance/exit **corridor** nav, and the **31-step exit-elevator tail would FALSE-FAIL under
the default `max_steps=30`** (objectives met by step 13, `chamber_complete` latches only at step 47). Root
cause: the cylindrical exit elevator (a `func_tracktrain` named `*departure_elevator*`) has **no mark** —
its only handle is the `@exit_airlock_door` frame. Deep adversarial post-mortem (48 verified findings) +
corridor-fix design panel (5 proposals, 3 judges) → **[laser_and_button_postmortem.md](laser_and_button_postmortem.md)**.
Recommended: recon-gate first, then **rescope the eval boundary** (end on objective-met, decoupled from the
ride — kills the false-fail) **+ annotate the elevator** (one name-gated `func_tracktrain` entry). Also P1:
cap the O(steps²) image-history token cost; batch the percept-noise cluster (ghost (0,0,0) portals, cube
double-marks, silent-teleport signal).

**RESOLVED (2026-06-27) — corridor rescope SHIPPED, signal corrected mid-session.** First cut hooked
`@exit_door.Open` — WRONG (fires at puzzle-solve, player still at the button, 0 navigation). User pushback:
"navigation stays the puzzle" — exit-door-unlocked ≠ agent reached the exit. I/O recon of the Q4 dump +
134-map corpus found the right signal: **`@exit_airlock_door.Open`** (`SIG_EXIT_AIRLOCK = 1<<5`). It's fired
by `relay_leaving_level`, gated on `@exit_door.OnFullyClosed` WHILE the player stands in a corridor trigger —
so it requires solved **+ walked through the exit door + up the corridor**, but fires BEFORE the bidirectional
`linked_portal_door` worldportal ride to the far elevator (the "~4600u teleport" is a *seamless worldportal
pair*, not a trigger_teleport; its bidirectionality caused the 31-step bounce). An agent that solves but
doesn't walk out gets NO early latch → must navigate → traversal stays part of the test. Shipped **proto-free,
Python-free**: `PuzzleExit::OnInput` latches the EXISTING `chamber_complete`, additive + backstopped by the
unchanged egress OR-set (zero regression). Generality: 108/134 in-scope PeTI maps have the door, 96% open it
via player-gated `relay_leaving_level`; 4 spawn-fire outliers backstopped. Also shipped: ghost-portal fix
(origin-reject extended to `prop_portal` in `IsHarnessMarkedEntity`). Deferred per user: cube-dup filter,
TELEPORTED signal, image-history cap. `sar.so` rebuilt + compiles. **NEXT (user verifies in macro_repl, THEN
runs eval):** macro_repl on `workshop/17093866141393312246/1782237070` — solve + walk into the exit corridor →
expect `chamber_complete exit_signal_mask=32` (bit 5 = SIG_EXIT_AIRLOCK), fired BEFORE reaching the elevator;
then the M3 **dual-role cube eval**. Corpus census also ran: **157 in-scope PeTI chambers**, 58
laser+cube+button candidates, benchmark-suite selection is the open M4 follow-up.

---

## Top of mind (2026-06-24) — lasers work mechanically; the VERB SURFACE needs a rethink

Lasers are **mechanically solved** at the SAR level. Part A percept shipped (transform-sane mark gate,
`point_laser_target {powered}`), the redirect spike PROVED computed-point teleport interception, and the
**dual-role cube P0 PASSED** — one cube presses a button sitting on the beam *and* redirects that beam to a
target, both catcher and relay, confirmed in-engine. SAR can clearly do a *lot* of powerful laser
manipulation (teleport-seat, closed-form +X aim, faithful button press, confirm-and-correct against ~2%
settling jank). → [laser_dual_role_cube_design.md](laser_dual_role_cube_design.md) (P0 RESULTS).

**The open problem is no longer "can SAR do it" — it's "what verbs expose it."** Both remaining laser
workstreams force a **verb-surface rethink before more code**:

- **A — build the laser verbs** (`interpose`/`redirect_to`/`power_with`, dual-role doc P1–P8). The sketch
  predates seeing how powerful *and* fiddly the mechanics are (dual-role, the jank loop, pitch-lock, the
  opportunistic-press NO-OP). Is this the right surface, or are we accreting verbs?
- **B — reachability/fairness layer** (`GoToPlanner` stepped-floor + portal frontier). Where a cube may
  *legally* be placed is its own can of worms and interacts with the verb semantics.

**Under-served bar: palatability to BOTH a frozen LLM AND a human baseline.** The human player is our
control arm — if a verb is awkward for a *person* to drive, it's a bad abstraction, not just a bad prompt.
Rethink the laser verb surface against *both* audiences before committing to P1–P8.

**RESOLVED (2026-06-24) — verb-surface rethink.** A 26-agent fan-out (7 competing grammars → critique
→ judge → synth → verify) plus a recovery-lens follow-up both selected **navigate/act-split**: one
free, capability-*fenced* `navigate()` over existing topology; every graph-*edit* (`place_portal` /
`paint` / `press` / the laser family) is its own explicit verb; ballistic *player* traversal is
SIMULATED (teleport reserved for inert objects); `fling` + faith-plate + gel-bounce collapse into one
`launch(via)`. The line: *free if it consumes an affordance, puzzle if it creates or changes one.* This
supersedes the "is this the right surface" question for **both** workstreams — A's laser verbs slot
into the table unchanged; B (`GoToPlanner` stepped-floor + portal edges) is build-order step 2. The
one open caveat: `redirect_to` absorbs beam-geometry feasibility, so crossfire-style chambers test
gate-identity + reflector choice but under-test spatial-feasibility (lever: make the model supply the
interposition point). → [verb_grammar_rethink.md](verb_grammar_rethink.md) (design + verb table + build
order), [verb_grammar_transcripts.md](verb_grammar_transcripts.md) (per-grammar try→fail→realign).

Docs: [laser_dual_role_cube_design.md](laser_dual_role_cube_design.md) (P0 results + verb sketch),
[laser_redirect_verb_design.md](laser_redirect_verb_design.md) (redirect surface + fairness),
[laser_percept_and_aim_design.md](laser_percept_and_aim_design.md) (L0 recon facts). Commits `68cd668e`
(Part A) + `271578a8` (dual-role recon + design).

---

## Top of mind (2026-06-21) — next steps

### ⭐ FIRST LIGHT ACHIEVED — third light SOLVED + what the robust verbs bought

A frozen VLM (gemini-3.5-flash) **SOLVED** the cube→button→door chamber end-to-end in **15 steps** —
`noteworthy_trajectories/third_light.trajectory`. The unlock was the enhanced verbs (A\* `go_to` +
closed-loop place-on-button `release`), both shipped this week. **M2 is done.** Items 1–3 in the
priority list below are now complete.

**The ablation writes itself** — same model, same chamber, only the verbs changed:

| | first light (06-15) | third light (06-21) |
|---|---|---|
| outcome | **BUDGET** (gave up, 25 steps) | **SOLVED** (15 steps) |
| `release` on the button | `SUCCESS released toward mark 7` ×2 (open-loop drop — cube fell off) | `SEATED m_bActivated 1/1` ×1 |
| cube re-grabs | 3 (kept re-fetching the cube that wouldn't stay) | 1 |
| `go_to` failures | BLOCKED ×4, WALL ×2 (old straight-line march) | 0 (A\* routes around) |
| tokens in | 686k | **286k** |

The agent's *plan* was correct in both runs (grab → carry → place → exit). First light failed because the
verbs **lied** — `release` said SUCCESS while the cube transiently seated and fell off, so the agent
re-grabbed and thrashed into walls until BUDGET. Third light's verbs told the truth (`SEATED` via the
`m_bActivated` dwell; A\* `BLOCKED` only when truly walled) and it solved in one clean pass. **Lesson: for
a frozen LLM, action-interface honesty + reliability dominates raw reasoning** — this *is* the
reasoning-gap-vs-locomotion-gap result (M5), now with a clean before/after.

**Place-on-button shipped (C1→P8, deferred bits noted):** `release <button>` = confirm-retry drop
(`m_hAttachedObject`) → displace the player off the seat if it stands there → flat dead-centre
`CBaseEntity::Teleport` → fairness gate (reach / press-normal / corridor / sightline / occupancy) →
`m_bActivated` dwell → `SEATED`/`NOT_FAIR`/`NOT_SEATED`. → [release_place_on_button_design.md](release_place_on_button_design.md).
*Deferred:* bisect the settle/dwell tick constants · R7 recon (past `prop_floor_button`) · strip-or-keep
the dormant `sar_harness_seat_*` commands.

**New frontiers to brainstorm next** (pick one for a fresh session):

1. **Portals — the missing mechanic, highest ceiling.** The agent can't place portals; every chamber so
   far is portal-free. A robust `shoot_portal` verb (aim at a portalable surface → fire; portalability is
   baked + statically recoverable per the BSP recon) + `go_to` that traverses portals (parked,
   `llm_percept_act_grammar.md` §4). Turns the eval into *actual Portal 2*.
2. **The benchmark + the result.** Turn the ad-hoc "lights" into a measured suite: N annotated chambers ×
   difficulty tiers × multi-model, scored on solve-rate / steps / tokens. The third-vs-first ablation is
   the template metric. Capitalises on the win now; feeds M4 + the M5 talk.
3. **Lasers (M3) — recon DONE; verb design + fairness brainstormed.** `sar_harness_laser_intercept_spike`
   PROVED computed-point teleport interception (down-trace rest, ±24u capture radius, no drift). Verbs =
   `interpose`/`power_with`/`redirect_to` (teleport-driven; held-aim demoted to oracle); mark
   `point_laser_target` only. **Next directions — independent (Part A percept, reachability recon) vs the
   chosen frontier (extend `GoToPlanner`: stepped-floor + portal edges, also upgrades `go_to`) — are in
   the handoff block at the top of** → [laser_redirect_verb_design.md](laser_redirect_verb_design.md).
4. **Percept enrichment — the I/O causal graph.** The button→door wiring is statically recoverable
   (`bsp_corpus_harness_improvements.md`). Feeding it to the agent unlocks multi-element, sequenced
   puzzles (which button opens which door) — the reasoning ladder past a single cube→button→door.

---

**`go_to` A\* routing — SHIPPED ✅ (P2.0–P2.6, money test passed).** VFH local control + A\*
global routing over a lazy hull-probed 16u grid: the cube-on-button pocket that oscillated →
BLOCKED now rounds the pocket and reaches the mark, `on_button` holds, and a line-of-sight `go_to`
keeps the zero-plan fast path. → [astar_routing_design.md](astar_routing_design.md),
[locomotion_tech.md](locomotion_tech.md). Verb-time camera view-hold also shipped (release/pick_up
no longer flip the view to the ceiling).

Next, roughly priority order (user to choose):

1. **P2.8 — grammar/prompt sync** *(A\* closeout, ~30 LOC Py)*. The model's `go_to` doc still says
   *straight-line*; rewrite it ("routes around obstacles; `BLOCKED` only if no path exists"), drop
   the caveat, add an `agentloop_smoke` assertion — else the LLM under-uses the new routing.
   (P2.7 path-simplification = optional smoothing if the legs look choppy.)
2. **P-manip — reliable place-on-button** *(design + phased plan LOCKED, 2026-06-21)*. The *other*
   first_light last-mile failure: `release` is open-loop, cubes only transiently seat (`on_button`
   flips back). **Direction:** a range-gated **central teleport** — static-trace fairness check
   (reach + press-normal + drop-corridor; the "sim N ticks" idea was killed) → snap the cube
   dead-center via FCPS's `CBaseEntity::Teleport`, orientation preserved → dwell-verify the held cube's
   `m_bActivated`. Net ≈ reuse, **0 new offsets**. Prototype spine for the laser `aim_laser` verb.
   → [release_place_on_button_design.md](release_place_on_button_design.md) (plan §10);
   [locomotion_tech.md](locomotion_tech.md) §4.
3. **⭐ First light (M2)** — the frozen-VLM ReAct driver (PR5–PR7) on `testchamber_000`. The core
   science; de-risked once go_to + place-on-button are both trustworthy. → [macro_executor_impl_plan.md](macro_executor_impl_plan.md).
4. **Lasers (M3)** — the next big element frontier, gated on the L0 recon spike. → [locomotion_tech.md](locomotion_tech.md) §5.
5. **Annotation improvements** — sharpen the in-engine percept (was priority #1; brainstorm pending).

**Camera free-run drift — parked.** The harness keeps the TasPlayer asserting the view every tick
even when `harnessControlActive == false` (warmup/idle "player control"), so the camera isn't truly
yours in free-run. Isolated (Harness.cpp PRE_TICK + TasController per-tick `SetAngles`); a fix
(stop/restart the TAS, or gate the assert) was prototyped and reverted — **not worth it right now.**

**Exit detection — parked as "good enough."** The PuzzleExit oracle's C++ core (P1–P4) is shipped + verified: it latches `chamber_complete` from the AcceptInput OR-set, reads out over gRPC, and re-arms per episode. The remaining phases (P5+: Python terminate-on-bit, smoke gate, prevention, radius-oracle deletion) are **not critical** and can wait. → [exit_detector_impl_plan.md](exit_detector_impl_plan.md)

**Someday / capstone (recorded, not scheduled).** A non-LLM **brute-force chamber solver** — engine save/load × the offline causal-graph prior × A\* verb primitives (black-box savestate planning; IW(1)/novelty-pruning over annotation atoms = the cheap instantiation). Real use = an experimenter-side **solvability + difficulty oracle** for eval construction (pays off only if automated chamber generation ever lands). Walled to shallow chambers: **PSPACE-complete** core fragment (Demaine, Lockhart & Lynch, FUN 2018 — *not* the folklore "NP-complete") + the ~4.3 s/node save-load warmup. Record-only, don't build. → [offline_map_preprocessing.md](offline_map_preprocessing.md) §7 + C9.

---

## Current status — 2026-06-11

- ✅ **Annotation (Track A, A1–A5):** colored boxes + Set-of-Marks labels + portal reticle, in-engine.
- ✅ **Recon mechanism:** every category-A status encoding understood. Schema locked in `status_field_recon.md`.
- ✅ **Scope:** decided — full stock-PeTI surface set is the v0 target, **phased after first light**.
- ✅ **Phase 1a — status into the snapshotter:** curated `[dm]` fields (cube type/activated, laser-target powered, faith-plate disabled) now flow over gRPC. Verified in-engine.
- ✅ **Macro executor (Track C, PR0–PR4):** all verbs built + validated against a live game — `aim_at`/`look`/`go_to`/`move`/`pick_up`/`release`/`interact`/`wait`/`done`. **Gate 2 passed: `testchamber_000` (an auto-dropper cube→button→door chamber) solved by hand through the real executor.** As-built deviations are in `macro_executor_impl_plan.md` §As-built carry-forward.
- ✅ **First-light chamber + manual driver:** `testchamber_000` provided and solvable; `py/macro_repl.py` is the human-driven macro REPL (the manual analogue of the ReAct driver).
- 🔜 **Next (critical path to first light):** the Python layer — `PR5` (entity parser + macro validator + `step_macro`), `PR6` (gRPC keepalive), then `PR7` ReAct driver (= ⭐ first light).

---

## Milestones

- [x] **M0 — Lock the ontology.** Annotation built; recon mechanism done; status schema + scope locked.
- [ ] **M1 — Status-aware percept** (Phase 1): curated category-A status flows over gRPC. *(1a ✅; 1b/1c remaining)*
- [x] **M2 — ⭐ FIRST LIGHT:** frozen VLM solves one cube→button→door chamber (no portals). *(Achieved 2026-06-21 — gemini-3.5-flash SOLVED it in 15 steps once the verbs were robust; `third_light.trajectory`. The robust-verbs-vs-reasoning ablation is the perception-vs-reasoning signal.)*
- [ ] **M3 — Ramp complexity:** add portals → lasers → panels; grow the chamber suite into difficulty tiers. *(Lasers: verb surface SHIPPED + a chamber solved verb-only, 2026-06-26. Portals: `place_portal` SHIPPED + verified in-game 2026-06-30 via an in-engine BSP-file surface enumerator (sidecar removed); next = portal-aware traversal (`go_to` portal edges). Panels remain.)*
- [ ] **M4 — Public benchmark:** multi-model eval (Claude/Gemini/GPT-class), scoring, reproducible packaging.
- [ ] **M5 — VP talk, with data:** the reasoning-gap-vs-locomotion-gap result.

---

## Phase plan — critical path

**To first light (M2):**
1. **Phase 1 — status into the snapshotter** *(the observation rework)* — **effectively done for first light**: `1a` ✅ + buttons are networked (SendTable already captures them); door deferred but non-blocking (visual + trigger-based success).
   - ✅ `1a` register curated per-class status (the `[dm]` fields the SendTable walk drops) — *done, verified in-engine*
   - `1b` catcher/relay → child `point_laser_target` association — **deferred → M3** (laser-only; not on the first-light path)
   - `1c` faith-plate name filter (avoid safety-net flood) — **deferred → ~M4** (stock-chamber hygiene; a hand-designed chamber has no safety-net flood to filter)
2. **First-light macro executor — ✅ done (PR0–PR4), validated live + Gate 2 solved by hand.** `C1` proto, `C2` aim_at+look, `C4` go_to+move, `C6` pick_up/release/interact/wait, `C7` mark-in-telemetry. (`C8` keepalive = PR6, still open.) Skipped `C3`/`C5` (no portals). As-built deviations: stable per-entity marks (not dense 1..N), full-`map`-reload reset for droppers, `+use` held ≥3 ticks, grabbable-class gate + movement-based grab-confirm — see `macro_executor_impl_plan.md` §As-built carry-forward.
3. **Python ReAct driver (PR5–PR7, remaining)** — `D1` entity parser, `D2` macro validator, `D3` driver + transcript logger, `D4` run on the chamber. (`py/macro_repl.py` is the human-driven prototype: `build_macro` ≈ D2, the loop ≈ D3.)

**Widen (after first light), by mechanism family:**
4. **Animation family** — `m_nSequence` state reader + flip-panel targetname matcher → brings panels **and** the door into the percept (one reader). Adds `C3` shoot_portal + `C5` nav-probe for portal chambers.
5. **Surface family** — gels (paint-map read), then light bridges (projector/volume read). Independent phases.
6. **Coverage cleanup (anytime):** recon a chamber with funnel + monster box + turret-tip.

---

## Code hygiene / tech debt (anytime, low-stakes)

Not on the critical path, but worth a sweep when touching a file: small *taste* debt
has crept into `py/` (and likely `src/`). Fix in passing, don't make a project of it.

- [ ] **Dict-access taste sweep** — kill pointless `.get(k)` guards on dicts whose
      schema *guarantees* `k` (e.g. mark dicts from `entities._mark_dict` always carry
      all keys), and the inconsistency of mixing `m['x']` and `m.get('x')` in one
      expression. Hoist the value into a local instead of burying a quoted subscript in
      an f-string (`f' "{m["name"]}"'` → `name = m['name']; tag = f' "{name}"'`). *Keep
      the legitimate `.get`s*: sparse delta field-maps and untrusted LLM JSON genuinely
      may miss keys. (First pass done in `gemini_agent._percept_text` + `macro_repl.dump_marks`, 2026-06-18.)
- [ ] **General readability pass** — convoluted inline f-strings / nested conditionals,
      when you're already in the file. Minimal, surgical, no churn-for-churn's-sake.

---

## Key decisions (log)

| Date | Decision | Detail |
|---|---|---|
| 2026-06-08 | Deep-narrow **fixed ontology** (stock PeTI), not wide-shallow | `fixed_ontology_scope.md` |
| 2026-06-08 | `.hdem` recorder = **generous** substrate; percept/rollout project to curated subset | `fixed_ontology_scope.md` #1 |
| 2026-06-09 | **v0 scope = full PeTI surface set, sequenced after first light** (panels = animation family; gels/bridges = surface family) | `fixed_ontology_scope.md` #3 |
| 2026-06-09 | Locomotion **engine-simulated**, split at **local (engine) / global (model)** | `llm_percept_act_grammar.md` §4 |
| 2026-06-09 | **Save/load anchors** reuse engine `save`/`load` (no custom restore) — *checkpoint-deferred grammar* | `llm_percept_act_grammar.md` §4 |
| 2026-06-09 | Portal-traversal during `go_to` — *checkpoint-deferred* | `llm_percept_act_grammar.md` §4 |
| 2026-06-09 | **Canonical mark numbering** (pure fn of world state, save/load-invariant) | `llm_percept_act_phased_plan.md` A3 |
| 2026-06-09 | **Category-A status schema locked** (bool vs `m_nSequence` vs child-target); door deferred | `status_field_recon.md` |
| 2026-06-09 | **First-light-first; element breadth is decoration for the core science** | Demaine: cube+button+door alone is PSPACE-complete → the reasoning-difficulty ladder needs no new elements. So `1b` (lasers) → M3, `1c` (safety-net filter) deferred (~M4 stock-chamber hygiene; a hand-designed chamber sidesteps the flood). First light is the de-risking gateway; in every VP/headcount scenario the *result* is the currency and breadth is downstream. Next = macro executor (C) + ReAct driver (D) + chamber. |
| 2026-06-10 | **Act-grammar altitude = closed semantic verbs (v0)**; code-as-action + skill library is a **P1 A/B arm**, gated on a demonstrated *in-step composition* bottleneck (not built for v0) | `llm_act_grammar_altitude.md` |
| — | **Eval only, no training**; **visual+symbolic always**; **macros C++-side** | `llm_percept_act_grammar.md` §8 |

---

## Doc index — what to read for what

| Doc | Read it for |
|---|---|
| **ROADMAP.md** (this) | state, milestones, decisions, where to look |
| `laser_and_button_postmortem.md` | **⭐ the laser-light eval post-mortem** — adversarial analysis of the first SOLVED laser-chamber trajectory (harness/model right+wrong, 48 verified findings) + the **corridor P0** brainstorm (2 problems: false-fail timeout + wasted nav; rescope-eval-boundary vs annotate-the-elevator, 5 proposals + 3-judge panel). Read for what to fix next on the eval/exit. |
| `fixed_ontology_scope.md` | *why* deep-narrow + the v0 scope decision (read first for scope) |
| `puzzlemaker_elements.md` | the element list (categories A/B/C, P1) |
| `status_field_recon.md` | per-class status fields (the locked schema) + recon protocol + I/O-edge vocabulary (PeTI vs BEEmod) |
| `exit_detection_brainstorm.md` | the map-completion oracle (exit detector): signal recon across 8 maps, the OR-set, the §9 shippable-v0 spec + corpus sweep |
| `exit_detector_impl_plan.md` | the PR-by-PR exit-detector build plan — **P1–P4 done + verified; P5+ deferred** (not critical, see Top of mind) |
| `exit_criteria_structure.md` | (parked, post-oracle) exposing the exit's dependency graph as structured hints / dense reward |
| `llm_percept_act_grammar.md` | the percept/act **design** (the macro verbs, the thesis) |
| `llm_act_grammar_altitude.md` | **why closed verbs over Voyager-style code-as-action** (industry sweep + decision) |
| `llm_percept_act_phased_plan.md` | the **build order** (tracks A–D, phase-by-phase) |
| `macro_executor_impl_plan.md` | **code-grounded PR plan** for the macro executor + driver (Track C/D detail, PR0–PR7 to first light) |
| `testchamber_bendy_design.md` | **⭐ CURRENT LOCKED DESIGN (2026-11-29)** — **TestChamber (`bendy`)** clean-slate breaking redesign: 8 typed C++ primitives, multi-step `bendycode` + NumPy + portable `SKILL.md`, `obs_ckpt()`, `visible`/`seen` + FOV-gated `raycast`, and `.p2sav` protobuf savestates. Supersedes `verb_grammar_genie_*`. |
| `testchamber_impl_plan.md` | **⭐ LOCKED 8-CL IMPLEMENTATION PLAN (2026-11-29)** — code-grounded CL ladder + 4-worker parallel `/swarm` execution DAG for TestChamber (`bendy`). |
| `verb_grammar_genie_seed.md` | **SUPERSEDED (2026-11-29)** — earlier "literal genie" + `PointExpr` AST seed; retired in favor of `testchamber_bendy_design.md`. |
| `verb_grammar_rethink.md` | **the chosen v0→M3 verb grammar** — navigate/act-split backbone, the locomotion-vs-puzzle cut, the full verb table (`navigate`/`ride`/`launch`/`place_portal`/`paint`/`press` + laser family), crux decisions (simulate-body/teleport-object), and the SAR-first build order. Read before building any traversal/element verb. |
| `verb_grammar_transcripts.md` | **per-grammar ReAct transcripts** (third_light + laser + the baited "crossfire" try→fail→realign chamber) for all 7 candidate grammars + the recovery-lens comparison. Read for *why* navigate/act-split wins on failure-legibility + realign-cost. |
| `portal_verb_recon_design.md` | **⭐ the `place_portal` L0** — recon plan (`sar_harness_portal_probe`/`_fire_spike` + traversal probe), the crux unknowns (does `TraceFirePortal` commit or only preview?), and the surface-designation fan-out verdict (6 schemes → judge panel: target = `surface_center`+coarse `where`; ship-now = `aim_ray_reticle`; the user's fractional-grid is rejected as hand-aim-in-costume). R1 decided pure-ship-right (M=0.678). Read before any portal verb/percept code. |
| `portal_unified_grammar_options_dossier.md` | **⭐ THE live portal-grammar dossier** — 28-agent brainstorm of the unified Portal-2 verb grammar across 6 axes (pass_through · flings · fractional-`(u,v)` · laser×portal · portal-naming · percept), all sharing `M`=`m_matrixThisToLinked`. Per-axis options + tradeoffs, 3 finalist grammars, per-finalist impl sketch, 7 crux decisions. User rulings recorded at top (dumb-laser · all-panel-`(u,v)` · spine-only · fling reopened). Read before any portal-grammar/verb code. |
| `portal_traversal_edge_design.md` | **SUPERSEDED (fork-B, dropped 2026-07-01)** — the GoToPlanner A\*-portal-edge plan; kept only for its R5-derived substrate notes. The dossier above replaces it. |
| `portal_place_verb_plan.md` | **⭐ the `place_portal` build plan** — two arcs (ARC A offline sidecar → verb/percept/labels; ARC B runtime BSP/trace enumeration), cross-cutting decisions (proto, S-prefixed surface marks, `IPanelSource` seam, leak-safe labels), phase-by-phase with per-phase verifies. **SHIPPED + verified in-game 2026-06-30:** the BSP-file enumerator (Track B, B0–B8, sidecar removed) + the verb (A7–A13); next = portal-aware traversal + A15/A16 polish. Read before any `place_portal`/enumerator/traversal code. |
| `dynamic_panel_enumeration.md` | **dynamic (angled/flip) panel enumeration** — brush-entity portalable surfaces posed from the live entity (recon facts, corpus census, design + phases P1–P5, probe gates G1/G2). Read before any angled-panel/S-mark-dynamism code. |
| `mark_identity_respawns.md` | **respawn-stable entity marks** — the infinite-dropper mark-churn problem; name-keyed mark inheritance design (canonical id = name minus `&NNNN` fixup) + dissolve exclusion; recon protocol R1/R2 + build plan B1–B3. |
| `locomotion_tech.md` | **`go_to` pathfinding (local controller + A*) + reliable place-on-button + the laser-routing frontier** — phased plan, substrate recon, ROADMAP #2 |
| `astar_routing_design.md` | **A\* global routing for `go_to`** (lazy hull-probed grid) + why save/restore tree-search is parked at the puzzle layer (C9), not locomotion |
| `release_place_on_button_design.md` | **gated-fair central-teleport `release` onto a button** (the P-manip place-on-button design + phased plan C1–D9) — button taxonomy, static-trace fairness check, FCPS `Teleport` reuse, dwell-verify; orientation = preserve-only |
| `laser_percept_and_aim_design.md` | **lasers — catcher/relay `powered` percept (the catcher↔child-target "child thing") + reflector-cube aiming verb** — proximity-vs-parent-handle association, the teleport-place-and-orient aim (sidesteps the held-view-coupling unknown, reuses the place-on-button spine), the L0 redirect-axis spike, forks |
| `offline_map_preprocessing.md` | **offline BSP→JSON prior** — I/O causal graph + affordance prior (static geometry parked; A\* dominates) + the recon-gated surface/region "spatial-vocabulary" idea; complements runtime A\*/telemetry, gated on a srctools spike (P0) |
| `bsp_corpus_harness_improvements.md` | **the §8 recon battery executed on all 277 workshop maps** (+ adversarially verified) — causal graph statically recoverable (proxy `OnProxyRelayN` baked at compile); `causal_confidence` 3-tier gate + edge-list sidecar + exit-relay resolver = build-first wins; corrects the "PeTI = no VScript" premise |
| `rollout_visualizer.md` | the `.rollout` browser viewer |
| `trajectory_visualizer.md` | the `.trajectory` (LLM eval) self-contained HTML viewer design |
| `trajectory_retry_capture.md` | the Observation+Call `.trajectory` data model (per-call retries) |
| `first_light_and_next_steps.md` | **⭐ post-first-light: the result, the reasoning-vs-locomotion finding, and next steps** |
| `diverge_catalog.md` | **the full idea space** — 259 consolidated ideas (A–M themes, stable IDs), skeptic's corner, next-7-days shortlist; raw council output in `.council/` |
| `hdem_implementation.md` / `_plan.md` | the `.hdem` sidecar recorder design |
| `entity_snapshotter_redesign.md` | snapshotter hot-path / perf design |
| `phase4_sendtable_discovery.md` | snapshotter field discovery + curated-status follow-up |
| `phase4_fixing_slowness_and_crashes.md` | snapshotter perf/crash post-mortem (lessons) |
| `entity_state_observe.md` / `_server_during_demo.md` | early entity-state extraction brainstorms |
