# Gate 0 Live In-Game Recon Report — TestChamber Phase 2

**Date:** 2026-12-05 | **Engine:** Portal 2 (9568), Linux 32-bit, `sar.so` at `d080940c` | **Zero hardcoded offsets** (every field verified via `server_classes.json` / `client_classes.json` / `server_datamap.json` / `client_datamap.json` + live `EntField::getServerOffset` / `datamap_t` / SAR SDK probes).

Raw logs preserved at `/tmp/gate0_results.txt`, `/tmp/gate0_followup_results.txt`, `/tmp/gate0_schemas/*.json`.

---

## 1. Master Gate 0 Verdict Table

| Gate | Target | Live Probe Status | Explicit Branch Verdict (vs §4 of `testchamber_phase2_elements_design.md`) | LOC / Design Delta for CL1–CL4 |
|---|---|---|---|---|
| **`G0.1`** | `prop_tractor_beam` / `projected_tractor_beam_entity` / `trigger_tractorbeam` | **PASS** (`1671048838`, `1503504932`) | **Child ents/endpos:** **ENGINE DIRECT** (no trace/portal-oval fallback).<br>**Radius:** **CONSTANT `55.0u`** -> **OMIT `FunnelInfo.radius`** (note `55.0u`, not `54u`/`64u`).<br>**Motor:** vPhysics shadow **does NOT sleep** (`wait(60)` rides `122.8 u/s`, `move('right',20)` exits `59u`), BUT `HandleUse` hardcodes `kSettle=20` ticks (`~41u` funnel drift) -> **TAKE +8 cond. LOC airborne settle guard** (`!OnGround ? 1 : kSettle`). | **CL2:** Read `projected_tractor_beam_entity` + `trigger_tractorbeam` directly; map `m_hTractorBeam` (`trigger_tractorbeam`) -> emitter mark via 2 handle hops; add airborne settle guard in `HandleUse` (+8 LOC). |
| **`G0.2`** | `prop_wall_projector` / `projected_wall_entity` | **PASS** (`1528060246`, `1671048838`) | **Geometry:** `OBBMins`/`OBBMaxs` are **RAZOR-TIGHT** (`solid=5`, world-rotated), and `m_vecStartPoint`/`m_vecEndPoint`/`m_flWidth=64.0` (±32u, **NOT ±64u!**) give exact 4 corners for any orientation (horiz/vert/portal clone).<br>**Traces (CRITICAL SURPRISE):** **ALL 4 MASKS (`MASK_OPAQUE` included!) HIT `projected_wall_entity`** (`surf="hard_light_bridge"`, `sflg=0x0000`, `nz=1.000`). `goto` over goo / `place(bridge.center)` / `shoot` from bridge **ALL PASSED**. | **CL1:** Landmine #5 `SURFACE_BRIDGE` (`portalable=false`) is **mandatory** (`sflg=0x0000`!); skip `projected_wall_entity` in `ignore_transparent=true`.<br>**CL2:** Skip `projected_wall_entity` in `LaserGeometry.cpp` `ComputeBeamSegment`; use half-width `m_flWidth * 0.5 = 32.0u`. |
| **`G0.3`** | `env_portal_laser` + `prop_laser_relay` | **PASS** (`sp_a2_laser_chaining`, `1686428355`) | **Multi-bounce:** **FAIL Path 3A -> TAKE Path 3C (primary-only, 0 of +36 cond. LOC; never Path 3B).** Portal transit spawns **ZERO** child `env_portal_laser` entities; primary `m_vEndPoint` extends into unfolded virtual space behind the portal (`y: 1784 -> 3720`).<br>**Relay trace:** Stock `prop_laser_relay` **STOPS `MASK_OPAQUE`** (`frac=0.4373`, `surf="**studio**"`) -> **TAKE +2 LOC relay skip** (+ bridge skip) in `LaserGeometry.cpp`. | **CL2:** Keep primary-only `ComputeBeamSegment` (Path 3C, saves −36 LOC) + add +2 LOC skip for `prop_laser_relay` and `projected_wall_entity`. |
| **`G0.4`** | `prop_testchamber_door` | **PASS** (`1587302363`, `1579996332`) | **Server bool EXISTS:** `CPropTestChamberDoor.m_bIsOpen` (`bool`, datamap-only) flips `0 -> 1` in lockstep with real puzzle button open and `MASK_PLAYERSOLID` passability (`0.429 -> 1.000`). -> **TAKE curated server bool (+3 LOC); CUT +8 LOC doorway trace & CUT Landmine #1 `observeLastVis` bit.** | **CL1:** Register `{"prop_testchamber_door", "m_bIsOpen", HDEM_BOOL}` (+3 LOC, saves −8 LOC + Landmine #1 complexity); keep `airlock_door` suppression. |
| **`G0.5`** | `trigger_catapult`, `npc_portal_turret_floor`, `func_movelinear` | **PASS** (`1437124440`, `1532030374`, `1429853447`, `1686428355`, `above_01`) | **Catapult target:** `m_hLaunchTarget` IS **`FIELD_EHANDLE`** (`[net]+[dm]`) -> resolve via `entityList->LookupEntity` (0 `string_t`/BSP work). Note: real Hammer plates on `above_01` have empty `targetname=""`.<br>**Turret:** No tipped bool; tipping sets **`m_lifeState` `0->2` (`LIFE_DEAD`)** while `m_bLaserOn`/`m_bEnabled`/`m_bIsDead` stay `1/1/0`! Use `m_lifeState==0 && m_bEnabled && !m_bSelfDestructing && up_z>=0.5`.<br>**MoveLinear:** `pl89-pist2/3` `m_vecPosition1/2` ARE **LOCAL-STAGE** -> **TAKE +12 cond. LOC `m_hMoveParent` chain sum**. **CATCH:** `m_toggle_state` stays `0` in motion; `m_movementType` flips `0->1` and `m_flSpeed` is on `CBaseEntity`. `elev_exit` cleanly rejected. | **CL3:** Catapult filter must allow empty `targetname` when `hasLaunchTarget || playerSpeed >= 150`; turret curates `m_lifeState` (`HDEM_BYTE`) + `m_bEnabled`/`m_bSelfDestructing`/`m_bCarriedByPlayer`; mover adds +12 LOC parent-chain sum & reads `m_movementType`/`m_vecFinalDest`/`vel` instead of `m_toggle_state`. |
| **`G0.6`** | Gels, Paint Proprioception, Stairs, `Raycast` Surfaces, Buttons & Monster Box | **PASS** (`1522174181`, `1337711824`, `sp_a3_end`, `1437124440`, `1553906433`, `1686428355`, `1778260566`, `above_01`) | **`prop_paint_bomb`:** Churned 8 `(idx,serial)` in 4s -> **LEAVE UNMARKED**.<br>**Player paint:** `m_PortalLocal.m_PaintedPowerType` stayed `4` on orange & blue gel -> **MUST use `Offsets::GetPaintPower(pl, i).m_State == 1`** (0 new offsets).<br>**Cube paint:** Field is **`m_nCurrentPaintedType`** (or `m_iPaintPower`), **NOT** `m_nPaintedPowerType`!<br>**White gel on black wall:** `sflg=0x0820` (`SURF_NOPORTAL`) persists; lazy-init `TraceFirePortal` returns `ret=1, res=2, d_sw=0.00` & `shoot` OK -> **CONFIRMS `SURFACE_PORTAL_GEL`**.<br>**Active fizzler:** Missed by ALL 4 masks (`MASK_SOLID\|WATER` passes) -> **KEEP +12 LOC manual fizzler OBB loop**.<br>**Grating (`metalgrate018`):** Uses `CONTENTS_PLAYERCLIP` (missed by `MASK_SOLID\|WATER`, hit by `MASK_PLAYERSOLID`); glass/frosted-glass & toxicslime hit `MASK_SOLID\|WATER`.<br>**Floor buttons:** All 3 variants share `DT_PropFloorButton.m_bButtonState` (verified `0->1` live).<br>**`prop_monster_box`:** Has **NO `m_bActivated`** (inherits `CPhysicsProp`: has `m_bHeld`/`m_bIsABox`/`m_bForcedAsBox`).<br>**Stairs (`1437124440`):** 27.9° ramp + 13.6° top easing safe under `MASK_PLAYERSOLID` (`MoveStop` MUST use `MASK_PLAYERSOLID`, not `MASK_OPAQUE`). | **CL1:** Keep +12 LOC fizzler OBB loop; do NOT register `m_bActivated` on `prop_monster_box`; curate `m_bButtonState` (`HDEM_BOOL`) on 3 floor button variants; **FIX Landmines #7 & #8 in `EntitySnapshotter.cpp` (below!)**.<br>**CL4:** Curate `prop_weighted_cube.m_nCurrentPaintedType` (`HDEM_INT32`); read `Offsets::GetPaintPower(pl, i).m_State == 1`; leave `prop_paint_bomb` unmarked. |

