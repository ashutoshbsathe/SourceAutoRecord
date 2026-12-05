# TestChamber (`bendy`) Phase 2 — Full Stock PeTI Element Design

> **Status: LOCKED ARCHITECTURE (2026-12-05, branch `yeeh`) — Forks 1A–5A accepted; Unified Field Provenance, Gel Proprioception & `MoveStop` Reflex added; Gated on Gate 0 live recon.**
> Extends [testchamber_bendy_design.md](testchamber_bendy_design.md) from Phase 1 (buttons, cubes, primary lasers, fizzlers, portals, panels, stairs, doors) to **100% of remaining stock Portal 2 Puzzle Maker (PeTI) elements** across the 277-map local Workshop corpus (`artifacts/bsp_recon/`).

---

## 0. Executive Summary & Non-Negotiable Constraints

Phase 2 unlocks the entire stock PeTI element inventory while preserving every Phase 1 invariant:

1. **Zero new solver verbs:** Every element runs on the locked **8 typed `MacroRequest` primitives** (`GoTo`, `Move`, `Look`, `Wait`, `Use`, `Place`, `ShootPortal`, `Traverse`). Motor/nav changes are strictly scoped to code-proven surgical fixes inside `HandleGoTo`/`FollowTo`, `PlaceHeldProp`, and `NavSkeleton` (+44 LOC) plus an optional `MoveStop` local reflex field on existing `MoveCmd` (+30 LOC) for orange/blue gel and ledge jumps.
2. **Zero confound / zero solver smuggling:** Telemetry exposes **live physical facts only** (geometry, provenance, polarity, speeds, surface class, player proprioception, entity state) — never pre-solved parabolas, causal-graph edges, safe-flank zones, or placement recommendations.
3. **`obs_mode=global` baseline with strict `obs_mode=egocentric` hygiene:** Every new entity and continuous field segment carries `visible`/`seen`, updates visibility on `ON_EVENT(RENDER)` and `InternalObserve` via shared helpers, gates emission on `if (egocentric && !seen) continue;`, and persists seen state in `.p2sav` (`SeenState`). `Raycast` remains camera-FOV-gated.
4. **SendTable/DataMap-first, zero brittle hardcoded offsets:** All entity fields resolve through `EntField::getServerOffset` (`src/Entity.cpp:112-151`) or existing SAR SDK interfaces (`server->GetPortalLocal` / `CPortalPlayerLocalData`, `Offsets::GetPaintPower`, `server->TraceFirePortal`, `engine->Trace`). Every unverified engine symbol or trace-mask behavior is quarantined behind **Gate 0 (§4)** before writing CL1–CL4.
5. **Minimal code liability:** After adversarial cuts (~180–200 LOC removed/avoided from the raw draft → 540 LOC audited base) plus the 3 locked user upgrades (+110 LOC: Unified `FieldSource` provenance, 3-pillar Gel API + `CPortalPlayerLocalData` proprioception, and `MoveStop` reflex on `MoveCmd`), the complete Phase 2 core budget is **650 LOC across 4 ROI-ordered CLs** (+ up to 68 conditional LOC triggered only if Gate 0 empirically requires them).

### Major Corpus Corrections (Verified on 277 Workshop BSPs)

Two prior assumptions in [bsp_corpus_harness_improvements.md](bsp_corpus_harness_improvements.md) were overturned by direct corpus mining:

- **Gels are 15.9% (44/277 maps), NOT 1.8%:** `1.8%` (5 maps) counted `paint_sphere` only (exclusively Gelocity maps). The real union across all gel entities is **44 maps (15.9%)**: `info_paint_sprayer` (39 maps / 351 ents, including 12 stock PeTI dropper maps), `prop_paint_bomb` (8 maps / 18 ents), and `paint_sphere` (5 maps / 1,492 ents). Furthermore, `*.geo.json` contains **zero** brush gel materials — painted surfaces live strictly in Portal 2's runtime paintmap.
- **Stock PeTI Track Platforms are `func_movelinear`, NOT `func_tracktrain`:** All 25 stock PeTI track platforms (19 maps) compile to `func_movelinear` (`railliftN-track_lift_movelinear`). Meanwhile **411/464 (88.6%)** of `func_tracktrain` entities are arrival/departure elevator cars and **0%** of stock PeTI chambers use `func_tracktrain`. Phase 2 marks `func_movelinear` only and skips `func_tracktrain`.

---

## 1. Element-by-Element Coverage Matrix

Every percentage and canonical map path below is verified on-disk (`causal_confidence=HIGH`, zero `scripts/vscripts/inject/*.nut`).

| Element Family | Corpus % (Maps / Ents) | Canonical Local Workshop Map(s) | C++ Sensing (`src/Features/Harness/`) | Proto / `WorldView` API | Motor / Nav Behavior + Surgical Fixes | Recon Gate |
|---|---:|---|---|---|---|---|
| **1. Excursion Funnels** (`prop_tractor_beam`) | **41.5%** (115 / 166) | `workshop/1999070698235054343/1671048838`, `workshop/851598582915772938/1503504932` | Already in `kClassColors`; curate `m_bEnabled` + force/polarity; filter portal-spawned clones from `MarkTable`; read active primary + portal segments with `FieldSource`; read `CPortalPlayerLocalData` for `in_funnel` | `FunnelInfo` (8 fields incl. unified `FieldSource`) in `GameState.funnels`; `GameState.in_funnel` → `me.in_funnel`; `bendy.funnels`; `ent.state={'active','reversed','speed'}` | `wait`/`move`/`look`/`shoot`/`use` work natively; **fix:** `HandleGoTo` fail-fast `NOT_GROUND` when `in_funnel && !ground` + skip `kGoToSettle`/`m_vecVelocity=0` when airborne/`NO_ROUTE` | `G0.1` |
| **2. Hard Light Bridges** (`prop_wall_projector` + `projected_wall_entity`) | **35.4%** (98 / 160) | `workshop/925933608038984203/1528060246`, `workshop/1999070698235054343/1671048838` | Add `prop_wall_projector` to `kClassColors` + curate enabled; keep `projected_wall_entity` out of `MarkTable`; transform top quad from `OBBMins`/`OBBMaxs` + `angles` with `FieldSource`; add `SURFACE_BRIDGE` to `Raycast` | `BridgeInfo` (6 fields incl. unified `FieldSource`, `corners[4]` only) in `GameState.bridges`; `bendy.bridges` (NumPy `center`/`normal`/`kind`/`uv`/`world_to_uv`); `ent.state={'active'}` | `NavSkeleton` (`MASK_PLAYERSOLID`) live-carpets connected bridges incl. over goo; `Place`/`Shoot` work natively; **fix:** replace `NavSkeleton.cpp:222` `assert` with `continue` guard | `G0.2` |
| **3. Aerial Faith Plates** (`trigger_catapult`) | **25.6%** (71 / 402 raw → **192 real**) | `workshop/433820153439287144/1437124440`, `workshop/931567283150289173/1532030374` | Filter 210/402 (52%) noise triggers in `IsHarnessMarkedEntity`; curate launch speeds/angles/target (`EHANDLE` or BSP `LUMP_ENTITIES`); emit `launch_target_pos` | Zero new proto msg; `ent.state={'active','launch_target','player_speed','physics_speed','launch_dir'}` (Fork 4A locked) | **fix:** `FollowTo` detects external launch (`!ground && (vz>200 || vxy>300)`), returns `OK` immediately without zeroing velocity or settling; `wait`/`move` handle flight | `G0.5` |
| **4. Turrets** (`npc_portal_turret_floor`) | **10.8%** (30 / 235) | `workshop/40859876106313880/above_01`, `workshop/43113035107333921/above_04` | Already marked & grabbable; never name-filter (133/235 unnamed); curate `m_lifeState`, `m_bLaserOn`, `m_bEnabled`, `m_bSelfDestructing`; `Raycast` hits `CONTENTS_MONSTER` | Zero new proto msg; `ent.state={'alive','enabled','tipped','laser_on'}` (physical `up_z < 0.5` tipped check) | `NavSkeleton` sees solid `CONTENTS_MONSTER`; `grab` works natively; document `use()`/`traverse(drop=)` to tip (since `place()` stands turret upright) | `G0.5` |
| **5. Moving Platforms & Pistons** (`func_movelinear`) | **49.5%** raw (137 / 543) → **95 real** (47 piston + 19 track maps) | `workshop/544150955166642086/1429853447`, `workshop/931567283150289173/1532030374`, `workshop/2020475078799287825/1686428355` | Add `func_movelinear` to `kClassColors`; strict PeTI+BEEmod leaf allowlist (95/95, 0 FPs); curate `m_vecPosition1/2`, `m_flSpeed`, `m_toggle_state`; skip `func_tracktrain` | Zero new proto msg; `ent.state={'start_pos','end_pos','speed','moving','phase'}` | `wait` rides natively; **fixes:** (1) record `standSupportKey` in `NavSkeleton::Plan` so `FollowTo` shifts `stand` only when goal support moves; (2) `PlaceHeldProp` moving-support drift delta | `G0.5` |
| **6. Gels** (`info_paint_sprayer`, `prop_paint_bomb`, `paint_sphere`) | **15.9%** union (44 maps: 39 sprayer / 8 bomb / 5 sphere) | `workshop/922549774202969884/1522174181`, `workshop/576772997799874062/1337711824`, `sp_a3_end` | Mark `info_paint_sprayer` (suppress `@pre_paint_sprayer`, lowest-index dedup of stacked PeTI pairs); curate `PaintType`/`active` + `prop_weighted_cube.m_nPaintedPowerType`; `prop_paint_bomb` gated on `G0.6`; read player `paint_power` & `on_ground` via `CPortalPlayerLocalData` / `GetPaintPower`; classify white gel as `SURFACE_PORTAL_GEL` in `Raycast` | `PaintPower` + `on_ground` on `GameState` → `me.paint_power`, `me.on_ground`; `SURFACE_PORTAL_GEL = 9` on `RaycastResponse`; `MoveStop stop_on = 5` on `MoveCmd` → `move(..., stop_on=...)`; `ent.state={'active','paint_type'}` | `FollowTo` launch exit (blue) + high-speed `effReach` (orange); **reflex:** `move(..., stop_on='edge_jump'|'airborne'|'landed')` fires `+jump` on blue gel or ramp/ledge lip preserving momentum | `G0.6` |
| **7a. Goo / Glass / Grating** | **76.5%** goo (212) · **>80%** glass/grating | `workshop/797611191256573720/1553906433` | Enrich `Raycast` from `MASK_OPAQUE` to `MASK_SOLID \| MASK_WATER` (optional `ignore_transparent` → `MASK_OPAQUE`, Fork 1A locked); fix `portalable` false positives; reject static brush dumps; `NavSkeleton` already rejects goo (`MASK_WATER`) | `enum SurfaceKind` (`UNKNOWN`..`PORTAL_GEL`) + `surface_kind = 8` on `RaycastResponse`, `ignore_transparent = 3` on `RaycastRequest`; `RaycastHit.surface: str` | `NavSkeleton` & `MarkVisible` untouched (already correct); `Raycast` distinguishes solid, white-gel, glass, grating, goo, fizzler, bridge | `G0.6` |
| **7b. Multi-Bounce Lasers** (`env_portal_laser`) | **50.9%** (141 / 203 emit, 319 catch, 51 relay) | `sp_a2_laser_chaining`, `workshop/2020475078799287825/1686428355` | Unified `segment` + `FieldSource` on `BeamInfo`; **Gate-decided (Fork 3A locked):** Path 3A reads `DT_PortalLaser` child bounce vectors directly iff exposed; else Path 3C (primary-only + 2-LOC `prop_laser_relay` skip if `MASK_OPAQUE` truncates). Path 3B custom C++ ray-bouncer CUT | `BeamInfo` adds `segment = 7`, `source = 8` (identical provenance header to `FunnelInfo`/`BridgeInfo`); `world.py` keys diff/`SeenTracker` by collision-free `(emitter_mark, segment)` | No motor changes; existing `place(yaw)`/`orient`/`shoot` + `Portal.M` handle all routing | `G0.3` |
| **8a. Monster Box** (`prop_monster_box`) | **1.4%** live (4 / 85 BSP templates) | `workshop/14153868345963634232/1778260566` | Already marked & grabbable; curate `m_bActivated` | `ent.state={'cube_type':'frankenturret','on_button':bool}` | Existing `grab`/`place`; document upright hop in `SKILL.md` | `G0.6` |
| **8b. Floor Button Variants** (`cube`/`ball`/`under_floor`) | **27.1%** / **6.1%** / **1.1%** | `workshop/40859876106313880/above_01`, `workshop/576772997799874062/1337711824` | Already marked, in `IsButtonClass`, & projected in `world.py:56`; **critical fix:** explicitly register `m_bButtonState` on all 3 classes in `kCuratedStatusFields` (fixes `baseclass` skip trap) | Existing `ent.state={'pressed':bool}` | Existing `goto`/`place`; document cube-only vs ball-only acceptance in `SKILL.md` | `G0.6` |
| **8c. Chamber Doors** (`prop_testchamber_door`) | **95.7%** (265 / 1,551 raw → **854 `airlock_door`**) | `workshop/1008186498344588142/1587302363`, `workshop/773991568444874262/1579996332` | Suppress `airlock_door` in `IsHarnessMarkedEntity`; read `open` via `G0.4` datamap bool OR `MASK_PLAYERSOLID` doorway trace; pack `open` into `observeLastVis` to prevent delta starvation | `ent.state={'open':bool}` | Existing `goto`/`move` | `G0.4` |
| **8d. Fizzler Dedup** (`trigger_portal_cleanser`) | **100%** (277 / 2,419 raw → med **2–3**) | `workshop/1008186498344588142/1587302363`, `workshop/773991568444874262/1579996332` | Suppress scaffolding cleansers (`@exit_elevator_cleanser`, `*-fizz_invis`, `*-dn_fizz`, `*-lift_fizzler`); restrict `MarkTable.cpp:152` `kRespawnBirthSq` to cubes; lowest-index canonical gate + sibling AABB/visibility union (Fork 5A locked) | Existing `ent.state={'active':bool}` with full unioned OBB bounds & 1:1 RGB mark | Existing `goto` (walkable; dissolves held cubes & clears portals) | `G0.6` |

