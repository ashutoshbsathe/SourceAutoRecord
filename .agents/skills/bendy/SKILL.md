---
name: bendy
description: Solve Portal 2 TestChamber puzzles by writing Python bendycode scripts using the bendy actor SDK and NumPy.
---

# TestChamber (`bendy`) Skill

Write one fenced ```` ```bendycode ... ``` ```` Python block per turn to inspect, reason over 3D geometry with NumPy, and act in a frozen Portal 2 test chamber.

## Execution Model

- Pre-bound globals: `bendy`, `np` (`numpy`), `math`, `ActionError`. Only `numpy` and `math` may be imported; OS/file/private-attribute access is blocked.
- The world stays **frozen** between calls and advances only during imperative `bendy.*` actions. Every action refreshes `bendy.*` immediately.
- Mechanical failures raise catchable `ActionError` (`e.code`, `e.detail`). Terminal events (`SOLVED`, `DIED`, `BUDGET_EXHAUSTED`, `GIVE_UP`) immediately abort the script and end the episode; if rollback budget remains when you die, the harness auto-restores your latest saved checkpoint (`DIED_ROLLBACK`, charging 1 rollback and ending the turn).
- **Zero-blind-turn rule:** if your script does not end right after an `obs_ckpt` frame, the harness automatically appends a fresh screenshot at script exit.

## Live World State (Read-Only `np.float32`)

- `bendy.me` -> `PlayerView(pos, eye_pos, vel, yaw, pitch, health, crouching, held_mark, in_funnel, paint_power, on_ground)` (`paint_power` in `'bounce' | 'speed' | 'portal' | None`)
- `bendy.entities` -> `[mark]`, `.first(cls=..., **state)`, `.where(cls=..., visible=..., seen=..., **state)`, `.by_name(name)`
  - `Entity(mark, cls, name, pos, angles, vel, obb_mins, obb_maxs, visible, seen, state)`
  - Decoded `.state` keys:
    - `prop_weighted_cube`: `cube_type` (`standard` | `companion` | `reflective` | `sphere` | `antique`), `on_button`, plus optional `paint_type` (`'bounce' | 'speed' | 'portal'`, present only when painted)
    - `info_paint_sprayer`: `active`, `paint_type` (`'bounce' | 'speed' | 'portal' | 'cleanse'`)
    - `prop_monster_box`: `cube_type` (`frankenturret`), `on_button`, `is_box` (upright Frankenturrets hop when not on a button)
    - `prop_floor_button` / `prop_floor_cube_button` / `prop_floor_ball_button` / `prop_under_floor_button`: `pressed` (cube buttons reject spheres; ball buttons require spheres)
    - `prop_button` (pedestal): `pressed`
    - `point_laser_target`: `powered`
    - `trigger_portal_cleanser` (fizzler): `active`
    - `prop_testchamber_door`: `open` (`@exit_door` is the chamber exit)
    - `prop_tractor_beam`: `active`, `reversed`, `speed`
    - `prop_wall_projector`: `active`
    - `trigger_catapult` (faith plate): `active`, `launch_target` (`np.ndarray | None`), `player_speed`, `physics_speed`, `launch_dir` (unit vector)
    - `npc_portal_turret_floor`: `alive`, `enabled`, `tipped`, `laser_on`
    - `func_movelinear` (moving platform / piston): `start_pos`, `end_pos`, `speed`, `moving`, `phase` (`'start' | 'end' | 'to_end' | 'to_start'`)
- `bendy.panels` -> `[id]` (1-based panel IDs), `.where(kind=..., visible=..., seen=...)`
  - `Panel(id, kind, normal, corners, center, visible, seen)` (`corners` shape `(4, 3)`, `kind` in `{'floor', 'ceiling', 'wall', 'angled'}`)
  - `panel.uv(u, v)` returns the 3D world point on `[0, 1]^2`; `panel.world_to_uv(pt)` inverts it.