---

## 2. Two Critical Bonus Engine Landmines Found Live in `EntitySnapshotter.cpp` (CL1 Must-Fixes)

Both were caught directly in live `harness.observe()` outputs during Gate 0 and would silently corrupt Phase 2 state if left unfixed:

1. **Landmine #7 — Packed 1-Byte SendTable Bool Bleed (`EntitySnapshotter.cpp:200, 313, 378`):**
   - `DiscoverSendTableFields` maps every `DPT_Int` prop to `HDEM_INT32` (4 bytes), so `ReadFields` executes `memcpy(dst, (const char*)se + fs.srcOffset, 4)`.
   - On 1-byte `bool` fields packed consecutively in C++ structs, the upper 3 bytes bleed adjacent bools!
   - **Live proof:** On `prop_tractor_beam` (`1671048838` & `1503504932`), `m_bNoEmitterParticles` (`bool@1252 = 0`) was observed as **`65536` (`0x00010000`)** because `m_bUse128Model` (`bool@1254 = 1`) bled into byte `+2`.
   - **Affected Phase 2 classes:** `DT_PortalLaser` (`m_bLaserOn@1944`, `m_bIsLethal@1945`, `m_bIsAutoAiming@1946`, `m_bShouldSpark@1947`), `DT_PaintSprayer` (`m_bActive@904`, `m_bSilent@905`, `m_bDrawOnly@906`), `DT_NPC_Portal_FloorTurret` (`m_bOutOfAmmo@4332`, `m_bLaserOn@4333`, `m_bIsFiring@4334`), `DT_Trigger_TractorBeam` (`m_bReversed@1016..1019`). Reading `m_bLaserOn=0` when `m_bShouldSpark=1` returns `16777216` (`bool(...) == True`)!
   - **Fix (~4 LOC in `EntitySnapshotter::InitSlot` + `ReadFields`):** `EntField::getServerOffset` ALREADY overrides SendTable types with datamap types (`EntField::Type::BOOL`, `CHAR`, `SHORT`). Store a `srcSize` / `isBool` flag (or narrow `fs.size` / zero-extend 1 byte into 4-byte `dst` when `val.second == EntField::Type::BOOL || val.second == EntField::Type::CHAR`, and also handle `HDEM_BOOL` cleanly).
