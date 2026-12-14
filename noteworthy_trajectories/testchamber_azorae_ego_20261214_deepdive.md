# TestChamber Egocentric Stress Test — Azorae's Stride (`2026-12-14`)

- **Map:** `workshop/927053855830294446/1522623535` (Azorae's Stride — multi-level laser/portal/fizzler chamber with 1 laser emitter, 2 elevated catchers at `z=288`, 1 reflective cube, 1 bisecting fizzler, 1 glass partition, and 5 portalable surfaces `S1–S5`)
- **Agent:** Google Antigravity SDK (`AntigravityBackend`, `LocalAgentConfig.eval()`, `thinking=high`, `compaction_threshold=600_000`, isolated scratchpad workspace ON, `obs_mode=egocentric`)
- **Outcome:** **`TURN_LIMIT` in 25 turns** (`197` actions, `7,697` engine ticks / ~128.3 s in-game, **`1/5` rollbacks used** — voluntary strategic `load`, zero deaths)
- **Tokens:** `2,690,274` total (`2,581,111` prompt, `2,367,639` cached — **91.7% cache hit rate**, `102,906` thinking, peak turn prompt `213,496` — **0 compactions**)
- **Files:** [testchamber_azorae_ego_20261214.trajectory](testchamber_azorae_ego_20261214.trajectory) · [testchamber_azorae_ego_20261214.trajectory.html](testchamber_azorae_ego_20261214.trajectory.html)

Azorae's Stride is a hard community Workshop puzzle used here as a Tier-3 ceiling probe under partial observability (`obs_mode=egocentric`). The goal of this run is to test whether the `bendy` harness stays out of the agent's way enough for genuine exploration, multi-step causal reasoning, and self-correction to emerge.

---

## 1. Longitudinal Comparison vs. Legacy Verb Surface

Compared against the prior 100-step run documented in [azorae_stride_remake_postmortem.md](../brainstorm/azorae_stride_remake_postmortem.md):

| Metric | 2026-07-08 (legacy verbs, `global`) | 2026-12-14 (`bendy`, `egocentric`) |
|---|---:|---:|
| Budget / Outcome | 100 steps (`BUDGET`) | 25 turns (`TURN_LIMIT`) |
| Total Tokens | `15,600,000` | **`2,690,274`** (`91.7%` prompt cached) |
| First Fizzler Kill (`[7]` powered) | Step 25 | **Turn 5** (zero-shot on first valid script) |
| Portal Traversals (`traverse`) | multiple | **`2` attempts, `1` clean transit (`S3 → S4`)** |
| Savestate Rollbacks (`load`) | n/a | **`1 / 5`** (`north_with_cube`, 0 ticks) |
| Cube Smuggled Past Fizzler? | No | **Yes (T09–T13, T18)** |
| `goto:NO_ROUTE` Errors | 0 | **`1`** (legitimate mid-air exit at `z=264` on T08) |

---

## 2. Episode Behavioral Arc

```mermaid
flowchart LR
  A["T01–T05: Blind Ego Scan + Phase 1<br/>Discovers S1, [4], [5], [7] · Cube@832,256<br/>Pb@S1 + Po@S4 → [7] ON, Fizzler OFF"] --> B["T06–T07: North Room Recon<br/>save('fizzler_off') · maps glass @ x=512"]
  B --> C["T08–T09: Cube-Freeing Breakthrough<br/>Pb→S3 · traverse S3→S4 · grabs cube<br/>Raw beam hits Pb@S3→Po@S4→[7]!<br/>Carries cube past disabled fizzler"]
  C --> D["T10–T13: S5 Ceiling Hunt<br/>save('north_with_cube') · uses Portal.M<br/>T12→T13 drops held cube occluding rays"]
  D --> E["T14–T17: Exit-Ledge Detour<br/>Shoots Po@S5 + Pb@S4 (breaks [7])<br/>S4 unreachable (z=256) · inspects S1 pit"]
  E --> F["T18: Strategic Savestate Rewind<br/>load('north_with_cube') in 0 ticks!<br/>Restores cube in north room + fizzler OFF"]
  F --> G["T19–T23: Exhaustive Falsification<br/>Routes 956u cleanly OUT of z=0 pit<br/>Confirms 0 LOS to S5 from north room"]
  G --> H["T24–T25: Deliberate Cube Parkour<br/>Computes jump apex (z=222 vs 256)<br/>Places cube @ y=615 to step-jump ledge"]
```

---

## 3. Standout Emergent Behaviors

### 3.1 Cube-Freeing Portal Transfer (T08–T09)
On **T05**, the agent dropped Fizzler `[1]` using the obvious Phase-1 setup: reflective cube `[9]` at `(832, 256)` bouncing Emitter `[4]` into `Pb@S1 → Po@S4 → Catcher [7]`. That configuration pins cube `[9]` in the south room holding the fizzler open.

On **T08–T09**, the agent broke out of that local basin on its own:
1. From inside the north room (`T08`), it moved **`Pb` from `S1` onto `S3 (832, 1280, 192)`** and called `bendy.traverse('blue')`, emerging out of `Po@S4` at `(1078, 497, 264)` back on the south side.
2. On **T09**, it stepped down off the `S4` ledge (`move('forward', 20)`), grabbed cube `[9]` off `(832, 256)`, and walked north.
3. The instant cube `[9]` left the beam line, the **unobstructed laser from `[4]` shot straight down `x=832` into `Pb@S3`**, exited `Po@S4` at `z=288`, and **powered Catcher `[7]` without the cube** — dropping Fizzler `[1]` so the agent carried cube `[9]` intact into the north room.

> *"I've successfully breached the northern room at coordinates (783.9, 930.0, 128.0) and secured cube [9]. Concurrently, I've confirmed that fizzler [1] is completely deactivated because switch [7] is successfully maintaining its blue power state at (832, 1280, 192)."* — **T10 Thinking**

### 3.2 Voluntary Strategic Savestate Rewind (T18)
The agent proactively saved three semantically named checkpoints across the episode:
- `T03`: `bendy.save("before_cube")`
- `T06`: `bendy.save("fizzler_off")`
- `T10`: `bendy.save("north_with_cube")`

After T14–T17 detoured back into the south room, overwrote `Pb`/`Po` (`Po@S5`, `Pb@S4`), re-enabled Fizzler `[1]`, and inspected the `S1` pit, it did not waste multiple turns reconstructing the rig by hand. On **T18**, line 1 executed:

```python
bendy.load("north_with_cube")
bendy.place((780, 900, 147))
```

In **0 engine ticks**, it rewound to tick `5868` with cube `[9]` in the north room, `Pb@S3 ↔ Po@S4`, Catcher `[7]` powered, and Fizzler `[1]` OFF — pure voluntary state-space backtracking (zero deaths).

### 3.3 Deliberate Cube-as-Stepping-Stone Kinematics (T24–T25)
After T23 ruled out direct LOS to ceiling panel `S5` from across the north room (`0/36` portalable hits), the agent inspected `bendy.physics` (`gravity=600.0`, `jump_speed=158.75`), reasoned explicitly over vertical jump reach, and intentionally staged cube `[9]` against the `y=640` exit ledge as a stepping stone:

```python
# T24
bendy.place((300, 615, 146), yaw=90)
# Jump onto the cube first
bendy.goto((300, 560, 128))
bendy.look_at((300, 615, 165))
bendy.move('forward', 15, jump=True)
...
# Now try jump+crouch onto y=640, z=256
bendy.look_at((300, 680, 256))
bendy.move('forward', 25, jump=True, crouch=True)
```

When T24's first jump missed the top of the cube (`pos=[288.7, 580.7, 160.5]`), **T25 computed the exact vertical shortfall** before attempting a tighter crouch-jump sequence:

> *"Calculating the vertical kinematics, my current apex at 222 falls well short of the required 256 threshold, leaving a crucial thirty-four unit deficit that I need to resolve."* — **T25 Thinking**

### 3.4 Self-Diagnosing Held-Cube Raycast Occlusion (T12–T13)
On **T12**, while carrying cube `[9]`, the agent fired 8 raycasts toward ceiling panel `S5` and hit `surf=entity` only ~45u in front of its eye (`pos=[553, 739, 234]`). On **T13**, it correlated the screenshot with the stdout coordinates, diagnosed that its own held cube was blocking its sightlines, and wrote:

```python
# Place cube briefly on floor so it doesn't block our raycast
bendy.place((750, 800, 147))
```

before cleanly re-running the sweep.

### 3.5 Unprompted `Portal.M` Math, Pit Traversal, & Designer-Intent Reasoning
- **Exact rigid-body portal math (`T10`):** Immediately applied `Portal.M` (`exit_pt = (M @ np.append(b4.endpoint, 1.0))[:3]`, `exit_dir = M[:3, :3] @ b4.forward`) to predict laser emergence through `S5`.
- **Clean multi-level pit navigation (`T20–T21`):** Voluntarily descended into the `z=0` pit `(1218, 239, 0)` to measure exact wall offsets (`x=1280` ledge vs. `x=1536` `S1`), then routed `956u` cleanly back out to `(327, 560, 128)` via `goto()`.
- **Meta-level Workshop reasoning (`T21–T22`):** Thinking traces explicitly modeled puzzle authorship (`**Unraveling designer intent through panels**`, `**Adopt community puzzle-solving strategies**`, `**Retracing initial human gameplay steps**`, `**Auditing potential map insolvability**`).

---

## 4. Thinking Tokens, `obs_ckpt`, & Uncertainty Dynamics

```mermaid
xychart-beta
    title "Thinking Tokens per Turn (Azorae Egocentric — 25 Turns)"
    x-axis [T1, T2, T3, T4, T5, T6, T7, T8, T9, T10, T11, T12, T13, T14, T15, T16, T17, T18, T19, T20, T21, T22, T23, T24, T25]
    y-axis "Thinking Tokens" 0 --> 10000
    bar [611, 545, 3931, 3114, 163, 464, 7690, 5849, 350, 2633, 6546, 2611, 4201, 4780, 348, 857, 4612, 7245, 4286, 6043, 9287, 7637, 9458, 5622, 4023]
```

1. **Thinking scales 3.4× under conceptual impasse (`r = +0.57` with turn index):**
   - **Phase 1 (`T01–T06`, discovery + fizzler drop):** mean **`1,471` thinking tok/turn**.
   - **Phase 2 (`T07–T25`, confronting the exit-platform constraint):** mean **`4,951` thinking tok/turn**, peaking at **`9,287` (T21)** and **`9,458` (T23)**.
2. **Mechanical errors trigger cheap reflexes; conceptual falsifications trigger deep compute:**
   - Mean thinking on turns immediately following an error is **`2,650` tok** vs. **`4,800` tok** after `COMPLETED` turns.
   - Script/actuation retries cost almost nothing: T04 `KeyError` → T05 **`163` tok**; T08 mid-air `NO_ROUTE` → T09 **`350` tok**; T14 `NO_LOS` → T15 **`348` tok**; T15 `NOT_AT_MOUTH` → T16 **`857` tok**.
   - Spatial/logical shocks spike thinking 10–20×: T10 glass blocks `S5` → T11 **`6,546` tok**; T20 pit bounds → T21 **`9,287` tok**; T22 conflicting ledge bounds → T23 **`9,458` tok**.
3. **Bimodal sensing (`obs_ckpt` vs. `raycast`):**
   - Overall `r(think, ckpts) = -0.08`, whereas **`r(think, raycasts) = +0.46`**.
   - The agent spontaneously splits sensing into two regimes:
     - **Visual survey bursts (`3–4` `obs_ckpt` frames, `0` raycasts)** when entering a new room or globally reframing (`T01`, `T02`, `T06`, `T11`, `T20`, `T22`).
     - **Programmatic LiDAR probing (`0–1` `obs_ckpt` frame, `8–36` raycasts)** when testing exact geometric hypotheses under high uncertainty (`T07`, `T13`, `T18`, `T19`, `T23`).

---

## 5. Next Steps

With actuation, egocentric nav seeding, savestates, and prompt/brain observability validated on a hard laser/portal/fizzler chamber, the next priorities are:

1. **Minor `SKILL.md` prompt polish (2 lines):**
   - All `27/27` `obs_ckpt()` calls explicitly passed `'full'` because [SKILL.md](../.agents/skills/bendy/SKILL.md) lists `'full'` first in the `obs_ckpt(thing, ...)` options. Reordering the bullet so bare `obs_ckpt(label=...)` (pose + delta) is the canonical pattern and `'full'` is listed last as an opt-in will trim another ~30–40k prompt tokens per episode.
   - Note explicitly that `bendy.panels[id]` uses 1-based panel IDs (preventing 1-turn `KeyError: 0` slips like T04).
2. **Multi-mechanic live pilot slice:** Run live VLM episodes across chambers covering the remaining Phase-2 stock PeTI elements (excursion funnels, hard light bridges, faith plates, turrets, moving platforms/pistons, and gels) to verify zero harness friction across the full element surface.
3. **Tiered Workshop benchmark curation & higher-budget sweeps:** Curate a stratified eval suite (`T1` single-mechanic, `T2` multi-element, `T3` hard puzzle-boxes like Azorae) from `artifacts/bsp_recon/` and evaluate higher turn budgets (`max_turns=40–50`) and `pass@k`.
