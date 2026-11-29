# TestChamber (`bendy`) — Locked Implementation Plan (8-CL Ladder + `/swarm` DAG)

> Implements the locked design in [`testchamber_bendy_design.md`](testchamber_bendy_design.md).
> **Status: LOCKED (2026-11-29, branch `yeeh`) — ready for execution (including parallel `/swarm`).**
>
> **Locked Ground Rules:**
> - Breaking changes to `MacroRequest`, `MacroResult`, `Observe`, and `py/p2harness/` are intentional and clean-slate.
> - **Camera-FOV-gated `raycast(yaw, pitch)`:** Robotics RGB-D parity — tests `engine->PointToScreen(eye + dir * 64.0f, s)` against `[0, sw) × [0, sh)` (~3 LOC, exact match to `InFrame`), returning `out_of_fov = true` if outside the current frustum.
> - **Legacy `.hdem` / `RolloutRecorder` / `RenderDemo` / `Act` / `py/rl/`:** Left **100% untouched**.
> - **Build & Verification Contract:** Agents run `make`, `make proto`, `./format.sh` (always reverting clang-format diffs on generated `harness.pb.*`/`harness.grpc.pb.*`), `ruff`, and offline `pytest`. **All live Portal 2 / `gamescope` runs (Gates G1–G4) are executed by the user.**

---

## 1. Parallel `/swarm` Execution DAG

CL1 and CL2 form a **tiny serial foundation** (shared recon deletions + regenerating checked-in protobuf stubs). Once CL2 merges, **CL3, CL4, CL5, and CL6+CL7 fan out into 4 nearly conflict-free parallel lanes** (`workspace: "share"` worktrees):

```mermaid
flowchart TD
    CL1["CL1: C++ Dead-Code Nuke & autoexec.cfg<br/>(Serial — coordinator or 1 worker)"]
    CL2["CL2: Breaking harness.proto + make proto + stubs<br/>(Serial — generates *.pb.* for all lanes)"]

    CL3["Worker A — CL3: C++ Sensing, visible/seen,<br/>FOV Raycast, Frame-Sync<br/>Files: PortalRead, PuzzleAnnotate, NavSkeleton, Portal2HarnessImpl"]
    CL4["Worker B — CL4: MacroExecutor 8-Cmd Collapse<br/>Files: MacroExecutor, LaserGeometry<br/>(ZERO file overlap with A, C, D)"]
    CL5["Worker C — CL5: Atomic .p2sav SaveState/LoadState<br/>Files: MarkTable, Harness, SaveState.{hpp,cpp}<br/>(1-line hooks in Portal2HarnessImpl)"]
    CL67["Worker D — CL6 + CL7: py/testchamber/ SDK,<br/>obs_ckpt, bendycode Runner, Driver, SKILL.md + pytest<br/>(ZERO file overlap with C++ workers)"]

    MERGE["Coordinator Merge + make + offline pytest + ruff"]
    CL8["CL8: py/testchamber/smoke.py + Docs Sync"]
    GATES["User In-Game Gates G1–G4"]

    CL1 --> CL2
    CL2 --> CL3
    CL2 --> CL4
    CL2 --> CL5
    CL2 --> CL67
    CL3 --> MERGE
    CL4 --> MERGE
    CL5 --> MERGE
    CL67 --> MERGE
    MERGE --> CL8
    CL8 --> GATES
```

---

## 2. Ladder Overview

