"""Immutable NumPy world model, delta-snapshot merger, and semantic diff."""

from collections.abc import Iterator
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from p2harness import harness_pb2

_CUBE_TYPES = {
    0: 'standard',
    1: 'companion',
    2: 'reflective',
    3: 'sphere',
    4: 'antique',
}

_SURFACE_KINDS = {
    0: 'unknown',
    1: 'portalable',
    2: 'noportal',
    3: 'glass',
    4: 'grating',
    5: 'goo',
    6: 'fizzler',
    7: 'entity',
    8: 'bridge',
    9: 'portal_gel',
}

_FIELD_SOURCES = {
    0: 'emitter',
    1: 'blue',
    2: 'orange',
    3: 'cube',
}

_PAINT_POWERS = {
    0: None,
    1: 'bounce',
    2: 'speed',
    3: 'portal',
}

_PAINT_TYPES = {
    0: 'bounce',
    2: 'speed',
    3: 'portal',
    4: 'cleanse',
}

_OFF_MAP_DOOR_KEYWORDS = ('airlock', 'elevator')
_DEFAULT_OFF_MAP_DIST = 2500.0
_OFF_MAP_DOOR_DIST = 1500.0
_PANEL_BBOX_PAD = 1024.0


def _vec3(v: harness_pb2.Vector3) -> np.ndarray:
    """Convert a protobuf Vector3 into a read-only float32 (3,) array."""
    arr = np.array((v.x, v.y, v.z), dtype=np.float32)
    arr.setflags(write=False)
    return arr


def _field_value(field: harness_pb2.EntityField) -> Any:
    """Extract the active oneof value from an EntityField, or None if unset."""
    which = field.WhichOneof('value')
    if not which:
        return None
    val = getattr(field, which)
    if which == 'vec3_val':
        return _vec3(val)
    return val


def _ro_vec3(v: np.ndarray | Sequence[float]) -> np.ndarray:
    """Convert a 3-element sequence into a read-only float32 (3,) array."""
    arr = np.array(v, dtype=np.float32)
    arr.setflags(write=False)
    return arr


def _angles_to_forward(angles: np.ndarray | Sequence[float]) -> np.ndarray:
    """Convert Source (pitch, yaw, roll) degrees into a read-only unit forward."""
    pitch = float(np.radians(angles[0]))
    yaw = float(np.radians(angles[1]))
    return _ro_vec3(
        (np.cos(pitch) * np.cos(yaw), np.cos(pitch) * np.sin(yaw), -np.sin(pitch))
    )


def _state_val_eq(a: Any, b: Any) -> bool:
    """Compare two Entity.state values safely when either is a NumPy array."""
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        if not (isinstance(a, np.ndarray) and isinstance(b, np.ndarray)):
            return False
        return a.shape == b.shape and bool(np.allclose(a, b, atol=1e-4))
    return bool(a == b)


def _fmt_state_val(v: Any) -> str:
    """Format an Entity.state value concisely for semantic diffs."""
    if isinstance(v, np.ndarray) and v.shape == (3,):
        return _fmt_xyz(v)
    return str(v)


