# TestChamber (`bendy`) — Paper Framing, Human Baseline Protocol, `.dem` Telemetry & Windows 10/11 Shipping Kit

> **Status:** Converged Design Doc — Pass 3 (updated with user alignment on Track A/B definitions, lean solvability verification, Steam playtime verification, separated publishing checklist in [`publishing_and_eval_hygiene.md`](publishing_and_eval_hygiene.md), and architectural tradeoff on custom SAR UI / Steam mod). No production code written yet — see **Section 5** for open decisions.
>
> **Track A vs. Track B (from [`ROADMAP.md`](ROADMAP.md#L23)):**
> - **Track A** = the curated **12-map human-grounded suite** (`benchmarks/suite_v1.json`) paired with blind human `.dem` baselines for deep human-vs-model diagnostics and failure taxonomy.
> - **Track B** = larger **open community collections** (e.g., *Demon Arisen*, *Azorae*, *Mikeastro*, or 50–100+ clean maps from the 606-map sieve) run with `batch.py` for broad, statistically powered model rankings (no human baselines needed).

---

## 1. Thesis & Reviewer 2 Defense Matrix

### 1.1 Primary Thesis — Conservative Upper-Bound Diagnostic

Our core thesis is **explicitly a conservative upper-bound diagnostic**, not a symmetric "apples-to-apples" comparison:
> **Even when frontier VLMs are granted superhuman geometric percepts (`float32` 3D coordinates, exact `4×4` portal transforms `M`, NumPy, `ignore_transparent` raycasts), frozen time, and macro locomotion — eliminating the standard pixel-perception and WASD-dexterity excuses — they still fail 3D spatial & causal reasoning chambers that blind humans solve from raw pixels in real time.**

Understanding the exact asymmetry makes clear both **why this framing is strong** and **what can still break it under Reviewer 2 scrutiny**:

| Dimension | Agent (`bendy` harness) | Human (blind Windows play) | Impact on Upper-Bound Thesis |
|---|---|---|---|
| **Geometry & transforms** | Exact `np.float32` coords (`pos`, `corners`, `obb_mins/maxs`), exact `4×4` portal matrix `M`, structured `beams`/`funnels`/`bridges` provenance, NumPy + 3-line recipes in `SKILL.md` | Raw 2D pixels, eyeballed angles, zero matrices | **Strengthens VLM failures** (conservative bias); **weakens VLM wins** on precision-alignment maps (*Reliquiae #11*) unless ablated. |
| **Visibility & occlusion** | `raycast(yaw, pitch, ignore_transparent=True)` sees through glass/grating/fizzlers at 0 ticks; decoded `.state` (`launch_target`, `phase`, `powered`) | Visual inspection only; can miss dark/custom panels | **Strengthens VLM failures**; requires ablation before crediting VLM wins. |
| **Time & execution** | World frozen (`SetAdvancing`) between turns; `traverse()` mid-air freeze; `edge_jump` reflex; optional `save()`/`load()` + `DIED_ROLLBACK` | 60 Hz real-time WASD + mouse; manual aiming/timing; no mid-air pause | **Strengthens VLM failures**; requires `rollbacks=0` (Ironman) ablation to separate search from reasoning. |
| **Harness / DSL friction** | `egocentric` active `look()` sweeps under 6-frame / 16 KB `obs_ckpt` cap; `Panel` depends on `IsWhiteTile`; `bendycode` quirks (`goto` 32u lattice, `NOT_GROUND` in funnels, turret pitch rules) | Decades of embodied physical intuition, continuous peripheral vision, natural locomotion | **SIGN-FLIP RISK:** if a map fails due to harness/DSL bugs rather than reasoning, the upper-bound argument flips against us. |

**The 4 Exact Attacks That Can Still Sink This Thesis in Review (and Our Defenses):**
1. **Sign-flip risk (harness bugs > geometric crutches):** The upper-bound argument holds *only* if `bendy` never causes false-negative failures. Any map where `IsWhiteTile` misses custom panels (*Reliquiae #11*), FOV-gated `raycast` blocks blind shots (*Azorae's Pinpoint*), or `goto` lacks a valid route lets reviewers dismiss model failures as harness bugs. **Defense (lean, no tedious 12-map hand-coding):** Run `testchamber.probe` on all 12 maps (~60s) + visually inspect `runs/probe_v1/` overlays for sketchy maps (*Reliquiae #11*, *Azorae's Pinpoint*) + audit `vis.py` failure trajectories on any `0/k` map to verify failures are reasoning, not harness bugs.
2. **Win-interpretation trap:** If a VLM matches or beats humans on a chamber (especially precision-alignment / `execution-heavy` maps), do **not** claim superior 3D reasoning — on wins, `Portal.M` + `np.cross` + savestates act as a CAD/search crutch. **Defense:** Run the **No-Oracle-Geometry** (strip `Portal.M`/`ignore_transparent`) and **Ironman (`rollbacks=0`)** ablations.
3. **Undocumented engine-quirk trap (`129438874` portal funneling):** An agent failing an undocumented Source movement assist is not a valid upper-bound reasoning failure. **Defense:** Freeze `SKILL.md` pre-eval and give humans a matching 1-page Portal 2 Mechanics Quick Refresher (or drop `129438874`).
4. **Contamination asymmetry (bonus for negative results, guardrail for wins):** On public Workshop chambers, any pretraining walkthrough leakage biases VLM scores *upward* — which actually makes VLM **failures** even stronger evidence of a reasoning gap! Keep map titles blinded in both VLM prompts and the human kit, and never claim "zero contamination" for VLM *wins* without original non-trivial canary maps (or Track B).

### 1.2 Claim Calibration Matrix

| Claim | Status | Reviewer 2 Defense / Required Evidence |
|---|---|---|
| *"Frontier VLMs fail 3D causal/spatial reasoning even when given structured geometric percepts, frozen time, and macro actuators (conservative upper bound)."* | **Bulletproof** | Core thesis; backed by oracle `bendycode` solvability proof on 100% of scored maps + Competence Gate (`c00`) + `egocentric` vs `global` ablation. |
| *"Stratified volunteer humans (`casual` + `veteran`) establish real-time raw-pixel solvability, empirical difficulty ordering, and construct-valid reasoning failure profiles."* | **Bulletproof** | Supported by Track A (`N ≥ 12`, blinded `c01..c12`, KM/RMST, participant-clustered CIs, 100% researcher `.dem` audit of unsolved runs). |
| *"Model rankings across frontier VLM families are statistically separated."* | **Safe ONLY on Track B** | `M = 12` gives 8.3 pp/map granularity (50 pp/map on `Hard-Large`). **Track A** is for deep human-grounded diagnostics; **Track B (50–100+ verified sieve maps)** carries model-ranking power. |
| *"Fair apples-to-apples pure reasoning comparison" / "VLMs beat humans on 3D reasoning"* | **Avoid Overclaiming** | Harness asymmetry is an *upper-bound* diagnostic on VLM failures, not a symmetric race; any VLM wins must be checked against the No-Oracle-Geometry & Ironman ablations. |
| *"General-population human baseline."* | **Fatal Overclaim — CUT** | Friends & family are a convenience sample; frame honestly as a **stratified volunteer reference cohort**. |
| *"Zero-contamination benchmark"* backed only by `3750451721` | **Fatal Overclaim — CUT** | Public Workshop leakage strengthens VLM *failures* (conservative bias), but 1 Competence Gate map cannot prove zero contamination for VLM *wins*; add 2 original Medium/Hard canaries if claiming zero contamination. |

### 1.3 `suite_v1.json` & `playtest_reviews.json` Audit (Pre-Study Gates)

Before collecting a single human `.dem`, resolve these repo-grounded issues *(pre-publication `scorecard.py` statistical fixes and NeurIPS D&B licensing/PII guardrails live in [`publishing_and_eval_hygiene.md`](publishing_and_eval_hygiene.md))*:

1. **Lean Solvability & Harness-Integrity Gate (replaces tedious 12-map oracle hand-coding):**
   - Run `testchamber.probe benchmarks/suite_v1.json` (~60s, zero LLM cost) and visually inspect `runs/probe_v1/` to verify clean boot, airlock clear, `@exit_door`, and panel annotation on all 12 maps.
   - Do a **targeted 5-min manual check ONLY on sketchy mechanics** (specifically: does `IsWhiteTile` detect every portalable wall in *Reliquiae #11*, and can `bendy.raycast`/`shoot` reach the blind shot in *Azorae's Pinpoint*?).
   - After the first model sweep, any map solved by *any* model is automatically proven harness-solvable; on `0/k` maps, inspect `vis.py` trajectories to confirm reasoning failure vs harness bug (testing only the specific blocked action if a harness issue is suspected).
2. **Position `3750451721` (*Dual-Role Laser*) as Explicit `Chamber 0: Basic Competence & Validity Gate`:**
   - *Why it is essential:* If a model cannot even solve *Dual-Role Laser*, it lacks basic Portal 2 mechanics or `bendycode` literacy — its Track A score reflects baseline/DSL failure rather than higher-order 3D reasoning.
   - *How to report cleanly (beats burying it as Easy #1):* Report **`Gate Pass (c00)` as its own first column/row** in Table 1 and `scorecard.py`, and **exclude `c00` from headline scored `pass@k`, human solve rate, and Spearman `ρ` / Kendall `τ_b`** (folding a near-100% prerequisite gate into a 12-map average inflates every competent model by ~+8 pp and adds a degenerate trivial anchor point that artificially inflates `ρ`).
   - *Repo hygiene:* Update `3750451721` in `benchmarks/playtest_reviews.json` (currently stale `verdict: "reject", notes: "trivial"`) to `verdict: "include", tier: "Gate", notes: "Basic competence & harness validity gate (author-original zero-contamination)"`.
3. **Restore `1349853768` (*Azorae's Stride*) to Hard-Tricky:**
   - In `benchmarks/playtest_reviews.json:732-742`, *Azorae's Stride* (`rating: 5`, `tags: ["clever-aha"]`, already live-VLM verified in `egocentric` mode per `ROADMAP.md:73`, zero `execution-heavy` flags) had `verdict: ""` left blank, so `playtest.py`'s `export_suite` silently dropped it!
   - **Fix:** Flip `1349853768` to `verdict: "include"` in `benchmarks/playtest_reviews.json` — it cleanly replaces an unverified/`execution-heavy` Hard-Tricky slot below.
4. **`execution-heavy` & `obscure-panel` Audit (3 maps in current `suite_v1.json`):**
   - `2057494469` (*Reliquiae #11*): tagged `execution-heavy` + `obscure-panel`, custom Hammer materials (`realworldtextures/walls/deepcharcoal=24`), curator unsure if `IsWhiteTile` detects panels, plus 3-axis laser alignment that invites NumPy `np.cross` crutches. **Swap out immediately for `1349853768` (*Azorae's Stride*) if `probe.py` / oracle fails.**
   - `103109678` (*Azorae's Pinpoint*): tagged `execution-heavy` (*"need to shoot blind"*), which risks colliding with FOV-gated `raycast` (`out_of_fov=True`). Swap out if oracle needs hacks (if both *Azorae's Pinpoint* and *Azorae's Stride* ever coexist, assign them to opposite blocks).
   - `68459208` (*Simplified*): tagged `execution-heavy`. Gate on clean oracle execution.
   - *Backup pool reality check:* **10/13** `maybe` backups in `benchmarks/playtest_reviews.json` are also `execution-heavy` (and 0/13 are Easy), so any additional Easy/Medium/Hard replacements should come from the 606-map sieve pool.
5. **Portal Funneling (`129438874`, *No Elements 03: Build*) & `SKILL.md` Symmetry:** `playtest_reviews.json:86-92` rejected `237739201` for portal-funneling abuse, while `suite_v1.json:79` debates patching `SKILL.md` for `129438874`. **Rule:** Freeze `SKILL.md` prior to all evaluations (zero per-map patching), and give human participants a **symmetric 1-page Portal 2 Mechanics Quick Refresher** (including portal funneling if `129438874` stays) so prior-knowledge assumptions match.
6. **Mechanic-Coverage Matrix + 4 Mandatory Model Ablations (across ≥2–3 frontier model families):**
   - Publish a per-map mechanic matrix over Track A (cubes, buttons, lasers, fizzlers, bridges, funnels, faith plates, gels, turrets, pistons).
   - Ablations: (1) **Perception:** `egocentric` vs `global`; (2) **Search/Backtracking:** `rollbacks=0` (Ironman) vs `rollbacks=5`; (3) **Oracle-Geometry Crutch:** full `bendy` vs **no-`Portal.M` / no-`ignore_transparent`**; (4) **Compute:** `thinking=low` vs `high`.
   - *(Pre-publication `scorecard.py` statistical fixes and NeurIPS D&B licensing/PII rules are tracked separately in [`publishing_and_eval_hygiene.md`](publishing_and_eval_hygiene.md).)*

---

## 2. Human Study Protocol & Statistical Analysis Plan

### 2.1 Scientific Purpose
Under the conservative upper-bound thesis, the human study establishes the **real-time, raw-pixel lower reference** against CAD/frozen-time VLMs via four concrete outputs:
1. **Stratified solvability & ceiling calibration:** empirical solve rates overall, by tier (`Easy`/`Medium`/`Hard-Tricky`/`Hard-Large`), and by proficiency (`casual` baseline vs `veteran` ceiling).
2. **Continuous difficulty ordering & human-vs-model rank correlation:** verifying tier ordering empirically and correlating human difficulty (right-censored solve time / RMST) with model difficulty (`pass@1`, solved-only turns) where binary solve rate saturates.
3. **Construct-validity QC (failure decomposition):** confirming via 100% `.dem` audit of unsolved runs that human failures on the clean scored suite are genuinely `reasoning` rather than `dexterity_execution`, `missed_feature`, or `bug_or_crash`.
4. **Upper-bound contrast:** demonstrating chambers blind humans solve from raw pixels in minutes where geometry-assisted frontier VLMs fail.

*Explicitly excluded:* head-to-head wall-clock races against frozen-world VLMs, speedrun-precision timing, or ad-hoc composite scores combining time/portals/deaths.

### 2.2 Stratification, Covariates & Honest Sample Size `N`

- **Pre-study covariates (4 items, <45s, written once to `participant.json`):**
  1. `consent_accepted`: 1-screen plain-language consent (voluntary, pseudonymous `P01..PN`, no mic/webcam, Portal 2 `.dem` + short ratings only).
  2. `p2_experience` (primary stratum) + **`p2_steam_hours` (objective playtime)**:
     - Ask testers to enter their exact Steam Portal 2 playtime shown next to the Play button (optional Steam profile screenshot for verification, OR with explicit consent read AppID `620` `Playtime` directly from local `<SteamPath>/userdata/*/config/localconfig.vdf` — note Steam screenshots shouldn't be stored long-term or published since they contain Steam handles/avatars).
     - **`casual` (primary reference):** beat Portal 2 campaign (or ~5–30h), <5 Workshop maps.
     - **`veteran` (human ceiling):** >30h or >15 Workshop maps (essential for Workshop-tier *Paradigm* / *Reliquiae* chambers).
     - **`novice` (exploratory appendix only — NOT pooled into headline baseline):** <2h or never played Portal 2.
  3. `fps_familiarity`: `low` | `moderate` | `high` (controls motor confound).
  4. `input_device`: `mouse_kb` (recommended) | `trackpad` | `controller` (logged for sensitivity check).
- **Minimum credible `N` & statistical honesty:**
  - **Floor:** **`N = 12` complete participants** (`≥6 casual`, `≥6 veteran`) = 144 chamber episodes.
  - **Target sweet spot:** **`N = 16–18`** (`8–10 casual`, `6–8 veteran`; any `novice` volunteers reported separately in appendix).
  - *Binomial precision (Wilson 95% CI):* `n = 12` at 10/12 (83%) gives `[55.2%, 95.3%]`; `n = 15` at 12/15 (80%) gives `[54.8%, 93.0%]`. **Never** make per-map subgroup claims (`n = 6` per stratum is too wide) — report `casual` vs `veteran` splits at **tier/overall level** only.
  - *Rank-correlation ceiling on `M = 12` maps:* with `df = 10`, two-sided `p < 0.05` requires `|ρ| ≥ 0.587` even at `N → ∞`, and true `ρ = 0.75` has ~`[0.31, 0.93]` 95% CI. State this power floor transparently; `N ≥ 10–12`/map stabilizes per-map RMST estimates so noise doesn't attenuate `ρ`.

### 2.3 Protocol Design (KISS & Volunteer-Realistic)

- **Chamber 0 — Basic Competence & Validity Gate (`3750451721` *Dual-Role Laser*, fixed first, ~2–4m):**
  - Serves **3 functions at once**: (1) **objective competence screen** confirming basic Portal 2 + WASD literacy empirically (not just self-reported hours — if a `novice` fails `c00`, we have an objective preregistered criterion for keeping them in the exploratory appendix), (2) **live `sar.dll` recording smoke-test** on Map 0 before timed scored chambers begin, and (3) **zero order-confounding** on the randomized scored blocks.
  - **Reported separately** in its own `Gate (c00)` column/row; excluded from headline scored solve rate, `pass@k`, and Spearman `ρ` so it never inflates scores or correlation.
- **Two Counterbalanced Tier-Balanced Scored Blocks (Part 1 & Part 2):**
  - Split the scored chambers into **Block A** and **Block B** (`6 + 6` if adding 1 Easy replacement to keep 12 scored maps, or `5 + 6` if keeping 11 scored maps — see Section 5.1), balanced across tiers (`Easy`, `Medium`, `Hard-Tricky`, `Hard-Large`), separating sibling series (*No Elements 01* vs *03*; *Reliquiae* maps; *Azorae* maps).
  - Counterbalance Block A vs Block B order across participants and randomize map order *within* each block using seeded Latin-square / balanced permutations (eliminates Easy→Hard fatigue confounding and cold-start Hard dropout).
  - Default expectation is **Full-12 across 2–3 self-paced sittings** (~1.5–2.5h typical), with a clean *"Part 1 Complete — Submit Now or Continue to Part 2"* checkpoint.
  - *MNAR dropout guard:* report retention rate + **Block-1-only vs Full-12 completers sensitivity check** (and stratum-weighted estimates if Part 2 skews veteran).
- **Time Cap, Pauses, Deaths & Give-Ups:**
  - **Uniform preregistered cap `τ`** (decision in Section 5: `20 min` vs `30 min` wall-clock cap; gentle audio/toast reminder at `T - 2m` and at `T = τ` with 60s clean-quit grace; **hide live countdown HUD in-game** to prevent speedrun anxiety; **never `taskkill /F`**).
  - **Breaks:** Take breaks *between* maps. If an emergency occurs mid-map, press `ESC → Quit Game` and choose `Paused for Later` (do not sit idle on ESC). Primary analysis uses `.dem` active play time and flags runs with `pause_overhead > 120s` (Section 3.3).
  - **Deaths & resets:** Free and unlimited; cumulative timer never resets on death, fizzle softlock, or `restart_level`.
  - **Voluntary give-ups:** Soft instruction to try for ≥5 min (launcher cannot lock users inside Portal 2; exiting <5 min defaults check-in to *"Resume Chamber"* with early give-up behind a secondary click).
  - **Critical Survival-Analysis Rule (Informative Censoring):** NEVER censor voluntary give-ups at `give_up_time` in Kaplan-Meier / RMST (that biases median solve time downward). Always code voluntary give-ups as **unsolved / right-censored at `τ`**; report `give_up_time` separately as persistence telemetry.
- **Blinding & Anti-Spoiler Integrity:**
  - Kit bundles neutral filenames `c00.bsp..c12.bsp`; participant `manifest.json` contains **zero Workshop IDs, titles, tiers, or URLs** (mapping table lives strictly researcher-side).
  - Honor pledge: no guides/walkthroughs/hints, no `sv_cheats`/`noclip`. `.dem` audit checks `0x02` cvars, `0x01` timescale, and post-pause sudden optimal solves.
  - Matching 1-page pre-study **Portal 2 Mechanics Quick Refresher** (zero puzzle spoilers) synced with frozen `SKILL.md`.

### 2.4 Metrics & Human Failure Taxonomy

- **Primary Metrics:**
  1. **Solve rate within `τ`:** overall, per-tier, per-map, and `casual` vs `veteran` (Wilson 95% CIs per-map; **participant-clustered bootstrap** 95% CIs per-tier/overall).
  2. **Right-censored solve time (`.dem` active play time):** **Kaplan-Meier median** (`>τ` if <50% solve) + **Restricted Mean Survival Time (`RMST(τ)`)** (always finite and strictly ordered even on Hard maps with <50% solve rate).
  3. **Human-vs-model difficulty rank correlation:** **Spearman `ρ` and Kendall `τ_b`** over `M = 12` maps (human `RMST(τ)` & solve rate vs model `pass@1` & solved-only median turns), with exact permutation p-values + bootstrap CIs.
  4. **Audited human failure taxonomy** (% of unsolved runs by root cause).
- **Secondary Metrics:** `.dem` behavioral stats (reloads/deaths, portals placed, active-vs-wall ratio, give-up rate/time), subjective difficulty (1–5) vs empirical `RMST(τ)`, and full exclusion/attrition/integrity audit table (`seen_before == "yes"` excluded from primary blind metrics and reported transparently).
- **5-Category Human Failure Taxonomy** (1-click participant self-report on unsolved runs **+ 100% researcher `.dem` replay audit** of all ~30–60 unsolved runs):
  1. `reasoning` — could not deduce causal plan / portal topology.
  2. `mechanics_gap` — unaware of a Portal 2 rule/interaction (e.g., lasers pass through fizzlers, portal funneling).
  3. `dexterity_execution` — knew the plan, failed motor/aim/timing execution.
  4. `missed_feature` — overlooked a portalable surface/element (e.g., obscured panel) that unlocks the chamber once noticed.
  5. `bug_or_crash` — engine crash, control bug, or softlock (excluded from cognitive failure rate and reported as `infra_errors`, mirroring `scorecard.py`).

---

## 3. `.dem` Sufficiency Audit & Minimal Sidecar Schema

Verified directly against stock upstream SAR C++ in `src/` (excluding our custom Linux `src/Features/Harness/`) and all 11 locally installed `suite_v1` BSPs + `portal2_dlc2/scripts/vscripts/transitions/voting_dialog.nut`.

### 3.1 What Stock Upstream `sar.dll` + `.dem` CAN Capture Reliably

Portal 2 `.dem` uses Source demo protocol 4 (`HL2DEMO\0` + 1072-byte header + typed packet stream, `src/Features/Demo/DemoParser.cpp:94-292`). Stock SAR hooks `CDemoRecorder::RecordCustomData` (`src/Modules/EngineDemoRecorder.cpp:378-398`, packet `0x08`, payload at `data+8`) and embeds:

| Signal | Packet / Source Verification | Reliability & Use |
|---|---|---|
| **Ground-truth chamber completion** | SAR `0x03`/`0x04` (`Server.cpp:588-614`, `DemoParser.cpp:29-47`) logs **every `CBaseEntity::AcceptInput`** (`targetname`, `classname`, `inputname`, `parameter`, tick) | **100% deterministic.** Matches `PuzzleExit.cpp:36-52` (`@relay_pti_level_end.Trigger`, `@transition_from_map.Trigger`, `ReadyForTransition`, `ChangeLevel`). Verified on 11/11 installed `suite_v1` BSPs. |
| **Full puzzle state trace** | SAR `0x03`/`0x04` entity inputs | Button presses, laser relays, fizzlers, cube respawns, turret kills, exit door open/close — free. |
| **Active play time (60 Hz ticks)** | `0x01` SignOn / `0x02` Packet tick stream | `dem_active_s = sum((solve_tick_or_last_tick - first_positive_tick) / 60.0)` across stitched segments. Trimming at `solve_tick` removes post-solve elevator/menu idle time. |
| **Player pose, viewangles & inputs** | `0x01`/`0x02` (`view_origin`, `view_angles`), `0x05` `UserCmd` (`+jump`, `+use`, `+attack`, `+attack2`, mouse deltas), `0x04` `ConsoleCmd` (`restart_level`, `load`, `echo`) | Complete trajectory & death/reload reconstruction for 100% unsolved replay audits. |
| **Portal placements** | SAR `0x05` (`Rules.cpp:533-543`) | Exact slot, blue/orange color, world `(x, y, z)` for every shot. |
| **Segment stitching & UTC stamps** | SAR `0x0B` (`EngineDemoRecorder.cpp:68-83`) writes UTC `YYYY-MM-DD HH:MM:SS` at every `SIGNONSTATE_FULL` | With `sar_autorecord 1`, every death reload / `restart_level` closes & signs prior segment and opens `_2.dem`, `_3.dem`, ... Stitch ordered by `(0x0B UTC, suffix)`. |
| **Anti-cheat & integrity audit** | SAR `0x02` (all non-default cvars at load, incl. `sv_cheats`), `0x01` (`TimescaleDetect.cpp:28-69`, >10% drift over 30 ticks), `0x0C` (`.nut`/`.vpk` checksums), `0xFE` (trailing Ed25519 signature on clean stop) | Automatic verification of `sv_cheats 0`, zero timescale tampering, and clean demo close (`has_0x07 && has_0xFE`). |

- **Blinded BSP paths (`maps/p2study/c01..c12.bsp`) are 100% SAR-safe:** Stock SAR only checks `workshop/` in `sar_workshop_skip` (`Client.cpp:862`) and `cond workshop` (`ConfigPlus.cpp:415`). Renaming BSPs keeps Workshop IDs out of `header.mapName`. Normalize `\` → `/` + lowercase in the parser.
- **Loading `sar.dll` from a subdirectory is SAR-safe:** `Utils::GetSARPath()` (`src/Utils.cpp:57-65`) uses `SymGetModuleBase` + `GetModuleFileNameA`, so `0xFE` signing works from `portal2/p2study/sar.dll`.
- **Clean Python Parsing (KISS):** Write a ~150 LOC zero-dependency pure-Python `struct` parser mirroring `DemoParser.cpp:94-292` (ignores `header.playbackTicks`, streams packets to EOF so crash demos are salvaged). Wrap `p2sr/mdp` (Rust CLI) only if full bit-unpacked `0x05` `UserCmd` or net-packet entity tables are ever needed.

### 3.2 What `.dem` CANNOT Capture + Critical Engine Traps Caught

1. **Wall-clock thinking time during ESC pause or Alt-Tab:**
   - Game ticks freeze during pause/menu.
   - **Do NOT trust SAR `0x08` (`PauseTimer.cpp:21-68`) as wall-clock pause time:** it counts non-simulated `GameFrame(false)` calls (`Server.cpp:719-730`). On Windows Alt-Tab, `engine_no_focus_sleep` (default `50` ms) throttles the loop to ~20 Hz (~3× undercount), and if the user quits/crashes while paused, `PauseTimer::Stop()` never fires so `0x08` is never written.
   - *Fix:* Active play time comes from `.dem` ticks; wall-clock time & cap come from the external launcher.
2. **Crashes / Alt+F4 / Forced Kills (`exit_code: 139` in 7/17 playtests!):**
   - `StopRecording()` never runs → `header.playbackTicks = 0`, `playbackTime = 0`, no `0x07` Stop, no `0xFE` signature, and the final few KB may truncate mid-packet.
   - *Fix:* Streaming parser salvages all complete packets to EOF; pre-zip validator must **never** reject `playbackTicks == 0` (flag `truncated_crash_demo: true` instead).
3. **Critical SAR/Source Launch Bugs Caught & Fixed:**
   - **Bug 1 (`playtest.py:244`):** `sar_record_at_increment 1` paired with `sar_autorecord 1` increments `lastDemoNumber` `1→2` on initial `SIGNONSTATE_SPAWN` (`EngineDemoRecorder.cpp:108-112`) — that's why every demo in `playtest_reviews.json` started at `_2.dem`. **Always set `sar_record_at_increment 0`.**
   - **Bug 2 (silent zero-demo trap):** Source's `+exec` resolves strictly relative to `portal2/cfg/`, NOT `portal2/`. Putting `session.cfg` in `portal2/p2study/` fails silently with `couldn't exec`. **Fix (KISS):** Pass the ~10 flags directly on the `portal2.exe` CLI (zero `portal2/cfg/` clutter).
   - **Bug 3 (missing `0xFE` signature on normal `quit`):** Verified in `Engine.cpp:171-180,586-588` + `ConfigPlus.cpp:846`: normal `quit` runs `SafeUnload` → `SAR_UNLOAD` (`sar_on_exit`) → `sar_exit` (unhooks SAR) → `quit`. **`+sar_on_exit "stop"` is mandatory** so SAR flushes `0x07` + `0xFE` while its hook is still live.
   - **Fact Correction (PeTI Exit Elevator Hang under `-nosteam`):** Verified in all 11 local `suite_v1` BSPs + `voting_dialog.nut`: `@relay_pti_level_end` fires `@vote.RunScriptCode("callvote()")`, which only calls `RequestMapRating()` — there is **no `disconnect` to Main Menu**. Under `-nosteam`, testers sit in a dark closed elevator indefinitely unless they press `ESC → Quit` or we use stock SAR's 6-line `sar_on_speedrun_finish` auto-quit hook (see Section 5.6).
4. **Outcome intent, failure attribution & prior exposure:** `.dem` cannot distinguish `gave_up` vs `time_cap` vs `paused_for_later` vs `crashed`, cannot label `seen_before`, and cannot auto-classify `reasoning` vs `dexterity_execution`. Requires the minimal 2-file sidecar below.
5. **PII Leak Inside Raw `.dem` Files:** `header.clientName` embeds the participant's Steam display name, and SAR `0x0C` embeds **full local Windows paths** (`Checksum.cpp:275,308`, e.g. `C:/Users/<RealName>/...`). Raw `.dem` files stay private; public artifacts release only anonymized parsed JSONL/metrics (or binary-scrubbed `.dem`s verified free of PII).

### 3.3 Minimal Frozen Sidecar Schema (2 Files) + Reconciliation Rules

**1. `participant.json`** (written once during ~40s onboarding):
```json
{
  "participant_id": "P07",
  "kit_version": "1.0.0",
  "created_utc": "2026-12-23T18:00:00Z",
  "consent_accepted": true,
  "assigned_blocks": {
    "warmup": "c00",
    "block_1": ["c03", "c08", "c01", "c11", "c05", "c09"],
    "block_2": ["c02", "c07", "c12", "c04", "c10", "c06"]
  },
  "covariates": {
    "p2_experience": "casual",
    "fps_familiarity": "moderate",
    "input_device": "mouse_kb"
  },
  "env": {
    "os_version": "Windows 11 23H2",
    "display_res": "1920x1080",
    "dpi_scale": 125,
    "window_mode": "borderless",
    "sar_sha256": "<pinned-sha256>"
  }
}
```
*(No Workshop IDs, titles, or tiers appear anywhere in the participant kit.)*

**2. `attempts.jsonl`** (append-only, 1 line per `portal2.exe` launch — crash-safe; transient `active_attempt.json` lockfile handles power loss):
```json
{
  "participant_id": "P07",
  "chamber_code": "c03",
  "order_idx": 1,
  "block_idx": 1,
  "attempt_idx": 1,
  "session_id": "20261223_180210",
  "wall_start_utc": "2026-12-23T18:02:10Z",
  "wall_end_utc": "2026-12-23T18:10:42Z",
  "wall_elapsed_s": 512.4,
  "cum_wall_elapsed_s": 512.4,
  "exit_code": 0,
  "demo_stem": "P07_01_c03_a1",
  "demo_files": [
    {"name": "P07_01_c03_a1.dem", "bytes": 3841024, "sha256": "...", "header_ticks": 29840, "valid_magic": true, "truncated_crash_demo": false}
  ],
  "time_cap_reached": false,
  "outcome": "solved",
  "micro_survey": {
    "seen_before": "no",
    "difficulty_1_to_5": 3,
    "primary_blocker": null,
    "note": ""
  }
}
```
- `outcome` enum: `"solved" | "gave_up" | "time_cap" | "paused_for_later" | "crashed"`.
- If `outcome` is `"paused_for_later"` or `"crashed"`, **1 click closes the dialog** (`micro_survey: null` until terminal).
- On terminal `"solved"`: **2 clicks** (`seen_before` + `difficulty_1_to_5`).
- On terminal `"gave_up"` / `"time_cap"`: **3 clicks** (`seen_before` + `difficulty_1_to_5` + `primary_blocker` in `reasoning | mechanics_gap | dexterity_execution | missed_feature | bug_or_crash`) + optional 1-line `note`.

**Offline Active-vs-Wall Reconciliation Rules:**
- **Ground truth:** `dem_solved` (from `.dem` `0x03`/`0x04` exit inputs) overrides self-reported `outcome == "solved"` (`outcome_mismatch` flagged and audited).
- **Primary solve criterion:** `dem_solved && dem_active_s <= tau`.
- **Pause-integrity audit flag:** `pause_overhead = cum_wall_elapsed_s - dem_active_s - (10 * num_launches)`. Flag `pause_anomaly = (pause_overhead > 120s)`; manually inspect `.dem` for post-pause zero-hesitation solves and report sensitivity with/without flagged runs.
- **Early give-up diagnostic:** `early_give_up = (!dem_solved && outcome == "gave_up" && dem_active_s < 300s)` (still right-censored at `τ`).

---

## 4. Windows 10/11 Zero-Friction Shipping & Collection Architecture

### 4.1 Kit Packaging & Isolation (Zero Python, Zero Unsigned `.exe`, Zero Console)

Ship a single self-contained zip (`p2_study_kit.zip`, ~15–35 MB):
```text
p2_study_kit/
├── Start_Study.cmd          # 5-line wrapper: powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\launcher.ps1
├── Quickstart_1Page.pdf     # 1-image SmartScreen unblock guide + Portal 2 Mechanics Quick Refresher
├── manifest.json            # kit_version, tau_s, sar_sha256, upload_url, opaque c00..c12 list + BSP sha256s (NO titles/IDs)
├── bin/sar.dll              # pinned mature official p2sr/SourceAutoRecord Windows x86 release (better Defender rep than nightlies)
├── maps/c00.bsp .. c12.bsp  # verified self-contained BSPs (blinded names)
└── scripts/launcher.ps1     # Windows PowerShell 5.1 / .NET 4.8 WinForms/WPF UI + .NET ZipFile bundler
```

- **Why `Start_Study.cmd` + PowerShell 5.1 (built into Win10/11):** PyInstaller/unsigned `.exe` binaries trigger `Trojan:Win32/Wacatac` Defender quarantines and harsh SmartScreen blocks. A `.cmd` + `.ps1` using built-in .NET (`System.Windows.Forms`, `System.IO.Compression.ZipFile`) needs zero runtimes. Because Explorer stamps Mark-of-the-Web on extracted zips, the first double-click shows **one** SmartScreen *"More info → Run anyway"* prompt — covered by a 1-image screenshot in `Quickstart_1Page.pdf`.
- **Steam & Portal 2 Auto-Detection (across drives):**
  1. Read `HKCU:\Software\Valve\Steam\SteamPath` (fallback `HKLM:\...\WOW6432Node\Valve\Steam\InstallPath`, `C:\Program Files (x86)\Steam`).
  2. Parse `<SteamPath>\steamapps\libraryfolders.vdf` for all `"path"` entries.
  3. Check each library's `steamapps\appmanifest_620.acf` (`installdir`) and verify `portal2.exe`.
  4. Fallback: standard Windows folder picker persisted locally.
- **Zero-Damage Profile Isolation:**
  - Stay on `-game portal2` so the tester keeps their existing mouse sensitivity, invert-Y, keybinds, audio, and resolution (`sar_*` cvars do not set `FCVAR_ARCHIVE`, so `config.cfg` stays clean).
  - Copy kit files strictly into `<Portal 2>\portal2\maps\p2study\` and `<Portal 2>\portal2\p2study\` (`sar.dll`, `demos/`, `logs/`).
  - **Never touch `autoexec.cfg` for 95% of users.** Only if an existing `portal2/cfg/autoexec.cfg` regex-matches `sar` or `plugin_load` (speedrunner edge case), atomically move it to `autoexec.cfg.p2study.bak` during the launch, restore it on exit, and auto-recover any stale `.bak` on next launcher boot.
  - **1-click Uninstall:** *"Clean Up Study Files"* button removes `portal2/maps/p2study/` + `portal2/p2study/` and restores any `.bak`.

### 4.2 Exact Verified Launch Command (Order Matters in Source)

Check Steam is running (`Get-Process steam`; prompt politely if closed), pre-create `portal2/p2study/logs/` and `portal2/p2study/demos/`, verify `sar.dll` SHA-256 (catches silent Defender quarantine before Map 0!), set `SteamAppId=620` in child env, and spawn `portal2.exe` directly (avoiding `steam://rungameid/620`, which shows a scary custom-args modal and detaches PID/exit code):

```bat
portal2.exe -game portal2 -novid -nosteam -windowed -noborder ^
  +con_logfile p2study/logs/<stem>.log ^
  +plugin_load p2study/sar ^
  +sv_cheats 0 ^
  +sar_autorecord 1 +sar_record_mkdir 1 +sar_demo_overwrite_bak 1 ^
  +sar_record_prefix "p2study/demos/" ^
  +sar_record_at 0 +sar_record_at_demo_name <stem> +sar_record_at_increment 0 ^
  +sar_on_exit "stop" +sar_on_load "echo __STUDY_SAR_OK__" ^
  +map p2study/cXX
```
*(Provide a launcher checkbox *"Use my normal Portal 2 fullscreen"* that omits `-windowed -noborder` in case of 125%/150% Win11 DPI scaling quirks.)*

### 4.3 Concrete Participant UX Flow

1. **First Launch (~45s):** Auto-detect Portal 2 → verify `sar.dll` SHA-256 → copy blinded BSPs → 1-screen onboarding form (Participant ID, consent, 3 covariates) → writes `participant.json`.
2. **Chamber 0 Warmup (~2–4m):** Click **"Play Warmup (Chamber 0)"** → boots in ~5s → tester completes or exits → launcher immediately verifies a valid `.dem` + `__STUDY_SAR_OK__` in `<stem>.log` (catches any Windows/AV/SAR issue on Map 0 instead of Map 12!).
3. **Part 1 (Chambers 1–6) & Part 2 (Chambers 7–12):**
   - Click **"Play Chamber K"** → Portal 2 launches directly into `p2study/cXX`.
   - Launcher tracks cumulative wall-clock time; plays a gentle chime + Windows toast at `T - 2m` and at `T = cap` (*"Time's up for Chamber K — press ESC → Quit Game when ready"*). **Never `taskkill /F`.**
   - On `portal2.exe` exit:
     - Non-zero exit code / crash → offers **"Resume Chamber K (X min left)"** or **"Mark Gave Up"**.
     - Exit <5 min without solve → defaults to **"Resume Chamber K"** (early give-up behind secondary confirm).
     - Terminal solve / give-up / time-cap → 2–3 click post-map modal → appends to `attempts.jsonl`.
   - After Chamber 6: clean milestone *"Part 1 Complete! Take a break, submit Part 1 now, or continue to Part 2."*
4. **Auto-Verified Collection & Cleanup:**
   - Click **"Bundle & Submit Results"** → pre-zip verifier checks every attempted map has ≥1 `.dem`, checks `size > 1072` & `HL2DEMO\0` magic, flags `header_ticks == 0` as non-blocking `truncated_crash_demo: true` (always zips crash demos!), checks `__STUDY_SAR_OK__`, scrubs `C:\Users\<Name>` from logs/metadata, writes `verify_report.json`.
   - Creates `<participant_id>_p2study_<YYYYMMDD>.zip` (~20–70 MB — too big for free Discord/Gmail) on Desktop + kit folder, highlights it in Explorer (`explorer.exe /select,"<zip>"`), and opens a no-login File Request upload URL (Dropbox / OneDrive / Google Drive).
   - Tester drags & drops the zip, then clicks **"Clean Up Study Files"**.

### 4.4 Mandatory Pre-Ship Windows 10/11 Smoke-Test & Failure-Mode Checklist

Before sending the kit to volunteer #1, verify all 6 gates on a real Windows 10/11 machine (including a 125%/150% DPI-scaled laptop):

- [ ] **Plugin subdir path:** `+plugin_load p2study/sar` loads `portal2/p2study/sar.dll` and prints `__STUDY_SAR_OK__` into `p2study/logs/<stem>.log` (if Win32 `plugin_load` rejects `/`, fall back to `portal2/sar_p2study.dll` → `+plugin_load sar_p2study`, still zero collision with stock `sar.dll`).
- [ ] **Direct launch:** `portal2.exe -game portal2 -novid -nosteam` with `SteamAppId=620` spawns as a directly tracked child PID with zero Steam modal prompt and zero Steam Cloud churn.
- [ ] **Recording & clean flush:** `sar_record_prefix "p2study/demos/"` + `sar_record_at_increment 0` + `sar_on_exit "stop"` creates `<stem>.dem` (not `_2.dem`), creates `_2.dem` on death/reload, and appends `0x07` + `0xFE` on `ESC → Quit`.
- [ ] **12-map stability & exit-state soak test:** Boot and complete all 12 final `c01..c12.bsp`s on Windows — verify zero `exit_code: 139`-equivalent crashes, zero `game_text` title leaks, and confirm exit-elevator behavior (manual `ESC → Quit` vs SAR auto-quit hook).
- [ ] **DPI / Alt-Tab stability:** Confirm `-windowed -noborder` renders uncropped at 125%/150% Win11 scaling and survives Alt-Tab without D3D9 device-lost crash.
- [ ] **Backup/restore & Defender check:** Verify `autoexec.cfg` `.bak` swap/restore with a mock speedrunner `autoexec.cfg`, verify 1-click cleanup leaves zero stray files, and verify pinned `sar.dll` passes Windows Defender clean.

---

## 5. Open Tradeoffs & Decisions for the User

Every item below has a genuine tradeoff between **short-term speed/hackability** and **long-term paper rigor/scalability**. Align on these before locking `suite_v1.json` or writing kit code:

### Decision 1: Suite Geometry (`1 Gate + 12 Scored` vs `1 Gate + 11 Scored`) & `"execution-heavy"` Maps
- **Gate (`c00`) + *Azorae's Stride* (`1349853768`) are locked in** (`3750451721` as separate Basic Competence Gate; `1349853768` restored to Hard-Tricky in `playtest_reviews.json`). Two remaining calls:
  1. **Suite size with `c00` separated:**
     - *Option 1A — `1 Gate (c00) + 12 Scored Chambers (c01..c12)`* (pick 1 genuine Easy replacement from the 606-map sieve so Easy stays `N = 3` and Blocks A/B stay a symmetric `6 + 6`). **Recommended** for clean 6+6 block symmetry and `M = 12` rank power (`|ρ| ≥ 0.587` for `p < 0.05`).
     - *Option 1B — `1 Gate (c00) + 11 Scored Chambers (c01..c11)`* (zero extra Easy curation; `5 + 6` blocks, `|ρ| ≥ 0.618` for `p < 0.05`).
  2. **`execution-heavy` & unverified maps** (*Reliquiae #11* `2057494469`, *Azorae's Pinpoint* `103109678`, *Simplified* `68459208`):
     - *Option 2A — Purge after `probe.py` + oracle gate:* hard-cut any map that misses custom panels (*Reliquiae #11* → swap in *Azorae's Stride* `1349853768`) or fights FOV-gated `raycast` (*Azorae's Pinpoint*), and swap in clean reasoning picks from the 606-map sieve. **Recommended** — eliminates sign-flip risk against our upper-bound thesis.
     - *Option 2B — Oracle-gated keep:* keep any `execution-heavy` map that passes `probe.py` + clean `bendycode` oracle (zero tick-fudging) and report metrics both overall and on the pure-reasoning subset (always checking VLM wins via the No-Oracle-Geometry ablation).

### Decision 2: Per-Map Time Cap (`20 min` vs `25–30 min`)
- **Option A — Uniform `20 min` wall-clock cap (`τ = 1200s`).**
  - *Pros:* Lowest volunteer burden (~1.5–2h typical, 4h worst-case), lowest dropout risk for friends & family.
  - *Cons:* Real risk of a casual **floor effect** (0–10% solve rate) on 2-subchamber `Hard-Large` maps (*Reliquiae #1/#4*) and *Paradigm* (curator spent 11m on *Reliquiae #11* without solving).
- **Option B — Uniform `30 min` wall-clock cap (`τ = 1800s`) with voluntary give-up allowed after ~5 min, preregistering BOTH `solve@20m` and `solve@30m` (from `.dem` active time).**
  - *Pros:* Zero extra telemetry cost; rescues minute-22 "aha" solves on `Hard-Large` without forcing stuck volunteers to suffer; gives built-in sensitivity analysis at 20m vs 30m.
  - *Cons:* Slightly higher worst-case ask (up to 6h if someone grinds all 12 maps to cap, though Easy/Medium finish in 3–8m).
- **Recommendation:** **Option B (`30 min` cap, voluntary give-up after ~5m, dual `solve@20m` + `solve@30m` reporting)** — or `25 min` compromise if volunteer time is tight. Must preregister one primary `τ` before collecting data.

### Decision 3: Zero-Contamination Canaries (1 Gate Map vs Authoring 2 Original Medium/Hard Chambers)
- **Option A — Fast ship (leverage contamination asymmetry):** Keep `3750451721` as Competence Gate `c00` + curated blinded Workshop maps, note transparently that any pretraining leakage biases VLM scores *upward* (strengthening negative results under our upper-bound thesis), and **avoid claiming "zero contamination" for VLM wins**.
- **Option B — Bulletproof D&B:** Spend 1 weekend authoring **2 non-trivial original PeTI chambers (1 Medium, 1 Hard)** as true zero-contamination canaries inside Track A (bulletproofs both VLM wins and failures).
- **Recommendation:** **Option B** if targeting NeurIPS/ICLR main-track D&B acceptance with strong frontier models that solve many Workshop maps; **Option A** if timeline is tight and headline findings are negative/upper-bound gaps.

### Decision 4: Portal Funneling (`129438874`, *No Elements 03: Build*) & `SKILL.md`
- **Option A — Keep `129438874` + Symmetric Frozen Mechanics Sheet:** Freeze a 1-liner on portal funneling in `SKILL.md` before all evals **and** include the exact same rule in the 1-page human Mechanics Quick Refresher.
- **Option B — Cut `129438874`:** Avoid debating whether an undocumented Source engine movement assist belongs in a 3D reasoning benchmark.
- **Recommendation:** **Option A** (keeps a 5/5-rated `No Elements` puzzle with zero knowledge-asymmetry attack) — as long as `SKILL.md` is frozen before any paper sweeps.

### Decision 5: Participant Stratification (Pure-Blind Novices vs `casual + veteran`)
- **Option A — 2-stratum core (`casual` `8–10` + `veteran` `4–6`, total `N = 12–18`), novices exploratory-only in appendix.**
  - *Pros:* Preserves statistical power per stratum; prevents WASD/portal-basics onboarding friction from artificially depressing the human reference baseline.
- **Option B — Mixed general pool including pure Portal 2 novices (`<2h`).**
  - *Pros:* Easier recruitment among non-gamer family; tests cold-start learning.
  - *Cons:* Pooling novices with veterans creates a noisy bimodal average that conflates controls/rules literacy with 3D reasoning.
- **Recommendation:** **Option A.** Welcome novice friends/family if eager, but keep them in a clearly separated `novice` appendix stratum rather than pooling into the headline reference baseline.

### Decision 6: Exit-Elevator Completion UX (Stock SAR Auto-Quit vs Manual `ESC → Quit`)
- **Option A — 6-line Stock SAR Auto-Quit Hook** (in-memory CLI/cfg only, verified across all 12 final BSPs via `srctools` to have `@relay_pti_level_end`):
  `sar_speedrun_category_create p2study; sar_speedrun_rule_create pti_end entity action=stop map=* targetname=@relay_pti_level_end inputname=Trigger; sar_speedrun_category_add_rule p2study pti_end; sar_speedrun_category p2study; sar_speedrun_start_on_load 2; sar_on_speedrun_finish "echo __P2STUDY_SOLVED__; hwait 180 quit"`
  - *Pros:* Eliminates the dark-elevator hang under `-nosteam`, guarantees clean `.dem` stop + `0xFE` flush, and lets the launcher auto-preselect `Solved` (2-click check-in!).
  - *Cons:* Requires verifying every final BSP fires `@relay_pti_level_end.Trigger` (11/11 already verified).
- **Option B — Manual `ESC → Quit` only (KISS).**
  - *Pros:* Zero speedrun-rule config; works even on non-standard Hammer exits.
  - *Cons:* Testers sit in a dark faded elevator until they remember to press `ESC → Quit`.
- **Recommendation:** **Option A** (with the `ESC → Quit` instruction kept as backup) — since 11/11 installed BSPs already use `@relay_pti_level_end.Trigger` and we verify all 12 final BSPs before shipping.

### Decision 7: Map Delivery (Bundled Blinded `.bsp` Kit vs Zero-Install Steam Workshop Collection)
- **Option A — Bundled blinded `c00..c12.bsp` inside `p2_study_kit.zip` (private study only; public release uses `suite_v1.json` + `workshop.py`).**
  - *Pros:* Zero Steam Community login/subscription lag, zero title/tier/comment leakage, immune to Workshop edits/deletions, total zip only ~15–35 MB.
- **Option B — Steam Workshop Collection.**
  - *Pros:* Smaller kit download (~2 MB).
  - *Cons:* Leaks map titles/difficulty/comments (breaks blinding), flaky UGC download mirroring, collides with prior subscriptions.
- **Recommendation:** **Strong Option A** for the private volunteer kit.

### Decision 8: Windows Launcher UI & Zip Upload Destination
- **Launcher UI:**
  - *Option A — PowerShell 5.1 WinForms/WPF:* zero sockets, zero firewall prompts, zero browser-tab confusion; slightly utilitarian visuals. (**Recommended** for lowest tech-support load on 15–30 volunteers.)
  - *Option B — PowerShell `HttpListener` (`127.0.0.1`) + HTML UI:* prettier styling; risks closed-tab confusion or occasional `http.sys`/AV prompts.
- **Result Upload Destination (~20–70 MB zips exceed free Discord 10 MB & Gmail 25 MB):**
  - *Option A (zero server ops):* Hardcode a no-login **Dropbox / OneDrive / Google Drive File Request** URL in the launcher's final **"Upload Zip"** button.
  - *Option B (1-click auto-upload from PowerShell):* Have `launcher.ps1` `Invoke-RestMethod -Method Post` the verified `<pid>.zip` straight to a tiny pre-signed R2/S3 bucket or lightweight upload endpoint when the user clicks **"Submit Results"** (zero custom DLL needed, zero drag-and-drop).

### Decision 9: Delivery Architecture — Lean Local Kit vs. Custom In-Game SAR UI vs. Standalone Portal 2 Mod ("TestChamber")
- **Option A — Lean Local Kit (pinned stock upstream `sar.dll` + PowerShell launcher + optional PowerShell HTTPS upload):**
  - *Short-term hackability:* Ships in ~1–2 days; zero Windows C++ cross-compile; mature `sar.dll` avoids Defender malware flags; external launcher survives Portal 2 crashes cleanly; supports private bundled `.bsp`s with zero Valve legal friction.
  - *Long-term scalability:* Requires 1 SmartScreen click ("More info → Run anyway"); separate from the Linux Python agent harness.
- **Option B — Custom `SAR` with In-Game UI + Networking:**
  - *Strong pushback:* Requires porting/building custom 32-bit Windows `sar.dll` + VGUI/ImGui forms + WinHTTP/libcurl inside DX9; freshly compiled unsigned DLL with upload code is an instant Windows Defender `Trojan:Win32` magnet; dies whenever Portal 2 segfaults (`exit_code: 139`), losing crash recovery and post-exit zipping.
- **Option C — Official Standalone Steam Store Portal 2 Mod ("TestChamber"):**
  - *Long-term polish:* 1-click Steam install, zero SmartScreen friction, Steamworks SDK integration, great paper branding.
  - *Short-term blockers:* Requires Steamworks partner account ($100 + tax review), manual Valve Portal 2 mod approval (weeks–months), **cannot legally bundle third-party Workshop `.bsp`s** without written permission from every author, still needs custom Windows + Linux C++ builds + hosted upload backend, and still doesn't replace the Python agent harness. *(Note: a local `sourcemods/TestChamber` zip bypasses Valve approval but still needs zip extraction + Steam restart and cannot read Steam hours over the web API for Friends-Only/Private Steam profiles.)*
- **Recommendation:** **Option A** now (optionally adding PowerShell 1-click HTTPS upload + local `localconfig.vdf` playtime read with consent for 90% of the "mod" convenience at 5% of the cost). Revisit a Steam Store mod **only** post-paper if building an all-original-chamber public community platform.