2. **Landmine #8 — `schemaDiscovered` Never Resets & Late-Spawned / Multi-Map Classes Get Empty Layouts (`EntitySnapshotter.cpp:41, 284`):**
   - `EntitySnapshotter::DiscoverSchema()` returns immediately after the first map (`if (schemaDiscovered) return;`). In `InitSlot()`, any entity class absent on Map 1 tick 0 calls `GetOrAddClass(slot.className)` without `RegisterClassSchema` or `DiscoverSendTableFields`, leaving `classes[cid].fields` **empty** (`fieldBufSize == 0`).
   - **Live proof:** In a single process running 4 maps, `prop_floor_cube_button` (present on Map 1) had full `pos` + `m_bButtonState`, whereas `env_portal_laser` (Map 2), `npc_portal_turret_floor` & `prop_under_floor_button` (Map 3), and `prop_floor_ball_button` (Map 4) ALL reported **`vis=True seen=True pos=(0.0, 0.0, 0.0) ang=(0.0, 0.0, 0.0) fields={}`**! Dynamically spawned classes (`projected_wall_entity`, `projected_tractor_beam_entity`, `trigger_tractorbeam`, dropper cubes if none at tick 0) hit the exact same bug even on Map 1.
   - **Fix (~6 LOC in `EntitySnapshotter::InitSlot`):** Before building `classLayouts[cid]`, if `classes[cid].fields.empty()`, lazily call `RegisterClassSchema(slot.className)`, `DiscoverSendTableFields(slot.className, sc->m_pTable)`, and apply matching `kCuratedStatusFields` entries. (Also consider resetting `schemaDiscovered = false` on map change if clean schema rebuild per map is preferred.)

---

## 3. Detailed Gate-by-Gate Findings & Verified Schemas

*(Offsets listed below are for cross-checking struct layout/packing only — CL1–CL4 MUST resolve every field dynamically via `EntField::getServerOffset` or existing SAR SDK methods, never hardcoded offsets.)*

### G0.1 — Excursion Funnels (`CPropTractorBeamProjector` / `CProjectedTractorBeamEntity` / `CTrigger_TractorBeam`)

**Maps tested:** `workshop/1999070698235054343/1671048838` (`tbeam51011-tbeam`), `workshop/851598582915772938/1503504932` (`tbeam6-tbeam`).

- **Emitter `prop_tractor_beam` (`CPropTractorBeamProjector` / `DT_PropTractorBeamProjector` -> `DT_BaseProjector`):**
  - `m_bEnabled`: `bool` (`[net]`+`[dm]`, `@1224`) — `0` off, `1` on.
  - `m_hFirstChild`: `EHANDLE` (`[net]` on `DT_BaseProjector` + `[dm]` `CBaseProjector`, `@1228`) — `none` when disabled; points to primary `projected_tractor_beam_entity` (`[50]`) when enabled. *(Skipped by `DiscoverSendTableFields` `baseclass` check!)*
  - `m_flLinearForce`: `float` (`[net]`+`[dm]`, `@1236`) — `250.0` (blue/forward), `-250.0` (orange/reversed) after `ent_fire tbeam6-tbeam SetLinearForce -250`.
  - `m_vEndPos`: `Vector` (`[net]` only, `@1240`) — `(0,0,0)` when disabled; `(448.0, 765.87, 448.0)` when enabled.
- **Projected segment `projected_tractor_beam_entity` (`CProjectedTractorBeamEntity` / `DT_ProjectedTractorBeamEntity` -> `DT_BaseProjectedEntity`):**
  - `m_hOwnerEntity`: `EHANDLE` (`[net]`+`[dm]` `CBaseEntity`, `@332`) — points to originating `prop_tractor_beam` (`[225]`) on **both** primary (`[50]`) and portal-projected clone (`[61]`).
  - `m_hTractorBeamTrigger`: `EHANDLE` (`[net]`+`[dm]`, `@980`) — points to paired `trigger_tractorbeam` (`[55]` / `[62]`).
  - `m_vecStartPoint` (`Vector`, `@940`), `m_vecEndPoint` (`Vector`, `@952`) — `[net]`+`[dm]` on `CBaseProjectedEntity`:
    - Primary `[50]`: `(448.0, 380.0, 448.0) -> (448.0, 765.87, 448.0)`
    - Portal clone `[61]` (blue `(448,768,448)` -> orange `(1408,576,192)`): `(1407.87, 576.0, 192.0) -> (2.13, 575.87, 192.0)`
  - `m_hHitPortal` (`EHANDLE`, `@884`), `m_hSourcePortal` (`EHANDLE`, `@888`), `m_hChildSegment` (`EHANDLE`, `@964`): `[50].m_hHitPortal=[57]prop_portal`, `[50].m_hChildSegment=[61]`, `[61].m_hSourcePortal=[222]prop_portal`.
- **Physics volume `trigger_tractorbeam` (`CTrigger_TractorBeam` / `DT_Trigger_TractorBeam` -> `DT_BaseVPhysicsTrigger`):**
  - `m_vStart` (`Vector`, `@984`), `m_vEnd` (`Vector`, `@996`), `m_flRadius` (`float`, `@1012`), `m_linearForce` (`float`, `@1008`), `m_linearLimit` (`float`, `@936`), `m_bReversed` (`bool`, `@1016`), `m_bFromPortal` (`bool`, `@1017`), `m_bToPortal` (`bool`, `@1018`), `m_hProxyEntity` (`EHANDLE`, `@980`), `m_bDisabled` (`bool`, `@884`) — ALL `[net]`+`[dm]`.
  - **Radius:** Constant **`55.000`** on both primary `[55]` and portal clone `[62]`; collision OBB `mins=(0,-55,-55) maxs=(len,55,55)`. **Note:** `55.0u`, not `54u`/`64u`.
  - **Polarity reversal nuance (`SetLinearForce -250`):** `projected_tractor_beam_entity` keeps emitter->wall `m_vecStartPoint`/`m_vecEndPoint`, whereas `trigger_tractorbeam` **swaps `m_vStart` and `m_vEnd`** (`(448,765.87,448) -> (448,380,448)`), sets `m_bReversed=1`, flips `m_linearForceAngles` `90 -> 270`, and keeps `m_linearForce = +250.0` (magnitude). Actual player cruise speed cap is `m_linearLimit = 125.0 u/s`.
  - **Portal flags:** `[55]` has `m_bToPortal=1, m_bFromPortal=0`; `[62]` has `m_bFromPortal=1, m_bToPortal=0`.