def _project_state(
    class_name: str,
    fields: dict[str, Any],
    *,
    pos: np.ndarray | None = None,
    vel: np.ndarray | None = None,
    angles: np.ndarray | None = None,
) -> dict[str, Any]:
    """Decode class-specific semantic status fields from merged entity fields."""
    if class_name == 'prop_weighted_cube':
        st: dict[str, Any] = {
            'cube_type': _CUBE_TYPES.get(fields.get('m_nCubeType'), 'standard'),
            'on_button': bool(fields.get('m_bActivated', False)),
        }
        pt = fields.get('m_nCurrentPaintedType')
        if pt is not None and int(pt) in (0, 2, 3):
            st['paint_type'] = _PAINT_TYPES[int(pt)]
        return st
    if class_name == 'info_paint_sprayer':
        pt = int(fields.get('m_PaintPowerType', 4))
        return {
            'active': bool(fields.get('m_bActive', False)),
            'paint_type': _PAINT_TYPES.get(pt, 'cleanse'),
        }
    if class_name == 'prop_monster_box':
        return {
            'cube_type': 'frankenturret',
            'on_button': bool(fields.get('m_bForcedAsBox', False)),
            'is_box': bool(fields.get('m_bIsABox', False)),
        }
    if class_name == 'point_laser_target':
        return {'powered': bool(fields.get('m_bPowered', False))}
    if class_name == 'trigger_portal_cleanser':
        return {'active': not bool(fields.get('m_bDisabled', False))}
    if class_name == 'trigger_catapult':
        lt = fields.get('launch_target_pos')
        launch_angles = fields.get('m_vecLaunchAngles')
        return {
            'active': not bool(fields.get('m_bDisabled', False)),
            'launch_target': _ro_vec3(lt) if lt is not None else None,
            'player_speed': float(fields.get('m_flPlayerVelocity', 0.0)),
            'physics_speed': float(fields.get('m_flPhysicsVelocity', 0.0)),
            'launch_dir': _angles_to_forward(
                (0.0, 0.0, 0.0) if launch_angles is None else launch_angles
            ),
        }
    if class_name == 'npc_portal_turret_floor':
        ang = (0.0, 0.0, 0.0) if angles is None else angles
        up_z = float(np.cos(np.radians(ang[0])) * np.cos(np.radians(ang[2])))
        tipped = bool(up_z < 0.5)
        alive = (int(fields.get('m_lifeState', 0)) == 0) and not bool(
            fields.get('m_bSelfDestructing', False)
        )
        enabled = bool(fields.get('m_bEnabled', True))
        laser_on = (
            bool(fields.get('m_bLaserOn', False)) and alive and enabled and not tipped
        )
        return {
            'alive': alive,
            'enabled': enabled,
            'tipped': tipped,
            'laser_on': laser_on,
        }
    if class_name == 'func_movelinear':
        p = _ro_vec3((0.0, 0.0, 0.0) if pos is None else pos)
        v = _ro_vec3((0.0, 0.0, 0.0) if vel is None else vel)
        raw_p1 = fields.get('world_pos1')
        if raw_p1 is None:
            raw_p1 = fields.get('m_vecPosition1')
        raw_p2 = fields.get('world_pos2')
        if raw_p2 is None:
            raw_p2 = fields.get('m_vecPosition2')
        start_pos = _ro_vec3(p if raw_p1 is None else raw_p1)
        end_pos = _ro_vec3(p if raw_p2 is None else raw_p2)
        speed = float(fields.get('m_flSpeed', 0.0))
        speed_now = float(np.linalg.norm(v))
        moving = bool(speed_now > 1.0 or int(fields.get('m_movementType', 0)) != 0)
        if speed_now > 1.0:
            phase = (
                'to_end' if float(np.dot(v, end_pos - start_pos)) >= 0.0 else 'to_start'
            )
        else:
            phase = (
                'start'
                if float(np.linalg.norm(p - start_pos))
                <= float(np.linalg.norm(p - end_pos))
                else 'end'
            )
        return {
            'start_pos': start_pos,
            'end_pos': end_pos,
            'speed': speed,
            'moving': moving,
            'phase': phase,
        }
    if class_name == 'prop_button':
        return {'pressed': fields.get('m_nSequence') == 3}
    if 'button' in class_name:
        return {'pressed': bool(fields.get('m_bButtonState', False))}
    if class_name == 'prop_testchamber_door':
        return {'open': bool(fields.get('m_bIsOpen', False))}
    if 'door' in class_name:
        return {}
    if class_name == 'prop_tractor_beam':
        speed = float(fields.get('m_flLinearForce', 0.0))
        return {
            'active': bool(fields.get('m_bEnabled', False)),
            'reversed': speed < 0.0,
            'speed': speed,
        }
    if class_name == 'prop_wall_projector':
        return {'active': bool(fields.get('m_bEnabled', False))}
    if class_name == 'env_portal_laser' and 'm_bLaserOn' in fields:
        return {'on': bool(fields['m_bLaserOn'])}
    return {}


def _panel_kind(normal: np.ndarray) -> str:
    """Classify a surface normal into floor, ceiling, wall, or angled."""
    nz = float(normal[2])
    if nz > 0.9:
        return 'floor'
    if nz < -0.9:
        return 'ceiling'
    if abs(nz) < 0.1:
        return 'wall'
    return 'angled'


