# TestChamber (`bendy`) — Locked Architecture & API Design

> **Status: LOCKED (2026-11-29, branch `yeeh`).**
> Supersedes `verb_grammar_genie_design.md` and `verb_grammar_genie_seed.md` (the 29-CL `PointExpr` protobuf AST is scrapped).
> Breaking changes in `harness.proto`, `src/Features/Harness/`, and `py/` are explicitly encouraged.

---

## 0. Locked Headline Decisions

| Axis | Locked Decision |
|---|---|
| **Project / Benchmark Name** | **`TestChamber`** (`testchamber`) |
| **Python Actor Handle** | **`bendy`** (Valve's canonical PeTI community-chamber subject — fits both Workshop and story maps) |
| **Core Thesis** | Cleanly decouple **dexterity (real-time motor control)** from **3D non-Euclidean spatial & causal reasoning** on unseen Portal 2 Workshop chambers (zero pretraining contamination). |
| **Execution Paradigm** | **Mineflayer-with-eyes (`bendy` + `numpy`) — multi-step Python script per turn** (NOT 1 JSON verb/turn, NOT a C++ geometry AST, NOT an MCP wrapper). An open-loop driver runs a single agent conversation (e.g. via `google-antigravity` SDK or any model harness), injects observations (`TurnReport` + annotated PNGs) as user messages, extracts fenced ```` ```bendycode ... ``` ```` blocks, executes them against the locked gRPC harness, and feeds back fail-fast truth. |
| **Portable Knowledge** | Interoperable **`skills/bendy/SKILL.md`** (Linux Foundation Agent Skills open standard — works across Antigravity, Codex, Cursor, Claude Code, and plain prompt injection) documenting the `bendy` API + 3-line NumPy recipes (beam projection, flat `atan2` redirect, portal matrix `M @ p`). |
| **Manipulation Cut** | Keep raw **`use()`** (+ `grab`, `press`) alongside fair reach-gated **`place(pos, yaw=None)`** + **`orient(cube, yaw)`** (explicit float yaw computed in NumPy). **Nuke** `interpose` / `power_with` / `redirect_to` (~400 LOC deleted, zero solver smuggling). |
| **Observability & Exploration** | Ship `visible: bool` + cumulative `seen: bool` on entities/panels (~35 LOC reusing `PuzzleAnnotate.cpp`'s `MarkVisible`/`EntityVisible`/`InFrame`), **camera-FOV-gated `raycast(yaw, pitch)`** (~28 LOC `TraceRay` + `PointToScreen` frustum check — robotics RGB-D parity, no secret 360° LiDAR behind Bendy's head), configurable **`obs_mode = global | egocentric`**, and 100%-Python **`bendy.obs_ckpt()` / `bendy.obs_ckpt(thing)`** (capped at 6 frames/turn). **`frontiers()` deferred** until empirical runs show L-corner navigation struggles. |
| **Savestates & Rollback** | Self-contained **`HarnessSaveState` (`.p2sav`) protobuf** wrapping verbatim Portal 2 `.sav` bytes + `MarkTableState` + `SeenState` + `GameState` summary, stored under `<episode_dir>/saves/`. `LOAD_WARMUP_TICKS = 3` (~0.3–0.8 s same-map load), nuke `g_heldEntityKey`, server-enforced monotonic global ledger + `max_rollbacks` cap (default `5`; `0` = Ironman ablation). |
| **Multi-Lab / Eval Harness Wiring** | Deferred until the `TestChamber` (`bendy`) harness itself is built and verified. Legacy `.hdem`/RL stack stays untouched for now. |

---

## 1. Architecture Overview

```mermaid
flowchart LR
    subgraph AGENT["Agent Conversation (e.g. Antigravity SDK / Any Model)"]
        LLM["Frontier / OSS VLM<br/>reads skills/bendy/SKILL.md<br/>outputs ```bendycode ... ```"]
    end

    subgraph RUNNER["Trusted Python Runner & Referee"]
        EXT["Code Extractor + Sandboxed Exec<br/>extracts ```bendycode``` · runs bendy.* + numpy<br/>enforces monotonic action/rollback ledger<br/>renders obs_ckpt() PNGs + TurnReport"]
    end

    subgraph SAR["Portal 2 + SAR C++ Harness (gRPC + POSIX SHM)"]
        CPP["World-freeze · 8 typed cmds + raw ticks<br/>Frame-synced SHM RGB · visible/seen · Raycast<br/>Atomic .p2sav SaveState / LoadState · PuzzleExit"]
    end

    LLM -->|"```bendycode```"| EXT
    EXT <-->|"gRPC + SHM"| CPP
    EXT -->|"TurnReport + annotated PNGs"| LLM
```

### Strict 3-Layer Boundary
1. **C++ Server (`src/Features/Harness/`) — Reality, Sensing, & Motor Primitives Only:**
   - Owns world-freeze tick stepping, frame-synced SHM RGB (`CopyPixelsToShm`), live telemetry (`entities`, `panels` with `corners[4]`, `portals` with 4×4 `matrix_to_linked`, `beams`, `PhysicsConstants`), `visible`/`seen` bits, `Raycast`, atomic `.p2sav` `SaveState`/`LoadState`, raw `ActionRequest`, and **8 typed `oneof` commands** (zero string parsing in C++).
   - **Never** owns ASTs, puzzle solvers, script orchestration, or `obs_ckpt` formatting.
2. **`bendy` Python SDK (`py/testchamber/`) — Thin Stateful Client:**
   - Exposes live read-only NumPy world state (`bendy.me`, `bendy.entities`, `bendy.panels`, `bendy.portals`, `bendy.beams`, `bendy.physics`, `bendy.tick`) and imperative methods that refresh state after every call and raise `ActionError` on mechanical failure (`_HarnessAbort(BaseException)` on `SOLVED`, `DIED`, or budget cap so `except Exception:` cannot swallow termination).
   - Owns `bendy.obs_ckpt()` / `bendy.obs_ckpt(thing)` (100% Python, frame cap `6/turn`, text cap `24 ckpts / 16 KB`, zero-blind-turn auto-snapshot on script exit).
3. **Open-Loop Conversation Driver (`py/testchamber/runner.py`) + `skills/bendy/SKILL.md`:**
   - Runs a single conversation per chamber: extracts fenced ```` ```bendycode ... ``` ```` blocks, executes them against `bendy`, and returns a structured `TurnReport` (`stop_reason`, `returned_early`, `stopped_at_line`, `error_detail`, `trace`, `ckpts`, `stdout`, `state_diff`, `final_frame_png`, monotonic `ledger`) as the next user message. If a turn ends without a `bendycode` block, nudges the model to emit one.

---

## 2. Empirical Manipulation Cut (Receipts from June Engine Recon)

Verified against `dual_role_cube_postmortem.md`, `release_place_on_button_design.md`, `laser_percept_and_aim_design.md`, `laser_redirect_verb_design.md`, and `MacroExecutor.cpp`:
- **Grabbing (`+use`):** Works cleanly via `AimAt + PulseUse` confirmed with `m_hAttachedObject`.
- **Floor-button drop (`+use`):** Flaky due to Source's steep-pitch floor-wedge drop refusal (`CPlayerPickupController`), 50–64u carry offset, and 28u fall bounce/spin.
- **Reflector cube aiming (`+use`):** Genuinely dexterity-gated — `1–3°` angular tolerance vs. `3.6°` awake drop tumble, 60u position-yaw lever-arm orbit, 1:1 3D pitch coupling, 64-tick (~1.07 s) carry lag, and eye-vs-cube parallax.

**Resulting Manipulation Surface:**
- **KEEP `use()`** (+ `grab(target)`, `press(target)`) for raw `+use`, pedestals, switches, and arbitrary interactions.
- **KEEP reach-gated (`≤96u`) `place(pos, yaw=None)` + `orient(cube, yaw)`:** C++ runs static `CheckFairness` traces + `FreeGrab` + `FindPlayerStandoff` + `DownTrace` + flat `SeatEntity` with `SetVelocity(0,0)`. Agent walks into reach, chooses `(x, y)`, and computes `yaw` itself in NumPy using `skills/bendy/SKILL.md`.
- **NUKE `interpose` / `power_with` / `redirect_to`** (~400 LOC deleted, zero solver smuggling).

---

## 3. Clean-Slate Breaking `harness.proto`

*(Legacy `Hdem*` / `RenderDemo` / `Act` / `Rollout*` remain untouched until explicitly retired.)*

```protobuf
// New / Updated RPCs on Portal2Harness
rpc Observe(ObserveRequest) returns (GameState);
rpc Raycast(RaycastRequest) returns (RaycastResponse);
rpc SaveState(SaveRequest) returns (SaveResponse);       // writes atomic <save_dir>/<tag>.p2sav
rpc LoadState(LoadRequest) returns (LoadResponse);       // restores .p2sav with LOAD_WARMUP_TICKS=3

enum PortalColor { BLUE = 0; ORANGE = 1; }
enum MoveDir { FORWARD = 0; BACK = 1; LEFT = 2; RIGHT = 3; }
enum ObsMode { OBS_GLOBAL = 0; OBS_EGOCENTRIC = 1; }

message PhysicsConstants {
  float tickrate = 1; float gravity = 2; float walk_speed = 3;
  float jump_speed = 4; float player_eye_z = 5; float grab_range = 6;
}
// Added to HandshakeResponse; obs_mode added to ResetRequest.

message ObserveRequest { bool copy_pixels_to_shm = 1; }
message RaycastRequest { float yaw = 1; float pitch = 2; }
message RaycastResponse {
  bool hit = 1; Vector3 pos = 2; Vector3 normal = 3;
  float dist = 4; bool portalable = 5; int32 hit_mark = 6;
  bool out_of_fov = 7;  // true if requested ray lies outside current camera frustum
}

// Self-contained .p2sav savestate wrapper
message MarkTableState {
  message Entry { uint32 entity_key = 1; int32 mark = 2; string targetname = 3; string classname = 4; Vector3 origin = 5; }
  message NameEntry { string canonical_name = 1; int32 mark = 2; Vector3 birth_origin = 3; }
  message SuppressedEntry { uint32 entity_key = 1; Vector3 origin = 2; }
  int32 next_mark = 1; bool primed = 2;
  repeated Entry assigned = 3;
  repeated NameEntry name_marks = 4;
  repeated SuppressedEntry suppressed = 5;
}
message SeenState {
  repeated int32 seen_entity_marks = 1;
  repeated int32 seen_panel_ids = 2;
  repeated int32 seen_beam_emitters = 3;
}
message HarnessSaveState {
  uint32 format_version = 1; string tag = 2; string map_name = 3;
  int32 server_tick = 4; int64 created_unix_ms = 5;
  bytes source_sav_bytes = 6;       // verbatim Portal 2 .sav payload
  MarkTableState mark_table = 7;
  SeenState seen_state = 8;
  GameState summary = 9;
}
message SaveRequest { string save_dir = 1; string tag = 2; }
message SaveResponse { bool ok = 1; string error = 2; string path = 3; }
message LoadRequest { string save_dir = 1; string tag = 2; bool copy_pixels_to_shm = 3; }
message LoadResponse { bool ok = 1; string error = 2; GameState state = 3; }

// 8 typed engine primitives — zero string lexing in C++.
message MacroRequest {
  oneof cmd {
    GoToCmd goto = 1; MoveCmd move = 2; LookCmd look = 3; WaitCmd wait = 4;
    UseCmd use = 5; PlaceCmd place = 6; ShootPortalCmd shoot = 7; TraverseCmd traverse = 8;
  }
}
message GoToCmd { Vector3 target = 1; bool reaim_on_stop = 2; }
message MoveCmd { MoveDir dir = 1; int32 ticks = 2; bool jump = 3; bool crouch = 4; }
message LookCmd { oneof mode { Vector3 point = 1; LookAngles angles = 2; } }
message LookAngles { float yaw = 1; float pitch = 2; bool relative = 3; }
message WaitCmd { int32 ticks = 1; }
message UseCmd { int32 target_mark = 1; bool expect_grab = 2; }
message PlaceCmd { Vector3 pos = 1; bool has_yaw = 2; float yaw = 3; int32 prop_mark = 4; }
message ShootPortalCmd { PortalColor color = 1; Vector3 target = 2; }
message TraverseCmd { PortalColor color = 1; bool jump = 2; int32 drop_mark = 3; }

enum ResultCode {
  OK = 0; REACHED_PROJECTION = 1; NO_ROUTE = 2; STUCK = 3; WALL = 4; EDGE = 5;
  BAD_MARK = 6; WRONG_KIND = 7; OUT_OF_REACH = 8; HANDS_FULL = 9; NOT_HOLDING = 10;
  GRAB_FAILED = 11; STILL_HELD = 12; NOT_SEATED = 13; NOT_FAIR = 14; NO_LOS = 15;
  FIZZLED = 16; CANT_FIT = 17; OVERLAP = 18; NOT_PORTALABLE = 19; UNLINKED = 20;
  NOT_GROUND = 21; NOT_AT_MOUTH = 22; CANCELLED = 23;
}
message MacroResult {
  bool ok = 1; ResultCode code = 2; string detail = 3;
  Vector3 resolved_point = 4; float residual = 5; float moved_dist = 6; int32 ticks_elapsed = 7;
}

// Enriched sensing on GameState
// EntityState adds: bool visible, bool seen, Vector3 obb_mins, Vector3 obb_maxs.
// SurfaceMark adds: bool visible, bool seen, repeated Vector3 corners (4 corners).
// PortalInfo adds: repeated float matrix_to_linked (16 floats, row-major 4x4 m_matrixThisToLinked).
// GameState adds: Vector3 eye_pos, repeated BeamInfo beams.
message BeamInfo {
  int32 emitter_mark = 1; bool visible = 2; bool seen = 3;
  Vector3 origin = 4; Vector3 forward = 5; Vector3 endpoint = 6;
}
```

---

## 4. `bendy` Python API Surface

- **Live read-only state (auto-refreshed after every call, all 3D vectors `np.ndarray` `float32`):**
  - `bendy.me` → `PlayerView(pos, eye_pos, vel, yaw, pitch, health, crouching, held_mark)`
  - `bendy.entities` → indexing `[mark]`, `.first(cls=..., **state)`, `.where(...)`, `.by_name(...)` (`Entity`: `.mark, .cls, .name, .pos, .angles, .vel, .obb_mins, .obb_maxs, .visible, .seen, .state`)
  - `bendy.panels` → `[id]` (`Panel`: `.id, .kind, .normal, .corners` `(4,3)`, `.center, .uv(u, v), .visible, .seen`)
  - `bendy.portals` → `.blue`, `.orange` (`.active, .linked, .center, .normal, .M` `(4,4)` | `None`)
  - `bendy.beams` → `list[Beam]` (`.emitter_mark, .origin, .forward, .endpoint, .length, .at(t), .visible, .seen`)
  - `bendy.physics`, `bendy.tick`, `bendy.solved`
- **Imperative methods:**
  - *Nav & Camera:* `goto(pos)`, `move(dir, ticks, *, jump=False, crouch=False)`, `look(yaw, pitch=0, *, relative=False)`, `look_at(pos_or_obj)`, `wait(ticks)`
  - *Manipulation:* `use()`, `press(target)`, `grab(target)`, `place(pos, *, yaw=None)`, `orient(cube, yaw)`
  - *Portals:* `shoot(color, pos)`, `traverse(color, *, jump=False, drop=None)`
  - *Perception & Control:* `obs_ckpt(thing=None, *, frame=None, label='')`, `raycast(yaw, pitch)`, `save(tag)`, `load(tag)`, `step_raw(...)`, `give_up(reason='')`

### Example `bendycode` Scripts (Dual-Role Laser + Exploration + Rollback)

```python
# Exploration + raycast + gravity wait + obs_ckpt
for yaw in (0, 90, 180, -90):
    bendy.look(yaw=yaw, pitch=0)
    bendy.obs_ckpt(label=f'yaw_{yaw}')
hit = bendy.raycast(yaw=bendy.me.yaw, pitch=35)
print(f'pit: dist={hit.dist:.0f}u z={hit.pos[2]:.0f} portalable={hit.portalable}')
if btns := bendy.entities.where(cls='prop_button'):
    bendy.goto(btns[0].pos)
    bendy.press(btns[0])
    bendy.wait(120)
    bendy.obs_ckpt('diff', frame=True, label='after_dropper')
```

```python
# Dual-role laser chamber (NumPy recipe from SKILL.md)
import numpy as np

em = bendy.beams[0]
btn = bendy.entities.first(cls='prop_floor_button')
recv = bendy.entities.first(cls='point_laser_target')
cube = bendy.entities.first(cls='prop_weighted_cube', cube_type='reflective')
door = bendy.entities.by_name('@exit_door')

rel_xy = btn.pos[:2] - em.origin[:2]
fwd_xy = em.forward[:2] / np.linalg.norm(em.forward[:2])
assert np.linalg.norm(rel_xy - np.dot(rel_xy, fwd_xy) * fwd_xy) <= 24.0

d = recv.pos - btn.pos
yaw_deg = float(np.degrees(np.arctan2(d[1], d[0])))

bendy.goto(cube.pos)
bendy.grab(cube)
bendy.goto(btn.pos)
bendy.place(btn.pos, yaw=yaw_deg)
bendy.obs_ckpt([btn, recv], frame=True, label='dual_role_check')
assert bendy.entities[btn.mark].state['pressed']
assert bendy.entities[recv.mark].state['powered']
bendy.goto(door.pos)
bendy.move('forward', ticks=60)
bendy.wait(180)
```

```python
# Rollback + exact 4x4 portal linkage matrix M (Azorae's Stride)
import numpy as np

bendy.load('fizzler_off')
bendy.goto(np.array([704.0, 860.0, 0.0]))
beam, s2, t14 = bendy.beams[0], bendy.panels[2], bendy.entities[14]
bendy.shoot('blue', beam.endpoint)
bendy.shoot('orange', np.array([s2.center[0], t14.pos[1] - 32.0, t14.pos[2]]))
M = bendy.portals.blue.M
exit_origin = (M @ np.append(beam.endpoint, 1.0))[:3]
exit_dir = M[:3, :3] @ beam.forward
print(f'exited_beam_miss={np.linalg.norm(np.cross(t14.pos - exit_origin, exit_dir)):.1f}u')
bendy.obs_ckpt([t14, 'portals'], frame=True, label='exit_side_rig')
```

---

## 5. Full Base-Game PeTI Element Coverage Matrix

Every stock Portal 2 Puzzle Maker element maps onto the **same 8 typed C++ commands — zero extra verbs**:

| Stock PeTI Element | Perception (v1) | Actuation (`bendy.*`) | Phase-2 Telemetry Note |
|---|---|---|---|
| **Buttons (Pedestal & Floor)** | `pressed` (`m_nSequence==3` / `m_bButtonState`) | `goto` + `press` / `place(btn.pos)` | Ready |
| **Cubes (all 5 types) + Droppers** | `cube_type`, `on_button`, `held_mark`, `.p2sav` `MarkTable` | `grab`, `place(pos, yaw)`, `orient`, `use`, `wait` | Ready |
| **Lasers (Emitter / Catcher / Relay)** | `BeamInfo`, `powered` | `place` / `orient` / `shoot` + NumPy `M` | Multi-bounce polyline optional later |
| **Fizzler / Portals / Angled & Flip Panels** | `active`, `blue/orange_portal` + `M`, dynamic `corners[4]` | `shoot(color, pos)` + `traverse` | Ready |
| **Chamber Door / Moving Platforms / Goo** | Visual RGB + `PuzzleExit` + `NavSkeleton` + `STOP_DIED` | `goto`, `move`, `wait`, `load()` | Ready |
| **Turret / Faith Plate / Funnel / Light Bridge / Gels** *(Phase 2)* | OBB + visual (**`shoot(color, xyz)` already works on white gel**) | Same 8 typed primitives | Add element-specific telemetry (funnel axis, bridge quads, gel paint-map, turret `tipped`) when those map tiers enter |