- **Live Bendy inside active funnel (`1503504932`):**
  - `CPortalPlayerLocalData`: `m_hTractorBeam` (`EHANDLE`, `@392`) = **`[55] trigger_tractorbeam`** (NOT `prop_tractor_beam`!), `m_nTractorBeamCount = 1`, `ground = none`, `m_InAirState = 3`. Resolve emitter mark via `trigger_tractorbeam.m_hProxyEntity -> projected_tractor_beam_entity.m_hOwnerEntity -> prop_tractor_beam`.
  - `wait(60)`: `(445.3, 500.8, 409.7) vel=(34.1, 117.9, 7.8)` -> `(448.0, 639.5, 412.0) vel=(0.4, 122.8, 0.1)` (`dy=+138.7u`, centered on `x=448`, `tbCnt=1`). **vPhysics shadow does NOT sleep.**
  - `move('right', 20)`: `OK ('moved 59u in 20 ticks')`, `(448.0, 516.6, 411.3)` -> `(508.5, 528.8, 411.5)` (`dx=+60.5u`, exits `55u` radius smoothly).
  - Airborne `use()`/`grab()` settle: `MacroExecutor.cpp:950,1019` calls `PulseUse(ctx, kSettle=20, ...)`, causing `~41u` of unintended funnel travel during settle (unlike `HandleShoot:1487`, which uses `airborne ? 1 : kSettle`). **Verdict:** Take the conditional `+8 LOC` airborne settle guard (`!OnGround(pl) ? 1 : kSettle`) in `HandleUse`.

---

### G0.2 — Hard Light Bridges (`CPropWallProjector` / `CProjectedWallEntity`)

**Maps tested:** `workshop/925933608038984203/1528060246` (horizontal + portal clone + goo), `workshop/1999070698235054343/1671048838` (vertical downward).

- **Projector `prop_wall_projector` (`CPropWallProjector` -> `CBaseProjector`):**
  - `m_bEnabled`: `bool` (`[net]`+`[dm]`, `@1224`); `m_hFirstChild`: `EHANDLE` (`[net]`+`[dm]`, `@1228`, points to primary `projected_wall_entity`). Disabling flips `m_bEnabled 1->0`, `m_hFirstChild -> none`, and deletes `projected_wall_entity`.
- **Bridge `projected_wall_entity` (`CProjectedWallEntity` / `DT_ProjectedWallEntity` -> `DT_BaseProjectedEntity`):**
  - `m_hOwnerEntity` (`EHANDLE`, `@332`): points to originating `prop_wall_projector` even on portal-projected clones (`[40]` -> `[219]bridge5-bridge`).
  - `m_hHitPortal` (`@884`), `m_hSourcePortal` (`@888` -> `[225]prop_portal` on clone `[40]`), `m_hChildSegment` (`@964` -> `[40]` on primary `[676]`), `m_hColorPortal` (`@1020`, `[net]`).
  - `m_vecStartPoint` (`Vector`, `@940`), `m_vecEndPoint` (`Vector`, `@952`), `m_vWorldSpace_WallMins` (`@996`), `m_vWorldSpace_WallMaxs` (`@1008`), `m_flLength` (`float`, `@1024`), **`m_flWidth` (`float`, `@1032` = `64.000` -> half-width `32.0u`, NOT `64.0u`!)**, `m_flHeight` (`float`, `@1028` = `0.016`), `m_bIsHorizontal` (`bool`, `@1036`, `1` on horizontal `[676]`/`[40]`, `0` on vertical `[643]`).
  - **OBB tightness:** `solid=5` (`SOLID_BBOX`); `OBBMins`/`OBBMaxs` are razor-tight and already world-axis-oriented (`(-0,-32,0)..(895.9,32,0)` on `[676]`, `(-639.7,-32,0)..(0,32,0)` on `ang=(0,180,0)` clone `[40]`, `(0,-32,-511.9)..(0,32,0)` on vertical `[643]`). Building `corners[4]` from `m_vecStartPoint`/`m_vecEndPoint` ± `right * (m_flWidth * 0.5)` works identically for horizontal, vertical, portal-cloned, and arbitrary yaw/pitch orientations.
- **Trace behavior on active `projected_wall_entity` (CRITICAL SURPRISE):**
  - **ALL 4 MASKS (`MASK_OPAQUE`, `MASK_SOLID`, `MASK_PLAYERSOLID`, `MASK_SOLID | MASK_WATER`) HIT `projected_wall_entity`** with `cnt=0x00000001`, `surf="hard_light_bridge"`, **`sflg=0x0000` (NO `SURF_NOPORTAL`!)**, `n=(0,0,1)` (`nz=1.000 > 0.95`) horizontal and `n=(-1,0,0)` vertical.
  - `TraceFirePortal` (eye & local): `ret=0, res=8 (PORTAL_PLACEMENT_INVALID_SURFACE)`.
  - **Consequences:** (1) Current `Raycast` (`MASK_OPAQUE`) falsely reports `portalable=True` on light bridges -> Landmine #5 (`SURFACE_BRIDGE`, `portalable=false`) is mandatory! (2) `ignore_transparent=true` (`MASK_OPAQUE`) and `LaserGeometry.cpp` `ComputeBeamSegment` (`MASK_OPAQUE`) MUST filter out `projected_wall_entity` so rays/lasers pass through light bridges as in Portal 2.
- **Motor smokes (`1528060246`):**
  - `goto(bridge midpoint over goo)`: `OK detail='dist=18u' pos=(453.9, 593.0, 528.0)`.
  - `place(bridge.center)`: `OK detail='placed at (400 576 546) drift=0.1u'`.
  - `shoot` from bridge: `blue=True, orange=True, linked=True` (spawned portal-projected clone `[40]`).