| CL | Title | Primary Files | Net LOC | Gate |
|---:|---|---|---:|---|
| **CL1** | C++ Dead-Code Nuke & `autoexec.cfg` Hygiene | `PuzzleAnnotate.cpp`, `MacroExecutor.cpp`, `NavSkeleton.cpp`, `BspFilePanelSource.cpp`, `verbs/`, `autoexec.cfg` | −1,600 | `make` clean |
| **CL2** | Breaking `harness.proto` (8 cmds + `.p2sav` + sensing) + `make proto` | `harness.proto`, generated `*.pb.*`, compile stubs in `Portal2HarnessImpl.{hpp,cpp}` | +75 | `make proto && make` |
| **CL3** | C++ Sensing (`visible`/`seen`, `beams`, `corners`, `M`), FOV `Raycast`, & Frame-Sync | `PortalRead.{hpp,cpp}`, `PuzzleAnnotate.{hpp,cpp}`, `Portal2HarnessImpl.cpp`, `NavSkeleton.cpp` | +185 | `make` + **User Gate G1** |
| **CL4** | `MacroExecutor` Collapse onto 8 Typed Commands | `MacroExecutor.{hpp,cpp}`, `LaserGeometry.{hpp,cpp}` | −1,510 | `make` + **User Gate G2** |
| **CL5** | Atomic `.p2sav` `SaveState` / `LoadState` + Fast Warmup (`LOAD_WARMUP_TICKS = 3`) | `MarkTable.{hpp,cpp}`, `Harness.{hpp,cpp}`, `SaveState.{hpp,cpp}`, `Portal2HarnessImpl.cpp` | +220 | `make` + **User Gate G3** |
| **CL6** | `py/testchamber/` (`WorldView`, `bendy` SDK, `obs_ckpt`, Referee Ledger, `repl`) | `py/testchamber/{world,bendy,repl}.py`; delete `macro_grammar.py`, `macro_repl.py`, `percept_grammar_smoke.py`, `check_status_fields.py` | −900 | Offline `pytest` + `ruff` |
| **CL7** | `bendycode` Runner, Open-Loop Driver, & Portable `SKILL.md` | `py/testchamber/{runner,driver}.py`, `.agents/skills/bendy/SKILL.md`, `.claude/skills/bendy`; replace `gemini_agent.py` | −60 | Offline `pytest` + `ruff` |
| **CL8** | End-to-End Smoke Suite (`py/testchamber/smoke.py`) & Docs Sync | `py/testchamber/smoke.py`, `CLAUDE.md`, `brainstorm/ROADMAP.md` | −320 | **User Gate G4** |
| **Total** | | | **~−3,910 LOC** | |

---

## 3. Detailed CL-by-CL Spec

### CL1 — C++ Dead-Code Nuke & `autoexec.cfg` Hygiene
- **Delete dead files & clutter:**
  - `src/Features/Harness/verbs/GoTo.cpp`, `verbs/GoTo.hpp`, `verbs/VerbContext.hpp`.
  - Untracked clutter in `src/Features/Harness/`: `Harness.o`, `harness_pb2.py`, `harness_pb2_grpc.py`, `log.txt`, `__pycache__/`. *(Keep `compat_stubs.cpp`.)*
- **Delete 19 one-off recon `CON_COMMAND`s & UV grid overlay:**
  - `PuzzleAnnotate.cpp`: delete recon commands (`dump_fields`, `laser_probe`, `laser_intercept_spike`, `portal_probe`, `portal_fire_spike`, `portal_surface_census`, `bsp_face_probe`, `bsp_lump_probe`, `angled_panel_probe`, `fling_recon`) and `sar_harness_annotate_uv*` grid overlay.
  - `MacroExecutor.cpp`: delete `seat_check`, `seat_place`, `dual_seat_spike`, `interpose_dryrun`, `interpose_run`.
  - `NavSkeleton.cpp`: delete `nav_dump`, `nav_plan`, `trace_bench`, `trace_down`.
  - `BspFilePanelSource.cpp`: delete `bsp_geo_dump`.
- **`src/Features/Harness/autoexec.cfg`:** remove `sar_harness_annotate_uv 1`; add `cc_subtitles 0`, `closecaption 0`, `save_screenshot 0`, `sar_disable_save_status_hud 1`.
- **Verify:** `make` compiles cleanly.

---

### CL2 — Breaking `harness.proto` + `make proto`
- **RPCs on `Portal2Harness`:**
  - Update `Observe(ObserveRequest) returns (GameState)`.
  - Add `Raycast(RaycastRequest) returns (RaycastResponse)` (with `bool out_of_fov = 7`).
  - Add `SaveState(SaveRequest) returns (SaveResponse)` and `LoadState(LoadRequest) returns (LoadResponse)`.
  - Keep `InitialHandshake` (+ `PhysicsConstants`), `Reset` (+ `ObsMode obs_mode`), `AgentLoop`, `ExecuteCommand`, `Act`, `RenderDemo`.