- `bendy.portals` -> `.blue`, `.orange` (`Portal(active, linked, center, normal, M)` where `M` is `(4, 4)` row-major transform to the linked portal, or `None`)
- `bendy.beams` -> `list[Beam]` (`Beam(emitter_mark, origin, forward, endpoint, visible, seen, segment, source)`, `.length`, `.at(t)`)
- `bendy.funnels` -> `list[Funnel]` (`Funnel(emitter_mark, segment, source, origin, endpoint, speed, visible, seen)`, `.length`, `.axis`, `.reversed`, `.flow_dir`, `.at(t)`)
- `bendy.bridges` -> `list[Bridge]` (`Bridge(emitter_mark, segment, source, corners, visible, seen)`, `.center`, `.normal`, `.kind` in `{'floor', 'wall', 'angled'}`, `.uv(u, v)`, `.world_to_uv(pt)`)
  - Unified `.source` provenance across `beams`/`funnels`/`bridges`: `'emitter' | 'blue' | 'orange' | 'cube'` (`segment = 0` primary, `1+` re-emitted).
- `bendy.physics`, `bendy.tick`, `bendy.solved`, `bendy.ledger`

## Imperative API

- **Nav & Camera:** `goto(pos, *, reaim_on_stop=False)` (pass `target.pos` directly — e.g. `bendy.goto(cube.pos)` — do not add manual standoff, since the 32u nav lattice already stops beside solids and extra offset can push you past the `96u` grab range), `move(dir, ticks, *, jump=False, crouch=False, stop_on=None)` (`dir` in `'forward'|'back'|'left'|'right'`; `stop_on` in `None|'airborne'|'edge_jump'|'landed'`), `look(yaw, pitch=0.0, *, relative=False)`, `look_at(pos_or_obj)`, `wait(ticks)`
- **Manipulation (reach `<= 96u`):** `use()`, `press(target)`, `grab(target)`, `place(pos, *, yaw=None)`, `orient(cube, yaw)`
- **Portals:** `shoot(color, pos)` (`color` in `'blue'|'orange'`, works on any portalable surface including white gel), `traverse(color, *, jump=False, drop=None)`
- **Sensing & Control:** `obs_ckpt(thing=None, *, frame=None, label='')`, `raycast(yaw, pitch, *, ignore_transparent=False)`, `save(tag)`, `load(tag)`, `step_raw(...)`, `give_up(reason='')`

## Exploration, `obs_ckpt`, FOV `raycast`, & Savestates

- **Pan & inspect:** loop `bendy.look(yaw, pitch)` + `bendy.obs_ckpt(label=...)` to scan the chamber. In `egocentric` mode, entities/panels appear once seen.
- **`obs_ckpt`:** Prefer bare `obs_ckpt(label=...)` — captures camera pose + state delta since the last checkpoint + PNG frame without repeating the full scene table. `obs_ckpt(thing, frame=True)` also accepts `'diff'`, `'portals'`, `'beams'`, `'funnels'`, `'bridges'`, any `Entity`/`Panel`/`Beam`/`Funnel`/`Bridge`, a list of them (e.g. `[btn, recv]` or `[t14, 'portals']`), or `'full'` when you explicitly need the full scene summary. Caps per turn: **6 frames**, **24 checkpoints**, **16 KB text**.
- **Camera-FOV-gated `raycast(yaw, pitch, *, ignore_transparent=False)`:** returns `RaycastHit(hit, pos, normal, dist, portalable, hit_mark, out_of_fov, surface)` where `surface` is `'portalable'|'portal_gel'|'noportal'|'glass'|'grating'|'goo'|'fizzler'|'entity'|'bridge'|'unknown'`. Pass `ignore_transparent=True` to probe portalable surfaces or white gel behind glass/grating/fizzlers/bridges. Rays outside the current camera frustum return `out_of_fov=True` immediately — call `look()` toward the direction first.
- **Savestates:** `'start'` is auto-saved at episode reset. Use `save(tag)` before risky moves and `load(tag)` to roll back cleanly. On death with rollback budget remaining, the harness automatically restores your latest saved checkpoint (`DIED_ROLLBACK`) and charges 1 rollback; with `max_rollbacks=0` (Ironman) or exhausted budget, `DIED` ends the episode. At most **1 `load()` per script**; `ledger` counters (`total_actions`, `total_ticks`, `rollbacks_used`) are monotonic and never reset.

## Portal 2 Physics & Gotchas