---

### G0.3 — Multi-Bounce Lasers (`DT_PortalLaser` + `prop_laser_relay`)

**Maps tested:** `sp_a2_laser_chaining`, `workshop/2020475078799287825/1686428355`.

- **`env_portal_laser` (`CPortalLaser` / `DT_PortalLaser`):**
  - SendTable + DataMap: `m_hReflector` (`EHANDLE`, `@1916`), `m_vStartPoint` (`Vector`, `@1920`), `m_vEndPoint` (`Vector`, `@1932`), `m_bLaserOn` (`bool`, `@1944`), `m_bIsLethal` (`bool`, `@1945`), `m_bIsAutoAiming` (`bool`, `@1946`), `m_bShouldSpark` (`bool`, `@1947`), `m_bUseParentDir` (`bool`, `@1948`), `m_angParentAngles` (`Vector`, `@1952`).
  - DataMap-only: `m_bFromReflectedCube` (`bool`, `@1909`), `m_pParentLaser` (`CLASSPTR`, `@1228`), `m_pChildLaser` (`CLASSPTR`, `@1232`), `m_angPortalExitAngles` (`Vector`, `@1964`).
- **Live linked-portal transit (`1686428355`):**
  - Primary `[181] le9-laser` baseline: `m_vStartPoint=(1344.0, 16.0, 160.1) -> m_vEndPoint=(1344.01, 1783.97, 160.10)`.
  - After linking `blue=(1344, 1784, 184) n=(0,-1,0)` and perpendicular `orange=(2832, 576, 192) n=(-1,0,0)`:
    - Still ONLY **1** `env_portal_laser` entity (`[181]`) — **ZERO child `env_portal_laser` entities spawned!**
    - `m_vEndPoint` jumped to **`(1344.01, 3719.91, 160.10)`** (unfolded virtual-space endpoint `1936u` behind the blue portal!) and `m_angPortalExitAngles` updated to `(0, -180, 0)`.
  - **Verdict:** **Path 3A FAILS** (no child `env_portal_laser` entities for portal transits; `m_vEndPoint` is unfolded behind portals, not world-clipped). **Take Path 3C** (primary-only `ComputeBeamSegment`; saves −36 LOC; never Path 3B).
- **`prop_laser_relay` trace verdict:**
  - Stock Valve `sp_a2_laser_chaining` `[72] prop_laser_relay`: `MASK_OPAQUE` **STOPS** (`frac=0.4373`, `surf="**studio**"`, `ent=[72]prop_laser_relay`). (BEE2 `1686428355` `lr57-relay` has a lower base so `z=160` cleared it and only `MASK_PLAYERSOLID` hit `BEE2/GLASS_PLAYER_CLIP`.)
  - **Verdict:** **YES — add +2 LOC skip in `LaserGeometry.cpp` `SkipEntities::ShouldHitEntity`** skipping `prop_laser_relay` AND `projected_wall_entity`.

---

### G0.4 — Test Chamber Doors (`CPropTestChamberDoor`)

**Maps tested:** `workshop/1008186498344588142/1587302363` (`@exit_door`, `@entrance_door`), `workshop/773991568444874262/1579996332` (`chdr37-door`, `@exit_door`, `bt38-btn`).

- **`prop_testchamber_door` (`CPropTestChamberDoor`, server DataMap only; client uses `C_DynamicProp`):**
  - **`m_bIsOpen` (`bool`, `@1336`)**, `m_bIsAnimating` (`bool`, `@1337`), `m_bIsLocked` (`bool`, `@1338`), `m_nSequenceOpen`/`OpenIdle`/`Close`/`CloseIdle`.
  - Also verified `CLogicBranch.m_bInValue` (`bool`, `@884`, server DataMap).
- **Live before/after real puzzle open (`1579996332` `chdr37-door` `[232]` via real button `bt38-btn`):**
  - **Closed:** `m_bIsOpen = 0`, `m_flCycle = 0.000`; `MASK_PLAYERSOLID` along local `forward` (`±40u` at `z+56`) HIT `[232]prop_testchamber_door` (`frac=0.4294`); local `right` hit `chdr37-clip_front` (`ss=1`).
  - **Open (after Bendy stepped on `bt38-btn`):** **`m_bIsOpen = 1`**, `m_flCycle = 1.000`; `MASK_PLAYERSOLID` passed cleanly along BOTH `forward` and `right` (`frac=1.0000`, `ent=null`).
  - Confirmed on `1587302363`: closed `@entrance_door` had `m_bIsOpen=0` (`frac=0.4294`), initially-open `@exit_door` had `m_bIsOpen=1` (`frac=1.0000`).
- **Verdict:** **CURATED SERVER DATAMAP BOOL `{"prop_testchamber_door", "m_bIsOpen", HDEM_BOOL}` (+3 LOC) WINS.** `EntitySnapshotter::Update()` automatically bumps `slot.changeVersion` on transitions, eliminating BOTH the +8 LOC doorway trace AND the Landmine #1 `observeLastVis` bit! Keep `airlock_door` suppression in `IsHarnessMarkedEntity`.

---

### G0.5 — Faith Plates (`CTriggerCatapult`), Turrets (`CNPC_Portal_FloorTurret`), Moving Platforms (`CFuncMoveLinear`)

**Maps tested:** `1437124440`, `1532030374`, `1429853447`, `1686428355`, `above_01`.