---

## 2. Detailed Per-Element Design

### 2.0 Six Code-Proven C++ Landmines (Mandatory Fixes)

Adversarial source inspection caught **6 concrete C++ bugs/traps** in the Phase 1 stack that MUST be fixed alongside Phase 2:

1. **Delta-snapshot starvation (`Portal2HarnessImpl.cpp:703`):** `InternalObserve` calls `PopulateEntityStateProto` only when `!wasSent || slot.changeVersion != observeLastVersion[i] || visChanged`. Because `prop_testchamber_door` has static `m_nSequence` (`status_field_recon.md` C5), any derived field computed outside `EntitySnapshotter::ReadFields` (such as a `MASK_PLAYERSOLID` doorway passability trace) never bumps `slot.changeVersion`, leaving `door.state['open']` frozen at `False` forever.
   - **Fix:** Pack the door's `open` bit into `curVis` (`observeLastVis` at `Portal2HarnessImpl.cpp:697`) so open/close transitions force `visChanged = true` with zero schema changes.
2. **`MarkTable` silent birth-radius collision (`MarkTable.cpp:93, 147-160`):** `kRespawnBirthSq = 96 * 96` suppresses any second entity sharing `CanonicalName` (`class:targetname`) within 96u of the first entity's birth origin (designed for cube-dropper respawns). On co-named non-cubes this silently suppresses stacked PeTI gel sprayers (40u apart), silently truncates narrow multi-brush fizzlers (`<96u`), and emits duplicate marks for wide fizzlers (`>96u` on tick 0 when `primed == false`).
   - **Fix:** Restrict `MarkTable.cpp:147-160` birth-origin suppression strictly to `{prop_weighted_cube, prop_monster_box}`, and handle fizzler/sprayer co-name canonicalization explicitly in `IsHarnessMarkedEntity`.