- **Messages:**
  - Replace `MacroRequest` with 8 typed `oneof cmd` sub-messages (`GoToCmd`, `MoveCmd`, `LookCmd`, `WaitCmd`, `UseCmd`, `PlaceCmd`, `ShootPortalCmd`, `TraverseCmd`).
  - Replace `MacroResult` with `{bool ok, ResultCode code, string detail, Vector3 resolved_point, float residual, float moved_dist, int32 ticks_elapsed}`.
  - Enrich `GameState` (`eye_pos`, `beams`), `EntityState` (`visible`, `seen`, `obb_mins`, `obb_maxs`), `SurfaceMark` (`visible`, `seen`, `corners[4]`), `PortalInfo` (`matrix_to_linked[16]`), `BeamInfo`.
  - Add `.p2sav` messages (`MarkTableState` matching `MarkTable.hpp`'s `uint32_t` keys + `Vector` origins, `SeenState`, `HarnessSaveState`).
- **Compile stubs:** Add stub implementations for new RPCs + empty `MacroExecutor::Execute` switch so `make` compiles cleanly and all 4 parallel workers branch off a green build.
- **Verify:** `make proto && make` (never clang-format generated `*.pb.*` / `*.grpc.pb.*`).

---

### CL3 — C++ Sensing (`visible`/`seen`, `beams`, `corners`, `M`), FOV `Raycast`, & Frame-Sync *(Worker A)*
- **`PortalRead.{hpp,cpp}`:** extend `LivePortal` with `bool hasMatrix; float matrixToLinked[16]`; read `m_matrixThisToLinked` (`VMatrix`, same offset used in `src/Features/Camera.hpp:108`) into row-major floats when linked.
- **`PuzzleAnnotate.{hpp,cpp}` (`SeenTracker`):**
  - Thread-safe `SeenTracker` (`mutex`, `visibleMarks`, `seenMarks`, `visiblePanels`, `seenPanels`, `visibleBeams`, `seenBeams`, `Clear()`, `Serialize(SeenState*)`, `Restore(const SeenState&)`).
  - Run visibility tracking in `ON_EVENT(RENDER)` before the `sar_harness_annotate` overlay-draw gate:
    - Entities: reuse existing `InFrame` + `EntityVisible` (center + 8 OBB corners).
    - Panels: test `center` + all 4 `PanelDesc::corners` with `InFrame` + `MarkVisible` (fixes center-only occlusion bug).
- **`Portal2HarnessImpl.cpp`:**
  - `InitialHandshake`: fill `PhysicsConstants` (`tickrate`, `sv_gravity`, `walk_speed`, `jump_speed`, `player_eye_z`, `grab_range = 96.0f`).
  - `Reset`: persist `obs_mode` on `Harness`.
  - `InternalObserve`: fill `eye_pos`, `SurfaceMark.corners[4]` + `visible`/`seen`, `EntityState.visible`/`seen`/`obb_mins`/`obb_maxs`, `PortalInfo.matrix_to_linked[16]`, `GameState.beams` (real unskipped `ComputeBeamSegment` on active `env_portal_laser` marks, 3-point visibility check). When `obs_mode == OBS_EGOCENTRIC`, omit entries with `!seen`.
  - **`Raycast(RaycastRequest)` (camera-FOV-gated):** compute ray direction `dir` from `{pitch, yaw, 0}`; test `engine->PointToScreen(eye + dir * 64.0f, s)` against `[0, sw) × [0, sh)` — if outside frustum (or behind camera), return `{hit=false, out_of_fov=true}` immediately! Otherwise run `TraceRay(MASK_OPAQUE)` skipping player and return `{hit, pos, normal, dist, portalable, hit_mark, out_of_fov=false}`.
  - **Frame-sync fix (Azorae A3):** whenever `copy_pixels_to_shm` is requested (`AgentLoop`, `Observe`, `Reset`), advance `kFrameSyncTicks = 1` before `InternalObserve` + `CopyPixelsToShm`.
- **`NavSkeleton.cpp`:** skip `EnumerateFloorSurfaces` extra seeds when `obs_mode == OBS_EGOCENTRIC`.
- **Verify:** `make` + **User Gate G1** (verify `m_matrixThisToLinked` convention, `beams`, `corners[4]`, FOV `Raycast` in-frame hit vs out-of-FOV reject, and frame-sync yaw match).

---

### CL4 — `MacroExecutor` Collapse onto 8 Typed Commands *(Worker B)*
- **Delete:** `TargetRef`, `ClassifyTarget`, `ResolveTarget`, `RequireEntityMark`, `AllDigits`, `ResolveMarkCenter`, `PortalOnPanel`, `Interpose`, `InterposeGate`, `ConfirmInterception`, `CubeOnAnyBeam`, `RedirectTo`, `AimCube`, `Done`, `DropInto`, **`g_heldEntityKey`** (replace with direct `m_hAttachedObject` helper), and `ComputeRedirectYaw` (keep `ComputeBeamSegment` and `DownTraceRest` in `LaserGeometry.cpp`).
- **Implement the 8 typed `MacroRequest` handlers:**
  1. `GoToCmd(target, reaim_on_stop)`: `FollowTo` + optional terminal `LookToward(target)` in `GoTo` (not shared `FollowTo`).
  2. `MoveCmd(dir, ticks, jump, crouch)`: non-braking framebulk (`1..400` ticks), echo `moved_dist`, `resolved_point`.
  3. `LookCmd(point | angles)`: point-aim or float `(yaw, pitch)` absolute/relative (`±89°` clamp).
  4. `WaitCmd(ticks)`: advance `1..600` ticks.
  5. `UseCmd(target_mark, expect_grab)`: `0` = raw `+use`; `> 0` = reach-gated aim + `+use` (`expect_grab` enforces empty hands, grabbable class, and `m_hAttachedObject` confirm).
  6. `PlaceCmd(pos, has_yaw, yaw, prop_mark)`: `prop_mark == 0` = reach-gated `CheckFairness` + `FreeGrab` + `FindPlayerStandoff` + `DownTraceRest` + flat `SeatEntity` (`SetVelocity(0,0)`) + settle verify; `prop_mark > 0` = reach-gated in-place flat yaw `SeatEntity` + `LookBackAt` cube. Echo `resolved_point`, `residual`.
  7. `ShootPortalCmd(color, target)`: aim at 3D `target` → `TraceFirePortal` + `portal_place` (**no `PortalOnPanel` gate** → works on white gel!) → settle (≤1 tick if airborne) → confirm `m_bActivated`. Echo `resolved_point`, clamp `residual`.
  8. `TraverseCmd(color, jump, drop_mark)`: live `ReadPortal`; floor-drop held object if `drop_mark > 0`, else wall/floor gentle entry or fling-jump freezing mid-emergence.
- **Verify:** `make` + **User Gate G2**.

---

### CL5 — Atomic `.p2sav` `SaveState` / `LoadState` + Fast Warmup *(Worker C)*
- **`MarkTable.{hpp,cpp}`:** add mutex-locked `Serialize(MarkTableState*)` and `Restore(const MarkTableState&)` (with `(classname, targetname, nearest origin)` fallback if entity serials shift across load).
- **`Harness.{hpp,cpp}`:** add `LOAD_WARMUP_TICKS = 3`, `hasPendingRestore`, and `pendingRestore`. On `SESSION_START`, if `hasPendingRestore`, restore `markTable` + `SeenTracker` immediately before first `RENDER`, set `warmupTicksRemaining = LOAD_WARMUP_TICKS`, and clear `EntitySnapshotter` `slot.alive`.
- **New `src/Features/Harness/SaveState.{hpp,cpp}`** (Makefile auto-discovers `*.cpp`; keeps `Portal2HarnessImpl.cpp` conflict-free via 1-line RPC forwarding!):
  - `SaveState`: reject if dead/solved/not running → `save _p2h_tmp_<N>` + 1 tick → read raw `.sav` bytes into `HarnessSaveState.source_sav_bytes` → immediately `remove()` temp file → pack `MarkTableState` + `SeenState` + `GameState` → atomic write `<save_dir>/<tag>.p2sav`.
  - `LoadState`: parse `.p2sav` → write temp `.sav` → stash `pendingRestore` → `sar_loads_uncap 1; load _p2h_tmp_<N>` → wait 3-tick warmup → immediately `remove()` temp file → `ResetObserveState()` → full `Observe` + optional `CopyPixelsToShm`.
- **Verify:** `make` + **User Gate G3** (carry cube + linked portals → `save` → drop/move → `load` → assert <1 s latency, empty Valve `SAVE/`, bit-exact `held_mark`/portals/marks/seen).

---

### CL6 — `py/testchamber/` (`WorldView`, `bendy` SDK, `obs_ckpt`, Referee Ledger, `repl`) *(Worker D)*
- **Delete:** `py/p2harness/macro_grammar.py`, `py/percept_grammar_smoke.py`, `py/macro_repl.py`, `py/check_status_fields.py`.
- **Create:**
  - `py/testchamber/world.py`: frozen NumPy dataclasses, all 5 `_CUBE_TYPES`, real `Panel.kind` + `.uv()`/`.world_to_uv()`, `Portal.M` `(4,4)`, `Beam.at(t)`, off-map distractor filter, `WorldView` delta merger + semantic diff.
  - `py/testchamber/bendy.py`: stateful `Bendy` actor, `ActionError(Exception)` + uncatchable `_HarnessAbort(BaseException)`, monotonic episode ledger (`total_actions`, `total_ticks`, `rollbacks_used`, `max_rollbacks`, auto-`'start'` save), `obs_ckpt(thing=None, *, frame=None, label='')` (`MAX_FRAMES_PER_TURN = 6`, `MAX_CKPTS_PER_TURN = 24`).
  - `py/testchamber/repl.py`: interactive Python REPL (`uv run python -m testchamber.repl`) pre-bound with `bendy` + `np`.
- **Verify:** Offline `pytest` (mock gRPC transport) + `ruff check`.

---

### CL7 — `bendycode` Runner, Open-Loop Driver, & Portable `SKILL.md` *(Worker D)*
- **`py/testchamber/runner.py`:** `extract_bendycode(text)`, sandboxed execution (`{'bendy': bendy, 'np': np, 'math': math}`), stdout/line capture, zero-blind-turn auto-frame on exit, `max_loads_per_script = 1`, structured `TurnReport`.
- **`py/testchamber/driver.py`:** minimal open-loop conversation driver (pluggable chat backend; replaces `py/llm_eval/gemini_agent.py`), injects `TurnReport` + PNGs, nudges on missing `bendycode`, logs `.trajectory`.
- **`.agents/skills/bendy/SKILL.md`** (+ `.claude/skills/bendy` symlink): concise portable Agent Skill with `bendy` API docs, exploration/`obs_ckpt`/`save`/`load` idioms, Portal 2 physics truths, and the 3-line NumPy recipes.
- **Verify:** Offline `pytest` + `ruff check`.

---

### CL8 — End-to-End Smoke Suite (`py/testchamber/smoke.py`) & Docs Sync
- Replace `py/agentloop_smoke.py` with `py/testchamber/smoke.py` covering handshake/`PhysicsConstants`, exploration (`look`, FOV `raycast` in-frame + out-of-FOV, `obs_ckpt`, `global` vs `egocentric`), all 8 typed commands, `.p2sav` round-trip, dual-role laser NumPy solve, and Azorae portal `M @ p`.
- Sync `CLAUDE.md` and `brainstorm/ROADMAP.md` after Gate G4 passes.
- **Verify:** **User Gate G4** (`uv run python -m testchamber.smoke`).
