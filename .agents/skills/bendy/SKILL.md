---
name: bendy
description: Solve Portal 2 TestChamber puzzles by writing Python bendycode scripts using the bendy actor SDK and NumPy.
---

# TestChamber (`bendy`) Skill

Write one fenced ```` ```bendycode ... ``` ```` Python block per turn to inspect, reason over 3D geometry with NumPy, and act in a frozen Portal 2 test chamber.

## Execution Model

- Pre-bound globals: `bendy`, `np` (`numpy`), `math`, `ActionError`. Only `numpy` and `math` may be imported; OS/file/private-attribute access is blocked.
- The world stays **frozen** between calls and advances only during imperative `bendy.*` actions. Every action refreshes `bendy.*` immediately.
- **Snapshots are immutable:** `PlayerView`, `Entity`, `Panel`, `Portal`, `Beam`, `Funnel`, and `Bridge` are frozen point-in-time views. Always re-read `bendy.me`, `bendy.entities[mark]`, `bendy.portals`, etc. after any action rather than reusing stale references.
- Mechanical failures raise catchable `ActionError` (`e.code`, `e.detail`). Terminal events (`SOLVED`, `DIED`, `BUDGET_EXHAUSTED`) immediately abort the script and end the episode; if rollback budget remains when you die, the harness auto-restores your latest safe checkpoint (`DIED_ROLLBACK`, charging 1 rollback and ending the turn).
- **Zero-blind-turn rule:** if your script does not end right after an `obs_ckpt` frame, the harness automatically appends a fresh screenshot at script exit.

## Live World State (Read-Only `np.float32`)

- `bendy.me` -> `PlayerView(pos, eye_pos, vel, yaw, pitch, health, crouching, held_mark, in_funnel, paint_power, on_ground)` (`paint_power` in `'bounce' | 'speed' | 'portal' | None`)
- `bendy.entities` -> `[mark]`, `.get(mark, default)`, `.first(cls=..., **state)`, `.where(cls=..., visible=..., seen=..., **state)`, `.by_name(name)`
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
- `bendy.panels` -> `[id]` (1-based panel IDs), `.get(id, default)`, `.where(kind=..., visible=..., seen=...)`
  - `Panel(id, kind, normal, corners, center, visible, seen)` (`corners` shape `(4, 3)`, `kind` in `{'floor', 'ceiling', 'wall', 'angled'}`)
  - `panel.uv(u, v)` returns the 3D world point on `[0, 1]^2`; `panel.world_to_uv(pt)` inverts it.
- `bendy.portals` -> `.blue`, `.orange` (`Portal(active, linked, center, normal, M)` where `M` is `(4, 4)` row-major transform to the linked portal, or `None`)
- `bendy.beams` -> `list[Beam]` (`Beam(emitter_mark, origin, forward, endpoint, visible, seen, segment, source)`, `.length`, `.at(t)`)
- `bendy.funnels` -> `list[Funnel]` (`Funnel(emitter_mark, segment, source, origin, endpoint, speed, visible, seen)`, `.length`, `.axis`, `.reversed`, `.flow_dir`, `.at(t)`)
- `bendy.bridges` -> `list[Bridge]` (`Bridge(emitter_mark, segment, source, corners, visible, seen)`, `.center`, `.normal`, `.kind` in `{'floor', 'wall', 'angled'}`, `.uv(u, v)`, `.world_to_uv(pt)`)
  - Unified `.source` provenance across `beams`/`funnels`/`bridges`: `'emitter' | 'blue' | 'orange' | 'cube'` (`segment = 0` primary, `1+` re-emitted).
- `bendy.world` (`WorldSnapshot`), `bendy.physics` (`PhysicsConstants`), `bendy.tick`, `bendy.solved`, `bendy.ledger` (`Ledger(total_actions, total_ticks, rollbacks_used, total_turns, max_rollbacks, max_actions, max_ticks)`), `bendy.scene_summary()`

## Imperative API

All positional `pos` / `pos_or_obj` parameters accept a 3D coordinate `[x, y, z]` (`np.ndarray` or sequence) or any world object (`Entity`, `Panel`, `Portal`, `Beam`, `Funnel`, `Bridge`). All `target` / `cube` / `drop` parameters accept an `Entity` or integer `mark`.

