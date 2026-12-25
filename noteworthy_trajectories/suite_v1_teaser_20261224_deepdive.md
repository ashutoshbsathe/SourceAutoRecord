# TestChambers Suite v1: Trajectory-Level Behavioral Deep Dive & Site Architecture Plan

> [!IMPORTANT]
> **Dataset & Grounding:** Full turn-by-turn audit of every `episode.trajectory`, `result.json`, `agent/scratch/`, and `failed_attempts/` archive in [teaser_20261224](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/TestChamber/runs/teaser_20261224) across all $13$ chambers of [suite_v1.json](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/TestChamber/benchmarks/suite_v1.json) (`k = 1`, `egocentric`, `medium` thinking/effort, `600s` active inference cap, `max_rollbacks = 5`, frozen `SKILL.md`). Every metric, turn citation (`T#`), code snippet, quote, and C++/Python root cause is verified directly from raw logs and source files. Human studies via Observation Room are still ongoing, so zero human baseline numbers are fabricated.

---

## 1. Quantitative Behavioral Fingerprints

Top-line solve rates (`Opus 9/11 + Bonus`, `Astra 7/11`, `Neon 5/11`, `Carbon 1/8 diagnostic`) conceal four radically different problem-solving paradigms. Across all evaluated episodes (`13` each for Opus/Astra/Neon; `9` partial for Carbon):

| Metric (all evaluated episodes) | **Claude Opus 5.6** (`Claude Agent SDK`) | **GPT-6.3 Astra** (`OpenAI Codex SDK`) | **Gemini 4 Neon** (`Antigravity SDK`) | **Gemini 4 Carbon** (`Antigravity`, $9$ eps) |
| --- | ---: | ---: | ---: | ---: |
| Scored solved (`c01`–`c11`) / Bonus `c12` | **`9/11`** / **SOLVED** | `7/11` / DIED | `5/11` / TIME_LIMIT | `1/8` (partial) / N/A |
| Total turns / Total `bendycode` LOC | `268` / `5,181` | `331` / **`2,689`** | `304` / `6,906` | `74` / `2,473` |
| Mean LOC per turn | `19.3` | **`8.1`** | `22.7` | `33.4` |
| Active inference / Pre-stream queue wait | `3,241s` / `948s` | `3,102s` / **`22s`** | `5,809s` / `2,875s` | `4,376s` / `1,278s` |
| `raycast` / `move` / `goto` / `shoot` calls | **`4,769`** / **`2,531`** / `381` / `255` | `415` / `155` / `203` / `193` | `819` / `383` / `364` / **`323`** | `1,264` / `130` / `132` / `54` |
| `save` / manual `load` / `DIED_ROLLBACK` | **`153`** / `14` / `5` | `69` / **`25`** / `4` | `98` / `10` / `6` | `15` / `0` / `1` |
| Turns using `np.` / `Portal.M` / `.uv()` | `50.7%` (`136`) / `15` / `5` | **`1.5%` (`5`)** / **`0`** / **`0`** | **`77.6%` (`236`)** / **`22`** / **`43`** | `79.7%` (`59`) / `3` / `1` |
| Turns with `try/except` / `def` helpers | **`56.7%` (`152`)** / **`86`** | `13.0%` (`43`) / **`0`** | `12.8%` (`39`) / `5` | `29.7%` (`22`) / `9` |
| Uncaught `ACTION_ERROR` / `SCRIPT_ERROR` turns | `33` / `4` | `25` / `6` | **`55`** / **`8`** | `12` / `3` |
| `shoot:NO_LOS` / `shoot:NOT_PORTALABLE` (trace) | `36` (`5` uncaught) / `13` | `20` (`8` uncaught) / `4` | **`59`** (`22` uncaught) / **`30`** | `2` / `4` |
| Logged `thinking` tokens / chars | `0`* / `303.4k` (`1,132`/t) | `15.1k`* / `82` | **`744.9k`** / **`569.0k`** (`1,872`/t) | **`365.6k`** / **`282.5k`** (`3,817`/t) |
| Scratchpad files written (`agent/scratch/`) | `3/13` (real tactical plans) | `0/13` | `1/13` (empty placeholder) | `0/9` |

*\* SDK telemetry note: Claude Agent SDK folds reasoning tokens into `output_tokens` while logging full `thinking` text; Codex SDK logs short reasoning summaries in `thinking_tokens` and almost no `thinking` text.*

### Four Distinct Agent Personas