3. **`EntitySnapshotter` `baseclass` skip + zero-size `HDEM_STRING` (`EntitySnapshotter.cpp:229`, `HdemFormat.hpp:43`):** `DiscoverSendTableFields` skips `if (name == "baseclass") continue;`, silently dropping inherited SendTable props (`m_bButtonState` on `prop_floor_{cube,ball}_button` / `prop_under_floor_button`, `m_lifeState` on turrets). Separately, `HdemFieldSize(HDEM_STRING)` returns `0`, so `string_t` datamap fields (e.g., if `trigger_catapult`'s `launchTarget` is `m_iszLaunchTarget` rather than an `EHANDLE`) CANNOT be registered in `kCuratedStatusFields` as `HDEM_STRING`.
   - **Fix:** Explicitly register all inherited/datamap scalar/vector/handle status fields in `kCuratedStatusFields` (`EntitySnapshotter.cpp:157`). For any string targetname property (like `launchTarget` if `G0.5` shows `string_t`), read `SE(ent)->field<const char*>` directly in `Portal2HarnessImpl` or parse from BSP `LUMP_ENTITIES`.
4. **`FollowTo` moving-goal regression (`MacroExecutor.cpp:623-628`):** Shifting `stand` by `pl->ground_entity()`'s delta whenever Bendy stands on a moving platform breaks stepping **off** a moving piston onto a static ledge (drags the static `stand` target up/down with the piston!).
   - **Fix:** Store `uint32_t standSupportKey` (the entity key of `tr.m_pEnt` supporting `plan->standPos`) in `NavSkeleton::PlanResult` (+6 LOC in `NavSkeleton.cpp`), and in `FollowTo` shift `stand` and remaining waypoints **only** when `standSupportKey` is non-world and moves.
5. **`Raycast` `TraceFirePortal` init/`BUMPED` trap + light-bridge blind spot (`Portal2HarnessImpl.cpp:218-248`, `MacroExecutor.cpp:1398-1411`, `PlacementScanner.cpp:157-203`):** Calling `server->TraceFirePortal` in `Portal2HarnessImpl::Raycast` before `FindPortal(linkage, orange, true)` populates `m_hPrimaryPortal`/`m_hSecondaryPortal` fails/crashes on an unfired portal gun; accepting `res <= PORTAL_PLACEMENT_BUMPED` without a displacement bound lets black noportal strips within ~40u of a white tile or placement helper falsely read `portalable=True`; and under `MASK_SOLID | MASK_WATER`, unmarked `projected_wall_entity` bridges would be misclassified as `SURFACE_NOPORTAL`/`SURFACE_ENTITY`.
   - **Fix:** Replicate `PlacementScanner.cpp:188-201`'s `FindPortal` lazy-init guard before calling `TraceFirePortal`, require `(pinfo.finalPos - tr.endpos).Length() <= 16.0f` on `PORTAL_PLACEMENT_BUMPED`/`USED_HELPER`, and classify hits on `projected_wall_entity` explicitly as `SURFACE_BRIDGE = 8` (`portalable=false`).
6. **`SeenTracker` key collision & `ON_EVENT(RENDER)` coverage (`PuzzleAnnotate.cpp:211, 367-448`):** Packing `(emitter_mark << 4) | segment` collides whenever two unresolved child segments fall back to `emitter_mark == 0`, leaking `seen` across rooms and clobbering `world.py` `semantic_diff`. Additionally, updating funnel/bridge visibility only inside `InternalObserve` misses fields passed mid-action during multi-tick `GoTo`/`Move` sweeps.
   - **Fix:** Resolve parent `emitter_mark` deterministically via handle/nearest projector (and for any unparented fallback, derive a collision-free negative/high-bit key from quantized `(origin, endpoint)` hash), and update funnel/bridge visibility inside ONE shared helper invoked from both `ON_EVENT(RENDER)` (`PuzzleAnnotate.cpp:211`) and `InternalObserve`.

---

### 2.0b Unified Portal-Interaction Taxonomy (Continuous Fields vs. Discrete Throwables)

All portal-transiting PeTI mechanics split cleanly into **two orthogonal physical families** with uniform telemetry and math contracts:

- **Family A — Continuous Projected Fields (`Beam`, `Funnel`, `Bridge`):**
  - **One uniform invariant across all three:** The static wall/floor emitter stays in `MarkTable` (`env_portal_laser`, `prop_tractor_beam`, `prop_wall_projector`). All live projected segments (`segment = 0` primary, `segment >= 1` re-emitted) stay **outside** `MarkTable` in `GameState.{beams, funnels, bridges}` and carry an **identical provenance header**:
    - `int32 emitter_mark` — mark of the originating static emitter (or `0` if unresolved)
    - `int32 segment` — `0` for primary segment from emitter, `1+` for re-emitted segments
    - `FieldSource source` (`SOURCE_EMITTER = 0`, `SOURCE_PORTAL_BLUE = 1`, `SOURCE_PORTAL_ORANGE = 2`, `SOURCE_CUBE = 3`), projected in `world.py` as `.source: str` (`'emitter' | 'blue' | 'orange' | 'cube'`)
    - `bool visible`, `bool seen` — updated via shared `ON_EVENT(RENDER)` + `InternalObserve` helpers and keyed collision-free in `SeenTracker` / `SeenState` (Landmine #6).
  - **Provenance classification in C++ (zero new offsets):** Segment `0` sets `SOURCE_EMITTER`. For `segment >= 1`, compare segment start origin against `ReadPortal(false).center` (blue) and `ReadPortal(true).center` (orange) within portal radius (`<= 64u`) to stamp `SOURCE_PORTAL_BLUE` / `SOURCE_PORTAL_ORANGE`; for `BeamInfo` bounce segments, also check proximity to active reflective `prop_weighted_cube` → `SOURCE_CUBE`.
  - **Physical portal-exit distinction:** **Lasers** transform rigidly via `Portal.M` (`p' = (M @ [p, 1])[:3]`, `d' = M[:3, :3] @ d`), whereas **Funnels & Bridges** snap/re-center onto `partner.center` along `partner.normal`. Reporting live segments with uniform `.source` lets the agent query `f.source == 'orange'` / `b.source == 'blue'` / `beam.source == 'cube'` identically across all three field types while keeping exact `Portal.M` available for planning before portals are placed.

- **Family B — Discrete / Ballistic "Throwables" (`prop_weighted_cube`, `prop_monster_box`, `npc_portal_turret_floor`, `prop_paint_bomb`, + `info_paint_sprayer` ballistic droplet streams):**
  - World-space ballistic bodies (never child field segments). They retain their own entity identity/mark (or live droplet physics for sprayers) and transit linked portals rigidly via `Portal.M` (`p' = (M @ [p, 1])[:3]`, `v' = M[:3, :3] @ v`) under `bendy.physics.gravity`.
  - Actuated uniformly via the existing primitives: `grab()`, `place()`, `look_at() + use()` (e.g. dropping into a funnel or onto a turret), and `traverse(color, drop=obj)`. Gel droplet streams emitted by `info_paint_sprayer` transit linked portals via `Portal.M` and paint downstream walls/floors cleanly.

---

### 2.1 Excursion Funnels (`prop_tractor_beam` — 41.5%, 115 maps, 166 ents)

- **Perception (Family A):**
  - `prop_tractor_beam` is already in `kClassColors` (`PuzzleAnnotate.cpp:64`). Curate `m_bEnabled` (proven `[net]`) + force/polarity field (`G0.1`; `linearforce` is `±250` with 210 `SetLinearForce` inputs across the corpus).
  - Keep portal-spawned child funnel entities OUT of `MarkTable` (guard `IsHarnessMarkedEntity` via parent handle / `(0,0,0)` — **never** `targetname.empty()`, since 7/166 real BSP emitters are unnamed).
  - Emit active segments in `GameState.funnels` (`FunnelInfo`: unified provenance header `emitter_mark`, `segment`, `source`, `visible`, `seen` + `origin`, `endpoint`, `speed` — signed u/s where `+` = blue push along `origin→endpoint`, `-` = orange pull). `axis = normalize(endpoint - origin)`, `length`, `reversed`, and `flow_dir` are computed in `world.py`. Omit `radius` from proto if `G0.1` confirms constant PeTI cylinder radius (~54–64u).
  - **Player proprioception:** Expose `bool in_funnel = 18;` on `GameState` (`PlayerView.in_funnel`) from proven `CPortalPlayerLocalData` (`src/Utils/SDK/PlayerLocalData.hpp:88-89`, used in `Hud.cpp:873`, `Speedrun/Rules.cpp:559`): `m_hTractorBeam != INVALID_EHANDLE_INDEX || m_nTractorBeamCount > 0`.
  - **Egocentric:** Reuse `BeamPointsVisible` (`PuzzleAnnotate.cpp:176`) on `(origin, mid, endpoint)`; persist collision-free keys in `SeenState.seen_funnels`.
- **Portal Interaction:**
  - `Portal.M` in Python alone cannot determine primary termination or exit-side termination, and Portal 2 **re-centers** portal-projected funnels onto `partner.center` along `partner.normal` (`source = 'blue' | 'orange'`).
  - Preferred C++ sensing: read live engine-spawned child funnel segment(s) directly (`G0.1`). Fallback if no readable child endpoints exist: trace from emitter along forward (stopping on solid/glass/light-bridge, passing fizzlers/grating), and if hit lands inside an active linked portal oval (`|ly| <= 32, |lz| <= 56`), spawn `segment = 1` with `source = SOURCE_PORTAL_{BLUE|ORANGE}` at `partner.center` along `partner.normal` and trace to stop.
- **Actuation & Nav (`MacroExecutor.cpp` + `NavSkeleton.cpp`):**
  - *Native (0 LOC):* `goto(entry)` + `move(..., jump=...)` or `traverse()` to enter; `wait(ticks)` (`kMaxWaitTicks=600`, ~2500u at 250 u/s, no velocity zero) to coast; `look()` + `move(dir, ticks, jump=..., crouch=...)` to steer/exit; `shoot()` already detects `airborne = !pl->ground_entity()` (`MacroExecutor.cpp:1371, 1487`) and steps 1 tick (funnel-hopping works out of the box); `look_at(funnel_pt)` + `use()` drops a held Family B throwable cleanly into the funnel (do **not** hack `PlaceHeldProp`, whose floor trace and 32-tick zero-drift check rightly apply to seated placement).
  - *Surgical Fix (unified in CL2):* At top of `HandleGoTo` (`MacroExecutor.cpp:745-758`), fail fast in 0 ticks with existing `ResultCode::NOT_GROUND` (`harness.proto:86`) when `in_funnel && !pl->ground_entity()`, preventing 32–96+ ticks of zero-g thrashing. In `FollowTo:700-709`, skip `m_vecVelocity = {0,0,0}` and `kGoToSettle = 24` whenever `!pl->ground_entity() || launched || plan->code == NO_ROUTE`.
  - *Quarantined to `G0.1` (0 LOC unless reproduced):* vPhysics shadow `Wake` (`src/Cheats.cpp:450-469`) inside `HandleWait`/`HandleMove`; shortening `HandleUse` airborne `kSettle` from 20 to 4 ticks.

---

### 2.2 Hard Light Bridges (`prop_wall_projector` + `projected_wall_entity` — 35.4%, 98 maps, 160 ents)

- **Perception & Portal Interaction (Family A):**
  - Add `{"prop_wall_projector", {0, 220, 255}}` to `kClassColors` + curate enabled field (`G0.2`).
  - Keep runtime-spawned `projected_wall_entity` (0/277 in BSP; includes through-portal segments) OUT of `MarkTable` to prevent mark churn.
  - Emit active bridge quads in `GameState.bridges` (`BridgeInfo`: unified provenance header `emitter_mark`, `segment`, `source`, `visible`, `seen` + `corners[4]`). **Never** overload `SurfaceMark` (`bendy.panels`), which strictly means portalable surfaces.
  - In `world.py`, `Bridge` derives `center`, `normal`, `kind` (`'floor'` | `'wall'` | `'angled'`), `uv(u, v)`, and `world_to_uv(pt)` via shared quad helpers reused from `Panel` (zero duplicated Gauss-Newton).
  - Preferred C++ quad build: transform each `projected_wall_entity`'s top face (`z = OBBMaxs().z`) via `Math::AngleMatrix(abs_angles())` (~29 LOC; automatically covers both primary `source='emitter'` and portal-projected `source='blue'|'orange'` bridges, horizontal walkways and vertical shields). Fallback if OBBs are loose (`G0.2`): trace from emitter + linked portal with PeTI half-width `64u`.
  - **Egocentric & overlay:** Test visibility at `{center, corners[0..3]}` via `PointInFrame && MarkVisible` **without** `PanelVisible`'s backface dot check (`PuzzleAnnotate.cpp:157`), because translucent cyan bridges are visible from below and both sides. Persist collision-free keys in `SeenState.seen_bridges`. Do not draw wireframe bridge overlays (already bright glowing cyan in RGB).
  - **`Raycast` integration (Landmine #5):** Classify hits on `projected_wall_entity` as `SURFACE_BRIDGE = 8` (`portalable = false`).
- **Actuation & Nav (`NavSkeleton.cpp` + `MacroExecutor.cpp`):**
  - `FollowTo` rebuilds `NavSkeleton` fresh on every `GoTo` (`MacroExecutor.cpp:566-567`) using `MASK_PLAYERSOLID`. Contingent on `G0.2` confirming `projected_wall_entity` hits `MASK_PLAYERSOLID` with `normal.z > 0.95`:
    - Any bridge reachable by walk, step-up `<= 18u`, or drop `<= 128u` (`NavSkeleton.cpp:205-230`) carpets automatically — **including bridges over goo**, because `NavSkeleton.cpp:141-145` rejects floors only when `liq.endpos.z > tr.endpos.z` (goo *above* floor).
    - Detached/elevated bridges do **not** need special seeding (CUT): `pl->abs_origin()` seeds them automatically once Bendy lands on them, and unreachable bridges cannot be walked to anyway.
    - Edge safety: 128u PeTI bridge = 4 cells on the 32u lattice; `kGoToReach = 12u < 16u` (player half-width), so even an edge cell keeps Bendy's `±16u` hull supported.
    - Bridges `19u..45u` above floor: `goto` reaches edge (`REACHED_PROJECTION`), `move('forward', ticks, jump=True)` mounts, then `goto` walks cleanly.
    - `Place` (`DownTraceRest`/`CheckFairness`/`FindPlayerStandoff` all use `MASK_PLAYERSOLID`) and `ShootPortal` (`TraceFirePortal` passes through bridges) work natively (`G0.2`).
  - *Surgical Fix (+2 LOC):* Replace hard `assert(cells_[ni].nbr[d ^ 1] == kNoCell)` at `NavSkeleton.cpp:222` with `if (cells_[ni].nbr[d ^ 1] != kNoCell) continue;` to prevent `SIGABRT` when a portal-projected or 45° bridge aligns `<72u` from another walkable surface.

---

### 2.3 Aerial Faith Plates (`trigger_catapult` — 25.6%, 71 maps, 402 raw → 192 real)

- **Noise Filtering (`PuzzleAnnotate.cpp:80`, ~14 LOC):**
  - 210/402 (52%) corpus `trigger_catapult` entities are non-plate noise (`<empty>` 64, `fizN-brush`/`dfizzN-hurt` 60 w/ `playerspeed=96, physicsspeed=0`, `tube_N_catapult_N` 42, `*-helperTrigger` 12, `monN-vel_check` 5 w/ `onlyvelocitycheck=1`).
  - Reject in `IsHarnessMarkedEntity` iff: `!name || !*name`, OR `m_bOnlyVelocityCheck == true`, OR name contains `-helperTrigger`/`tube_`/`vel_check` or starts with `fiz`/`dfizz`, OR (`m_flPlayerVelocity < 150 && !hasLaunchTarget`). Retains **192/192** real plates with 0 noise. Do not mark `catapultN-catapult_arm`.
- **Perception (zero new proto msg):**
  - `m_bDisabled` is already curated (`EntitySnapshotter.cpp:162`). Add `m_flPlayerVelocity`, `m_flPhysicsVelocity`, `m_vecLaunchAngles`, `m_bOnlyVelocityCheck`, plus `m_hLaunchTarget` if `G0.5` confirms `EHANDLE` (if `string_t`, read directly via `SE(ent)->field<const char*>` or BSP `LUMP_ENTITIES` — Landmine #3).
  - Resolve `launchTarget` (329/330 resolve in corpus) to world origin `launch_target_pos` in `Portal2HarnessImpl` (~12 LOC) since `info_target` is unmarked.
  - `world.py:_project_state`: `{'active': bool, 'launch_target': np.ndarray | None, 'player_speed': float, 'physics_speed': float, 'launch_dir': np.ndarray}` (Fork 4A locked). Zero parabola/landing smuggling.
- **Actuation & Nav (`MacroExecutor.cpp:622-709`):**
  - *Proven Bug:* `FollowTo` currently zeroes `m_vecVelocity` and steps `kGoToSettle = 24` ticks at termination (killing catapult flight mid-air) or fights the launch with `W` for up to 400 ticks.
  - *Surgical Fix (unified in CL2):* Inside `FollowTo`'s 4-tick loop, detect external launch: `bool launched = !pl->ground_entity() && (vel.z > 200.0f || vel.Length2D() > 300.0f);` (normal `GoTo` never jumps and caps at 175 u/s; `DROP` edges have `vel.z <= 0` and `vxy <= 175`). Break immediately returning `OK` (`detail="launched vel=(...)"`) and skip velocity-zero & `kGoToSettle` whenever `!pl->ground_entity() || launched`. Identically fixes blue gel bounces and vertical funnel pickups!
  - `HandleWait` and `HandleMove` (incl. `stop_on='landed'`) preserve momentum natively for mid-flight coasting and air-control. Do not add `NavSkeleton` catapult avoidance (CUT).

---

### 2.4 Turrets (`npc_portal_turret_floor` — 10.8%, 30 maps, 235 ents)

- **Perception (Family B throwable, zero new proto msg):**
  - Already in `kClassColors` (`PuzzleAnnotate.cpp:61`) and `IsGrabbableClass` (`MacroExecutor.cpp:177`). **Never** filter by `targetname` (133/235 are unnamed).
  - Curate in `kCuratedStatusFields`: `m_lifeState` (`HDEM_BYTE`, `0` = alive), `m_bLaserOn`, `m_bEnabled`, `m_bSelfDestructing` (+ verified tipped field if `G0.5` surfaces one).
  - `world.py:_project_state`: `{'alive': bool, 'enabled': bool, 'tipped': bool, 'laser_on': bool}`. Compute `tipped` physically from `Entity.angles` (`R(angles)[2, 2] < 0.5`, i.e., tilt `>60°`) even if no datamap tipped bool exists. Facing direction is `forward(angles)`; standard range is `1024u` (217/235).
- **Actuation & Nav (0 C++ motor LOC):**
  - `NavSkeleton` (`MASK_PLAYERSOLID` includes `CONTENTS_MONSTER`) already treats turrets as solid obstacles; `Raycast` (`MASK_SOLID | MASK_WATER`) hits turrets as `SURFACE_ENTITY`.
  - `grab(turret)` works natively via `HandleUse` (`<= 96u`, `m_hAttachedObject`).
  - Document in `SKILL.md`: `place(pos)` calls `SeatEntity(..., QAngle{0, yaw, 0})` which stands a held turret **back upright** — to disable a grabbed turret, drop via raw `use()` (while moving/looking down), `traverse(color, drop=turret)`, or `place(pos, yaw=wall_yaw)` facing a wall. Carrying a cube shields turret bullets.

---

### 2.5 Moving Platforms & Pistons (`func_movelinear` — 49.5% raw → 95 real across 47 piston + 19 track maps)

- **Scope & Strict Surgical Filter (`PuzzleAnnotate.cpp:80`, ~20 LOC):**
  - Skip `func_tracktrain` entirely (88.6% elevator cars, 0% stock PeTI).
  - Add `{"func_movelinear", {255, 165, 0}}` to `kClassColors`. Mark a `func_movelinear` iff:
    1. Non-empty `targetname` NOT matching `elevator_door|lift_door|lower_clip|collision_stairs|^rbut|^mon\d+|^cp\d+`,
    2. Has **no child `func_movelinear`** (checked via `m_hMoveParent` scan across live `func_movelinear`s — eliminates 38 BEEmod inner telescoping rods `plN-pist1..K-1`), AND
    3. Name matches `(lift_platform|track_lift_movelinear|pist\d+)$`.
  - Captures **95/95 (100%)** of stock PeTI pistons (`pistonliftN-lift_platform`, 42), BEEmod leaf pistons (`plN-pistK`, 28), and stock PeTI track platforms (`railliftN-track_lift_movelinear`, 25) with **0** false positives.
- **Perception (zero new proto msg):**
  - Curate `m_vecPosition1`, `m_vecPosition2`, `m_flSpeed`, `m_toggle_state` (`HDEM_FIELD_TOGGLESTATE`).
  - *Quarantined to `G0.5` (+12 cond. LOC):* Verify whether `plN-pist3`'s `m_vecPosition1/2` is local-stage vs world coordinates before adding recursive `m_hMoveParent` summation.
  - `world.py:_project_state`: `{'start_pos': np.ndarray, 'end_pos': np.ndarray, 'speed': float, 'moving': bool, 'phase': 'start'|'end'|'to_end'|'to_start'}`.
- **Actuation & Nav — TWO Proven Surgical Fixes (+24 LOC):**
  1. **`FollowTo` moving-goal tracking (Landmine #4 — +6 LOC `NavSkeleton.cpp`, +10 LOC `MacroExecutor.cpp`):** `FollowTo` (`MacroExecutor.cpp:623-628`) checks `|feet.z - stand.z| <= 24u` against tick-0 `stand.z`, causing guaranteed stall on a `150 u/s` piston (`>24u` drift in 10 ticks). Fix: record `standSupportKey` in `NavSkeleton::PlanResult`; shift `stand` and remaining waypoints ONLY when `standSupportKey` is non-world and moves (so stepping OFF a moving piston onto static ground never drags the static goal).
  2. **`PlaceHeldProp` moving-support drift (+8 LOC `MacroExecutor.cpp:1252, 1323-1329`):** Over `kSeatSettle = 32` ticks (`0.53s`), a `100–150 u/s` mover carries a seated cube `53–80u > ~26u` tolerance, guaranteeing false `NOT_SEATED`. Fix: record `hitEntKey` + `hitStartOrigin` from `DownTraceRest`; add `curHitOrigin - hitStartOrigin` when seating post-`FreeGrab` and when computing `driftXY`/`driftZ`.
  - Detached `func_movelinear` seeding in `NavSkeleton::Build` is CUT (`pl->abs_origin()` + `kMaxDrop=128u` already covers every reachable platform). Riding via `wait(ticks)` works natively.

---

### 2.6 Gels — Repulsion / Propulsion / Conversion / Cleansing (15.9% union, 44 maps)

#### A. Fractional Addressing Compatibility (`Panel.uv()` vs. Blobby White Gel)
Fractional `(u, v)` addressing (`Panel.uv(u, v)` and `Panel.world_to_uv(pt)` in `py/testchamber/world.py:210-245`) is **100% Python-side helper math over 4-corner `Panel` quads**, whereas C++ `ShootPortalCmd` (`harness.proto:178-181`) takes ONLY a raw 3D world point `Vector3 target` (`bendy.shoot(color, pos)`). Therefore **arbitrary blobby/irregular white-gel patches are already 100% compatible with `bendy.shoot(color, pos)`** — no quad fitting, no `Panel` entry, and no `(u, v)` addressing is ever required!

#### B. Clean 3-Pillar Gel API (Zero `CPaintDatabase` Quad-Fitting or New Offsets)
World paintmap patch dumps and `CPaintDatabase` sigscanning are **CUT** (saves 300–500 brittle LOC). Gel perception stands on three zero-offset pillars:

1. **Pillar 1 — Gel Sources & Painted Props (Family B throwables/droplet streams):**
   - Add `{"info_paint_sprayer", {80, 200, 255}}` to `kClassColors`. Suppress `@pre_paint_sprayer` (136 static start-of-map splatters across 7 maps) and apply a lowest-index canonical gate for co-named PeTI dropper pairs (`paintdropperN-sprayer`/`pdN-sprayer`, stacked 40u apart — point-colocated, no AABB union needed).
   - Curate `info_paint_sprayer` active + `PaintType` (`G0.6`: `0`=bounce, `2`=speed, `3`=portal, `4`=cleanse) and `prop_weighted_cube.m_nPaintedPowerType` (detects painted cubes). Droplet streams transit linked portals via `Portal.M` (§2.0b).
   - **`prop_paint_bomb` (2.9% / 8 maps) quarantined to `G0.6`:** Mark only if `G0.6` confirms continuous bomb droppers do not churn `MarkTable::nextMark` unboundedly. Keep out of `IsGrabbableClass`. Do not mark `paint_sphere` (300+/map on 5 Gelocity maps).
2. **Pillar 2 — Blobby White-Gel Aiming via 0-Tick `Raycast` (`SURFACE_PORTAL_GEL = 9`):**
   - `HandleShoot` (`MacroExecutor.cpp:1417`) already calls `TraceFirePortal` + `portal_place` (works natively on white gel; verify in `G0.6`).
   - Fix `Portal2HarnessImpl.cpp:233` (`!(tr.surface.flags & SURF_NOPORTAL)`, which returns `false` on white-gel-painted black walls): when Bendy holds a portal gun, run lazy `FindPortal` init + local `TraceFirePortal(gun, tr.endpos + tr.plane.normal * 8.0f, -tr.plane.normal, false, 2, pinfo)` and return `portalable = true` iff `(res <= PORTAL_PLACEMENT_BUMPED && (pinfo.finalPos - tr.endpos).Length() <= 16.0f) || res == PORTAL_PLACEMENT_OVERLAP_*` (Landmine #5).
   - **Zero-offset white-gel classification:** When `TraceFirePortal` reports `portalable = true` on a brush whose underlying material is NOT a portalable tile (`(tr.surface.flags & SURF_NOPORTAL) || !IsWhiteTile(tr.surface.name)`), classify `surface_kind = SURFACE_PORTAL_GEL` (`hit.surface == 'portal_gel'`). Bendy sees an irregular white blob in RGB, runs 0-tick `hit = bendy.raycast(yaw, pitch)` (or a small `(yaw, pitch)` sweep), confirms `hit.portalable and hit.surface == 'portal_gel'`, and calls `bendy.shoot(color, hit.pos)`. When gunless (50% of maps), fall back to `!SURF_NOPORTAL && IsWhiteTile && !(contents & (WINDOW|GRATE|WATER|SLIME))`.
3. **Pillar 3 — Player Gel Proprioception (ZERO new offsets via existing SAR SDK):**
   - SAR already exposes `server->GetPortalLocal(pl)` (`src/Modules/Server.cpp:103`, `src/Utils/SDK/PlayerLocalData.hpp:12-21, 59, 76, 81, 86` — `m_paintedPowerType`, `m_cachedPaintPowerChoiceResults[4]`, `m_inAirState`, `m_bBouncedThisFrame`) **and** `Offsets::GetPaintPower` (`src/Offsets/Portal 2 9568.hpp:169`, used in `src/Features/Tas/TasPlayer.cpp:383-386`: `GetPaintPower(player, paintId).m_State == 1` for `ACTIVE_PAINT_POWER`), plus `pl->ground_entity()` (`src/Entity.hpp:107`).
   - Expose `PaintPower paint_power = 19;` (`PAINT_NONE=0, PAINT_BOUNCE=1, PAINT_SPEED=2, PAINT_PORTAL=3`) and `bool on_ground = 20;` on `GameState` → `me.paint_power: str | None` (`'bounce' | 'speed' | 'portal' | None`) and `me.on_ground: bool`.
   - `G0.6` verifies whether `m_PortalLocal.m_paintedPowerType` updates cleanly on gel entry/exit or lags on `m_paintedPowerTimer` (`PlayerLocalData.hpp:77`); if it lags, read `GetPaintPower(player, i).m_State == 1` (priority `BOUNCE > SPEED > PORTAL`, exact `TasPlayer.cpp:383-386` pattern, zero new offsets).

#### C. Gel Actuation & `MoveStop` Reflex on Existing `MoveCmd` (ZERO New Verbs, +30 LOC)
- **Existing `FollowTo` fixes (CL2):** Unified launch exit (§2.3) preserves blue-gel bounce velocity; 3-LOC adaptive reach `effReach = std::max(reachRadius, stepMoved2D * 0.6f)` fixes 600–800 u/s orange-gel overshoot.
- **Surgical `MoveStop` Reflex on `MoveCmd` (`harness.proto:142`, `MacroExecutor.cpp:790-859`):**
  - Supports `"run along orange gel and jump at the end / on blue"` cleanly without adding a 9th verb. Extend `MoveCmd` with one optional field `MoveStop stop_on = 5;` (`MOVE_STOP_NONE = 0` default, `MOVE_STOP_AIRBORNE = 1`, `MOVE_STOP_EDGE_JUMP = 2`, `MOVE_STOP_LANDED = 3`), exposed as `bendy.move(dir, ticks, *, jump=False, crouch=False, stop_on=None)`.
  - **Exact `HandleMove` specification (~30 LOC):**
    - `MOVE_STOP_NONE`: 100% unchanged (4-tick batches).
    - `stop_on != MOVE_STOP_NONE`: step **1 tick at a time** (up to `ticks <= kMaxMoveTicks = 400`, checking `PuzzleExit`, `PlayerAlive`, and gRPC cancel each tick; never zeroes `m_vecVelocity` on exit):
      - `MOVE_STOP_AIRBORNE`: return `OK` (`"airborne vel=(...)"`) on the first tick after stepping where `!pl->ground_entity()`.
      - `MOVE_STOP_LANDED`: track `bool sawAirborne = !startGrounded;`, flip `sawAirborne = true` once `!pl->ground_entity()`, and return `OK` (`"landed ..."`) on the first tick where `sawAirborne && pl->ground_entity() != nullptr` (prevents false tick-1 exit when called grounded with `jump=True`).
      - `MOVE_STOP_EDGE_JUMP`:
        1. If already `!pl->ground_entity()` at tick 0, step 1 tick and return `OK` (`"already airborne vel=(...)"`).
        2. If `!pl->ground_entity()` occurs naturally mid-run (e.g. automatic blue-gel bounce or clearing a sharp lip faster than 1 tick), clear framebulk immediately and return `OK` (`"bounce_jump vel=(...)"` if `m_inAirState == IN_AIR_BOUNCED`, else `"airborne vel=(...)"`).
        3. While grounded, test two local triggers each tick:
           - **(a) Blue gel pad:** `!crouch` AND active `BOUNCE_POWER` (`G0.6`-verified `m_PortalLocal.m_paintedPowerType == BOUNCE_POWER` or `GetPaintPower(pl, 0).m_State == 1`). *(Fires on tick 1 if starting on blue uncrouched, or on the exact tick Bendy runs from orange → blue; crouch-walking across blue uses `crouch=True` with `stop_on=None|'airborne'`.)*
           - **(b) Slope-aware player-hull lip / goo probe:** Trace down `24u` (`MASK_PLAYERSOLID`) from `feet + (0,0,8)` to get current floor `z0` & normal `n0` (`n0.z >= 0.7f`). Let horizontal unit vector `u` be `normalize(vel_xy)` when `speed2d >= 40 u/s` else camera-rotated wish dir from `dir`, and `horiz_step = std::clamp(speed2d * 0.05f, 18.0f, 36.0f)`. Predict plane height `expected_z = z0 - (n0.x * u.x + n0.y * u.y) / n0.z * horiz_step`, then issue **two separate traces** at `probeXY = feet_xy + u * horiz_step` (matching `NavSkeleton.cpp:97-99, 137-145`): (1) a player-hull `TraceHull` (`hmin, hmax`, `MASK_PLAYERSOLID`) from `(probeXY, expected_z + 32u)` down to `(probeXY, expected_z - 40u)` into `probeTr` (matching Source's `±16u` trailing-edge ungrounding so takeoff fires exact `18u..36u` before ungrounding and ignores floor seams), and (2) a `MASK_WATER` down-ray from `(probeXY, expected_z + 32u)` by `72u` into `liq`. Lip triggers iff `!probeTr.startsolid` (never false-jumps into an upward wall!) AND `(!hit || probeTr.plane.normal.z < 0.7f || expected_z - probeTr.endpos.z > 28.0f || (liqHit && liq.endpos.z > probeTr.endpos.z))`. *(Exact slope math: PeTI 27.9° downward stairs drop only `9.5u` at 175 u/s and `19.1u` at 800 u/s — strictly `< 28u`; upward 45° fling ramps track `expected_z` with `~0u` error and clear `hullLift ≈ 25u < 32u` until the true ramp lip!)*
        4. When (a) or (b) fires, hold `Jump = true` (keeping `dir` held) for up to `kJumpHold = 2` single ticks until `!pl->ground_entity()`, clear framebulk WITHOUT zeroing velocity, and return `OK` (`"bounce_jump vel=(...)"` / `"edge_jump vel=(...)"`). If `ticks` expires still grounded, clear framebulk and return `OK` (`me.on_ground` reports whether takeoff fired).

---

### 2.7 Goo / Glass / Grating + Multi-Bounce Lasers

#### A. Goo (76.5%) / Glass / Grating — Enriched `Raycast` (NO Static Brush Dumps)
- **Root defect (#6 §3):** `Portal2HarnessImpl.cpp:218` traces `MASK_OPAQUE`, making `Raycast` blind to glass (`CONTENTS_WINDOW`), grating (`CONTENTS_GRATE`), goo (`CONTENTS_WATER|SLIME`), light bridges, turrets (`CONTENTS_MONSTER`), and fizzlers — and clear glass, `metalgrate018`, `toxicslime*`, and `effects/fizzler*` all lack `SURF_NOPORTAL`.
- **Fix:** Switch default `Raycast` mask to **`MASK_SOLID | MASK_WATER`** (when `RaycastRequest.ignore_transparent == true`, Fork 1A locked, trace `MASK_OPAQUE` so Bendy can probe walls/white gel *behind* grating where portals pass!).
- Classify hits deterministically into `SurfaceKind`:
  1. `tr.m_pEnt` is `projected_wall_entity` → `SURFACE_BRIDGE` (`portalable=false`)
  2. `tr.contents & (CONTENTS_WATER | CONTENTS_SLIME)` or `surface.name` contains `slime`/`goo` → `SURFACE_GOO` (`portalable=false`)
  3. `surface.name` contains `fizzler` (or manual active-fizzler ray-OBB fallback iff `G0.6` shows `MASK_SOLID` misses active fizzler brushes) → `SURFACE_FIZZLER` (`portalable=false`)
  4. `tr.contents & CONTENTS_GRATE` or `surface.name` contains `grate` → `SURFACE_GRATING` (`portalable=false`)
  5. `tr.contents & CONTENTS_WINDOW` or `surface.name` contains `glass` → `SURFACE_GLASS` (`portalable=false`)
  6. `surface.name == "**studio**"` → `SURFACE_ENTITY` (`portalable=false`; still populate `hit_mark` on all entity hits, and let non-studio brush entities such as portalable `func_movelinear` heads fall through to step 7)
  7. Else evaluate `portalable` via `TraceFirePortal` (or `IsWhiteTile` fallback): if `portalable` and `((tr.surface.flags & SURF_NOPORTAL) || !IsWhiteTile(tr.surface.name))` → `SURFACE_PORTAL_GEL`; else if `portalable` → `SURFACE_PORTALABLE`; else `SURFACE_NOPORTAL`.
- Keep `NavSkeleton.cpp:141-145` (`MASK_WATER` goo rejection), `PuzzleAnnotate.cpp:107` (`MarkVisible` `MASK_OPAQUE`), and `LaserGeometry.cpp:39` (`ComputeBeamSegment` `MASK_OPAQUE`) intact.

#### B. Multi-Bounce Lasers (`env_portal_laser` — 50.9%, 141 maps)
- Primary `BeamInfo` + `Portal.M` + reflective cube pose (`local +X` exit) + `point_laser_target.powered` + RGB already solve single-bounce portal/cube chambers, but leave bounce `>= 1` blind to unmodeled black-wall/pillar occlusion and Portal 2's ~1–3° laser auto-aim snap.
- **Zero-confound & Family A unity:** Live rendered bounce segments are already drawn in RGB; exposing `(origin, forward, endpoint)` with unified `segment` + `FieldSource` leaks zero placement conclusions. `BeamInfo` adds `int32 segment = 7;` and `FieldSource source = 8;` unconditionally in CL2 (primary beams emit `segment = 0, source = SOURCE_EMITTER`).
- **Gate-decided branch (`G0.3` / Fork 3A locked):**
  - **Path 3A (KEEP if `G0.3` passes, +36 cond. LOC):** `DT_PortalLaser` has 9 SendTable fields (`condump001`) and spawns transient child `env_portal_laser` entities per bounce (`status_field_recon.md:165`). If `G0.3` confirms child entities expose exact start/end vectors via SendTable/DataMap, read them directly into `GameState.beams` with `segment >= 1` and `source` (`SOURCE_PORTAL_BLUE` | `SOURCE_PORTAL_ORANGE` | `SOURCE_CUBE`; **never** a single polyline `repeated Vector3 points`, because portal bounces are discontinuous!). Keep transient children out of `MarkTable`; key `SeenTracker` and `semantic_diff` with collision-free `(emitter_mark, segment)` / quantized-origin hash (Landmine #6).
  - **Path 3B (CUT — avoids ~90 LOC):** Do **NOT** build a custom C++ shadow ray-bouncer (portal oval + cube lens + auto-aim + glass physics is drift-prone liability).
  - **Path 3C (Fallback if `G0.3` fails Path 3A):** Keep primary-only `BeamInfo` (`segment=0, source=SOURCE_EMITTER`) + 2-LOC `prop_laser_relay` skip in `LaserGeometry.cpp` if `G0.3` shows `MASK_OPAQUE` stops on relays.

---

### 2.8 Remaining Stock PeTI Edge Cases

1. **`prop_monster_box` (1.4% live / 4 maps):** Already in `kClassColors` (`PuzzleAnnotate.cpp:45`) and `IsGrabbableClass` (`MacroExecutor.cpp:176`). Register `{"prop_monster_box", "m_bActivated", HDEM_BOOL}` in `kCuratedStatusFields`; project `{'cube_type': 'frankenturret', 'on_button': bool}` in `world.py`.
2. **`prop_floor_cube_button` (27.1%) / `prop_floor_ball_button` (6.1%) / `prop_under_floor_button` (1.1%):** Already marked, in `IsButtonClass`, and decoded by `world.py:56`. Register `"m_bButtonState"` (`HDEM_BOOL`) for all 3 classes in `kCuratedStatusFields` to defeat the `baseclass` skip trap (Landmine #3).
3. **`prop_testchamber_door` open/closed (95.7% / 265 maps):** Suppress 854/1,551 `airlock_door` noise entities in `IsHarnessMarkedEntity`. Read `open: bool` from `G0.4` server datamap bool (preferred, ~3 LOC) or zero-offset `MASK_PLAYERSOLID` doorway trace across `origin + (0,0,56) ± normal*24` (~8 LOC), and pack `open` into `observeLastVis` to fix delta starvation (Landmine #1).
4. **`trigger_portal_cleanser` fizzler deduplication (100% / 277 maps, 2,419 raw → med 2–3):**
   - Suppress pure scaffolding cleansers in `IsHarnessMarkedEntity`: `@exit_elevator_cleanser` (140), `*-fizz_invis`, `*-dn_fizz`, `*-lift_fizzler` (164). Keep `doorexit*-fizz`/`chdr*-fizz` (real active fizzlers that dissolve held cubes).
   - After fixing `MarkTable.cpp:152` to cube-only (Landmine #2), apply Fork 5A (locked): 10-line lowest-index canonical gate in `IsHarnessMarkedEntity` for co-named chamber fizzlers (`fiz21-brush` ×3, `barrierhazard7_brush` ×4) + ~8-line sibling world-AABB & visibility union in `PuzzleAnnotate`/`Portal2HarnessImpl` (PeTI fires `Enable`/`Disable` to all co-named brushes in lockstep, so `changeVersion` stays synchronized).

---

## 3. Minimal Proto, `WorldView`/`Bendy`, and `SKILL.md` Deltas + LOC Budget

### 3.1 Exact `harness.proto` Delta (+61 Core Lines, 0 Field Conflicts)

```protobuf
// --- Motor Reflex (CL4) ---
enum MoveStop {
  MOVE_STOP_NONE = 0;
  MOVE_STOP_AIRBORNE = 1;
  MOVE_STOP_EDGE_JUMP = 2;
  MOVE_STOP_LANDED = 3;
}
// MoveCmd (existing fields 1..4): add field 5
//   MoveStop stop_on = 5;

// --- Enriched Raycast (CL1) ---
// RaycastRequest (existing fields 1..2): add field 3 (Fork 1A locked)
//   bool ignore_transparent = 3;  // true => MASK_OPAQUE (probe walls/gel behind grating)

enum SurfaceKind {
  SURFACE_UNKNOWN = 0;
  SURFACE_PORTALABLE = 1;
  SURFACE_NOPORTAL = 2;
  SURFACE_GLASS = 3;
  SURFACE_GRATING = 4;
  SURFACE_GOO = 5;
  SURFACE_FIZZLER = 6;
  SURFACE_ENTITY = 7;
  SURFACE_BRIDGE = 8;
  SURFACE_PORTAL_GEL = 9;
}
// RaycastResponse (existing fields 1..7): add field 8
//   SurfaceKind surface_kind = 8;

// --- Unified Continuous-Field Provenance & Proprioception (CL2 / CL4) ---
enum FieldSource {
  SOURCE_EMITTER = 0;
  SOURCE_PORTAL_BLUE = 1;
  SOURCE_PORTAL_ORANGE = 2;
  SOURCE_CUBE = 3;
}

enum PaintPower {
  PAINT_NONE = 0;
  PAINT_BOUNCE = 1;
  PAINT_SPEED = 2;
  PAINT_PORTAL = 3;
}

// SeenState (existing fields 1..3): add fields 4-5 (wire-compatible with kSaveFormatVersion = 1)
//   repeated int32 seen_funnels = 4;
//   repeated int32 seen_bridges = 5;

// BeamInfo (existing fields 1..6): add unified provenance fields 7-8 (CL2; bounces populated iff G0.3 Path 3A)
//   int32 segment = 7;       // 0 = primary, 1+ = portal/cube bounce
//   FieldSource source = 8;  // SOURCE_EMITTER | SOURCE_PORTAL_{BLUE|ORANGE} | SOURCE_CUBE

message FunnelInfo {
  int32 emitter_mark = 1;
  int32 segment = 2;       // 0 = primary, 1+ = through-portal
  FieldSource source = 3;  // SOURCE_EMITTER | SOURCE_PORTAL_{BLUE|ORANGE}
  bool visible = 4;
  bool seen = 5;
  Vector3 origin = 6;
  Vector3 endpoint = 7;
  float speed = 8;         // signed linear_force (+ push/blue, - pull/orange)
  // float radius = 9;     // ONLY if G0.1 finds non-constant radius
}

message BridgeInfo {
  int32 emitter_mark = 1;
  int32 segment = 2;       // 0 = primary, 1+ = through-portal
  FieldSource source = 3;  // SOURCE_EMITTER | SOURCE_PORTAL_{BLUE|ORANGE}
  bool visible = 4;
  bool seen = 5;
  repeated Vector3 corners = 6;  // 4 world corners (same bilinear winding as SurfaceMark)
}

// GameState (existing fields 1..15): add fields 16-20
//   repeated FunnelInfo funnels = 16;   // CL2
//   repeated BridgeInfo bridges = 17;   // CL2
//   bool in_funnel = 18;                // CL2
//   PaintPower paint_power = 19;        // CL4
//   bool on_ground = 20;                // CL4
```

### 3.2 Python `WorldView` (`world.py`) & `Bendy` (`bendy.py`) API Delta

```python
# PlayerView adds:
#   in_funnel: bool
#   paint_power: str | None  # 'bounce' | 'speed' | 'portal' | None
#   on_ground: bool

# RaycastHit adds:
#   surface: str  # 'portalable'|'portal_gel'|'noportal'|'glass'|'grating'|'goo'|'fizzler'|'entity'|'bridge'|'unknown'

# Beam adds (Family A unified provenance header):
#   segment: int = 0
#   source: str = 'emitter'  # 'emitter' | 'blue' | 'orange' | 'cube'

@dataclass(frozen=True)
class Funnel:
    """Snapshot of one active excursion funnel segment."""

    emitter_mark: int
    segment: int
    source: str           # 'emitter' | 'blue' | 'orange'
    origin: np.ndarray
    endpoint: np.ndarray
    speed: float          # signed u/s (+ blue push along origin->endpoint, - orange pull)
    visible: bool
    seen: bool

    @property
    def length(self) -> float: ...
    @property
    def axis(self) -> np.ndarray: ...      # unit(endpoint - origin)
    @property
    def reversed(self) -> bool: ...        # speed < 0
    @property
    def flow_dir(self) -> np.ndarray: ...  # axis * sign(speed)
    def at(self, t: float) -> np.ndarray: ...

@dataclass(frozen=True)
class Bridge:
    """Snapshot of one active hard light bridge quad (walkable floor, vertical shield, or angled)."""

    emitter_mark: int
    segment: int
    source: str           # 'emitter' | 'blue' | 'orange'
    corners: np.ndarray   # shape (4, 3) float32
    visible: bool
    seen: bool

    @property
    def center(self) -> np.ndarray: ...
    @property
    def normal(self) -> np.ndarray: ...
    @property
    def kind(self) -> str: ...             # 'floor'|'wall'|'angled' via _panel_kind
    def uv(self, u: float, v: float) -> np.ndarray: ...
    def world_to_uv(self, pt: np.ndarray | Sequence[float]) -> tuple[float, float]: ...

# WorldSnapshot / Bendy add:
#   bendy.funnels -> list[Funnel]
#   bendy.bridges -> list[Bridge]
#   bendy.raycast(yaw, pitch, *, ignore_transparent=False) -> RaycastHit
#   bendy.move(dir, ticks, *, jump=False, crouch=False, stop_on=None) -> MacroResult
#   bendy.obs_ckpt('funnels' | 'bridges' | Funnel | Bridge, ...)
#   bendy._resolve_point supports Funnel (midpoint) and Bridge (center)
```

- **New `Entity.state` keys in `_project_state` (`world.py:43`):**
  - `prop_tractor_beam`: `{'active': bool, 'reversed': bool, 'speed': float}`
  - `prop_wall_projector`: `{'active': bool}`
  - `trigger_catapult`: `{'active': bool, 'launch_target': np.ndarray | None, 'player_speed': float, 'physics_speed': float, 'launch_dir': np.ndarray}`
  - `npc_portal_turret_floor`: `{'alive': bool, 'enabled': bool, 'tipped': bool, 'laser_on': bool}`
  - `func_movelinear`: `{'start_pos': np.ndarray, 'end_pos': np.ndarray, 'speed': float, 'moving': bool, 'phase': str}`
  - `info_paint_sprayer`: `{'active': bool, 'paint_type': 'bounce'|'speed'|'portal'|'cleanse'}`
  - `prop_weighted_cube`: adds `'paint_type'` when painted; `prop_monster_box`: `{'cube_type': 'frankenturret', 'on_button': bool}`
  - `prop_testchamber_door`: `{'open': bool}`

### 3.3 `.agents/skills/bendy/SKILL.md` Delta (~52 Lines)

- Document `me.in_funnel`, `me.paint_power`, `me.on_ground`, `bendy.funnels`, `bendy.bridges`, unified `.source` provenance (`'emitter'|'blue'|'orange'|'cube'`) across `beams`/`funnels`/`bridges`, `raycast(..., ignore_transparent=False)` + `hit.surface` (incl. `'portal_gel'`), `move(..., stop_on='airborne'|'edge_jump'|'landed')`, and new `.state` schemas.
- **Physical operating recipes (facts only, zero solver smuggling):**
  - *Portal taxonomy:* Continuous fields (`beams`, `funnels`, `bridges`) expose live portal-exiting segments with `.source in ('blue', 'orange')` (lasers transform via `Portal.M`, funnels/bridges re-center on `partner.center` along `partner.normal`); discrete throwables (cubes, turrets, gel streams) transit portals via `Portal.M`.
  - *Funnels:* Coast via `wait(int(dist / abs(f.speed) * physics.tickrate))`; steer/exit via `look()` + `move()`; `goto()` fails `NOT_GROUND` while floating; drop cubes into funnels with `look_at(pt)` + `use()` (not `place()`).
  - *Bridges:* `b.kind == 'floor'` is walkable via `goto(b.uv(u, v))` and supports `place()`; `b.kind == 'wall'` blocks bullets/movement; portals & lasers pass through bridges.
  - *Gels & blobby white gel:* `Panel.uv()` is only a helper for rectangular white panels; `shoot(color, pos)` takes any 3D point. On irregular white-gel blobs, inspect RGB, call 0-tick `hit = bendy.raycast(yaw, pitch)` to confirm `hit.portalable` (`hit.surface == 'portal_gel'`), and call `bendy.shoot(color, hit.pos)`.
  - *Orange/Blue gel & ledge reflex:* Run along orange gel and launch cleanly at a blue pad or ramp/ledge lip with `bendy.move('forward', 120, stop_on='edge_jump')` (returns mid-flight preserving momentum; follow with `wait()` or `move(..., stop_on='landed')`). Hold `crouch=True` on blue gel to suppress bounce.
  - *Faith plates & Turrets:* `goto(plate.pos)` halts immediately on launch preserving momentum. `place()` stands turrets back upright — disable by dropping with `use()`, `traverse(color, drop=turret)`, or `place(..., yaw=wall_yaw)`. Held cubes shield turret fire.
  - *Edge cases:* `prop_floor_cube_button` rejects spheres (unless `acceptsball`); `prop_floor_ball_button` requires spheres; upright Frankenturrets (`prop_monster_box`) hop when not on a button; ride moving pistons/platforms with `wait()`.

### 3.4 File-by-File LOC Budget (Audited Core = 650 LOC)

*(540 LOC audited base + 110 LOC for Unified `FieldSource` provenance, 3-pillar Gel API + proprioception, and `MoveStop` reflex.)*

| File | CL1 | CL2 | CL3 | CL4 | Core LOC | Conditional (Gate 0) |
|---|---:|---:|---:|---:|---:|---|
| `src/Features/Harness/harness.proto` | 15 | 31 | — | 15 | **61** | — |
| `src/Features/Harness/EntitySnapshotter.cpp` | 6 | 4 | 12 | 4 | **26** | — |
| `src/Features/Harness/MarkTable.cpp` | 4 | — | — | — | **4** | — |
| `src/Features/Harness/PuzzleAnnotate.cpp` | 28 | 45 | 35 | 14 | **122** | — |
| `src/Features/Harness/Portal2HarnessImpl.cpp` | 61 | 68 | 12 | 10 | **151** | +12 fizzler OBB (`G0.6`), +30 Path 3A lasers (`G0.3`), +12 piston chain (`G0.5`) |
| `src/Features/Harness/LaserGeometry.cpp` | — | — | — | — | **0** | +2 relay skip (`G0.3`) |
| `src/Features/Harness/NavSkeleton.cpp` | — | 2 | 6 | — | **8** | — |
| `src/Features/Harness/MacroExecutor.cpp` | — | 18 | 18 | 30 | **66** | +8 funnel shadow `Wake` / airborne `use` settle (`G0.1`) |
| `py/testchamber/world.py` | 16 | 54 | 32 | 18 | **120** | +4 (`G0.3` multi-bounce diff/keys) |
| `py/testchamber/bendy.py` | 5 | 27 | — | 8 | **40** | — |
| `.agents/skills/bendy/SKILL.md` | 5 | 14 | 15 | 18 | **52** | — |
| **TOTAL** | **140** | **263** | **130** | **117** | **650** | **+68 max conditional** |

### 3.5 Explicit Cuts & Rejected Complexity

| Rejected / Trimmed Item | Verdict | Reason & Savings |
|---|---|---|
| World paintmap patch dump / `CPaintDatabase` sigscan / blobby gel quad-fitting | **CUT** | RGB + 0-tick `Raycast` (`SURFACE_PORTAL_GEL`) + `shoot(color, hit.pos)` + `CPortalPlayerLocalData` proprioception cover all gel mechanics with 0 new offsets. **Avoids ~300–500 LOC.** |
| Static brush dumps for goo / glass / grating | **CUT** | Hundreds of split faces bloat proto/`SeenTracker`/tokens; enriched `Raycast` + `NavSkeleton` `MASK_WATER` + RGB suffice. **Avoids ~200+ LOC.** |
| Custom C++ multi-bounce laser tracer (Path 3B) | **CUT** | Re-implementing portal oval + lens + auto-aim + glass physics is drift-prone liability; primary + `Portal.M` + RGB suffice if `G0.3` fails Path 3A. **Avoids ~90 LOC.** |
| 9th `MacroRequest` verb for gel speed-jumps | **CUT** | Extending existing `MoveCmd` with optional `MoveStop stop_on` keeps the 8-primitive contract intact at ~30 LOC. |
| `func_tracktrain` support, `NavSkeleton` catapult avoidance, custom Hammer `func_movelinear` geometry fallback | **CUT** | 88.6% `func_tracktrain` are elevators (0% stock PeTI); strict PeTI+BEEmod allowlist gets 95/95 w/ 0 FPs; `FollowTo` launch exit handles plates cleanly. **Avoids ~115 LOC.** |
| `MarkTable.cpp` generic co-name dedup + AABB union for sprayers | **TRIM** | Over-engineered; PeTI sprayers are point-colocated (40u); lowest-index canonical gate in `IsHarnessMarkedEntity` + fizzler-only union saves **−25 LOC**. |
| Redundant proto fields (`FunnelInfo.{axis,radius}`, `BridgeInfo.{normal,center}`) | **TRIM** | 2-line NumPy properties in `world.py`. Saves **−25 LOC**. |
| Detached bridge & `func_movelinear` seeding in `NavSkeleton::Build` | **CUT** | `NavSkeleton.cpp:205-230` already discovers every reachable surface within `kStepClimb=18u` / `kMaxDrop=128u` from `pl->abs_origin()`; `seen`-seeding broke egocentric invariant. Saves **−16 LOC**. |

---

## 4. Gate 0 — Quarantined 5-Minute Live In-Game Recon Protocol

**BLOCKS CL1–CL4.** Run once using SAR's built-in recon commands (`sar_dump_server_classes`, `sar_dump_server_datamap`, `sar_list_ents`, `sar_ent_info`) plus short harness probes on the canonical `HIGH`-confidence maps below. Zero hardcoded offsets may be introduced to bypass a failed probe.

| Gate ID | Target Class / System | Canonical Map(s) | Exact Console / Harness Probe | Pass / Fail Branching Rule |
|---|---|---|---|---|
| **`G0.1`** | `CPropTractorBeam` (Excursion Funnels) | `workshop/1999070698235054343/1671048838`, `workshop/851598582915772938/1503504932` | 1. Dump SendTable + datamap of `prop_tractor_beam` (force/polarity, radius, endpoint, child handle).<br>2. Shoot linked portal into funnel → `sar_list_ents` + `ent_fire <tbeam> SetLinearForce -250`.<br>3. Step into funnel under harness pause/advance → run `wait(60)`, `move('right', 20)`, `look_at + use()` w/ cube, `grab(cube)`. | **Child ents/endpos found:** read engine directly; **absent:** use trace + portal-oval fallback.<br>**Radius constant:** omit `FunnelInfo.radius`; **variable:** keep field 9.<br>**Smooth drift & cube grab/drop:** 0 extra motor LOC; **shadow sleep or grab drift:** add cond. +8 LOC (`Wake` / 4-tick airborne settle). |
| **`G0.2`** | `CPropWallProjector` / `CProjectedWallEntity` (Hard Light Bridges) | `workshop/925933608038984203/1528060246`, `workshop/1999070698235054343/1671048838` | 1. `sar_list_ents` + dump SendTable/datamap on emitter & spawned bridge (enabled, classname, `OBBMins`/`OBBMaxs`, parent handle, portal clone).<br>2. Trace active bridge with `MASK_PLAYERSOLID`, `MASK_OPAQUE`, `MASK_SOLID`.<br>3. Smoke `goto` over goo, `place(bridge.center)`, `shoot` from/through bridge. | **`OBBMins`/`OBBMaxs` tight:** transform top face directly; **loose:** trace + 64u half-width fallback.<br>**`MASK_PLAYERSOLID` hits (`nz>0.95`) & `MASK_OPAQUE` passes:** `NavSkeleton`/`Place`/lasers confirmed green. |
| **`G0.3`** | `DT_PortalLaser` + `prop_laser_relay` (Multi-Bounce Lasers) | `sp_a2_laser_chaining`, `workshop/2020475078799287825/1686428355` | 1. Route laser through portal & off reflective cube → dump all 9 SendTable + datamap fields on primary & transient child `env_portal_laser`s.<br>2. Run `ComputeBeamSegment` (`MASK_OPAQUE`) across a `prop_laser_relay`. | **Child ents expose start/end vectors:** ship Path 3A bounce reader (+36 cond. LOC; populates `BeamInfo.{segment,source}`). **Absent:** take Path 3C (primary-only; never Path 3B).<br>**`MASK_OPAQUE` stops on relay:** add 2-LOC relay skip in `LaserGeometry.cpp`. |
| **`G0.4`** | `CPropTestChamberDoor` (Door Open State) | `workshop/1008186498344588142/1587302363`, `workshop/773991568444874262/1579996332` | 1. Dump full server+client datamap on `@exit_door` & `chdrN-door` before and after a real puzzle open (also check `logic_branch.m_bInValue`).<br>2. Test `MASK_PLAYERSOLID` trace across doorway center closed vs open. | **Server bool exists:** curate in `kCuratedStatusFields` (+3 LOC).<br>**Absent:** use `MASK_PLAYERSOLID` doorway trace (+8 LOC) + `observeLastVis` bit (Landmine #1). |
| **`G0.5`** | `CTriggerCatapult`, `CNPC_Portal_FloorTurret`, `CFuncMoveLinear` | `workshop/433820153439287144/1437124440`, `workshop/931567283150289173/1532030374`, `workshop/544150955166642086/1429853447`, `workshop/2020475078799287825/1686428355`, `workshop/40859876106313880/above_01` | 1. Dump `CTriggerCatapult` datamap (`m_hLaunchTarget` `EHANDLE` vs `string_t`) + verify `fiz19-brush` / `catapult13-helperTrigger` filter.<br>2. Dump `CNPC_Portal_FloorTurret` before/after grab, tip (`up_z < 0.5`), laser-kill.<br>3. Dump `CFuncMoveLinear` (`m_vecPosition1/2` coordinate space on `pl89-pist3`, `m_toggle_state`, `m_flSpeed`) + verify `elev_exit` rejected. | **Catapult target is `EHANDLE`:** resolve via `LookupEntity`; **`string_t`:** read `const char*`/BSP `LUMP_ENTITIES` (Landmine #3).<br>**`pl89-pist3` `m_vecPosition1/2` is local:** add +12 LOC `m_hMoveParent` world sum; **world:** 0 extra LOC. |
| **`G0.6`** | Gels, `CPortalPlayerLocalData` Paint, `MoveStop` Lip, `Raycast` Surfaces, Buttons & Monster Box | `workshop/922549774202969884/1522174181`, `workshop/576772997799874062/1337711824`, `sp_a3_end`, `workshop/433820153439287144/1437124440`, `workshop/797611191256573720/1553906433`, `workshop/14153868345963634232/1778260566`, `workshop/40859876106313880/above_01` | 1. Dump `info_paint_sprayer`, `prop_paint_bomb` (check mark churn on active bomb dropper!), `prop_weighted_cube.m_nPaintedPowerType`.<br>2. Compare `server->GetPortalLocal(pl).m_paintedPowerType` vs `GetPaintPower(pl, 0/2/3).m_State` across blue/orange/white gel entry & exit; verify `MoveStop` slope-projected lip trace does NOT false-trigger on PeTI 27.9° stairs (`1437124440`) or angled ramps.<br>3. Paint black wall white (`sp_a3_end`) → verify lazy-init `TraceFirePortal` (`<=16u` bump check) → `SURFACE_PORTAL_GEL` & `portal_place`.<br>4. Trace `MASK_SOLID \| MASK_WATER` on frosted glass, `metalgrate018`, `toxicslime`, and active `effects/fizzler`.<br>5. Confirm `m_bButtonState` on 3 floor button variants + `prop_monster_box.m_bActivated`. | **`m_paintedPowerType` tracks entry/exit cleanly:** read it directly; **lags on timer:** use SAR's `GetPaintPower(pl, i).m_State == 1` (`TasPlayer.cpp:383-386`, 0 new offsets).<br>**`prop_paint_bomb` bounded marks:** mark it; **churns `nextMark`:** leave unmarked.<br>**`MASK_SOLID` hits `effects/fizzler`:** cut 12-LOC manual fizzler ray-OBB loop; **misses:** keep OBB loop. |

---

## 5. Top 5 Design Forks — LOCKED Decisions (All Option A)

| # | Fork | Decision | Locked Option A Specification | Rejected Option B & Rationale |
|---|---|---|---|---|
| **1** | **`Raycast` through transparent barriers** (`glass`, `grating`, `fizzler`, `bridge`) | **LOCKED (Option A)** | Default `MASK_SOLID \| MASK_WATER` (stops & reports `SurfaceKind`) **plus** optional `RaycastRequest.ignore_transparent = 3` (`MASK_OPAQUE`, +8 LOC) | Single-mode `MASK_SOLID \| MASK_WATER` leaves Bendy unable to raycast-verify white gel or portalable tiles behind grating (where portals pass). |
| **2** | **Funnel & Bridge proto schema** | **LOCKED (Option A)** | `FunnelInfo` (8 fields) + `BridgeInfo` (6 fields, `corners[4]` only) with unified `FieldSource` provenance + `GameState.in_funnel` | Emitter-only `EntityState` saves ~240 LOC but leaves NumPy blind to funnel termination/portal re-centering (where `M @ origin` is wrong) and dynamic bridge `uv` extents. |
| **3** | **Multi-bounce lasers (`BeamInfo.{segment,source}`)** | **LOCKED (Option A)** | Unified `segment`/`source` fields on `BeamInfo`; **Gate-decided (`G0.3`):** ship Path 3A bounce reader (+36 cond. LOC) ONLY if `DT_PortalLaser` exposes bounce start/end vectors directly; else Path 3C (primary-only + relay skip) | Unconditional primary-only sacrifices free engine-exact multi-bounce if `DT_PortalLaser` already exposes it; Path 3B custom ray-bouncer remains permanently CUT. |
| **4** | **Faith plate `launch_target` exposure** | **LOCKED (Option A)** | Expose raw `launch_target` (`Vector3`), `player_speed`, `physics_speed`, `launch_dir` on `trigger_catapult.state` (gated on plate `seen` in `egocentric`, +12 LOC) | Omitting `launch_target` leaves 329/330 plates blind (their `launchDirection` is unused when `launchTarget` is set); raw target point has zero parabola smuggling. |
| **5** | **Split fizzler deduplication** (`trigger_portal_cleanser`) | **LOCKED (Option A)** | Cube-only `MarkTable.cpp:152` fix + lowest-index canonical gate + sibling AABB/visibility union in C++ (+18 LOC) | Leaving split chamber fizzlers raw produces 2–7 overlapping marks per fizzler in RGB screenshots and scene summaries. |

---

## 6. ROI-Ordered Implementation Ladder & Verification Plan

Ordered by `(corpus % unlocked × engineering leverage) / risk`:

1. **Gate 0 (0 shipped LOC — 5-Min Live Recon, BLOCKS CL1–CL4):** Execute `G0.1`–`G0.6` (§4) on the canonical maps and record exact field names & branch verdicts.
2. **CL1 — Universal Foundation & High-ROI Bugfixes (140 core LOC + 12 cond. | impacts 100% fizzlers, 95.7% doors, 76.5% goo, 34% button variants, glass/grating, white-gel portalability):**
   - Files: `harness.proto` (+15), `EntitySnapshotter.cpp` (+6), `MarkTable.cpp` (+4, Landmine #2), `PuzzleAnnotate.cpp` (+28), `Portal2HarnessImpl.cpp` (+61, Landmines #1/#5 + `SURFACE_PORTAL_GEL`), `world.py` (+16), `bendy.py` (+5), `SKILL.md` (+5).
   - Scope: 3 button variants + `prop_monster_box` curated fields; `prop_testchamber_door` `airlock_door` suppress + `open` w/ `observeLastVis` fix; fizzler scaffolding suppress + Fork 5A canonical dedup; enriched `Raycast` (`MASK_SOLID | MASK_WATER`, `SurfaceKind` incl. `SURFACE_BRIDGE` & `SURFACE_PORTAL_GEL`, Fork 1A `ignore_transparent`, `TraceFirePortal` w/ `FindPortal` init & `<=16u` bump check).
3. **CL2 — Continuous Fields (Unified Provenance) & Momentum Fixes (263 core LOC + 44 cond. | unlocks 41.5% funnels + 35.4% bridges + 50.9% lasers):**
   - Files: `harness.proto` (+31), `EntitySnapshotter.cpp` (+4), `PuzzleAnnotate.cpp` (+45, Landmine #6), `Portal2HarnessImpl.cpp` (+68), `NavSkeleton.cpp` (+2, `:222` `assert`→guard), `MacroExecutor.cpp` (+18, unified `HandleGoTo` `NOT_GROUND` + `FollowTo` launch exit + airborne/`NO_ROUTE` no-zero/no-settle + high-speed `effReach`), `world.py` (+54), `bendy.py` (+27), `SKILL.md` (+14); plus conditional `G0.3` Path 3A (`+36`) and `G0.1` funnel fixes (`+8`).
   - Scope: `FieldSource` unified provenance across `BeamInfo`/`FunnelInfo`/`BridgeInfo`, `GameState.in_funnel`, `SeenState.{seen_funnels,seen_bridges}` with shared `RENDER`/`Observe` visibility & collision-free keys; unified momentum/funnel motor fixes; conditional multi-bounce laser read / relay skip.
4. **CL3 — Faith Plates, Turrets & Moving Platforms/Pistons (130 core LOC + 12 cond. | unlocks 25.6% faith plates, 10.8% turrets, ~24% stock/BEEmod pistons & track platforms):**
   - Files: `EntitySnapshotter.cpp` (+12), `PuzzleAnnotate.cpp` (+35), `Portal2HarnessImpl.cpp` (+12, Landmine #3), `NavSkeleton.cpp` (+6, Landmine #4 `standSupportKey`), `MacroExecutor.cpp` (+18, moving-goal `FollowTo` + moving-support `PlaceHeldProp`), `world.py` (+32), `SKILL.md` (+15); plus conditional `G0.5` piston parent-chain sum (`+12`).
   - Scope: `trigger_catapult` 52%-noise filter + launch fields (Fork 4A); `npc_portal_turret_floor` curated fields + physical `up_z < 0.5` tipped check; strict PeTI+BEEmod `func_movelinear` filter + moving-platform nav/place fixes.
5. **CL4 — Gels, Proprioception, `MoveStop` Reflex & Phase-2 Verification Gate (117 core LOC + smoke suite | completes 15.9% gel chambers & speed/bounce reflexes):**
   - Files: `harness.proto` (+15), `EntitySnapshotter.cpp` (+4), `PuzzleAnnotate.cpp` (+14), `Portal2HarnessImpl.cpp` (+10), `MacroExecutor.cpp` (+30, `HandleMove` `MoveStop` reflex), `world.py` (+18), `bendy.py` (+8), `SKILL.md` (+18), plus `py/testchamber/smoke.py` live gates.
   - Scope: `info_paint_sprayer` (`@pre_paint_sprayer` suppress + canonical pair dedup + `active`/`paint_type`), `prop_weighted_cube.m_nPaintedPowerType`, `G0.6`-gated `prop_paint_bomb`, `GameState.{paint_power,on_ground}`, `MoveCmd.stop_on` (`airborne`/`edge_jump`/`landed`), and full Phase-2 smoke gates.

### Verification Plan (`make`, `ruff`, `pytest`, + Live `py/testchamber/smoke.py`)

Each CL must pass `make -j$(nproc)` (0 warnings in `Harness/`), `ruff check`, offline `pytest -v py/tests` (unit tests for `Funnel`/`Bridge` NumPy geometry & `.source`, `_project_state`, `semantic_diff`, `RaycastHit.surface`, `MoveStop` mapping), and live Portal 2 smoke gates on canonical `HIGH`-confidence Workshop maps in **both `obs_mode=global` and `obs_mode=egocentric`** plus **`.p2sav` `save()`/`load()` round-trip** (verifying `MarkTable` + `SeenState.{seen_funnels,seen_bridges}` persistence):

| Smoke Gate | Canonical Map | Verified Invariants |
|---|---|---|
| **G5 (Foundation & `Raycast`)** | `workshop/1008186498344588142/1587302363` + `workshop/797611191256573720/1553906433` | Split fizzler dedup (`fiz21-brush` ×3 → 1 mark w/ full bounds), `airlock_door` hidden, `door.state['open']` flips on real open, `Raycast` classifies `glass`/`grating`/`goo`/`fizzler` & `ignore_transparent=True` sees portalable tile behind grating. |
| **G6 (Funnel + Bridge + Portal Provenance)** | `workshop/1999070698235054343/1671048838` + `workshop/925933608038984203/1528060246` | `bendy.funnels` primary (`source='emitter'`) + through-portal segment (`source='blue'|'orange'`) + polarity flip; `me.in_funnel` true while floating; `goto` fails fast `NOT_GROUND`; `wait`/`move`/`look_at+use` succeed; `bendy.bridges` `source` + `uv()` match `NavSkeleton` walk over goo + `place(bridge.center)` OK + `Raycast` reports `bridge`; `egocentric` + `.p2sav` round-trip preserves `seen_funnels`/`seen_bridges`. |
| **G7 (Faith Plate + Turret + Mover)** | `workshop/931567283150289173/1532030374` + `workshop/2020475078799287825/1686428355` + `workshop/40859876106313880/above_01` | `fiz19-brush` & `elev_exit` filtered out; `goto(plate.pos)` exits on launch w/ velocity intact; turret grabbed & tipped (`tipped=True`); `goto` onto/off moving `raillift` + `place()` on moving platform succeed; 3 floor button variants flip `pressed`. |
| **G8 (Gels, White-Gel Portal & `MoveStop` Reflex)** | `workshop/922549774202969884/1522174181` + `workshop/433820153439287144/1437124440` + `sp_a3_end` | `pd{15,23,41}-sprayer` 6→3 dedup; `me.paint_power` (`'speed'`/`'bounce'`) & `me.on_ground` track live state; `move('forward', 120, stop_on='edge_jump')` runs orange gel and fires jump on blue pad / lip without zeroing velocity (and does NOT false-trigger on PeTI 27.9° stairs in `1437124440`); `move(..., stop_on='landed')` stops on landing; white-gel-painted black wall returns `Raycast.portalable=True`, `surface='portal_gel'`, and accepts `shoot(color, hit.pos)`. |