- **Nav & Camera:**
  - `bendy.goto(pos, *, reaim_on_stop=False)` — navigate on foot to `pos`. Pass `target.pos` directly (e.g. `bendy.goto(cube.pos)`) without manual standoff, since the `32u` nav lattice already stops beside solids and extra offset can push you past the `96u` grab range. When stepping onto a floor button, `goto(btn.pos)` can occasionally stop on the button rim; check `bendy.entities[btn.mark].state['pressed']` and follow with a short `move()` onto the plunger if needed.
  - `bendy.move(dir, ticks, *, jump=False, crouch=False, stop_on=None)` — hold movement for `ticks` ticks (`dir` in `'forward' | 'back' | 'left' | 'right'`; `stop_on` in `None | 'airborne' | 'edge_jump' | 'landed'`).
  - `bendy.look(yaw, pitch=0.0, *, relative=False)` — set or offset camera angles in degrees (`1` tick).
  - `bendy.look_at(pos_or_obj)` — aim camera directly at `pos_or_obj` (`1` tick).
  - `bendy.wait(ticks)` — advance the frozen world by `ticks` ticks with neutral input.
- **Manipulation (reach `<= 96u`):**
  - `bendy.use()` — pulse raw `+use` without a target (drops a held prop in place without standing it upright, or interacts directly ahead).
  - `bendy.press(target)` — aim at and press a pedestal button / interactable within reach.
  - `bendy.grab(target)` — grab a carryable prop within reach and confirm `bendy.me.held_mark`.
  - `bendy.place(pos, *, yaw=None)` — set the held object down at `pos` with optional absolute `yaw` (deg).
  - `bendy.orient(cube, yaw)` — rotate a nearby seated cube flat in place to absolute `yaw` (deg).
- **Portals:**
  - `bendy.shoot(color, pos)` — fire `'blue'` or `'orange'` portal at `pos` (works on any portalable surface including white gel). Takes `~20` ticks grounded (portalgun settle) vs `1` tick airborne. Immediately after `traverse()`, you may sit directly on the exit portal plane where steep shots can fail with `NO_LOS` — step 1–2 ticks clear of the mouth first.
  - `bendy.traverse(color, *, jump=False, drop=None)` — walk through, jump into (`jump=True`), or drop a held prop (`drop=cube`) into a linked portal.
- **Sensing, Checkpoints, & Low-Level Escape Hatch:**
  - `bendy.obs_ckpt(thing=None, *, frame=None, label='')` — record an in-script observation checkpoint and optional PNG frame.
  - `bendy.raycast(yaw, pitch, *, ignore_transparent=False)` — 0-tick camera-FOV-gated raycast.
  - `bendy.save(tag)` — save atomic `.p2sav` checkpoint (`tag` matches `[A-Za-z0-9_-]{1,64}`; allowed anywhere including mid-air).
  - `bendy.load(tag)` — restore a saved checkpoint (at most 1 `load()` per script).
  - `bendy.step_raw(num_ticks=1, *, forward=False, backward=False, left=False, right=False, use=False, jump=False, crouch=False, zoom_in=False, zoom_out=False, portal_primary=False, portal_secondary=False, mouse_dx=0.0, mouse_dy=0.0, copy_pixels=False)` — low-level per-tick input bundle returning `WorldSnapshot` (useful for simultaneous inputs, air-strafing, or suppressing portal funneling).

## Exploration, `obs_ckpt`, FOV `raycast`, & Savestates

- **Pan & inspect:** loop `bendy.look(yaw, pitch)` + `bendy.obs_ckpt(label=...)` to scan the chamber. In `egocentric` mode, entities/panels/fields appear once seen.
- **`obs_ckpt`:** Prefer bare `obs_ckpt(label=...)` — captures camera pose + state delta since the last checkpoint + PNG frame without repeating the full scene table. `obs_ckpt(thing, frame=True)` also accepts `'diff'`, `'portals'`, `'beams'`, `'funnels'`, `'bridges'`, any `Entity`/`Panel`/`Beam`/`Funnel`/`Bridge`, a list of them (e.g. `[btn, recv]` or `[t14, 'portals']`), or `'full'` when you explicitly need the full scene summary. Caps per turn: **6 frames**, **24 checkpoints**, **16 KB text**.
- **Camera-FOV-gated `raycast(yaw, pitch, *, ignore_transparent=False)`:** returns `RaycastHit(hit, pos, normal, dist, portalable, hit_mark, out_of_fov, surface)` where `surface` is `'portalable' | 'portal_gel' | 'noportal' | 'glass' | 'grating' | 'goo' | 'fizzler' | 'entity' | 'bridge' | 'unknown'`. Pass `ignore_transparent=True` to probe portalable surfaces or white gel behind glass/grating/fizzlers/bridges. Rays outside the current camera frustum return `out_of_fov=True` immediately — call `look()` toward the direction first. Zero-tick `raycast()` calls use their own high per-turn cap (`8192`) separate from motor actions.
- **Savestates:** `'start'` is auto-saved at episode reset. Use `save(tag)` before risky moves and `load(tag)` to roll back cleanly. Discovered `seen` entities/panels/fields are **monotonic** across `load()` and `DIED_ROLLBACK` within an episode (rolling back never erases map knowledge). On death with rollback budget remaining, the harness auto-restores your latest saved checkpoint (`DIED_ROLLBACK`, charging 1 rollback); if a restored save is immediately lethal (e.g. saved mid-air over goo) and you die again without saving a newer tag, the next auto-rollback automatically steps back down your save stack toward `'start'`. With `max_rollbacks=0` (Ironman) or exhausted budget, `DIED` ends the episode. At most **1 `load()` per script**; `ledger` counters (`total_actions`, `total_ticks`, `rollbacks_used`) are monotonic and never reset.