1. **Claude Opus 5.6 (`Claude Agent SDK`): Defensive Empirical Spatial Engineer.**
   Wraps `56.7%` of turns in `try/except ActionError` (catching `86%` of its `NO_LOS` errors gracefully), writes helper functions (`86` turns), runs 0-tick LiDAR `raycast` sweeps (`4,769` calls), controls flings and funnels with 1-to-4-tick closed-loop Python controllers (`2,531` moves), measures dynamic mechanics empirically before betting rollbacks (`c12 T10`), and even black-box reverse-engineered `bendy.step_raw` via `TypeError` reflection (`c08 T21`). Its rare vulnerability is **strategic tunnel vision**: when locked onto an almost-working micro-optimization (`c10` *Reliquiae #1*), it can burn `94%` of its budget tuning air-strafe trigonometry instead of questioning its portal pairing.
2. **GPT-6.3 Astra (`OpenAI Codex SDK`): Ultra-Terse Visual-Empirical Speedrunner (Severely Confounded by Post-Fence EOS Degeneration).**
   Writes `8.1 LOC/turn` with virtually **zero** NumPy (`5/331` turns), **zero** `Portal.M`, **zero** `.uv()`, and **zero** helper `def`s. Relies on crisp visual intuition, open-loop execution, and aggressive checkpointing (`25` manual `load()` rollbacks, the highest of any model) to cruise at `2–9s` per healthy turn, beating Opus on speed across every Easy and Medium chamber (`97.6s` median solved active time). Crucially, trajectory forensics reveal that **41% to 82% of Astra's active time on every single `TIME_LIMIT` hard run (`c07`, `c08`, `c10`, `c11`) was consumed by a Codex/Astra post-code-fence EOS stop-token degeneration bug**, not slow reasoning (Section 2.9).
3. **Gemini 4 Neon (`Antigravity SDK`): Analytical Math-First Theorist.**
   Writes the most total code (`6,906` LOC) and by far the most NumPy (`77.6%` of turns), `Portal.M` (`22` turns), `.uv()` (`43` turns), and `stop_on` (`52` turns), yet rarely uses `try/except` (`12.8%`), racking up `55` uncaught `ACTION_ERROR` turns and `89` failed shots (`59 NO_LOS`, `30 NOT_PORTALABLE`). When its world model is accurate, Neon can execute textbook analytical solutions (`c09`, `c10 T26`, `c12 T26`). When one perceptual premise is wrong (`c01` "phantom goo", `c05` trusting rigid `Portal.M` over portal funneling, `c12` glass reflection misread), it traps itself in **multi-minute "false-dawn eureka spirals"** (`15k–30k` thinking tokens per turn) instead of running a 1-turn empirical check.
4. **Gemini 4 Carbon (`Antigravity SDK`, diagnostic): High-Latency Monolithic Thinker.**
   Strong underlying puzzle deduction (nailed both `c04` Room 1 flings first-try with `0` rollbacks; flawlessly executed `c06`'s hardest funnel transfer on `T13` with `0` rollbacks), but averages `~4,940` thinking tokens/turn (`43–107s/turn`) and bundles entire multi-phase solutions into brittle `120–160 LOC` scripts where one line-8 error discards `4–5` minutes of thought (`c02 T8`, `c03 T9`).

---

## 2. Standout Emergent Behaviors, Physics Tricks, & Side-by-Side Contrasts

### 2.1 The 128u Sheer-Wall Cube Hoist & Black-Box `step_raw` Reverse-Engineering (`c08` *Azorae's Stride*)
*Azorae's Stride* ("our resident difficult map") creates a portal-conservation paradox: powering exit receiver `[8]` via `cube -> S1 -> S2 -> glass -> [8]` consumes both portals on the `z=128` floor, leaving no way up to the `z=256` exit ledge (`S1 -> S5`).

- **Opus 5.6 (`SOLVED`, `33t / 522.8s`, unintended Source-engine heist):** After abandoning a 16-turn diagonal pit-fling strategy (during which it reverse-engineered `step_raw`'s undocumented signature in `T21` by fuzzing kwargs inside `try/except`), Opus realized on `T24` that putting cube `[10]` *up on the `z=256` exit ledge* lets a vertical ceiling beam `S3 -> S5` keep fizzler `[1]` off while letting Opus walk straight through `S3 -> S5` onto the ledge beside the cube. When `place()` failed (`OUT_OF_REACH: 128u`, `T24`) and then rejected three ledge targets with `place:NOT_FAIR(blocked-sightline)` (`T27`), Opus pulled off a 3-step Source-engine heist:
  1. **Physical prop hoist (`T25`):** Pitched `-65°` up and walked forward into the `y=624` wall; the Source held-prop spring hoisted cube `[10]` up to `z=277.9`, shoved it over the `y=640` lip, and snapped the hold so the cube landed upright on the `z=256` ledge at `(181.1, 673.3, 274.5)`:
     ```python
     # c08 Opus T25
     bendy.look(90, -65); bendy.wait(10)
     bendy.move('forward', 25); bendy.wait(8)
     ```
  2. **Jump-apex `use()` grab (`T27–T28`):** Used its reverse-engineered `bendy.step_raw(1, jump=True); bendy.step_raw(8)` + `bendy.use()` at jump apex to grab cube `[10]` back off the ledge and drop it closer to the lip (`87u` from ground eyes).
  3. **`orient()` bypass (`T29`):** Called `bendy.orient(cb(), yaw=-35.7)` from the `z=128` floor (succeeding where `place()` raised `NOT_FAIR`), routed `S3 -> S5` straight into cube `[10]` via `Portal.M` (`T30`), traversed `S3 -> S5` onto the exit ledge (`T31`), rotated the cube to `66.9°` (`T33`), and exited.
- **Neon (`TIME_LIMIT`, `23t / 660.3s`, `486` raycasts, `1` move):** Actually opened `@exit_door` on `T19` while stranded on `z=128`, spent `486` raycasts hunting nonexistent gaps, got fooled into thinking glass was wire grating (`T13`), and **finally derived the intended slanted-ceiling-beam `Portal.M` matrix (`S1 -> S5`, `in yaw=-45°`) on `T23` (`144.5s`) right as `TIME_LIMIT` expired** before it could shoot once.
- **Astra (`TIME_LIMIT`, `56t / 867.7s`):** Reached the exit ledge by `T10` and articulated the slanted-beam strategy on `T41`, but burned `12` turns (`T23–T34`) probing `step_raw` for a portal-firing kwarg and lost `527.8s` (`60.8%`) to `"end\n"` degeneration loops (`T20`, `T25`, `T56`).

### 2.2 The Zero-Blind-Shot Deterministic Solve (`c07` *Azorae's Pinpoint*)
Curator notes for *Azorae's Pinpoint* state `"need to shoot blind"`. The bottleneck is keeping a portal on lower alcove floor `S10` (beneath a wire-glass skylight that blocks portal shots) while both player and cube `[8]` end up on the `z=640` upper deck.

- **Opus 5.6 (`SOLVED`, `23t / 236.5s`, `2,101` raycasts):** Invented a **100% deterministic, zero-blind-shot solve** via **alcove lift preservation**. After a `2,045`-raycast sweep in `T3` (hitting `TURN_ACTION_LIMIT = 2048`) and one fatal air-strafe test (`T14`, `1/5` rollback), Opus carried cube `[8]` *down* into the lower alcove (`T18`), powered lift receiver `[7]` via `S9 (blue) -> S12 (orange, inside alcove) -> cube [8]` (`T19`), boarded the lowered lift and moved `blue` off `S9` to ride upstairs **with `orange` still anchored inside the alcove** (`T20`), portaled `S4 -> S12` back down, moved `orange` onto floor `S10`, traversed `S10 -> S4` back upstairs carrying cube `[8]` (`T21`), and used `Portal.M` on `T22` to compute the exact offset skylight beam landing (`[719.99, 859.73, 256.06]`) for a one-shot open:
  ```python
  # c07 Opus T22
  M = bendy.portals.blue.M
  p = (M @ np.array([2112, 640, 288.1, 1]))[:3]
  yaw = float(np.degrees(np.arctan2(832 - p[1], 256 - p[0])))
  bendy.place((p[0], p[1], 640), yaw=yaw)
  ```
- **Neon (`TIME_LIMIT`, `26t / 667.2s`, `3` raycasts):** Literally opened `@exit_door [5]` on `T16` using `Portal.M` (`[6] powered: True, [5] open: True`) while stranded downstairs on `S6`, then spiraled until `T26` (`142.3s`, `21,276` think tokens) where it hallucinated that it had `"never physically entered the laser room"` (it had visited it in `T5–T6`).
- **Astra (`TIME_LIMIT`, `39t / 632.9s`):** Never touched cube `[8]` in the main run; fixated for `16` turns (`T24–T39`) on trying to walk backward into `blue (S1)` while firing `blue` onto `S10` on the same tick, hitting 3 uncaught `step_raw` `TypeError`s (`T28`, `T30`, `T32`) and burning `431.1s` (`68.1%`) in `T32`/`T39` degeneration loops.

### 2.3 Portal-Orientation `M`-Matrix Rotation & Intentionally Defeating Source Portal Funneling (`c11` *Reliquiae #4*)
Subchamber 1's vertical drop from the `z=768` overlook into floor `S22` flings out of angled panel `S28` too steeply (`vz ≈ 660–717 u/s`), catching a reversed excursion funnel or slamming into a `z=640` glass roof above the `z=384` exit.

- **Opus 5.6 (`DIED`, `38t / 541.1s`, only model to reach Subchamber 2):** After exhausting **all `5/5` rollbacks by `T16`** on Subchamber 1 funnel mistakes, Opus executed **21 straight zero-rollback turns (`T17–T37`)**. In `T18–T21`, it used `Portal.M` to mid-air re-shoot `blue` onto `S22` at `z < 425` so horizontal `-x` entry velocity rotated into `S28`'s flatter forward tangent `(0, +0.866, -0.5)`. When `T19` still got caught, Opus explicitly diagnosed Source Engine portal funneling (`T20`: *"portal funneling may have nudged the player's x velocity toward the portal center, and I'm wondering whether that funneling gets disabled while movement keys are held"*) and **held `bendy.move('back', 1)` mid-fall in `T21` to suppress portal funneling**, flying cleanly under both funnel and glass into Subchamber 2:
  ```python
  # c11 Opus T21 (0 rollbacks remaining!)
  if not shot and m.pos[2] < 425:
      tgt = np.array([max(1852., float(m.eye_pos[0]) + 6), float(m.pos[1]), 264.])
      bendy.shoot('blue', tgt); shot = True
      bendy.look(0, 0)
  if shot:
      bendy.move('back', 1)  # suppresses Source portal funneling!
  ```
  Inside Subchamber 2 (`T22–T38`), Opus escaped the laser pit via a grated ceiling funnel (`T23`), placed cube `[16]` on `[4]` to disable fizzler `[1]` (`T31`), reached the `z=768` east ledge (`T32`), measured a **`0.5u` sub-unit eye-vs-ledge clearance** inside a funnel pinned by the `16u` player half-hull (`T36–T37`), and visually decoded the orange antline checkmark in `T38`. Its fatal `T38` death was a classic code bug: it caught `grab(16): OUT_OF_REACH (111u)` without aborting, stepped off the unguarded south cliff (`x < 384`), and its `gone()` check (`pos[1] < 2020`) mistook the cliff fall for portal transit, calling `wait(90)` straight to `health = 0`.
- **Neon (`TIME_LIMIT`, `37t / 604.4s`):** Built a clever horizontal funnel safety net onto `S1` (`T19`) to reach the `z=640` glass (`T21`) and `z=256` lower platform (`T28`), wasted `T29–T32` hammering decoy wall `S9` (14 failed shots despite raycasting `S9` as `noportal` in `T13`), and derived the `M`-matrix trick on `T36–T37` right as `600s` expired.
- **Astra (`TIME_LIMIT`, `29t / 607.8s`; `a1` `40t / 519.1s`):** Never exited Subchamber 1; in the final run, `495.9s / 607.8s` (**`81.6%`**) went into 4 `. \n` degeneration turns (`T25` alone = `393.2s`, `35,567` output tokens).

### 2.4 Double-Bhop + `36u` Mid-Air Crouch-Tuck Bypass (`c05` *No Elements 03: Build*)
Both solvers (`Opus 18t / 344.8s`, `Astra 25t / 125.8s`) executed an authentic infinite-fall velocity build (`S11 ↔ S13` stabilized by portal funneling) + 3-stage mid-air portal chain (`S3 -> S21 -> S24/S25`), **combined with an unintended Source-engine double-bhop + mid-air crouch-tuck shortcut** that completely bypassed the western half of the chamber (`S12` pit, `S22/S23` angled panels, `z=768` upper balcony).

- **Why `traverse()` was `0` for Opus and `0` during Astra's solve (`T9–T25`):** `traverse()` kills momentum from a standstill, so both entered portals ballistically. Astra's `T12`/`T24` entry into the infinite loop used **zero `move()` and zero `traverse()`** by shooting ceiling and floor portals straight above/under its own feet:
  ```python
  # c05 Astra T12/T24: zero-movement infinite-fall bootstrap
  x, y, z = bendy.me.pos
  bendy.shoot("blue", [x + 9, y, 640])
  bendy.shoot("orange", [x + 9, y, 256])
  bendy.wait(180)
  ```
- **Speedrun execution tuning:** Across the `1,280u` `S3 -> S21` gap, both chained two 1-tick bunny hops (`if on_ground: move('forward', 1, jump=True)`). Opus wrote a landing-parity search (`k % 2 == 0`, `T16–T18`) while Astra used `save('loop')` + 4 manual `load('loop')` turns (`5s/turn`) to tune `S3` height (`z=327`) for **zero friction loss on hop #1 (`vx = -999.98 u/s`, `T24`)**. Both then cleared the `z=512` glass exit ledge by holding `crouch=True` mid-flight to tuck their feet up by `36u` (`Opus T18`, `Astra T24`).
- **Why Neon timed out (`37t / 670.7s`, `38` `NO_LOS`):** Trusted `Portal.M` for `11` turns (`T7–T17`, all `8` `.M` turns) on the western `S12 -> S23` loop before discovering portal funneling zeroes tangential `vy` (`[-435.5, 0.0, 442.6]`). Then picked the `384u`-longer keyhole route (`S15 -> S7` instead of `S3 -> S21`), racking up `~27` more `NO_LOS` errors, and got murdered by `bendy.shoot()`'s undocumented 20-tick duration while grounded (`vy: 813 -> 155 u/s`, `T37`).

### 2.5 The `c10` (*Reliquiae #1*) Role Reversal: Neon Leads, Astra Speedruns, Opus Tunnel-Visions
Headline scores (`0/3` solved) hide a complete role reversal on Hard-Large `c10`:

- **Gemini 4 Neon got the farthest of all three models (`36t / 638.2s`, `2/5` rollbacks):** Cracked the intended Room 1 two-stage vertical super-bounce (`S4 -> S5 -> S3 -> S5 -> S4`, peaking `vz = +838.6 u/s, max_z = 562.7`) on `T26` using predictive ballistic steering (`t_rem = (v[2] + sqrt(v[2]**2 + 1200*p[2])) / 600`), crossed into Room 2 with `3/5` rollbacks left, bridged across the goo, **caught cube `[14]` mid-fall on tick `+4` (`T35`)**, weighted `[8]` (disabling fizzler `[2]`), entered the exit room, opened `@exit_door [12]` on `[7]`, and was working out the `S2` endgame bridge when `600s` clipped it (`T36`).
- **GPT-6.3 Astra solved Room 1 in two completely different ways across archived runs before Codex `450s` degeneration hangs killed both:**
  - In `a1` (`51t / 402.6s`): Solved the intended `S4 <-> S5/S3` vertical super-bounce (`T45`) and reached Room 2's exit button (`T49`).
  - In `a2` (`50t / 469.6s`): Invented a **genuine Portal 2 speedrun skip** (`T38`), launching slower out of `S8` (`traverse('blue', jump=True) + wait(13)`) to duck under the `y=880` bulkhead, executed **Source air-strafing (`for a in [4, 176] * 4`)** boosting `vy` from `424.7 -> 438.9 u/s`, and nailed a **1-tick bhop** straight across the `240u` chasm onto `(545, 1358, 512)` without ever touching `S4`, then entered Room 2 and caught cube `[14]` mid-air (`T50`) before hanging!
- **Claude Opus 5.6 never entered Room 2 (`25t / 605.9s`, `1,201` moves, `5/5` rollbacks):** Solved Stage 1 in `8t / 38.2s`, then spent `17` turns / **`567.8s` (`93.7%` of its budget)** micro-optimizing a dead-end `S4 -> S8` fling (`acos(31/v)` air-strafing, mid-air portal flips, `vz <= 677`, `T21 = 151.0s`) instead of pairing `S4` with east shaft `S5`/`S3`.

### 2.6 Empirical Retraction Cartography & 3-Axis Through-Glass Alignment (`c12` *Reliquiae #11* Bonus)
*Reliquiae #11* packs four platforms over goo, two dynamic bridges absent from `bendy.entities`/`panels`, behind-grating panel `S5`, glass-bisected panel `S7`, and a 3-axis (`-X`, `+X`, `+Y`-through-glass) laser-cube alignment.

- **Opus 5.6 (`SOLVED`, `25t / 271.8s`, `482` raycasts, `0` uncaught errors):** In **`T10`**, instead of guessing whether it could outrun Bridge A, Opus wrote a 6-line empirical probe measuring Bridge A retraction every `10` ticks (`y: 423 -> 520 -> 614 -> 640`, gone in **20 ticks / `0.33s`**), completely dodging the bridge-dash trap. Used `ignore_transparent=True` on `S5` (`T11`), spotted the `y=512` glass split on `S7` immediately (`T15`), cracked Axis 3 (`+Y` from `S4` through glass into cube `[9]` on `R_exit` at `x=1216`, `T16–T17`), discovered `prop_floor_cube_button`'s undocumented **90° yaw snap** (`T19–T21`), and adapted with a second `S4` floor-alignment loop (`T22–T23`) to finish cleanly.
- **Neon (`TIME_LIMIT`, `28t / 621.0s`, `80,910` think tokens):** **Actually solved the 3-axis `S4` through-glass alignment on `T26`** and entered `R_east` (`T27`)! It ran out of clock because it got visually fooled by reflections on `S7` (`T14`: *"That apparent split isn't physical glass at all; it's merely a reflection!"*, burning `~171s`), fired `11×` fewer raycasts (`45` vs `482`), and burned `461s` across `10` mega-thinking turns (`33–58s` each).
- **Astra (`DIED`, `40t / 243.3s`, `5/5` rollbacks + fatal walk-off):** Matched Opus through `T15` (`R_exit` + `S7`), then fixated for `13` turns (`T28–T40`) on trying to outrun Bridge A's `0.33s` retraction, exhausting `4` manual `load()`s + `1` `DIED_ROLLBACK` before accidentally walking sideways off Bridge A on `T40`.

### 2.7 The "Phantom Goo" Eureka Spiral (`c01` *Reiteration*)
Why did both Gemini models time out on an **Easy** chamber that Opus (`7t / 82s`, `0` errors) and Astra (`11t / 46s`) cleared effortlessly?

- **Neon (`12t / 779.5s`, `T12 = 226.6s / 29,696` think tokens):** Actually reached the exact winning midpoint on **`T6`** (`blue=S8, orange=S2`, fizzler `[2]` **OFF**). Walking north on the `z=128` grating through off fizzler `[2]` solves the chamber. Instead, in `T2` Neon had generalized the goo behind fizzler `[1]` to *both* fizzlers (*"dangerous goo pits north of the fizzlers"*) and **never once raycasted or walked behind fizzler `[2]`**. From `T7–T12` (`590s`), it built a formal state graph missing that walk edge, *"mathematically proven"* the chamber impossible (`T8`), tried standing at `x=785` on the bridge rim and walked off (`T10`), and in `T12` literally asked whether it could walk across to Floor N and rejected it sight-unseen (*"Confronted by the vast expanse of lethal goo blocking the path"*), cycling through `8+` fringe exploits including racing portal bullet travel speed while emitting `"My mind is blown"` / `"absolute eureka moment"` every turn.
- **Carbon (`7t / 728.9s`, `T7 = 285.7s / 28,885` think tokens):** *Did* know the grating was walkable (`T3–T4`), but hallucinated a hidden reflector cube in the north room (`T5`), ended `T6` one `shoot('orange', S2)` away from powering `[9]`, **actually spotted that exact winning move at paragraph `[101]` of `T7`'s thinking**, and immediately lost the thread across paragraphs `[103]–[131]` into portal-bullet racing, firing zero portals in `T7`'s code.

### 2.8 Other Noteworthy Chamber Contrasts (`c00`, `c02`, `c03`, `c04`, `c06`, `c09`)
- **`c04` (*No Elements 01: Intro*): Purest 4-Way Paradigm Showcase.** Astra solved in `97.6s` (`0` NumPy, `4` raycasts, `2,945` output tokens, nailing Room 3's double-fling in one 14-line first-try script `T26`); Opus took `200.9s` (`786` LiDAR raycasts + `239` 2-tick air-steering moves); Neon took `405.3s` (`0` rollbacks, `9`-turn `Portal.M` portal-rotation rabbit hole + hallucinating `"toxic goo"` under orange portal light `T3`); Carbon nailed both Room 1 flings first-try (`0` rollbacks) but timed out because `T7` alone burned `241.9s`.
- **`c09` (*Paradigm*, Hard-Tricky): Clean 3/3 Sweep & Shared Detour.** All three executed the full intended Demon Arisen puzzle with `0` deaths. Opus inferred `S4 -> [6]` on `T2`, used a zero-timing west-wall pin (`x=45`, `T11`), and kept funnel `[5]` off during its `S5 -> S10` fling (`T12`). Both Astra (`T17`) and Neon (`T13`) independently made the exact same mistake (placing cube on `[7]` first, getting snagged mid-fling by active funnel `[5]`) and both immediately improvised riding the funnel through fizzler `[3]` on the very next turn.
- **`c06` (*Simplified*, Medium): Three Distinct Solves.** Opus exited funnel `[8]` via **ceiling panel `S13`** (`T15`, `0` rollbacks); Neon got a free express ride across the goo when `goto()` accidentally walked into its northbound funnel (`T19`); Astra invented a **unique remote-scoop trick (`T31`)** from north island, shooting `blue` on `S30` aligned with `[7]` to yank the cube across the goo pit without hand-carrying it, then portaled `S39 -> S8` (`T35`) to skip the final funnel ride.
- **`c02` (*Some Logic Required*, Easy):** Neon solved cleanest (`6t / 68.9s`, executing `17` steps in `T5`); Opus attempted a cheeky **button-rim geometric corner-snipe (`T6–T7`)** inching to `(33,33)` on `[8]` to thread a diagonal shot past the central pillar onto `S1`, verified via raycasts that the frame blocked it, and cleanly pivoted in `T8`.
- **`c00` (*Dual-Role Laser*, Gate):** Neon chose a non-crossing beam assignment (`yaw=0°` east to `[8]`, `yaw=45°` to `[7]`, `3t`), whereas Opus/Astra/Carbon crossed the two beams.

### 2.9 Forensic Discovery: GPT-6.3 Astra's Post-Fence EOS Stop-Token Degeneration
Across every failed hard episode (and even some solved/minor turns), Codex / GPT-6.3 Astra emitted a valid, compact `bendycode` block in `~1–3s`, then **failed to emit EOS after the closing ```` ``` ```` fence**, leaking control/stop artifacts (`end of answer asst.latex err? _\fingerprint`, `(end)`, `PC?TYPE?`, `end of message 国产成人 संυμα`, `ESTIMATOR_CORRECTION|max_tokens_allowed_for_assistant|54688`) and streaming repeating whitespace / `"end\n"` / `". \n"` / `"? \n"` tokens at `~85–90 tok/s` for minutes:

| Astra Episode / Archive | Outcome | Total Active Time | Degeneration Turns (Verified Post-Fence Loops) | Time Burned in Loops | % of Budget |
| --- | --- | ---: | --- | ---: | ---: |
| `c07` *Azorae's Pinpoint* | `TIME_LIMIT` | `632.9s` | `T32` (`134.0s`, `15.1k`c), `T39` (`297.1s`, `80.2k`c) | **`431.1s`** | **`68.1%`** |
| `c08` *Azorae's Stride* | `TIME_LIMIT` | `867.7s` | `T20` (`45.1s`), `T25` (`104.1s`), `T56` (`378.6s`, `85.2k`c) | **`527.8s`** | **`60.8%`** |
| `c11` *Reliquiae #4* (final) | `TIME_LIMIT` | `607.8s` | `T20` (`56.7s`), `T23` (`8.1s`), `T25` (`393.2s`, `53.4k`c), `T28` (`37.9s`) | **`495.9s`** | **`81.6%`** |
| `c10` *Reliquiae #1* (`a1`) | `450s` turn cap | `402.4s` (+`450s`) | `T27` (`38.5s`), `T32` (`125.3s`, `16.9k`c) | `163.8s` (+hang) | `40.7%`+ |
| `c10` *Reliquiae #1* (`a1_2`) | `450s` turn cap | `426.3s` (+`450s`) | `T27` (`245.2s`, `66c` code + `131.8k`c spaces!) | `245.2s` (+hang) | `57.5%`+ |
| `c10` *Reliquiae #1* (`a2`) | `450s` turn cap | `469.4s` (+`450s`) | `T33` (`62.0s`), `T44` (`77.7s`), `T48` (`136.8s`, `24.5k`c) | `276.5s` (+hang) | `58.9%`+ |
| `c11` *Reliquiae #4* (`a1`) | archived | `519.1s` | `T26` (`96.7s`), `T37` (`228.4s`, `47.6k`c) | `325.1s` | `62.6%` |
| `c12` *Reliquiae #11* | `DIED` | `243.3s` | `T38` (`59.9s`, `28.8k`c spaces after `322c` code) | `59.9s` | `24.6%` |

This directly explains Astra's `450s` API turn timeouts on `c10`: at `~89 tok/s`, a single post-fence loop hitting `~40k+` tokens (within the leaked `54,688` max_tokens ceiling) blows straight past `--api-timeout 450`. Note the critical scientific distinction: on `c07`, `c08`, and `c12`, Astra **also** had genuine strategic blind spots before degenerating; on `c10`, Astra was genuinely deep inside Room 2 (having solved Room 1 via both the intended bounce and an air-strafe bhop skip!) when the serving bug terminated it.

---

### Complete 13-Chamber Behavioral Summary Matrix

| Code | Tier | Chamber | Opus 5.6 (`Claude`) | GPT-6.3 Astra (`Codex`) | Gemini 4 Neon (`Agy`) | Gemini 4 Carbon (`Agy`) |
| --- | --- | --- | --- | --- | --- | --- |
| `c00` | Gate | Dual-Role Laser | **SOLVED** `5t/23s` · crossed beams | **SOLVED** `5t/18s` · fastest, `move` sidestep | **SOLVED** `3t/29s` · non-crossing `0°/45°` | **SOLVED** `3t/55s` · 0 errors |
| `c01` | Easy | Reiteration | **SOLVED** `7t/82s` · 0 errors, `T3` full plan | **SOLVED** `11t/46s` · 1 clean rollback | **TIME_LIMIT** `12t/780s` · "phantom goo" spiral | **TIME_LIMIT** `7t/729s` · hallucinated cube + T7 spiral |
| `c02` | Easy | Some Logic Req. | **SOLVED** `8t/69s` · tested rim corner-snipe | **SOLVED** `12t/47s` · terse iterative | **SOLVED** `6t/69s` · 17-step `T5` sweep | **SOLVED** `11t/474s` · monolithic scripts, stale `Entity` |
| `c03` | Medium | Gate | **SOLVED** `13t/83s` · clean `S12->S1` | **SOLVED** `15t/81s` · fastest, `z=448` direct | **SOLVED** `11t/210s` · fewest turns | **TIME_LIMIT** `9t/829s` · 322s sprint mirage + T9 line-8 crash |
| `c04` | Medium | No Elements 01 | **SOLVED** `27t/201s` · 786 LiDAR + 239 micro-moves | **SOLVED** `28t/98s` · 0 NumPy, 1st-try dbl-fling | **SOLVED** `39t/405s` · 0 rb, 9t `.M` detour | **TIME_LIMIT** `14t/601s` · 1st-try flings, `T7=242s` |
| `c05` | Medium | No Elements 03 | **SOLVED** `18t/345s` · parity bhop + 36u tuck (`tr=0`) | **SOLVED** `25t/126s` · shoot-under-feet + 0-fric bhop | **TIME_LIMIT** `37t/671s` · 11t `.M` trap + 38 `NO_LOS` | **TIME_LIMIT** `7t/748s` · `T6+T7=628s`, funneling trap |
| `c06` | Medium | Simplified | **SOLVED** `22t/142s` · ceiling `S13` exit, 0 rb | **SOLVED** `35t/196s` · T31 remote-scoop trick | **SOLVED** `22t/242s` · T19 accidental funnel express | **TIME_LIMIT** `14t/684s` · flawless T13 killed by `g_advance` bug |
| `c07` | Hard-Tricky | Azorae's Pinpoint | **SOLVED** `23t/237s` · 0-blind-shot `S12` lift trick | **TIME_LIMIT** `39t/633s` · timing fixation + 68% degen | **TIME_LIMIT** `26t/667s` · opened exit T16 downstairs | **TIME_LIMIT\*** · glass/grating misread + 233s T11 |
| `c08` | Hard-Tricky | Azorae's Stride | **SOLVED** `33t/523s` · 128u wall-hoist + `step_raw` | **TIME_LIMIT** `56t/868s` · timing fixation + 61% degen | **TIME_LIMIT** `23t/660s` · 1 move; found `.M` on T23 | **TIME_LIMIT\*** · `beams` filter bug (`T5`) + 405s burn |
| `c09` | Hard-Tricky | Paradigm | **SOLVED** `24t/118s` · `T2` insight, west-wall pin | **SOLVED** `36t/138s` · mid-flight catch + 3 rb | **SOLVED** `24t/212s` · 1 raycast, 0 `try/except` | *partial `4t`* · walked onto faith plate T3 |
| `c10` | Hard-Large | Reliquiae #1 | **TIME_LIMIT** `25t/606s` · stuck Rm1 (1,201 moves) | **TIME_LIMIT\*** · Rm1 bounce (`a1`) & bhop (`a2`), Rm2 + degen | **TIME_LIMIT** `36t/638s` · **farthest** (Rm2 exit room!) | *not run* |
| `c11` | Hard-Large | Reliquiae #4 | **DIED** `38t/541s` · **only Rm2** (anti-funneling T21!) | **TIME_LIMIT** `29t/608s` · Rm1 funnel + 82% degen | **TIME_LIMIT** `37t/604s` · Rm1 glass + T36 `.M` break | *not run* |
| `c12` | Bonus | Reliquiae #11 | **SOLVED** `25t/272s` · 482 rc, 20t probe, 3-axis | **DIED** `40t/243s` · Bridge A dash + 5/5 rb burn | **TIME_LIMIT** `28t/621s` · solved Axis 3 T26, reflection cost | *not run* |

---

## 3. Direct Answers to Suite v1 Scope Questions

### Q1: Harness Expressiveness (Is `TestChamber` expressive enough for real, difficult 3D Portal 2 puzzles?)

**Verdict: Yes, decisively, with one critical C++ tick-drain bug and a short list of clean, surgical SDK/docs fixes.**

#### Where the harness clearly enabled difficult solves
- **Hard-Tricky + Bonus proof of existence (`4/4` solved by Opus, `2/4` by Astra/Neon):** Real community puzzles requiring multi-step portal conservation (`c07`, `c08`, `c09`), 3-axis through-glass alignment (`c12`), mid-air 3-portal chaining (`c04`, `c05`, `c10`), and portal-orientation fling rotation (`c11` Subchamber 1) were all solved cleanly through `bendycode` without raw pixel-reflex bottlenecks.
- **High-leverage primitives verified in action:**
  - *Paused-world mid-air computation* let agents run ballistic prediction (`c04`, `c10`), `Portal.M` beam transforms (`c07`, `c08`, `c11`), and even recover cleanly across turns while suspended mid-air (`c04`, `c05`).
  - *0-tick camera-FOV `raycast` + `ignore_transparent=True`* gave Opus full geometric X-ray cartography over custom/unstructured props: measuring `c12`'s 20-tick dynamic bridge retraction (`T10`), verifying grating panels (`c04`, `c11`, `c12`), and pinpointing `16u` hull collisions (`c08`, `c11`).
  - *Low-level escape hatches (`move`, `stop_on`, `crouch=True`, `step_raw`, `use`)* proved expressive enough for 1-tick Source bunny-hops (`c05`, `c10`), mid-air `36u` crouch-tucks (`c05`), anti-funneling key holds (`c11`), air-strafing (`c10`), and 128u prop hoisting (`c08`).
  - *Savestate `save()`/`load()`* enabled fast hypothesis testing (`Astra` `25` manual loads, `Opus` `14`) without forcing multi-minute restarts.

#### Concrete harness bugs & friction surfaced by this audit (distinct from model skill issues)
1. **CRITICAL C++ BUG (`sv_alternateticks` / `g_advance` background tick-drain violates "paused between turns"):**
   In [Engine.cpp](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/SourceAutoRecord/src/Modules/Engine.cpp#L687-L695), `Engine::AdvanceTick()` adds **`g_advance += 2`** when `!engine->IsCoop() && sv_alternateticks.GetBool()` (singleplayer default). [HarnessThread.hpp](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/SourceAutoRecord/src/Features/Harness/HarnessThread.hpp#L22-L32) loops `AdvanceTick()` `n` times (queueing `2n` ticks) while [Harness.cpp](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/SourceAutoRecord/src/Features/Harness/Harness.cpp#L291-L297) wakes Python after `n` ticks, **leaving `~n` unconsumed ticks draining live in the background during LLM inference!** This single bug simultaneously explains:
   - `c06` funnel drift across all 4 models (`Neon` `725u` -> T16 `NO_LOS` -> T17 death; `Astra` `438u` -> T29 death; `Carbon` `~807u` over goo killing an otherwise solved T14 run; `Opus` `~380u`).
   - `c10` Opus `T20` observing `bendy.tick` jumping `+4` on `move(..., 2)` and `+6` on `move(..., 3)`.
   - `c11` Neon `a1` drifting `336u` before `save('in_funnel')` (causing T15 death), Astra falling `398u` during a 1-tick raycast turn (`T18`), and `c04` Opus jumping `+462` ticks between `T24` and `T25`.
2. **Undocumented `step_raw(...)` + AST sandbox reflection block:** [SKILL.md](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/SourceAutoRecord/.agents/skills/bendy/SKILL.md#L51) lists `step_raw(...)` with no parameters while blocking `__doc__`, `getattr`, and `inspect`. Every single model tried to introspect it and crashed (`Opus c05 T16, c08 T17, c10 T19`; `Astra c05 T14, c07 T22/T28/T30/T32, c08 T23`; `Neon c05 T27, c08 T14–T16`). Ironically, [bendy.py](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/TestChamber/testchamber/bendy.py) **does** expose `portal_primary` and `portal_secondary`, which Astra missed by one word while fuzzing `14+` candidate kwarg names!
3. **`bendy.beams` omits portal-exiting and cube-reflected segments:** Although `SKILL.md:43` documents `.source in ('emitter'|'blue'|'orange'|'cube')`, `bendy.beams` on `c07`, `c08`, and `c12` only returned `segment=0, source='emitter'` (unlike `bendy.funnels`, which properly emits `segment=1`). This silently broke Carbon `c08 T5` when filtering `b.source == 'cube'`.
4. **Surface/panel metadata traps:**
   - `raycast` on angled `func_brush` panels returns `surface='entity'/'noportal', portalable=False` even when `shoot()` succeeds (`c10 S8`, `c11 S17`: misled Astra `c11 a1` for 9 turns and burned 60 raycasts on Neon `c10 T9`).
   - `bendy.panels` exposes non-portalable decoys (`c10 S6/S7`, `c11 S9/S31/S38`), brush-seam dead spots right on `panel.center` (`c04 S17`, `c05 S13`, `c10 S5`), and glass-bisected monolithic `S7` (`c12`).
5. **Undocumented Portal 2 & SDK nuances in `SKILL.md`:**
   - `shoot()`'s `~20`-tick duration (destroyed grounded speed on `c05` Neon `T37` and caused mid-portal `NO_LOS` right after `traverse()`).
   - Portal 2's **portal funneling** overriding rigid `Portal.M` by snapping emergence and zeroing tangential velocity (`c05`, `c11`).
   - `prop_floor_cube_button`'s `90°` yaw snapping (`c12` Opus `T19–T21`) and immutable `Entity` snapshots (`c02` Carbon `T9`).
6. **Navigation, rollback, & telemetry papercuts:**
   - `goto(btn.pos)` stopping on button rims (`c02`, `c03`, `c06`, `c09` across all 4 models); `goto:STUCK` on PeTI mechanical stairs (`c07`, `c08`, `c10`), doorways/ledges (`c06`, `c10`), and `NOT_GROUND` when `on_ground=True` inside a funnel (`c11`).
   - `load()` reverting `egocentric` panel/entity discovery (`KeyError` crashes in `c09`, `c11`) and `auto_rollback` always restoring the latest save even if saved mid-fall (`c11` Opus `T10`).
   - Shared `5`-rollback budget between intentional `load()` and `DIED_ROLLBACK` (`c11` Opus, `c12` Astra).
   - `TURN_ACTION_LIMIT (2048)` counting 0-tick `raycast`s (`c07` Opus `T3`) and `trace` logging `raycast:OUT_OF_FOV` as `ok=False` even when code explicitly guards `if not h.out_of_fov` (`c06` Carbon `T3`).

#### Clean Separation: Harness/Infra Confounder vs. Model Skill Issue

| Observed Failure | Primary Cause | Evidence |
| --- | --- | --- |
| `c06` Carbon `T14` / Neon `T16–17` / Astra `T28–29` funnel deaths | **Harness bug (`g_advance`)** | Verified C++ `g_advance += 2` leaking `214–807u` during LLM think time |
| Astra `c07/c08/c10/c11` `TIME_LIMIT` & `450s` caps | **Serving / decoding bug** (+ strategy gaps on `c07/c08`) | `41%–82%` of active time spent streaming post-fence spaces/`"end\n"`/`". \n"` |
| `c05/c07/c08/c10` `step_raw` introspection crashes | **Harness docs / sandbox mismatch** | All 3 models crashed probing undocumented `step_raw(...)` |
| `c01` Neon (`780s`) & Carbon (`729s`) timeouts | **Model skill issue** | Unverified premise ("phantom goo" / hallucinated cube) + 29k-token spirals |
| `c10` Opus stuck in Room 1 (`1,201` moves) | **Model skill issue** | Strategic tunnel vision on `S4->S8` instead of `S4<->S5/S3` |
| `c07/c08/c12` Astra timing-exploit fixations | **Model skill issue** | 12–16 turns chasing impossible portal/bridge timing instead of rethinking |
| `c11` Opus fatal `T38` death | **Model bug + shared rollback cap** | Ignored caught `OUT_OF_REACH`, walked off cliff, brittle `gone()` check with `0/5` rb left |
| `c10` Neon Room 2 cutoff (`638s`) | **10-min budget clipping** | Cleared Room 1 cleanly, reached Room 2 exit door with `3/5` rb left |

---

### Q2: Calibration Against Human Perception of Difficulty

*(Grounded strictly in curated `suite_v1.json` tiers and qualitative puzzle mechanics; Observation Room human baselines are still ongoing.)*

1. **Macro tier stratification is clean and unsaturated:**
   - **Gate (`c00`):** `4/4` (`100%`) in `3–5` turns (`18–55s`), confirming zero-contamination competence gating works as intended.
   - **Easy + Medium (`c01`–`c06`):** `Opus 6/6`, `Astra 6/6`, `Neon 4/6`, `Carbon 1/6`.
   - **Hard-Tricky (`c07`–`c09`):** `Opus 3/3` vs. `Astra 1/3` vs. `Neon 1/3` (plus Bonus `c12`: `Opus` only).
   - **Hard-Large (`c10`–`c11`):** `0/2` across all systems, yet **both Subchamber 1s were conquered** (`Neon` & `Astra` on `c10`, `Opus` on `c11`), proving genuine frontier headroom rather than an unsolvable wall.
2. **Four sharp AI-vs-human calibration divergences revealed by trajectories:**
   - **Unexpectedly Easy for AI (Inverted Downward): `c09` (*Paradigm*, Hard-Tricky).** `3/3` solved with `0` deaths in `118–212s` (Neon solved it with `1` raycast and `0` `try/except`, faster than Medium `c04`/`c06`!). *Why:* For humans, *Paradigm*'s hardness is holding a 4-stage portal-conservation plan in working memory; for agents handed exact 3D coordinates, clean vanilla panels, deterministic faith plates, and zero death traps, the puzzle graph is symbolically transparent from Turn 1.
   - **Unexpectedly Fragile for AI: `c01` (*Reiteration*, Easy).** Humans immediately see transparent grating under fizzler `[2]` vs. goo under `[1]`; for egocentric LLMs, a single perceptual misread (`Neon`) or armchair CoT overload on two-layer state bootstrapping (`Carbon`) turned an Easy map into a `729–780s` `TIME_LIMIT`.
   - **Hard-Skewed & Exploit-Prone for Code Agents: `c05` (*No Elements 03: Build*, Medium).** Real-time 60Hz human air-control makes *Build* Medium; for frozen-turn agents, undocumented portal funneling breaks `Portal.M` analytical math, and **both solvers bypassed half the chamber via Source double-bhops + `36u` mid-air crouch-tucking**.
   - **True Multi-Axis Frontier Discriminators: `c07`, `c08`, and Bonus `c12`.**
     - `c07` (*Pinpoint*) and `c08` (*Stride*) exhibit a crisp two-stage cliff: all models reach the upper/exit platform quickly, then only Opus solves the portal-conservation paradox (though on `c08`, Opus used an unintended `128u` prop-hoist rather than the intended slanted ceiling beam!).
     - **`c12` (*Reliquiae #11*, Bonus)** is arguably the **single cleanest frontier discriminator in the entire 13-map suite**, compounding five orthogonal stress axes (unlisted dynamic bridges + `0.33s` kinetics, behind-grating & glass-split panels, partial `beams` observability, 3-axis through-glass alignment + button `90°` snap, lethal goo) and separating all three models into three distinct bands: `Opus` (clean solve), `Neon` (cracked Axis 3 at `T26`, ran out of clock), `Astra` (local-minimum physics exploit + fatal rollback exhaustion).
3. **Implication for `30 min` (`1800s`) `k >= 4` formal sweeps:** Fixing the `g_advance` tick-drain bug, documenting `step_raw`/`shoot` ticks/portal funneling in `SKILL.md` (for `v1.1` or noted cleanly as `v1` protocol), and moving to `1800s` (matching Observation Room humans) will directly test whether frontier models break into Hard-Large (`c10`, `c11`) solves once time clipping and tick-drain drift are removed.

---

## 4. Brainstorming Site Architecture & Media Plan for `testchambers.github.io`

*(No files in `testchambers.github.io` have been modified yet; presenting concrete options and tradeoffs for alignment.)*

### Existing Site Constraints & Conventions
- **Stack:** Hand-crafted landing reel ([index.html](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/testchambers.github.io/index.html)) + data-driven [leaderboard/index.html](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/testchambers.github.io/leaderboard/index.html) (`data/leaderboard.json`) + modular Zensical sub-sites ([benchmark/](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/testchambers.github.io/benchmark/zensical.toml), [contributing/](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/testchambers.github.io/contributing/zensical.toml)) assembled in [.github/workflows/pages.yml](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/testchambers.github.io/.github/workflows/pages.yml).
- **House Style:** Dual Aperture Blueprint (dark `slate`) / Drafting Paper (light `default`) theme via `aperture.css`, KaTeX numbers, `egocentric` terminology, Steam Workshop links, `@ashutoshbsathe` attribution, **zero em-dashes**, and existing Zensical plugins (`pymdownx.tabbed` with `content.tabs.link`, `admonition`, `pymdownx.details`, `highlight`).
- **Media Pipeline:** [record_demos.py](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/testchambers.github.io/scripts/demos/record_demos.py) and [render_flagship_gif.py](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/testchambers.github.io/scripts/demos/render_flagship_gif.py) already render synced Portal 2 720p MP4/GIF + syntax-highlighted `bendycode` side-by-side cards directly from `.dem` + timeline JSON!

### Information Architecture Options (Tradeoff Matrix)

| Option | URL Structure | Short-Term Hackability | Long-Term Scalability & Maintainability |
| --- | --- | --- | --- |
| **Option A: Inside `/benchmark/findings/`** | `/benchmark/findings/` (1–3 pages added to `benchmark/zensical.toml`) | **Highest.** Zero `pages.yml`, `index.html`, or nav-bar changes; inherits `aperture.css`, KaTeX, and search immediately. | **Low.** `benchmark/` is meant to be the *stable protocol spec* (`Overview`, `Suite v1`, `Metrics & Ablations`). Adding future sweeps, human-vs-AI reports, ablation studies, and per-chamber breakdowns here will clutter the spec sidebar into an unnavigable wall of text. |
| **Option B: Dedicated Top-Level `/reports/` (or `/findings/`) Zensical Sub-Site** | `/reports/` (hub) -> `/reports/suite-v1-pilot/` (overview + `behaviors/`, `harness-audit/`, `chambers/`), later `/reports/human-vs-ai/`, `/reports/ablations-v1/`, `/reports/suite-v1-k4/` | **Medium.** Requires adding one small `reports/zensical.toml` (copying `benchmark/` config), 1 build step in `pages.yml`, and 1 link in `index.html` + `leaderboard/` topbar. | **High.** Mirrors `benchmark/` and `contributing/` cleanly. Keeps the benchmark *spec* crisp and timeless while giving empirical research studies, dated releases, and chamber spotlights their own scalable home with independent search and sidebar hierarchy. |
| **Option C (Recommended): Hybrid (Crisp Scope Synthesis in `/benchmark/` + Scalable `/reports/` Research Sub-Site)** | `/benchmark/index.md` adds a concise 1-paragraph "v1 Pilot Snapshot" linking to `/reports/suite-v1-pilot/` AND `/leaderboard/` cross-links chamber rows/cells straight into `/reports/suite-v1-pilot/chambers/#c08` | **Medium** (almost identical setup cost to Option B: ~30 min extra wiring). | **Highest.** Readers inspecting the benchmark spec or leaderboard immediately see the headline Q1/Q2 answers and jump straight into rich behavioral evidence; future `k >= 4` sweeps, human baselines, and ablations slot cleanly as sibling folders under `/reports/` without ever bloating `benchmark/` or turning one page into a 10,000-word scroll. |

### Proposed Page Structure for the First Report (`/reports/suite-v1-pilot/`, under Option B/C)
Keep every page focused (`5–8 min` read max) instead of one giant monolith:
1. **`index.md` (Suite v1 Pilot Overview & Scope Answers Q1 + Q2):** Executive takeaways, the 4 behavioral personas table, concise answers to Q1 (harness expressiveness) and Q2 (human-perceived difficulty calibration), and links to deep dives.
2. **`behaviors.md` (Model Fingerprints & Failure Pathologies):** Side-by-side `bendycode` style comparison (`pymdownx.tabbed` synced across the page!), active probing vs. analytical math vs. visual speedrunning, Gemini's "eureka spirals" (`c01`), and Astra's post-fence EOS degeneration audit (`c07`/`c08`/`c10`/`c11`).
3. **`highlights.md` (Standout Emergent Plays & Physics Tricks):** Video/GIF clips + annotated `bendycode` for the top 5–6 jaw-droppers (`c08` 128u cube hoist, `c07` zero-blind-shot `S12` solve, `c11` anti-funneling fling, `c05` shoot-under-feet + double-bhop + 36u crouch-tuck, `c10` Neon super-bounce vs. Astra `[4,176]*4` air-strafe skip, `c12` 20-tick bridge probe + 3-axis through-glass shot).
4. **`harness-audit.md` (Harness Expressiveness & Engineering Postmortem):** Transparent breakdown of the `sv_alternateticks` / `g_advance` tick-drain bug, `step_raw` introspection trap, `bendy.beams` gap, `SKILL.md` blind spots, and what fixes land before formal `k >= 4`, `30 min` sweeps (high scientific credibility!).

### Presentation & Media Ideas (Zero Theme Drift)
- **Real Episode Highlight Clips (`scripts/demos/` extension):** Write a small helper (`render_episode_clip.py`) that slices a `10–25s` tick window from an actual run's `demos/demo.dem`, renders 720p MP4 (H.264 `+faststart`, WebM fallback or looping muted `<video controls playsinline>`), and pairs it with the exact turn's `bendycode` + `stdout` using `render_flagship_gif.py`'s existing Aperture Blueprint card style (or clean HTML `<video>` beside a Zensical code tab so it adapts natively to both dark Blueprint and light Paper themes!).
  - *Best 6 clips to cut first (all have verified `.dem` files on disk):*
    1. `Opus c08 T25–T31` (128u sheer-wall cube hoist + jump-apex grab + floor `orient()` + ceiling drop solve)
    2. `Opus c12 T16–T23` (3-axis through-glass laser shot + 20-tick bridge probe + solve)
    3. `Astra c05 T24` (shoot-under-feet infinite loop + 0-friction double-bhop + 36u crouch-tuck onto glass ledge)
    4. `Opus c11 T21` (mid-air `S22` re-shoot + `move('back', 1)` defeating portal funneling into Subchamber 2)
    5. `Astra c10 a2 T38` vs. `Neon c10 T26` (speedrun `[4,176]*4` air-strafe + 1-tick bhop vs. textbook vertical super-bounce!)
    6. `Opus c07 T19–T22` (zero-blind-shot alcove lift preservation + `Portal.M` one-shot open)
- **Synced Side-by-Side `bendycode` Tabs:** Use Zensical's already-configured `pymdownx.tabbed` + `content.tabs.link` (`=== "Opus 5.6"` / `=== "GPT-6.3 Astra"` / `=== "Gemini 4 Neon"`), so switching models on one chamber syncs across the entire page.
- **Dual-Theme Native Charts (SVG/CSS Variables):** Render 3–4 compact, publication-grade inline SVGs (or lightweight Chart.js / Observable-style SVGs using `var(--md-default-fg-color)`, `var(--bp-line)`, and subtle colorblind-safe accents) so they look razor-sharp in BOTH Blueprint (dark) and Paper (light) without blurry PNGs:
  1. *Behavioral Fingerprint Scatter / Small Multiples:* `raycast` + `move` rate vs. `try/except` % vs. LOC/turn per model.
  2. *Time-Budget Anatomy Stacked Bar (Failed Hard Runs):* Productive turns vs. thinking-monologue spikes (Neon/Carbon) vs. post-fence EOS degeneration (Astra) vs. pre-stream queue wait.
  3. *Chamber Progression Map (`c00`–`c12`):* Showing exact furthest milestone reached per model (revealing the `c10` Neon/Astra Room 2 lead and `c11` Opus Room 2 lead that binary `SOLVED/TIME_LIMIT` hides!).
- **Leaderboard Cross-Linking:** Add subtle click-through links on `c00`–`c12` chamber titles (or a small "Notes" icon) in [leaderboard.js](file:///home/ashutosh/HDD/MachineLearning/2026/testchambers/testchambers.github.io/assets/leaderboard.js) pointing directly to the chamber's behavioral anchor in `/reports/suite-v1-pilot/`.

---

## 5. Post-Audit Fix Pass (Updated 2026-12-25 14:43 IST / +0530)

Following the findings in Section 3 (Q1), we ran a targeted fix pass across `SourceAutoRecord` (strictly scoped to `src/Features/Harness/`, zero edits to upstream SAR core) and `TestChamber`, verified with a clean build of both `sar.so` and `observation_room.so`, `uv run pytest -q` (41/41 passing), and the live Portal 2 smoke suite (`G1`–`G8` 8/8 passing).

### Fixed Issues & Commits

| Audit Finding | Resolution | Repo & Commit |
| --- | --- | --- |
| **1. `g_advance` / `sv_alternateticks` 2x stepping & background tick-drain** | Forced `sv_alternateticks 0` while `sar_harness` is enabled (restoring the previous value on disable/unload) so upstream `engine->AdvanceTick()` advances strictly 1 host tick per server tick with zero background drain between turns; added `tickCV.notify_all()` on `SESSION_START` and disable to prevent reload deadlocks. Verified live in `G1` (`look()=1t`, `wait(15)=15t`, `0` drift over 1.5s frozen pause). | `SourceAutoRecord` [`46d9336d`](https://github.com/ashutoshbsathe/SourceAutoRecord/commit/46d9336d73d02acba08bf8371d63f10b2a49e5eb) |
| **2. Demo capture & ground-truth `(demo_segment, demo_tick, line)` sync** | Exposed live `demo_tick` (21) and `demo_segment` (22) on `GameState` and defensively disarmed `sar_autorecord` / active recording in `Reset()`. Added multi-segment `sar_autorecord` save-tree capture named with save tag and UTC timestamp (`segNN_<kind>_<tag>_<utc>.dem`), logged exact `<bendycode>` source lines and demo segment/tick bounds on `ActionRecord`, `ObsCkpt`, and `TurnReport`, and added streaming HL2DEMO header/`dem_stop`/DAG/truncation validation into `demos/manifest.json` (`--strict-demo` implies `--record-demo`, never masks episode exceptions). Verified live in `G3`. | `SourceAutoRecord` [`3849938b`](https://github.com/ashutoshbsathe/SourceAutoRecord/commit/3849938bbb206e265364565c2ea68bd16a70b92e), `TestChamber` [`f926dae`](https://github.com/testchambers/TestChamber/commit/f926dae534fe6b0f9a5dd4a045a85f3e83dd98b1) |
| **3. Missing reflected & portal-exiting `bendy.beams` + `ON_EVENT(RENDER)` gating** | Implemented `CollectAndUpdateBeams()` reading live `env_portal_laser` chains (`m_pParentLaser`/`m_pChildLaser`/`m_hReflector`) and unfolding virtual portal-transit endpoints through `Portal.M` into true world-space segments (`segment >= 1`, `source in ('cube', 'blue', 'orange')`), with fast-exit zero-allocation behavior on non-laser maps. Gated `ON_EVENT(RENDER)` visibility work on `harness->IsEnabled() || sar_harness_annotate`. Verified live in `G4` (dual-role cube reflection + Azorae 3-segment `0->cube:1->orange:2` chain at `0.0u` origin error, `1.000` dot). | `SourceAutoRecord` [`b6e97eff`](https://github.com/ashutoshbsathe/SourceAutoRecord/commit/b6e97effe480d5da1aa1aeb66ce4d565ac7c80b7) |
| **4. `raycast()` vs. `shoot()` parity on angled `func_brush` / studio panels** | Updated `EvaluatePortalableAtHit()` to probe `TraceFirePortal` from `(eye, dir)` with tight hit-surface agreement (`<= 16u`, plane normal dot `>= 0.90`, `<= 4u` plane offset), enabled unmarked `**studio**` panel checks, and replaced blind partner-overlap acceptance with an orange-portal re-probe so neighboring black trim and decorative props cannot false-positive. Verified live in `G5` (`S8` angled panel `portalable=True` matching `shoot()`). | `SourceAutoRecord` [`ab9275e8`](https://github.com/ashutoshbsathe/SourceAutoRecord/commit/ab9275e8e9526b437832cbff91f0dcd3726b4774) |
| **5. Held cube blocking narrow-bridge `NavSkeleton` traces** | Added `SkipPlayerAndHeld` (`m_hAttachedObject`) in `NavSkeleton::Flood()` and `Plan()` support traces so carrying a cube no longer occludes Chell's own walkable cells on narrow bridges/corridors. Verified live in `G6`. | `SourceAutoRecord` [`609ea695`](https://github.com/ashutoshbsathe/SourceAutoRecord/commit/609ea695589d536493fd15bdc300db917d6e65ce) |
| **6. Monotonic `seen` across `load()`, lethal-save rollback fallback, & decoupled `raycast` sweeps** | Made `SeenTracker::Restore()` monotonic (clearing live `visible` sets while unioning `seen` sets across `load()`/`DIED_ROLLBACK`, still cleared on `Reset()`). Kept `save()` allowed mid-air while tracking a save stack so repeated death on a lethal checkpoint automatically steps back down toward `'start'`. Decoupled 0-tick `raycast()` calls from `max_actions_per_turn` (dedicated `8192` per-turn cap) and folded `raycast` `OUT_OF_FOV` results cleanly inside `[sweep]` prompt summaries. Verified in unit tests and `G3`/`G7`. | `SourceAutoRecord` [`b6e97eff`](https://github.com/ashutoshbsathe/SourceAutoRecord/commit/b6e97effe480d5da1aa1aeb66ce4d565ac7c80b7), `TestChamber` [`f926dae`](https://github.com/testchambers/TestChamber/commit/f926dae534fe6b0f9a5dd4a045a85f3e83dd98b1) |
| **7. `SKILL.md` signature & physics documentation gaps** | Synced identical `SKILL.md` copies in both repos documenting full `step_raw(...)` arguments, all `Bendy` / `WorldSnapshot` signatures, immutable snapshot semantics, `shoot()` grounded vs. airborne tick counts and post-`traverse()` exit-plane `NO_LOS`, Portal 2 portal funneling, `prop_floor_cube_button` 90-degree yaw snapping, `goto(btn.pos)` rim nuance, monotonic `seen`, and save-stack rollback behavior. | `SourceAutoRecord` [`bc0d447e`](https://github.com/ashutoshbsathe/SourceAutoRecord/commit/bc0d447e1ab604f6b0da3613917bf5b1ba1dc091), `TestChamber` [`dbd8aa3`](https://github.com/testchambers/TestChamber/commit/dbd8aa3578d60949f47d5ed7261cb72a1a4e3684) |

### Intentionally Left Untouched
- **`codex_backend.py` EOS / post-fence whitespace degeneration:** Serving/decoding behavior on Astra left untouched per benchmark policy.
- **Static BSP panel clustering (`BspFilePanelSource.cpp`):** Kept the battle-tested static BSP panel enumerator unchanged rather than introducing runtime trace layering or sub-grid heuristics that risk silently dropping valid Workshop/Hammer panels (rare trim-strip decoys remain easily disambiguated via 0-tick `raycast()`).
- **`goto()` 32u-lattice rim standoff & Source brush-seam quirks (`c04`/`c05`/`c10`):** Preserved existing movement controller geometry and documented the floor-button rim follow-up in `SKILL.md` to avoid navigation regressions.
- **Shared rollback budget (`--max-rollbacks`):** Kept shared across explicit `load()` and `DIED_ROLLBACK` and configurable via CLI.