1. **`trigger_catapult` (`CTriggerCatapult` / `DT_TriggerCatapult`):**
   - Verified fields (`[net]`+`[dm]`): `m_flPlayerVelocity` (`float`, `@1324`), `m_flPhysicsVelocity` (`float`, `@1328`), `m_vecLaunchAngles` (`Vector`, `@1332`), `m_bOnlyVelocityCheck` (`bool`, `@1372`), `m_bDisabled` (`bool`, `@1004`), **`m_hLaunchTarget` (`FIELD_EHANDLE`, `@1368`)** (+ `[dm]` `m_strLaunchTarget` `STRING@1344`).
   - **Verdict:** `m_hLaunchTarget` IS an `EHANDLE` -> resolve target position directly via `entityList->LookupEntity(handle)` (zero `string_t` / BSP parsing!).
   - **Noise filter verified + Hammer nuance:**
     - `fiz19-brush` (`1532030374`): `m_flPlayerVelocity=96.0`, `m_flPhysicsVelocity=0.0`, `m_hLaunchTarget=none` -> cleanly rejected.
     - `catapult13-helperTrigger` (`1437124440`): `m_bDisabled=1`, `m_hLaunchTarget=none`, name contains `-helperTrigger` -> cleanly rejected.
     - `fp17-trigger` (`1532030374`): `m_hLaunchTarget=[11]info_target"fp17-target"` -> kept.
     - **IMPORTANT:** On `above_01`, real player faith plates (`[407]`, `[514]`) have **`targetname=""`** with `m_flPlayerVelocity=600/520` and valid `m_hLaunchTarget` (`info_target`). Do **NOT** reject solely on empty `targetname`; filter by `m_bOnlyVelocityCheck || (!hasLaunchTarget && m_flPlayerVelocity < 150.f) || noise_name_substring` (`helperTrigger`, `fiz`, `antline`, etc.).
2. **`npc_portal_turret_floor` (`CNPC_Portal_FloorTurret` / `DT_NPC_Portal_FloorTurret`):**
   - Verified fields: `m_lifeState` (`char`, `[dm]` `CBaseEntity@573`), `m_bLaserOn` (`bool`, `[net]+[dm]@4333`), `m_bIsFiring` (`bool`, `[net]+[dm]@4334`), `m_bOutOfAmmo` (`bool`, `[net]+[dm]@4332`), `m_bEnabled` (`bool`, `[dm]@3759`), `m_bActive` (`bool`, `[dm]@3757`), `m_bSelfDestructing` (`bool`, `[dm]@3761`), `m_bCarriedByPlayer` (`bool`, `[dm]@3788`), `m_bIsDead` (`bool`, `[dm]@4340`), `m_iLastState` (`int`, `[dm]@4396`), `m_NPCState` (`int`, `[dm]@2448`), `m_flTurretRange` (`1024.0`). No tipped bool exists.
   - **Live state transitions (`above_01` `[205]`):**
     - **Idle upright:** `m_lifeState=0`, `m_bEnabled=1`, `m_bLaserOn=1`, `m_bActive=0`, `m_bCarriedByPlayer=0`, `m_bSelfDestructing=0`, `m_iLastState=1`, `up_z=+1.000`.
     - **Held (`b.use()` pickup -> `held=9`):** `m_bCarriedByPlayer: 0->1`, `m_bActive: 0->1`, `m_iLastState: 1->10`, `m_lifeState=0`.
     - **Tipped over (`ang=(-20.7, 72.5, 97.9)`, `up_z=-0.129 < 0.5`):** **`m_lifeState: 0->2` (`LIFE_DEAD`), `m_NPCState: 1->7`, `m_iEyeState: 2->0`, `m_iLastState: 10->6` — while `m_bLaserOn=1`, `m_bEnabled=1`, `m_bIsDead=0`, `m_bSelfDestructing=0`, `m_iHealth=10` ALL stayed unchanged!**
     - **SelfDestruct / kill:** `m_bSelfDestructing: 0->1`, `m_iLastState: 1->7`, then entity deleted.
   - **Verdict:** Curate `m_lifeState` (`HDEM_BYTE`), `m_bEnabled`, `m_bSelfDestructing`, `m_bCarriedByPlayer` (`HDEM_BOOL`). Compute `tipped = (up_z < 0.5)` and `active = (m_lifeState == 0) && m_bEnabled && !m_bSelfDestructing && !tipped`.
3. **`func_movelinear` (`CFuncMoveLinear` / `DT_FuncMoveLinear` -> `DT_BaseToggle`):**
   - Verified fields: `m_vecPosition1` (`POS_VEC`, `[dm]@900`), `m_vecPosition2` (`POS_VEC`, `[dm]@912`), `m_vecFinalDest` (`POS_VEC`, `[net]+[dm]@968`), `m_flMoveDistance` (`float`, `[dm]@1036`), `m_vecMoveDir` (`Vector`, `[dm]@1004`), `m_toggle_state` (`int`, `[dm]@884`), `m_movementType` (`int`, `[net]+[dm]@992`), `m_hMoveParent` (`EHANDLE`, `[net]+[dm]@228`), `m_flSpeed` (`float`, `[dm]` on `CBaseEntity@528`).
   - **Parent-chain coordinate space (`1532030374` BEEmod `pl89-pist1..3`):**
     - `pl89-pist1` (root, `parent=none`): `pos1=(1216,704,-64)`, `pos2=(1216,704,64)` (world).
     - `pl89-pist2` (`parent=pl89-pist1`): `pos1=(0,0,0)`, `pos2=(0,0,128)` (**LOCAL!**).
     - `pl89-pist3` (`parent=pl89-pist2`): `pos1=(0,0,0)`, `pos2=(0,0,128)` (**LOCAL!**). Opening all 3 moved `pl89-pist3` world origin from `z=-64` to `z=320` (`-64 + 128 + 128 + 128`).
     - **Verdict:** **YES — add +12 cond. LOC `m_hMoveParent` parent-chain summation** for `start_pos`/`end_pos`.
   - **Motion state catch:** On BOTH `raillift59` (`1686428355`, `vel=(100,0,0)`) and `pistonlift5` (`1429853447`, `vel=(0,0,150)`), **`m_toggle_state` stayed `0` throughout motion**, while **`m_movementType` flipped `0 -> 1`** and `m_vecFinalDest` flipped `pos1 -> pos2`. Use `vel` / `m_movementType` / `m_vecFinalDest` (NOT `m_toggle_state`!).
   - `elev_exit-departure_elevator-elevator_door` (`1686428355`) cleanly rejected by allowlist.