## Portal 2 Physics & Gotchas

- **Constants:** read live engine values from `bendy.physics` (`tickrate`, `gravity`, `walk_speed`, `jump_speed`, `player_eye_z`, `grab_range`) — typically `60 Hz`, `gravity = 600 u/s^2`, `walk_speed = 175 u/s`, standing `eye_z = +64u` (crouching `+28u`), `grab_range = 96u`, and `bendy.physics.jump_speed` from `InitialHandshake`.
- **Coordinates:** `+Z` up; `yaw = 0` faces `+X`, `+yaw` turns left (CCW); `-pitch` looks up, `+pitch` looks down (`+-89 deg`).
- **Fizzlers:** **lasers pass through active fizzlers**; **portal shots are blocked** (`FIZZLED`); **players walk through unharmed**, which **clears placed portals and dissolves carried cubes**.
- **Reflector cubes & cube sockets:** reflector cubes rest flat on the floor (horizontal redirection only); to lift or drop a laser beam vertically, route it through a linked portal pair. `prop_floor_cube_button` sockets mechanically snap seated cubes to `90 deg` yaw increments (`0/90/180/270`), so do not rely on arbitrary fine cube yaw inside a cube-socket button.
- **Portal traversal & funneling:** `traverse(color)` freezes mid-emergence / mid-flight preserving momentum — follow with `wait(ticks)` to coast or land. Note Portal 2's built-in **portal funneling** snaps low-speed emergence toward portal centers and zeroes tangential velocity; hold a movement key (`move()` or `step_raw()`) during emergence to suppress funneling when you need lateral drift.
- **Portal taxonomy:** Continuous fields (`beams`, `funnels`, `bridges`) expose live re-emitted segments with `.source in ('blue', 'orange', 'cube')` (lasers transform rigidly via `Portal.M`; funnels/bridges re-center on `partner.center` along `partner.normal`); discrete throwables (cubes, turrets) transit portals via `Portal.M`.
- **Excursion funnels:** Player cruise speed caps near `~125 u/s` (`wait()` coasts smoothly along `f.flow_dir`); steer/exit via `look()` + `move()`; `goto()` fails fast with `NOT_GROUND` while floating (`me.in_funnel`); drop held cubes into funnels with `look_at(pt)` + `use()` (not `place()`).
- **Hard light bridges:** `b.kind == 'floor'` is walkable via `goto(b.uv(u, v))` and supports `place()`; `b.kind == 'wall'` blocks movement/bullets; portals and lasers pass through bridges.
- **Faith plates (`trigger_catapult`):** `goto(plate.pos)` halts immediately on launch preserving momentum — follow with `wait()` to coast to landing or `move()` for air steering.
- **Turrets (`npc_portal_turret_floor`):** `place()` stands held turrets back upright — disable a grabbed turret by dropping via `use()` while moving or looking level/slightly up (avoid steep downward pitch, which wedges props into the floor), `traverse(color, drop=turret)`, or `place(..., yaw=wall_yaw)` facing a wall. Held cubes shield turret fire.
- **Moving platforms & pistons (`func_movelinear`):** ride with `wait()`; `goto()` and `place()` track moving supports natively.
- **Gels & blobby white gel:** `Panel.uv()` is only a helper for rectangular white panels; `shoot(color, pos)` takes any 3D point. On irregular white-gel blobs, inspect RGB, call 0-tick `hit = bendy.raycast(yaw, pitch)` to confirm `hit.portalable` (`hit.surface == 'portal_gel'`), and call `bendy.shoot(color, hit.pos)`.
- **Orange/Blue gel & ledge reflex:** run along orange gel and launch cleanly at a blue pad or ramp/ledge lip with `bendy.move('forward', 120, stop_on='edge_jump')` (returns mid-flight preserving momentum; follow with `wait()` or `move(..., stop_on='landed')`). Hold `crouch=True` on blue gel to suppress bounce.
- **Solving:** the engine detects `SOLVED` when you walk through `@exit_door` into the exit corridor/airlock (`wait(180)` if the exit door/elevator sequence is finishing).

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