- **Constants:** read live engine values from `bendy.physics` (`tickrate`, `gravity`, `walk_speed`, `jump_speed`, `player_eye_z`, `grab_range`) — typically `60 Hz`, `gravity = 600 u/s^2`, `walk_speed = 175 u/s`, standing `eye_z = +64u` (crouching `+28u`), `grab_range = 96u`, and `bendy.physics.jump_speed` from `InitialHandshake`.
- **Coordinates:** `+Z` up; `yaw = 0` faces `+X`, `+yaw` turns left (CCW); `-pitch` looks up, `+pitch` looks down (`+-89 deg`).
- **Fizzlers:** **lasers pass through active fizzlers**; **portal shots are blocked** (`FIZZLED`); **players walk through unharmed**, which **clears placed portals and dissolves carried cubes**.
- **Reflector cubes:** rest flat on the floor (horizontal redirection only). To lift or drop a laser beam vertically, route it through a linked portal pair.
- **Portal traversal:** `traverse(color)` freezes mid-emergence / mid-flight so momentum is preserved — follow with `wait(ticks)` to land or coast.
- **Portal taxonomy:** Continuous fields (`beams`, `funnels`, `bridges`) expose live portal-exiting segments with `.source in ('blue', 'orange')` (lasers transform rigidly via `Portal.M`; funnels/bridges re-center on `partner.center` along `partner.normal`); discrete throwables (cubes, turrets) transit portals via `Portal.M`.
- **Excursion funnels:** Player cruise speed caps near `~125 u/s` (`wait()` coasts smoothly along `f.flow_dir`); steer/exit via `look()` + `move()`; `goto()` fails fast with `NOT_GROUND` while floating (`me.in_funnel`); drop held cubes into funnels with `look_at(pt)` + `use()` (not `place()`).
- **Hard light bridges:** `b.kind == 'floor'` is walkable via `goto(b.uv(u, v))` and supports `place()`; `b.kind == 'wall'` blocks movement/bullets; portals and lasers pass through bridges.
- **Faith plates (`trigger_catapult`):** `goto(plate.pos)` halts immediately on launch preserving momentum — follow with `wait()` to coast to landing or `move()` for air steering.
- **Turrets (`npc_portal_turret_floor`):** `place()` stands held turrets back upright — disable a grabbed turret by dropping via `use()` while moving or looking level/slightly up (avoid steep downward pitch, which wedges props into the floor), `traverse(color, drop=turret)`, or `place(..., yaw=wall_yaw)` facing a wall. Held cubes shield turret fire.
- **Moving platforms & pistons (`func_movelinear`):** ride with `wait()`; `goto()` and `place()` track moving supports natively.
- **Gels & blobby white gel:** `Panel.uv()` is only a helper for rectangular white panels; `shoot(color, pos)` takes any 3D point. On irregular white-gel blobs, inspect RGB, call 0-tick `hit = bendy.raycast(yaw, pitch)` to confirm `hit.portalable` (`hit.surface == 'portal_gel'`), and call `bendy.shoot(color, hit.pos)`.
- **Orange/Blue gel & ledge reflex:** run along orange gel and launch cleanly at a blue pad or ramp/ledge lip with `bendy.move('forward', 120, stop_on='edge_jump')` (returns mid-flight preserving momentum; follow with `wait()` or `move(..., stop_on='landed')`). Hold `crouch=True` on blue gel to suppress bounce.
- **Solving:** the engine detects `SOLVED` when you walk through `@exit_door` into the exit corridor/airlock (`wait(180)` if the exit door/elevator sequence is finishing). Benchmark chambers are verified solvable (`give_up()` is disabled by default).

## 3-Line NumPy Spatial Recipes

**1. Check if a floor spot / button intercepts a laser beam (2D horizontal distance):**

```python
rel_xy = btn.pos[:2] - em.origin[:2]
fwd_xy = em.forward[:2] / np.linalg.norm(em.forward[:2])
perp_err = float(np.linalg.norm(rel_xy - np.dot(rel_xy, fwd_xy) * fwd_xy))  # <= 24u hits
```

**2. Flat redirect yaw from cube position to target (horizontal degrees):**

```python
d = target.pos - cube_pos
yaw_deg = float(np.degrees(np.arctan2(d[1], d[0])))
bendy.place(cube_pos, yaw=yaw_deg)  # or bendy.orient(cube, yaw_deg)
```

**3. Exact 4x4 portal linkage matrix (`blue -> orange` exit point & direction):**

```python
M = bendy.portals.blue.M
exit_origin = (M @ np.append(beam.endpoint, 1.0))[:3]
exit_dir = M[:3, :3] @ beam.forward
miss = float(np.linalg.norm(np.cross(target.pos - exit_origin, exit_dir)))
```