---

### G0.6 — Gels, Paint Proprioception, Stairs, `Raycast` Surfaces, Buttons & Monster Box

**Maps tested:** `1522174181`, `1337711824`, `sp_a3_end`, `1437124440`, `1553906433`, `1686428355`, `1778260566`, `above_01`.

1. **`info_paint_sprayer` (`CPaintSprayer` / `DT_PaintSprayer`):**
   - `m_bActive` (`bool`, `[net]+[dm]@904`, flips `0->1` on `Start`), `m_PaintPowerType` (`int`, `[net]+[dm]@912`: `0`=bounce/blue, `2`=speed/orange, `3`=portal/white, `4`=cleanse/water — all 4 observed live!).
   - Verified `pd{15,23,41}-sprayer` (`1522174181`) & `paintdropper{82,131}-sprayer` (`1337711824`) are colocated 40u co-named pairs toggling `m_bActive` in lockstep -> lowest-index canonical gate deduplicates cleanly.
2. **`prop_paint_bomb` (`CPropPaintBomb`):**
   - Active dropper `paintdropper54` (`1337711824`) spawned **8 distinct `(idx, serial)` pairs in 240 ticks (4s)**.
   - **Verdict:** **LEAVE `prop_paint_bomb` UNMARKED** (prevents unbounded `MarkTable::nextMark` churn).
3. **`prop_weighted_cube` painted field (NAME CORRECTION):**
   - `m_nPaintedPowerType` does **NOT** exist in `CPropWeightedCube` SendTable or DataMap.
   - Live orange-gelled cube `[178]` (`1522174181`) verified **both** `m_nCurrentPaintedType` (`int`, `[dm]` `CPropWeightedCube@2260`) and `m_iPaintPower` (`int`, `[dm]` `PaintableEntity@1840`) flip **`4 -> 2`** (while `m_PrePaintedPower@2112` stays `4`). Curate `m_nCurrentPaintedType` (or `m_iPaintPower`) as `HDEM_INT32` in `kCuratedStatusFields`.
4. **Player paint proprioception (`CPortalPlayerLocalData` vs `Offsets::GetPaintPower`):**
   - `CPortalPlayerLocalData.m_PaintedPowerType` (`int@352`, capital `P`) **stayed `4` (`NO_POWER`)** on active orange gel AND crouched blue gel!
   - `Offsets::GetPaintPower(pl, i)` (`TasPlayer.cpp:383-386`, 0 new offsets):
     - Standing on **orange gel** (`1522174181`): `paint[2]` = `type=2, state=1 (ACTIVE_PAINT_POWER)` + `cached[2].wasValid=1`; immediately `state=3 (INACTIVE)` + `wasValid=0` upon stepping off.
     - Standing on **blue gel**: immediate bounce (`vel.z=531.4`, `m_InAirState=2 (IN_AIR_BOUNCED)`). **Crouched on blue gel**: engine suppresses bounce (`paint[0].state=3`, `cached[0].wasValid=1, ignored=1`).
   - **Verdict:** **MUST use `Offsets::GetPaintPower(pl, i).m_State == 1` (`TasPlayer.cpp:383-386`, 0 new offsets).** Do NOT read `m_PaintedPowerType`.
5. **White-gel-painted black wall (`sp_a3_end`):**
   - Unpainted black wall (`sflg=0x0820` `SURF_NOPORTAL`): `TFP(eye)` & `TFP(loc)` return `ret=0, res=8`.
   - White-gel-painted black metal (`METAL/METALWALL_BTS_006A`, `sflg=0x0820` STILL has `SURF_NOPORTAL` set!): `TFP(eye)` & `TFP(loc)` return **`ret=1, res=2 (PORTAL_PLACEMENT_BUMPED)`, `d_sw=0.00 <= 16.0u`**, and `bendy.shoot('blue', hit)` succeeds with `residual=0.0u`.
   - **Verdict:** **100% confirms `SURFACE_PORTAL_GEL` + lazy-init `TraceFirePortal` (`<=16u` bump check).**
6. **`Raycast` surface masks (`1553906433` + `1686428355`):**
   - **Glass (`glasswindow007a_less_shiny`) & Frosted Glass (`GLASS/GLASSWINDOW_FROSTED`):** `MASK_OPAQUE` passes (`frac=1.0`); `MASK_SOLID` & `MASK_SOLID | MASK_WATER` **HIT** (`cnt=0x18000002`, `sflg=0x0010`/`0x0030`). Note `MASK_PLAYERSOLID` hits `toolsplayerclip` / `BEE2/GLASS_PLAYER_CLIP` 3–3.5u in front (`cnt=0x08010000`).
   - **Toxic Slime (`nature/toxicslime_a2_bridge_intro`):** `MASK_OPAQUE`, `MASK_SOLID`, `MASK_PLAYERSOLID` all pass; **`MASK_SOLID | MASK_WATER` HITS** (`cnt=0x10000020`, `sflg=0x3808`).
   - **Active Fizzler (`trigger_portal_cleanser` `fiz7-brush`):** **ALL 4 MASKS PASS (`frac=1.0000`)**; `TraceFirePortal` from eye stops at `y=1342` with `res=4 (FIZZLER)`. -> **Verdict: KEEP +12 LOC manual fizzler ray-OBB intersection loop!**
   - **Grating (`metal/metalgrate018`, both `1553906433` horiz & `1686428355` vert):** Compiled as non-solid visual face backed by `CONTENTS_PLAYERCLIP` (`0x08010000`, `tools/toolsplayerclip` / `bee2/grate_player_clip`), so `MASK_OPAQUE` and `MASK_SOLID | MASK_WATER` **PASS** (matching portal gun shots through grates!), while **`MASK_PLAYERSOLID` HITS**. Because `CONTENTS_PLAYERCLIP` also sits 3.5u in front of glass windows, do NOT OR `CONTENTS_PLAYERCLIP` into the primary `MASK_SOLID | MASK_WATER` trace (it would misclassify glass as playerclip); optionally run a secondary `CONTENTS_PLAYERCLIP`-only check ONLY if grating classification is needed (comparing hit distance vs glass hit, >5u separation => `SURFACE_GRATING`, else glass wins).