def _plane_axes(normal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Compute an orthonormal (u, v) basis on a plane with the given normal."""
    n = normal.astype(np.float64)
    norm = np.linalg.norm(n)
    if norm < 1e-6:
        return np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
    n = n / norm
    up = np.array([0.0, 0.0, 1.0]) if abs(n[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    u = np.cross(n, up)
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    v /= np.linalg.norm(v)
    return u, v


def _quad_center(corners: np.ndarray) -> np.ndarray:
    """Return read-only float32 centroid of a (4, 3) quad."""
    c = corners.mean(axis=0).astype(np.float32)
    c.setflags(write=False)
    return c


def _quad_normal(corners: np.ndarray) -> np.ndarray:
    """Return read-only float32 unit normal of a (4, 3) quad from its diagonals."""
    c0, c1, c2, c3 = corners.astype(np.float64)
    n = np.cross(c2 - c0, c3 - c1)
    norm = float(np.linalg.norm(n))
    arr = (n / norm if norm > 1e-6 else np.array((0.0, 0.0, 1.0))).astype(np.float32)
    arr.setflags(write=False)
    return arr


def _quad_uv(corners: np.ndarray, u: float, v: float) -> np.ndarray:
    """Return the 3D world point on a (4, 3) quad at bilinear coordinates (u, v)."""
    c0, c1, c2, c3 = corners
    bot = c0 + np.float32(u) * (c1 - c0)
    top = c3 + np.float32(u) * (c2 - c3)
    return (bot + np.float32(v) * (top - bot)).astype(np.float32)


def _quad_world_to_uv(
    corners: np.ndarray, pt: np.ndarray | Sequence[float]
) -> tuple[float, float]:
    """Project a 3D world point onto a (4, 3) quad's (u, v) coordinates."""
    p = np.asarray(pt, dtype=np.float64)
    c0, c1, c2, c3 = corners.astype(np.float64)
    du = c1 - c0
    dv = c3 - c0
    if np.linalg.norm(du) < 1e-6 or np.linalg.norm(dv) < 1e-6:
        return (0.5, 0.5)

    basis = np.column_stack((du, dv))
    uv_sol, *_ = np.linalg.lstsq(basis, p - c0, rcond=None)
    u, v = float(uv_sol[0]), float(uv_sol[1])

    twist = c0 - c1 + c2 - c3
    if np.linalg.norm(twist) > 1e-4:
        for _ in range(4):
            q = (1.0 - v) * ((1.0 - u) * c0 + u * c1) + v * ((1.0 - u) * c3 + u * c2)
            dq_du = (1.0 - v) * (c1 - c0) + v * (c2 - c3)
            dq_dv = (1.0 - u) * (c3 - c0) + u * (c2 - c1)
            jac = np.column_stack((dq_du, dq_dv))
            delta, *_ = np.linalg.lstsq(jac, p - q, rcond=None)
            u += float(delta[0])
            v += float(delta[1])
            if float(np.linalg.norm(delta)) < 1e-7:
                break
    return (u, v)


def _corners_array(pts: Sequence[harness_pb2.Vector3]) -> np.ndarray:
    """Convert 4 protobuf Vector3 corners into a read-only (4, 3) float32 array."""
    arr = np.array([(c.x, c.y, c.z) for c in pts], dtype=np.float32)
    arr.setflags(write=False)
    return arr


def _panel_corners(sm: harness_pb2.SurfaceMark, normal: np.ndarray) -> np.ndarray:
    """Build read-only (4, 3) float32 corners from a SurfaceMark."""
    if len(sm.corners) == 4:
        return _corners_array(sm.corners)

    # Fallback for snapshots without explicit corners: project AABB onto plane.
    u, v = _plane_axes(normal)
    mins = np.array((sm.mins.x, sm.mins.y, sm.mins.z), dtype=np.float64)
    maxs = np.array((sm.maxs.x, sm.maxs.y, sm.maxs.z), dtype=np.float64)
    center = np.array((sm.center.x, sm.center.y, sm.center.z), dtype=np.float64)
    n = normal.astype(np.float64)
    n_norm = np.linalg.norm(n)
    if n_norm > 1e-6:
        n = n / n_norm
    dist = float(np.dot(center, n))
    box_pts = np.array(
        [
            [
                mins[0] if (i & 1) == 0 else maxs[0],
                mins[1] if (i & 2) == 0 else maxs[1],
                mins[2] if (i & 4) == 0 else maxs[2],
            ]
            for i in range(8)
        ],
        dtype=np.float64,
    )
    us = box_pts @ u
    vs = box_pts @ v
    umin, umax = float(us.min()), float(us.max())
    vmin, vmax = float(vs.min()), float(vs.max())
    arr = np.array(
        [
            umin * u + vmin * v + dist * n,
            umax * u + vmin * v + dist * n,
            umax * u + vmax * v + dist * n,
            umin * u + vmax * v + dist * n,
        ],
        dtype=np.float32,
    )
    arr.setflags(write=False)
    return arr


@dataclass(frozen=True)
class PhysicsConstants:
    """Engine movement and sensing constants from InitialHandshake."""

    tickrate: float = 60.0
    gravity: float = 600.0
    walk_speed: float = 175.0
    jump_speed: float = 158.75
    player_eye_z: float = 64.0
    grab_range: float = 96.0

    @classmethod
    def from_proto(cls, pb: harness_pb2.PhysicsConstants | None) -> 'PhysicsConstants':
        """Construct constants from protobuf, falling back to defaults if unset."""
        defaults = cls()
        if pb is None:
            return defaults
        return cls(
            tickrate=pb.tickrate or defaults.tickrate,
            gravity=pb.gravity or defaults.gravity,
            walk_speed=pb.walk_speed or defaults.walk_speed,
            jump_speed=pb.jump_speed or defaults.jump_speed,
            player_eye_z=pb.player_eye_z or defaults.player_eye_z,
            grab_range=pb.grab_range or defaults.grab_range,
        )


@dataclass(frozen=True)
class PlayerView:
    """Snapshot of Bendy's pose, velocity, health, and held entity."""

    pos: np.ndarray
    eye_pos: np.ndarray
    vel: np.ndarray
    yaw: float
    pitch: float
    health: int
    crouching: bool
    held_mark: int | None
    in_funnel: bool = False
    paint_power: str | None = None
    on_ground: bool = True


@dataclass(frozen=True)
class Entity:
    """Snapshot of one marked puzzle entity."""

    mark: int
    cls: str
    name: str
    pos: np.ndarray
    angles: np.ndarray
    vel: np.ndarray
    obb_mins: np.ndarray
    obb_maxs: np.ndarray
    visible: bool
    seen: bool
    state: dict[str, Any]


@dataclass(frozen=True)
class Panel:
    """Snapshot of one portalable surface quad."""

    id: int
    kind: str
    normal: np.ndarray
    corners: np.ndarray
    center: np.ndarray
    visible: bool
    seen: bool

    def uv(self, u: float, v: float) -> np.ndarray:
        """Return the 3D world point on the quad at bilinear coordinates (u, v)."""
        return _quad_uv(self.corners, u, v)

    def world_to_uv(self, pt: np.ndarray | Sequence[float]) -> tuple[float, float]:
        """Project a 3D world point onto this quad's (u, v) coordinates."""
        return _quad_world_to_uv(self.corners, pt)


@dataclass(frozen=True)
class Portal:
    """Snapshot of one portal slot (blue or orange)."""

    active: bool
    linked: bool
    center: np.ndarray
    normal: np.ndarray
    M: np.ndarray | None


@dataclass(frozen=True)
class PortalsView:
    """Pair of blue and orange portal snapshots."""

    blue: Portal
    orange: Portal

    def __getitem__(self, color: str) -> Portal:
        """Index portal by color name ('blue' or 'orange')."""
        key = color.lower()
        if key == 'blue':
            return self.blue
        if key == 'orange':
            return self.orange
        raise KeyError(color)


@dataclass(frozen=True)
class Beam:
    """Snapshot of one active laser beam segment."""

    emitter_mark: int
    origin: np.ndarray
    forward: np.ndarray
    endpoint: np.ndarray
    visible: bool
    seen: bool
    segment: int = 0
    source: str = 'emitter'

    @property
    def length(self) -> float:
        """Return Euclidean length of the beam segment in world units."""
        return float(np.linalg.norm(self.endpoint - self.origin))

    def at(self, t: float) -> np.ndarray:
        """Return parametric point origin + t * (endpoint - origin) for t in [0, 1]."""
        return (self.origin + np.float32(t) * (self.endpoint - self.origin)).astype(
            np.float32
        )


@dataclass(frozen=True)
class Funnel:
    """Snapshot of one active excursion funnel segment."""

    emitter_mark: int
    segment: int
    source: str
    origin: np.ndarray
    endpoint: np.ndarray
    speed: float
    visible: bool
    seen: bool

    @property
    def length(self) -> float:
        """Return Euclidean length of the funnel segment in world units."""
        return float(np.linalg.norm(self.endpoint - self.origin))

    @property
    def axis(self) -> np.ndarray:
        """Return read-only float32 unit vector from origin to endpoint."""
        d = (self.endpoint - self.origin).astype(np.float64)
        norm = float(np.linalg.norm(d))
        arr = (d / norm if norm > 1e-6 else np.zeros(3)).astype(np.float32)
        arr.setflags(write=False)
        return arr

    @property
    def reversed(self) -> bool:
        """True when funnel pulls toward origin (negative speed)."""
        return self.speed < 0.0

    @property
    def flow_dir(self) -> np.ndarray:
        """Return read-only float32 unit travel direction along funnel polarity."""
        arr = (-self.axis if self.reversed else self.axis).astype(np.float32)
        arr.setflags(write=False)
        return arr

    def at(self, t: float) -> np.ndarray:
        """Return parametric point origin + t * (endpoint - origin) for t in [0, 1]."""
        return (self.origin + np.float32(t) * (self.endpoint - self.origin)).astype(
            np.float32
        )


@dataclass(frozen=True)
class Bridge:
    """Snapshot of one active hard light bridge quad."""

    emitter_mark: int
    segment: int
    source: str
    corners: np.ndarray
    visible: bool
    seen: bool

    @property
    def center(self) -> np.ndarray:
        """Return read-only float32 centroid of the bridge quad."""
        return _quad_center(self.corners)

    @property
    def normal(self) -> np.ndarray:
        """Return read-only float32 unit surface normal of the bridge quad."""
        return _quad_normal(self.corners)

    @property
    def kind(self) -> str:
        """Classify bridge orientation into floor, wall, or angled."""
        k = _panel_kind(self.normal)
        return 'floor' if k == 'ceiling' else k

    def uv(self, u: float, v: float) -> np.ndarray:
        """Return the 3D world point on the bridge quad at (u, v)."""
        return _quad_uv(self.corners, u, v)

    def world_to_uv(self, pt: np.ndarray | Sequence[float]) -> tuple[float, float]:
        """Project a 3D world point onto this bridge quad's (u, v) coordinates."""
        return _quad_world_to_uv(self.corners, pt)


@dataclass(frozen=True)
class RaycastHit:
    """Result of a camera-FOV-gated raycast."""

    hit: bool
    pos: np.ndarray
    normal: np.ndarray
    dist: float
    portalable: bool
    hit_mark: int | None
    out_of_fov: bool
    surface: str = 'unknown'

    @classmethod
    def from_proto(cls, resp: harness_pb2.RaycastResponse) -> 'RaycastHit':
        """Construct a RaycastHit from a protobuf RaycastResponse."""
        kind = int(getattr(resp, 'surface_kind', 0))
        return cls(
            hit=bool(resp.hit),
            pos=_vec3(resp.pos),
            normal=_vec3(resp.normal),
            dist=float(resp.dist),
            portalable=bool(resp.portalable),
            hit_mark=resp.hit_mark or None,
            out_of_fov=bool(resp.out_of_fov),
            surface=_SURFACE_KINDS.get(kind, 'unknown'),
        )


class EntityCollection:
    """Read-only indexed collection of marked entities sorted by mark."""

    def __init__(self, entities: Sequence[Entity] = ()):
        """Build an entity collection sorted by ascending mark."""
        ordered = tuple(sorted(entities, key=lambda e: e.mark))
        self._items = ordered
        self._by_mark = {e.mark: e for e in ordered}

    def __getitem__(self, mark: int) -> Entity:
        """Return entity with the given integer mark, or raise KeyError."""
        if mark not in self._by_mark:
            raise KeyError(
                f'entity mark {mark} not found (valid marks: {sorted(self._by_mark)})'
            )
        return self._by_mark[mark]

    def __contains__(self, item: object) -> bool:
        """Check membership by integer mark or Entity instance."""
        if isinstance(item, Entity):
            return item.mark in self._by_mark
        return item in self._by_mark

    def __iter__(self) -> Iterator[Entity]:
        """Iterate over entities in ascending mark order."""
        return iter(self._items)

    def __len__(self) -> int:
        """Return number of entities."""
        return len(self._items)

    def get(self, mark: int, default: Any = None) -> Any:
        """Return entity by mark, or default if absent."""
        return self._by_mark.get(mark, default)

    def where(
        self,
        cls: str | None = None,
        *,
        visible: bool | None = None,
        seen: bool | None = None,
        name: str | None = None,
        **state: Any,
    ) -> list[Entity]:
        """Filter entities by class, visibility, seen bit, name, and state keys."""
        out: list[Entity] = []
        for ent in self._items:
            if cls is not None and ent.cls != cls:
                continue
            if visible is not None and ent.visible is not visible:
                continue
            if seen is not None and ent.seen is not seen:
                continue
            if name is not None and ent.name != name:
                continue
            if state and not all(
                k in ent.state and _state_val_eq(ent.state[k], v)
                for k, v in state.items()
            ):
                continue
            out.append(ent)
        return out

    def first(
        self,
        cls: str | None = None,
        *,
        visible: bool | None = None,
        seen: bool | None = None,
        name: str | None = None,
        **state: Any,
    ) -> Entity | None:
        """Return the first entity matching the filters, or None."""
        matches = self.where(cls, visible=visible, seen=seen, name=name, **state)
        return matches[0] if matches else None

    def by_name(self, name: str) -> Entity | None:
        """Return the entity matching targetname (exact first, then substring)."""
        for ent in self._items:
            if ent.name == name:
                return ent
        for ent in self._items:
            if name and name in ent.name:
                return ent
        return None

    def __repr__(self) -> str:
        """Return a concise collection representation."""
        return f'EntityCollection({len(self._items)} entities)'


class PanelCollection:
    """Read-only indexed collection of portalable panels sorted by id."""

    def __init__(self, panels: Sequence[Panel] = ()):
        """Build a panel collection sorted by ascending panel id."""
        ordered = tuple(sorted(panels, key=lambda p: p.id))
        self._items = ordered
        self._by_id = {p.id: p for p in ordered}

    def __getitem__(self, panel_id: int) -> Panel:
        """Return panel with the given integer id, or raise KeyError."""
        if panel_id not in self._by_id:
            raise KeyError(
                f'panel id {panel_id} not found '
                f'(valid 1-based ids: {sorted(self._by_id)})'
            )
        return self._by_id[panel_id]

    def __contains__(self, item: object) -> bool:
        """Check membership by integer id or Panel instance."""
        if isinstance(item, Panel):
            return item.id in self._by_id
        return item in self._by_id

    def __iter__(self) -> Iterator[Panel]:
        """Iterate over panels in ascending id order."""
        return iter(self._items)

    def __len__(self) -> int:
        """Return number of panels."""
        return len(self._items)

    def get(self, panel_id: int, default: Any = None) -> Any:
        """Return panel by id, or default if absent."""
        return self._by_id.get(panel_id, default)

    def where(
        self,
        kind: str | None = None,
        *,
        visible: bool | None = None,
        seen: bool | None = None,
    ) -> list[Panel]:
        """Filter panels by kind, visibility, and seen bit."""
        out: list[Panel] = []
        for panel in self._items:
            if kind is not None and panel.kind != kind:
                continue
            if visible is not None and panel.visible is not visible:
                continue
            if seen is not None and panel.seen is not seen:
                continue
            out.append(panel)
        return out

    def first(
        self,
        kind: str | None = None,
        *,
        visible: bool | None = None,
        seen: bool | None = None,
    ) -> Panel | None:
        """Return the first panel matching the filters, or None."""
        matches = self.where(kind, visible=visible, seen=seen)
        return matches[0] if matches else None

    def __repr__(self) -> str:
        """Return a concise collection representation."""
        return f'PanelCollection({len(self._items)} panels)'


@dataclass(frozen=True)
class WorldSnapshot:
    """Immutable snapshot of the entire parsed chamber state at one server tick."""

    tick: int
    me: PlayerView
    entities: EntityCollection
    panels: PanelCollection
    portals: PortalsView
    beams: tuple[Beam, ...]
    solved: bool
    exit_signal_mask: int
    funnels: tuple[Funnel, ...] = ()
    bridges: tuple[Bridge, ...] = ()


def _portal_from_proto(pinfo: harness_pb2.PortalInfo) -> Portal:
    """Build a Portal dataclass from protobuf PortalInfo."""
    mat = None
    if len(pinfo.matrix_to_linked) == 16:
        mat = np.array(pinfo.matrix_to_linked, dtype=np.float32).reshape(4, 4)
        mat.setflags(write=False)
    return Portal(
        active=bool(pinfo.active),
        linked=bool(pinfo.linked),
        center=_vec3(pinfo.mouth_center),
        normal=_vec3(pinfo.mouth_normal),
        M=mat,
    )


def _panel_bounds(panels: Sequence[Panel]) -> tuple[np.ndarray, np.ndarray] | None:
    """Return padded (mins, maxs) bounding box across all panels, or None."""
    if not panels:
        return None
    pts = np.concatenate([p.corners for p in panels], axis=0)
    return (
        pts.min(axis=0) - _PANEL_BBOX_PAD,
        pts.max(axis=0) + _PANEL_BBOX_PAD,
    )


def _is_off_map_distractor(
    ent: Entity,
    player_pos: np.ndarray,
    held_mark: int | None,
    panel_bbox: tuple[np.ndarray, np.ndarray] | None,
    max_dist: float,
) -> bool:
    """Identify baked off-map elevator/airlock frames far outside the chamber."""
    if ent.visible or ent.mark == held_mark:
        return False
    dist = float(np.linalg.norm(ent.pos - player_pos))
    if ent.cls == 'prop_testchamber_door' and dist > _OFF_MAP_DOOR_DIST:
        lower = ent.name.lower()
        if any(kw in lower for kw in _OFF_MAP_DOOR_KEYWORDS):
            return True
    if dist <= max_dist:
        return False
    if panel_bbox is not None:
        bmin, bmax = panel_bbox
        in_chamber = bool(np.all(ent.pos >= bmin) and np.all(ent.pos <= bmax))
        if in_chamber:
            return False
    return True


def _fmt_xyz(vec: np.ndarray) -> str:
    """Format a 3D vector compactly as (x,y,z)."""
    return f'({vec[0]:.0f},{vec[1]:.0f},{vec[2]:.0f})'


def _field_key(
    emitter_mark: int, segment: int, anchor: np.ndarray
) -> tuple[int, int, int, int, int]:
    """Return a collision-free diff key for a projected field segment."""
    if emitter_mark > 0:
        return (emitter_mark, segment, 0, 0, 0)
    qx, qy, qz = (int(round(float(v) / 8.0)) for v in anchor)
    return (0, segment, qx, qy, qz)


def _field_label(emitter_mark: int, segment: int, source: str) -> str:
    """Format compact mark/segment/source label for field diff entries."""
    if segment == 0 and source == 'emitter':
        return str(emitter_mark)
    return f'{emitter_mark}.{segment}({source})'


def semantic_diff(before: WorldSnapshot | None, after: WorldSnapshot) -> str:
    """Produce a compact human-readable diff between two WorldSnapshots."""
    if before is None:
        return (
            f'initial tick={after.tick} pos={_fmt_xyz(after.me.pos)} '
            f'entities={len(after.entities)} panels={len(after.panels)}'
        )

    lines: list[str] = []
    p_move = float(np.linalg.norm(after.me.pos - before.me.pos))
    if p_move > 4.0:
        lines.append(
            f'player moved {_fmt_xyz(before.me.pos)} -> {_fmt_xyz(after.me.pos)} '
            f'({p_move:.0f}u)'
        )
    if before.me.held_mark != after.me.held_mark:
        lines.append(f'held: {before.me.held_mark} -> {after.me.held_mark}')
    if before.me.health != after.me.health:
        lines.append(f'health: {before.me.health} -> {after.me.health}')
    if before.me.in_funnel != after.me.in_funnel:
        lines.append(f'in_funnel: {before.me.in_funnel} -> {after.me.in_funnel}')
    if before.me.paint_power != after.me.paint_power:
        lines.append(f'paint_power: {before.me.paint_power} -> {after.me.paint_power}')
    if before.me.on_ground != after.me.on_ground:
        lines.append(f'on_ground: {before.me.on_ground} -> {after.me.on_ground}')

    before_marks = {e.mark: e for e in before.entities}
    after_marks = {e.mark: e for e in after.entities}

    for mark in sorted(after_marks.keys() - before_marks.keys()):
        e = after_marks[mark]
        tag = f' "{e.name}"' if e.name else ''
        lines.append(f'+ entity [{mark}] {e.cls}{tag} @{_fmt_xyz(e.pos)} {e.state}')

    for mark in sorted(before_marks.keys() - after_marks.keys()):
        e = before_marks[mark]
        lines.append(f'- entity [{mark}] {e.cls}')

    for mark in sorted(before_marks.keys() & after_marks.keys()):
        b, a = before_marks[mark], after_marks[mark]
        changed = {
            k: (b.state.get(k), a.state.get(k))
            for k in sorted(set(b.state) | set(a.state))
            if not _state_val_eq(b.state.get(k), a.state.get(k))
        }
        if changed:
            changes = ', '.join(
                f'{k}: {_fmt_state_val(ov)}->{_fmt_state_val(nv)}'
                for k, (ov, nv) in changed.items()
            )
            lines.append(f'~ [{mark}] {a.cls}: {changes}')
        delta = float(np.linalg.norm(a.pos - b.pos))
        if delta > 8.0:
            lines.append(
                f'~ [{mark}] {a.cls} moved {_fmt_xyz(b.pos)} -> {_fmt_xyz(a.pos)}'
            )
        if not b.seen and a.seen:
            lines.append(f'~ [{mark}] {a.cls} newly seen')

    for p in after.panels:
        if p.seen and (before.panels.get(p.id) is None or not before.panels[p.id].seen):
            lines.append(
                f'+ panel S{p.id} {p.kind} center={_fmt_xyz(p.center)} '
                f'n=({p.normal[0]:.1f},{p.normal[1]:.1f},{p.normal[2]:.1f})'
            )

    for color in ('blue', 'orange'):
        bp = before.portals[color]
        ap = after.portals[color]
        if bp.active != ap.active or bp.linked != ap.linked:
            lines.append(
                f'portal.{color}: active={ap.active} linked={ap.linked} '
                f'@{_fmt_xyz(ap.center)}'
            )
        elif ap.active and float(np.linalg.norm(ap.center - bp.center)) > 4.0:
            lines.append(
                f'portal.{color} moved {_fmt_xyz(bp.center)} -> {_fmt_xyz(ap.center)}'
            )

    b_beams = {_field_key(b.emitter_mark, b.segment, b.origin): b for b in before.beams}
    a_beams = {_field_key(b.emitter_mark, b.segment, b.origin): b for b in after.beams}
    for key in sorted(a_beams.keys() - b_beams.keys()):
        b = a_beams[key]
        lbl = _field_label(b.emitter_mark, b.segment, b.source)
        lines.append(f'+ beam[{lbl}] -> {_fmt_xyz(b.endpoint)} ({b.length:.0f}u)')
    for key in sorted(b_beams.keys() - a_beams.keys()):
        b = b_beams[key]
        lbl = _field_label(b.emitter_mark, b.segment, b.source)
        lines.append(f'- beam[{lbl}]')
    for key in sorted(b_beams.keys() & a_beams.keys()):
        bb, ab = b_beams[key], a_beams[key]
        if float(np.linalg.norm(ab.endpoint - bb.endpoint)) > 8.0:
            lbl = _field_label(ab.emitter_mark, ab.segment, ab.source)
            lines.append(
                f'~ beam[{lbl}] endpoint {_fmt_xyz(bb.endpoint)} -> '
                f'{_fmt_xyz(ab.endpoint)}'
            )

    b_funnels = {
        _field_key(f.emitter_mark, f.segment, f.origin): f for f in before.funnels
    }
    a_funnels = {
        _field_key(f.emitter_mark, f.segment, f.origin): f for f in after.funnels
    }
    for key in sorted(a_funnels.keys() - b_funnels.keys()):
        f = a_funnels[key]
        lbl = _field_label(f.emitter_mark, f.segment, f.source)
        lines.append(
            f'+ funnel[{lbl}] speed={f.speed:.0f} -> '
            f'{_fmt_xyz(f.endpoint)} ({f.length:.0f}u)'
        )
    for key in sorted(b_funnels.keys() - a_funnels.keys()):
        f = b_funnels[key]
        lbl = _field_label(f.emitter_mark, f.segment, f.source)
        lines.append(f'- funnel[{lbl}]')
    for key in sorted(b_funnels.keys() & a_funnels.keys()):
        bf, af = b_funnels[key], a_funnels[key]
        lbl = _field_label(af.emitter_mark, af.segment, af.source)
        if bf.reversed != af.reversed or abs(af.speed - bf.speed) > 1.0:
            lines.append(f'~ funnel[{lbl}] speed {bf.speed:.0f} -> {af.speed:.0f}')
        if float(np.linalg.norm(af.endpoint - bf.endpoint)) > 8.0:
            lines.append(
                f'~ funnel[{lbl}] endpoint {_fmt_xyz(bf.endpoint)} -> '
                f'{_fmt_xyz(af.endpoint)}'
            )

    b_bridges = {
        _field_key(br.emitter_mark, br.segment, br.center): br for br in before.bridges
    }
    a_bridges = {
        _field_key(br.emitter_mark, br.segment, br.center): br for br in after.bridges
    }
    for key in sorted(a_bridges.keys() - b_bridges.keys()):
        br = a_bridges[key]
        lbl = _field_label(br.emitter_mark, br.segment, br.source)
        lines.append(f'+ bridge[{lbl}] {br.kind} @{_fmt_xyz(br.center)}')
    for key in sorted(b_bridges.keys() - a_bridges.keys()):
        br = b_bridges[key]
        lbl = _field_label(br.emitter_mark, br.segment, br.source)
        lines.append(f'- bridge[{lbl}]')
    for key in sorted(b_bridges.keys() & a_bridges.keys()):
        bbr, abr = b_bridges[key], a_bridges[key]
        if float(np.linalg.norm(abr.center - bbr.center)) > 8.0:
            lbl = _field_label(abr.emitter_mark, abr.segment, abr.source)
            lines.append(
                f'~ bridge[{lbl}] center {_fmt_xyz(bbr.center)} -> '
                f'{_fmt_xyz(abr.center)}'
            )

    if not before.solved and after.solved:
        lines.append('SOLVED!')

    return '\n'.join(lines) if lines else '(no state change)'


class WorldView:
    """Running delta-snapshot merger producing immutable WorldSnapshots."""

    def __init__(self, *, off_map_dist: float = _DEFAULT_OFF_MAP_DIST):
        """Initialize an empty WorldView with configurable off-map cull radius."""
        self._off_map_dist = float(off_map_dist)
        self._ents: dict[int, dict[str, Any]] = {}
        self._snapshot: WorldSnapshot | None = None

    @property
    def snapshot(self) -> WorldSnapshot | None:
        """Return the latest merged immutable WorldSnapshot, if any."""
        return self._snapshot

    def reset(self) -> None:
        """Clear accumulated delta state (e.g. across map reset or load)."""
        self._ents.clear()
        self._snapshot = None

    def observe(
        self,
        state: harness_pb2.GameState,
        physics: PhysicsConstants | None = None,
    ) -> WorldSnapshot:
        """Merge a full or delta GameState and return an immutable WorldSnapshot."""
        snap = state.entity_snapshot
        if snap.is_full_snapshot:
            self._ents.clear()

        for ent_pb in snap.entities:
            if ent_pb.deleted:
                rec = self._ents.get(ent_pb.entity_index)
                if rec is not None and rec['serial'] == ent_pb.serial_number:
                    del self._ents[ent_pb.entity_index]
                continue

            rec = self._ents.get(ent_pb.entity_index)
            if rec is None or rec['serial'] != ent_pb.serial_number:
                rec = {'serial': ent_pb.serial_number, 'fields': {}, 'seen': False}
                self._ents[ent_pb.entity_index] = rec

            rec['mark'] = ent_pb.mark
            rec['cls'] = ent_pb.class_name
            rec['name'] = ent_pb.target_name
            rec['pos'] = _vec3(ent_pb.position)
            rec['angles'] = _vec3(ent_pb.angles)
            rec['vel'] = _vec3(ent_pb.velocity)
            rec['obb_mins'] = _vec3(ent_pb.obb_mins)
            rec['obb_maxs'] = _vec3(ent_pb.obb_maxs)
            rec['visible'] = bool(ent_pb.visible)
            rec['seen'] = bool(rec['seen'] or ent_pb.seen)
            for field in ent_pb.fields:
                rec['fields'][field.name] = _field_value(field)

        player_pos = _vec3(state.position)
        eye_z = physics.player_eye_z if physics is not None else 64.0
        if state.HasField('eye_pos'):
            eye_pos = _vec3(state.eye_pos)
        else:
            offset_z = 28.0 if state.is_crouching else eye_z
            eye_arr = np.array(
                (player_pos[0], player_pos[1], player_pos[2] + offset_z),
                dtype=np.float32,
            )
            eye_arr.setflags(write=False)
            eye_pos = eye_arr

        held_mark = state.held_mark or None
        me = PlayerView(
            pos=player_pos,
            eye_pos=eye_pos,
            vel=_vec3(state.velocity),
            yaw=float(state.camera.y),
            pitch=float(state.camera.x),
            health=int(state.health),
            crouching=bool(state.is_crouching),
            held_mark=held_mark,
            in_funnel=bool(getattr(state, 'in_funnel', False)),
            paint_power=_PAINT_POWERS.get(int(getattr(state, 'paint_power', 0))),
            on_ground=bool(getattr(state, 'on_ground', True)),
        )

        panels: list[Panel] = []
        for sm in state.surface_marks:
            normal = _vec3(sm.plane_normal)
            corners = _panel_corners(sm, normal)
            panels.append(
                Panel(
                    id=int(sm.mark),
                    kind=_panel_kind(normal),
                    normal=normal,
                    corners=corners,
                    center=_vec3(sm.center),
                    visible=bool(sm.visible),
                    seen=bool(sm.seen),
                )
            )
        panel_col = PanelCollection(panels)
        panel_bbox = _panel_bounds(panels)

        entities: list[Entity] = []
        for rec in self._ents.values():
            mark = rec.get('mark', 0)
            if mark <= 0:
                continue
            ent = Entity(
                mark=int(mark),
                cls=rec['cls'],
                name=rec['name'],
                pos=rec['pos'],
                angles=rec['angles'],
                vel=rec['vel'],
                obb_mins=rec['obb_mins'],
                obb_maxs=rec['obb_maxs'],
                visible=rec['visible'],
                seen=rec['seen'],
                state=_project_state(
                    rec['cls'],
                    rec['fields'],
                    pos=rec['pos'],
                    vel=rec['vel'],
                    angles=rec['angles'],
                ),
            )
            if _is_off_map_distractor(
                ent, player_pos, held_mark, panel_bbox, self._off_map_dist
            ):
                continue
            entities.append(ent)

        portals = PortalsView(
            blue=_portal_from_proto(state.blue_portal),
            orange=_portal_from_proto(state.orange_portal),
        )

        beams = tuple(
            Beam(
                emitter_mark=int(b.emitter_mark),
                origin=_vec3(b.origin),
                forward=_vec3(b.forward),
                endpoint=_vec3(b.endpoint),
                visible=bool(b.visible),
                seen=bool(b.seen),
                segment=int(getattr(b, 'segment', 0)),
                source=_FIELD_SOURCES.get(int(getattr(b, 'source', 0)), 'emitter'),
            )
            for b in state.beams
        )

        funnels = tuple(
            Funnel(
                emitter_mark=int(f.emitter_mark),
                segment=int(f.segment),
                source=_FIELD_SOURCES.get(int(f.source), 'emitter'),
                origin=_vec3(f.origin),
                endpoint=_vec3(f.endpoint),
                speed=float(f.speed),
                visible=bool(f.visible),
                seen=bool(f.seen),
            )
            for f in getattr(state, 'funnels', ())
        )

        bridges = tuple(
            Bridge(
                emitter_mark=int(br.emitter_mark),
                segment=int(br.segment),
                source=_FIELD_SOURCES.get(int(br.source), 'emitter'),
                corners=_corners_array(br.corners),
                visible=bool(br.visible),
                seen=bool(br.seen),
            )
            for br in getattr(state, 'bridges', ())
            if len(br.corners) == 4
        )

        world_snap = WorldSnapshot(
            tick=int(state.server_tick),
            me=me,
            entities=EntityCollection(entities),
            panels=panel_col,
            portals=portals,
            beams=beams,
            solved=bool(state.chamber_complete),
            exit_signal_mask=int(state.exit_signal_mask),
            funnels=funnels,
            bridges=bridges,
        )
        self._snapshot = world_snap
        return world_snap