7. **Floor button variants & `prop_monster_box`:**
   - **Floor buttons (`prop_floor_cube_button`, `prop_floor_ball_button`, `prop_under_floor_button`):** All 3 share `ServerClass == CPropFloorButton` (`DT_PropFloorButton`, own prop `m_bButtonState: DPT_Int@1784`, NOT in DataMap). Verified live `0 -> 1` on `prop_floor_cube_button` (`button12-button`, `1503504932`). Curate `m_bButtonState` (`HDEM_BOOL`) for all 3 in `kCuratedStatusFields` (together with Landmine #8 lazy schema fix!).
   - **`prop_monster_box` (`CPropMonsterBox`, `1778260566`):** Inherits directly from `CPhysicsProp` (NOT `CPropWeightedCube`) and has **NO `m_bActivated`**! Actual DataMap fields: `m_bHeld` (`bool@1835`, verified `0->1` on grab), `m_bIsABox` (`bool@1836`, `1` in dropper / `0` walking), `m_bForcedAsBox` (`bool@1837`), `m_bIsFlying` (`bool@1838`), `m_bIsShortcircuit` (`bool@1834`). Do NOT register `m_bActivated` on `prop_monster_box`.
8. **PeTI 27.9° stairs (`1437124440` `stairs67-stair_ramp_door`):**
   - Live `MASK_PLAYERSOLID` down-traces: bottom bevel `39.5°` (`+6.6u`), main ramp exact `27.89°` (`n=(-0.468,0,0.884)`), top easing `13.63°` (`n=(-0.236,0,0.972)`). Flat-to-downward transition drops only `~4.3u` at `18u` / `~8.7u` at `36u` (safe vs `28u` lip threshold).
   - `MASK_OPAQUE` falls through step gaps (`frac=1.0`) -> `MoveStop` lip trace MUST use `MASK_PLAYERSOLID`.

---

## 4. Concrete CL1–CL4 Implementation Adjustments Required from Gate 0

- **CL1:**
  1. Fix **Landmine #7** (1-byte bool read in `EntitySnapshotter` for packed `DPT_Int` SendTable bools) and **Landmine #8** (lazy class schema discovery in `EntitySnapshotter::InitSlot` for multi-map / dynamically spawned classes).
  2. `prop_testchamber_door`: curate `m_bIsOpen` (`HDEM_BOOL`, +3 LOC); **cut** doorway trace (+8 LOC) & `observeLastVis` bit.
  3. `prop_monster_box`: curate `m_bHeld` / `m_bIsABox` (NOT `m_bActivated`, which does not exist).
  4. `Raycast`: keep +12 LOC manual active fizzler ray-OBB loop; classify `projected_wall_entity` as `SURFACE_BRIDGE` (`portalable=false`) and filter `projected_wall_entity` out in `ignore_transparent=true`; handle `CONTENTS_PLAYERCLIP` carefully so glass windows are not masked by their front playerclip.
- **CL2:**
  1. Funnels: read `projected_tractor_beam_entity` + `trigger_tractorbeam` directly; omit `FunnelInfo.radius` (constant `55.0u`); note `trigger_tractorbeam` swaps `m_vStart`/`m_vEnd` on reverse and keeps `m_linearForce` positive (`prop_tractor_beam.m_flLinearForce` carries the sign); map `m_hTractorBeam` (`trigger_tractorbeam`) -> emitter mark via `m_hProxyEntity -> m_hOwnerEntity`.
  2. Funnel motor: add **+8 cond. LOC** airborne settle guard (`!OnGround ? 1 : kSettle`) in `HandleUse`.
  3. Bridges: build `corners[4]` from `m_vecStartPoint`/`m_vecEndPoint` ± `right * (m_flWidth * 0.5)` (`32.0u`, NOT `64.0u`!).
  4. Lasers: **Path 3C** (primary-only; cut +36 cond. LOC Path 3A) + **+2 LOC** skip for `prop_laser_relay` and `projected_wall_entity` in `LaserGeometry.cpp`.
- **CL3:**
  1. `trigger_catapult`: resolve `m_hLaunchTarget` via `entityList->LookupEntity`; allow unnamed Hammer plates when `hasLaunchTarget || m_flPlayerVelocity >= 150.f`.
  2. `npc_portal_turret_floor`: curate `m_lifeState` (`HDEM_BYTE`), `m_bEnabled`, `m_bSelfDestructing`, `m_bCarriedByPlayer`; compute `active = (m_lifeState == 0) && m_bEnabled && !m_bSelfDestructing && up_z >= 0.5`.
  3. `func_movelinear`: add **+12 cond. LOC** `m_hMoveParent` parent-chain summation; use `vel` / `m_movementType` / `m_vecFinalDest` (NOT `m_toggle_state`).
- **CL4:**
  1. `prop_weighted_cube`: curate `m_nCurrentPaintedType` (or `m_iPaintPower`), **NOT** `m_nPaintedPowerType`.
  2. `prop_paint_bomb`: leave **unmarked**.
  3. Player paint proprioception: use `Offsets::GetPaintPower(pl, i).m_State == 1` (`TasPlayer.cpp:383-386`), **NOT** `m_PaintedPowerType`.
  4. `MoveStop` lip trace: use `MASK_PLAYERSOLID` (verified safe on 27.9° PeTI stairs).
