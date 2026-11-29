#include "MacroExecutor.hpp"

#include <algorithm>
#include <atomic>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>

#include "Entity.hpp"
#include "Event.hpp"
#include "Features/EntityList.hpp"
#include "Features/Tas/TasController.hpp"
#include "Features/Tas/TasPlayer.hpp"
#include "Features/Tas/TasScript.hpp"
#include "Harness.hpp"
#include "HarnessThread.hpp"
#include "LaserGeometry.hpp"
#include "MarkTable.hpp"
#include "Modules/Console.hpp"
#include "Modules/Engine.hpp"
#include "Modules/Server.hpp"
#include "NavSkeleton.hpp"
#include "Offsets.hpp"
#include "PortalRead.hpp"
#include "Scheduler.hpp"
#include "SurfaceMarkTable.hpp"
#include "Utils.hpp"
#include "Utils/Math.hpp"
#include "Utils/SDK/EntityEdict.hpp"
#include "Utils/SDK/Trace.hpp"
#include "Variable.hpp"

Variable sar_harness_goto_debug(
    "sar_harness_goto_debug", "0",
    "Log per-batch go_to flood-follow steering (waypoint, heading, dist).\n");

namespace {

// wait() upper bound (~10s @ 60fps): a verb must not freeze the world forever.
constexpr int kMaxWaitTicks = 600;
// Source view-pitch limit. The TAS re-apply clamps to the cl_pitch* cvars
// regardless; this just keeps look()'s requested angle sane before SetAngles.
constexpr float kPitchLimit = 89.0f;

// go_to / move march tuning (flat chambers).
constexpr int kGoToTickBatch = 4;   // ticks advanced per march iteration
constexpr int kGoToMaxTicks = 400;  // give up after this many ticks
constexpr int kGoToSettle = 24;  // ticks to bleed off walk velocity at the end
constexpr float kReachRadius = 48.0f;  // horizontal dist that counts as arrived
constexpr float kGoToReach = 32.0f;  // go_to stops this near the target's stand
                                     // cell -- tighter than kReachRadius so a
                                     // follow-up pick_up/interact is in range
// pass_through: approach the mouth, then push straight in until the engine
// transits the body (feet jump to the far side).
constexpr float kMouthStandoff = 28.0f;  // approach point in front of the mouth
constexpr float kMouthReach = 80.0f;  // march must leave us at least this near
constexpr int kPassBatch = 2;         // ticks per push-into-mouth batch
constexpr int kPassMaxTicks = 160;    // give up pushing into the mouth
constexpr float kPassJump = 48.0f;    // feet displacement that flags a transit
constexpr float kEmergeRadius = 128.0f;  // emerged this near the partner = ok
// jump_into fling (from the P0 fling recon): jump = a +207 impulse, the funnel
// centers us over a floor portal given a held down-aim, transit = a huge
// single-tick position jump (observed 700-880u; 128 clears any real movement).
constexpr int kJumpHold = 2;        // ticks to hold key_jump (edge-triggered)
constexpr int kJumpMaxTicks = 200;  // give up waiting for the funnel transit
constexpr float kJumpTransit =
    128.0f;  // single-tick pos jump that flags transit
constexpr float kFloorNormalZ =
    0.7f;  // portal normal.z gate: floor-ish, <45deg
constexpr float kJumpApproach =
    40.0f;                          // approach stops this far short of center
constexpr int kJumpRunTicks = 120;  // give up approaching the mouth
constexpr float kJumpMoveSpeed =
    0.5f;  // gentle forward: arc lands at the mouth
           // with little horizontal for the funnel to
           // zero (a full run overshoots)
constexpr float kDropStandoff =
    64.0f;  // drop_into object arm: carry-stop this far in front of the mouth
            // so the straight march never crosses the disc (the object drops
            // over it)
constexpr int kMaxReplans = 2;  // re-Build+re-Plan attempts on a stalled follow
constexpr float kFollowAdvance =
    24.0f;  // advance to the next plan waypoint within this 2D distance
constexpr float kFollowStallEps =
    2.0f;  // per-batch feet move under this counts as no progress
constexpr int kFollowStallBatches =
    8;  // consecutive no-progress batches -> re-plan (then STUCK)
constexpr float kStuckEps = 1.0f;      // <this much progress/iter twice = stuck
constexpr float kProbeHeight = 18.0f;  // lift the edge ray to ~step height
constexpr float kStepAhead = 24.0f;    // edge ray is cast this far ahead
constexpr float kStepDownMax = 64.0f;  // no floor within this below = edge

// Interaction-verb tuning (pick_up / release / interact).
constexpr int kSettle = 20;       // ticks to let a grab/drop/use resolve
constexpr int kUseHoldTicks = 3;  // hold +use past the press/tick-advance race
constexpr float kGrabRange = 96.0f;     // reach gate: ~80u radius + half a cube
constexpr float kReleasePitch = 75.0f;  // mark-less release: look-down pitch
constexpr int kReleaseDropSettle = 4;   // ticks to free the grab before a seat
constexpr int kDropTries =
    3;  // +use drop pulses to retry if the hand stays full
constexpr int kSeatSettle = 32;    // ticks for the press to register post-seat
constexpr int kSeatDwellGap = 16;  // ticks between the two press reads
constexpr int kButtonRiseTicks = 12;  // ticks for a button to rise once the
                                      // player steps off it

// Place-on-button seat-find tuning.
constexpr float kSeatProbeUp =
    24.0f;  // down-trace starts this far over the button OBB top
constexpr float kSeatProbeDown =
    16.0f;  // ...and ends this far under its OBB bottom
constexpr float kSeatBias =
    1.0f;  // sink the cube bottom this far into the press volume
constexpr float kStandoffMargin =
    8.0f;  // gap past the button footprint for a stepped-off player to stand
constexpr int kStandoffBearings = 16;  // directions probed around the button
constexpr float kBeamClearSin =
    0.4f;  // reject interpose standoffs within ~24 deg of the beam axis (the
           // player would occlude the beam it's clearing the cube onto)
constexpr float kStandoffLift =
    2.0f;  // lift the player-fit hull test off the floor
constexpr float kPressNormalMin =
    0.7f;  // press surface must face up at least this much (1 = flat)
constexpr float kCorridorSlack =
    8.0f;  // drop sweep may settle at most this far above the seat
constexpr float kEyeLineSlack =
    8.0f;  // eye->seat ray may stop at most this short of the seat
constexpr float kOccupancyLift =
    2.0f;  // raise the seat-occupancy hull this far clear of the button

int Slot() { return GET_SLOT(); }

// index<<16 | serial (MarkTable convention), to match entities by identity.
uint32_t PackEntKey(int index, uint16_t serial) {
  return (static_cast<uint32_t>(index) << 16) | serial;
}

// Cube held by the last pick_up (0 = none); go_to skips it as an obstacle.
std::atomic<uint32_t> g_heldEntityKey{0};

// Wrap a yaw to [-180, 180]. Keeps reported aim angles readable and stops the
// cumulative look() (cur.y + yaw) from drifting unbounded across many turns, so
// the model never has to do +-360 mod-arithmetic on its own facing.
float NormalizeYaw(float yaw) {
  yaw = std::fmod(yaw, 360.0f);
  if (yaw > 180.0f) yaw -= 360.0f;
  if (yaw < -180.0f) yaw += 360.0f;
  return yaw;
}

// Eye position of the host player (slot 0 -> entity index 1): abs_origin +
// view offset + portal-local eye offset. False if no player. Main thread only.
bool PlayerEye(Vector* outEye) {
  ServerEnt* pl = server->GetPlayer(1);
  if (!pl) return false;
  *outEye = pl->abs_origin() + server->GetViewOffset(pl) +
            server->GetPortalLocal(pl).m_vEyeOffset;
  return true;
}

// Mark -> live CEntInfo. Revalidates the serial so a recycled slot cannot
// resolve to a different entity. Sets *code = "BAD_MARK" on an absent/stale
// mark. Main thread only (touches the live entity list).
bool ResolveMarkInfo(int mark, CEntInfo** outInfo, std::string* code) {
  auto [index, serial] = markTable.GetEntityFromMark(mark);
  if (index < 0) {
    *code = "BAD_MARK";
    return false;
  }
  CEntInfo* info = entityList->GetEntityInfoByIndex(index);
  if (!info || !info->m_pEntity ||
      static_cast<uint16_t>(info->m_SerialNumber) != serial) {
    *code = "BAD_MARK";
    return false;
  }
  *outInfo = info;
  return true;
}

// Classes pick_up can actually carry via +use. Gating on this keeps a wrong
// mark (e.g. a button) from being +use-pressed as a side effect of a bad grab.
bool IsGrabbableClass(const char* cls) {
  if (!cls) return false;
  std::string s(cls);
  return s == "prop_weighted_cube" || s == "prop_monster_box" ||
         s == "npc_portal_turret_floor";
}

// Button classes that accept an object placed on their press surface. The
// pedestal prop_button is a use-press, not a place, so it is not here.
bool IsButtonClass(const char* cls) {
  if (!cls) return false;
  std::string s(cls);
  return s == "prop_floor_button" || s == "prop_floor_cube_button" ||
         s == "prop_floor_ball_button" || s == "prop_under_floor_button";
}

// OBB centre of an entity, unrotated (origin + (mins+maxs)/2): correct for
// axis-aligned elements, approximate for tilted ones. Main thread only (live
// entity).
Vector EntityCenter(ServerEnt* se) {
  ICollideable& coll = se->collision();
  return se->abs_origin() + (coll.OBBMins() + coll.OBBMaxs()) * 0.5f;
}

// Packed key (index<<16 | serial) -> live ServerEnt, serial-revalidated so a
// recycled slot can't resolve to a stranger. null if absent or stale. Main
// thread only.
ServerEnt* EntFromKey(uint32_t key) {
  if (!key) return nullptr;
  int index = static_cast<int>(key >> 16);
  uint16_t serial = static_cast<uint16_t>(key & 0xFFFF);
  CEntInfo* info = entityList->GetEntityInfoByIndex(index);
  if (!info || !info->m_pEntity ||
      static_cast<uint16_t>(info->m_SerialNumber) != serial)
    return nullptr;
  return SE(info->m_pEntity);
}

// The cube the last pick_up grabbed (0 = none). Main thread only.
ServerEnt* HeldCube() { return EntFromKey(g_heldEntityKey.load()); }

// Where a held cube should land to rest on a button's press surface. A press is
// pure bbox-overlap of the button's trigger, so the recipe is geometric: trace
// down through the button centre to read the real collision plane, sit the cube
// on it (bottom a hair into the trigger), laid flat (pitch/roll zeroed, yaw
// kept) so it settles stably instead of toppling off-centre. Read-only --
// traces + field reads, mutates nothing. Main thread only (live entities).
struct Seat {
  bool ok;  // false => no solid press surface found under the button
  Vector
      origin;  // target m_vecAbsOrigin (CBaseEntity::Teleport takes an origin)
  QAngle angles;   // flat placement angle (pitch/roll zeroed, cube yaw kept)
  Vector center;   // world point the cube centre lands on
  Vector surface;  // press surface the down-trace hit
  float normalZ;   // up-component of that surface (1 = flat, ~0 = wall)
};
Seat ComputeSeat(ServerEnt* button, ServerEnt* cube) {
  Seat s{};
  ICollideable& bcoll = button->collision();
  Vector bOrigin = button->abs_origin();

  // X/Y: midpoint of the button's trigger volume; if the vfunc hands back a
  // degenerate box, fall through to the prop origin (these buttons are
  // axis-aligned, so the two share an X/Y centre anyway).
  Vector tmin = bOrigin, tmax = bOrigin;
  bcoll.WorldSpaceTriggerBounds(&tmin, &tmax);
  float cx = bOrigin.x, cy = bOrigin.y;
  if (tmax.x >= tmin.x && tmax.y >= tmin.y) {
    cx = (tmin.x + tmax.x) * 0.5f;
    cy = (tmin.y + tmax.y) * 0.5f;
  }

  // Z: a point ray straight down through that centre reads the real press
  // plane (its height and up-ness), so a recessed socket or a flush button is
  // handled by the trace rather than by trusting the prop OBB top.
  Vector bmin = bcoll.OBBMins(), bmax = bcoll.OBBMaxs();
  Vector start{cx, cy, bOrigin.z + bmax.z + kSeatProbeUp};
  QAngle down{90, 0, 0};
  float span = (bmax.z - bmin.z) + kSeatProbeUp + kSeatProbeDown;
  CTraceFilterSimple filter;
  filter.SetPassEntity(server->GetPlayer(1));
  CGameTrace tr;
  if (!engine->Trace(start, down, span, MASK_PLAYERSOLID, filter, tr)) {
    s.ok = false;
    return s;
  }
  s.surface = tr.endpos;
  s.normalZ = tr.plane.normal.z;

  // Cube world-space Z half-extent and its centre->origin offset, both from one
  // collision-to-world matrix so a tilted cube stays consistent.
  ICollideable& ccoll = cube->collision();
  Vector cmin = ccoll.OBBMins(), cmax = ccoll.OBBMaxs();
  Vector localCenter = (cmin + cmax) * 0.5f;
  Vector localExtents = cmax - localCenter;
  matrix3x4_t m = ccoll.CollisionToWorldTransform();
  Vector cubeCenter = m.VectorTransform(localCenter);
  const float* zrow = m.m_flMatVal[2];
  float halfH = std::fabs(localExtents.x * zrow[0]) +
                std::fabs(localExtents.y * zrow[1]) +
                std::fabs(localExtents.z * zrow[2]);

  // Seat the cube centre over the press point with its bottom kSeatBias into
  // the trigger (overlap latches the press; resting a hair above never would).
  s.center = Vector{cx, cy, tr.endpos.z + halfH - kSeatBias};
  s.origin = s.center + (cube->abs_origin() - cubeCenter);
  s.angles = QAngle{0, cube->abs_angles().y, 0};  // lay flat, keep yaw
  s.ok = true;
  return s;
}

// Horizontal half-extent of an entity's OBB -- the radius the player must clear
// to avoid shoving it (a button to step off, a cube about to be seated).
float HalfWidthXY(ServerEnt* e) {
  ICollideable& c = e->collision();
  Vector mn = c.OBBMins(), mx = c.OBBMaxs();
  return 0.5f * Vector{mx.x - mn.x, mx.y - mn.y, 0}.Length2D();
}

// A spot ringR off `ringCenter` where the player hull fits on solid floor,
// taken from the first fit in a ring of bearings (scanned from startYaw). Steps
// the player clear of a seat -- a button it stands on, or a laser seat it would
// otherwise shove the cube off. footprintHalfW sizes the ring to whatever the
// player must clear; startYaw aims the scan (e.g. perpendicular to a beam, so
// the displaced player doesn't occlude it). Read-only -- traces. Main thread.
bool FindPlayerStandoff(const Vector& ringCenter, float footprintHalfW,
                        ServerEnt* player, Vector* out, float startYaw = 0.0f,
                        const float* beamYaw = nullptr) {
  ICollideable& pcoll = player->collision();
  Vector pmin = pcoll.OBBMins(), pmax = pcoll.OBBMaxs();
  float ringR = footprintHalfW + HalfWidthXY(player) + kStandoffMargin;

  float feetZ = player->abs_origin().z;
  CTraceFilterSimple filter;
  filter.SetPassEntity(player);
  for (int i = 0; i < kStandoffBearings; ++i) {
    float bearing = startYaw + (360.0f / kStandoffBearings) * i;
    // A laser interpose passes the beam yaw: skip bearings near the beam axis,
    // where the standoff would sit on the beam and occlude it (the "player
    // blocks the beam" miss). Both axis directions are rejected.
    if (beamYaw &&
        std::fabs(std::sin(DEG2RAD(bearing - *beamYaw))) < kBeamClearSin)
      continue;
    QAngle a{0, bearing, 0};
    Vector dir;
    Math::AngleVectors(a, &dir);
    float cx = ringCenter.x + dir.x * ringR, cy = ringCenter.y + dir.y * ringR;
    // Floor under the candidate?
    Vector top{cx, cy, feetZ + kProbeHeight};
    QAngle down{90, 0, 0};
    CGameTrace floorTr;
    if (!engine->Trace(top, down, kProbeHeight + kStepDownMax, MASK_PLAYERSOLID,
                       filter, floorTr))
      continue;
    // Player hull fits there? (a hull inside a wall reads startsolid)
    Vector at{cx, cy, floorTr.endpos.z + kStandoffLift};
    CGameTrace hullTr;
    if (engine->TraceHull(at, at, pmin, pmax, MASK_PLAYERSOLID, filter, hullTr))
      continue;
    *out = Vector{cx, cy, floorTr.endpos.z};
    return true;
  }
  return false;
}

// Trace filter that ignores two entities (e.g. the placer and the cube being
// placed) so neither registers as a blocker in the drop path or at the seat.
struct TraceSkip2 : public CTraceFilterSimple {
  const void* skip2 = nullptr;
  bool ShouldHitEntity(void* ent, int mask) override {
    return CTraceFilterSimple::ShouldHitEntity(ent, mask) && ent != skip2;
  }
};

// Whether placing the held cube on this seat is something a clean hand-drop
// from where the player stands could have done -- a battery of static traces,
// each a prove-or-refuse gate. selfOnSeat is the one occupant that stays fair:
// the player is in the seat itself, which a displacement step clears. All
// read-only -- traces + field reads. Main thread (live entities).
struct Fairness {
  bool reach = false;        // eye close enough to the seat to have placed it
  bool pressNormal = false;  // press surface faces up, not a wall/steep button
  bool corridor = false;     // a drop from above reaches the seat unobstructed
  bool eyeLine = false;      // clear line of sight from the eye to the seat
  bool seatClear = false;    // nothing foreign already in the seat
  bool selfOnSeat = false;   // the only seat occupant is the player (displace)
  bool fair = false;
  float reachDist = 0;    // eye -> seat distance
  float corridorGap = 0;  // how far above the seat the drop sweep settled
  float eyeGap = 0;       // eye -> seat distance still uncovered at a block
  std::string occupant;   // seat occupant class (empty if clear/self)
  std::string eyeHit;     // eye-line blocker class (empty if clear)
};
Fairness CheckFairness(ServerEnt* button, ServerEnt* cube, ServerEnt* player,
                       const Seat& seat) {
  Fairness f;
  const void* pl = player;
  const void* cu = cube;
  const void* bt = button;

  Vector eye;
  PlayerEye(&eye);

  // 1. Reach: the player must already be next to the seat (no cross-room snap).
  f.reachDist = (seat.center - eye).Length();
  f.reach = f.reachDist <= kGrabRange;

  // 2. Press surface faces up -- a wall or steep button can't hold a dropped
  // cube even though the bbox would technically overlap the trigger.
  f.pressNormal = seat.normalZ > kPressNormalMin;

  ICollideable& ccoll = cube->collision();
  Vector cmin = ccoll.OBBMins(), cmax = ccoll.OBBMaxs();
  float cubeH = cmax.z - cmin.z;

  // 3. Drop corridor: sweep the cube hull straight down from one cube-height
  // above the seat, skipping the player and the cube. It must settle on the
  // press surface, not catch on geometry/grate/fizzler in the path.
  {
    TraceSkip2 filter;
    filter.SetPassEntity(pl);
    filter.skip2 = cu;
    Vector top = seat.center + Vector{0, 0, cubeH}, bot = seat.center;
    CGameTrace tr;
    engine->TraceHull(top, bot, cmin, cmax, MASK_PLAYERSOLID, filter, tr);
    f.corridorGap = tr.endpos.z - seat.center.z;
    f.corridor = !tr.startsolid && f.corridorGap <= kCorridorSlack;
  }

  // 4. Seat occupancy: a zero-length cube hull resting ON the press surface --
  // lifted clear of the button the seat dips into, so the button it sits on
  // never reads as the occupant. The player in the seat is self (still fair --
  // displace it off); any other solid is a foreign occupant we won't disturb.
  {
    TraceSkip2 filter;
    filter.SetPassEntity(bt);
    filter.skip2 = cu;
    Vector occ = seat.center + Vector{0, 0, kSeatBias + kOccupancyLift};
    CGameTrace tr;
    engine->TraceHull(occ, occ, cmin, cmax, MASK_PLAYERSOLID, filter, tr);
    if (!tr.startsolid) {
      f.seatClear = true;
    } else {
      const char* oc =
          tr.m_pEnt ? server->GetEntityClassName(tr.m_pEnt) : "world";
      f.occupant = oc ? oc : "world";
      f.selfOnSeat = f.occupant == "player";
    }
  }

  // 5. Eye line: a clear ray from the eye to the seat, skipping the player and
  // the cube, rejects "in reach but walled off behind glass".
  {
    TraceSkip2 filter;
    filter.SetPassEntity(pl);
    filter.skip2 = cu;
    Vector d = seat.center - eye, up{0, 0, 1};
    float dist = d.Length();
    QAngle ang{0, 0, 0};
    Math::VectorAngles(d, up, &ang);
    Vector from = eye;
    CGameTrace tr;
    bool hit = engine->Trace(from, ang, dist, MASK_PLAYERSOLID, filter, tr);
    f.eyeGap = hit ? (1.0f - tr.fraction) * dist : 0.0f;
    f.eyeLine = !hit || f.eyeGap <= kEyeLineSlack;
    if (!f.eyeLine)
      f.eyeHit = tr.m_pEnt ? server->GetEntityClassName(tr.m_pEnt) : "world";
  }

  f.fair = f.reach && f.pressNormal && f.corridor && f.eyeLine &&
           (f.seatClear || f.selfOnSeat);
  return f;
}

// The first failing fairness gate, for a result detail. "" if all pass.
std::string FairnessFailReason(const Fairness& f) {
  if (!f.reach) return "out-of-reach";
  if (!f.pressNormal) return "not-flat";
  if (!f.corridor) return "blocked-corridor";
  if (!f.eyeLine) return "blocked-sightline";
  if (!f.seatClear && !f.selfOnSeat) return "seat-occupied";
  return "";
}

// Teleport a free entity to an absolute origin + angles, zeroing its velocity.
// One game-layer vfunc moves it, relinks it spatially, and resyncs vphysics.
// The entity must already be free (drop a held cube first), or the grab
// controller fights the move on the next tick. Main thread only.
void SeatEntity(void* ent, const Vector& origin, const QAngle& angles) {
  Vector zeroVel{0, 0, 0};
  using _Teleport =
      void(__rescall*)(void* ent, const Vector* pos, const QAngle* ang,
                       const Vector* vel, bool slowAccurate);
  _Teleport Teleport = Memory::VMT<_Teleport>(ent, Offsets::StartTouch + 11);
  Teleport(ent, &origin, &angles, &zeroVel, true);
  // Teleport zeros LINEAR velocity only; a held-then-dropped cube keeps its
  // spin and walks off the seat a tick later. Zero the physics object's
  // velocity (linear + angular) so it settles in place.
  IPhysicsObject* phys = SE(ent)->collision().GetVPhysicsObject();
  if (phys) {
    Vector zero{0, 0, 0};
    using _SetVelocity = void(__rescall*)(void*, const Vector*, const Vector*);
    _SetVelocity SetVelocity =
        Memory::VMT<_SetVelocity>(phys, Offsets::SetVelocity);
    SetVelocity(phys, &zero, &zero);
  }
}

// Mark -> world-space aim point (OBB centre). Sets *code on a bad mark. Main
// thread only.
bool ResolveMarkCenter(int mark, Vector* outCenter, std::string* code) {
  CEntInfo* info = nullptr;
  if (!ResolveMarkInfo(mark, &info, code)) return false;
  *outCenter = EntityCenter(SE(info->m_pEntity));
  return true;
}

bool AllDigits(const char* s) {
  if (!*s) return false;
  for (; *s; ++s)
    if (!std::isdigit(static_cast<unsigned char>(*s))) return false;
  return true;
}

// A target label from the percept's Set-of-Marks namespace: "<n>" entity mark,
// "S<n>" surface panel, "Pb"/"Po" portal. NONE for an empty/garbage label.
struct TargetRef {
  enum Kind { NONE, ENTITY, PANEL, PORTAL } kind = NONE;
  int mark = 0;         // ENTITY: entity mark; PANEL: surface mark
  bool orange = false;  // PORTAL: orange vs blue
  float u = 0.5f,
        v = 0.5f;  // PANEL: fractional target point, (0.5,0.5) = center
};

// "Pb"/"Po", "Sn", or "Sn@u,v" (fractional panel point, u,v in [0,1]), or a
// bare entity mark. A malformed "@u,v" (no comma) rejects to NONE.
TargetRef ClassifyTarget(const std::string& t) {
  TargetRef r;
  if (t == "Pb" || t == "Po") {
    r.kind = TargetRef::PORTAL;
    r.orange = (t == "Po");
  } else if (t.size() >= 2 && t[0] == 'S') {
    size_t at = t.find('@');
    std::string digits =
        t.substr(1, at == std::string::npos ? std::string::npos : at - 1);
    if (AllDigits(digits.c_str())) {
      r.kind = TargetRef::PANEL;
      r.mark = atoi(digits.c_str());
      if (at != std::string::npos) {
        size_t comma = t.find(',', at + 1);
        if (comma == std::string::npos) {
          r.kind = TargetRef::NONE;
          return r;
        }
        auto clamp01 = [](float x) {
          return std::min(std::max(x, 0.0f), 1.0f);
        };
        r.u = clamp01((float)atof(t.substr(at + 1, comma - at - 1).c_str()));
        r.v = clamp01((float)atof(t.substr(comma + 1).c_str()));
      }
    }
  } else if (AllDigits(t.c_str())) {
    r.kind = TargetRef::ENTITY;
    r.mark = atoi(t.c_str());
  }
  return r;
}

// A target label -> world center. Sets *code = "BAD_MARK" on an absent/garbage
// target. Main thread only (touches the entity list / portal read).
bool ResolveTarget(const std::string& target, Vector* outCenter,
                   std::string* code) {
  TargetRef ref = ClassifyTarget(target);
  if (ref.kind == TargetRef::PORTAL) {
    LivePortal lp = ReadPortal(ref.orange);
    if (!lp.active) {
      *code = "BAD_MARK";
      return false;
    }
    *outCenter = lp.center;
    return true;
  }
  if (ref.kind == TargetRef::PANEL) {
    PanelDesc panel;
    if (!surfaceMarkTable.GetPanelFromMark(ref.mark, &panel)) {
      *code = "BAD_MARK";
      return false;
    }
    *outCenter = ResolvePanelPoint(panel, ref.u, ref.v);
    return true;
  }
  if (ref.kind == TargetRef::ENTITY)
    return ResolveMarkCenter(ref.mark, outCenter, code);
  *code = "BAD_MARK";
  return false;
}

// The entity mark for a verb that needs an entity target. False with *code set
// on a panel/portal target ("WRONG_TARGET") or an empty/garbage one
// ("BAD_MARK"). Pure string parse -- no entity list, callable off any thread.
bool RequireEntityMark(const std::string& target, int* outMark,
                       std::string* code) {
  TargetRef ref = ClassifyTarget(target);
  if (ref.kind == TargetRef::ENTITY) {
    *outMark = ref.mark;
    return true;
  }
  *code = ref.kind == TargetRef::NONE ? "BAD_MARK" : "WRONG_TARGET";
  return false;
}

QAngle AimAnglesTo(const Vector& eye, const Vector& target) {
  Vector forward = target - eye;
  Vector up{0, 0, 1};
  QAngle a{0, 0, 0};
  Math::VectorAngles(forward, up, &a);
  a.z = 0;  // never roll the view
  return a;
}

// Zero the harness framebulk so no stale movement/keys from a prior verb carry
// in. FetchInputs always reads framebulk[0] -- the same slot Act() writes.
void ClearFramebulk() {
  TasFramebulk& fb = tasPlayer->playbackInfo.slots[0].framebulks[0];
  fb.moveAnalog = {0, 0, 0};
  fb.viewAnalog = {0, 0, 0};
  for (int i = 0; i < TAS_CONTROLLER_INPUT_COUNT; i++)
    fb.buttonStates[i] = false;
}

// The aiming primitive: clamp pitch, zero roll, set the absolute view, and zero
// the framebulk view delta so the TAS per-tick re-apply (GetAngles() -
// viewAnalog) preserves it (delta 0 => idempotent). Returns the commanded angle
// (== camera if SetAngles survived). Main thread only.
QAngle ApplyAbsoluteView(QAngle angles) {
  angles.x = std::min(std::max(angles.x, -kPitchLimit), kPitchLimit);
  angles.y =
      NormalizeYaw(angles.y);  // commanded == reported, bounded [-180,180]
  angles.z = 0;
  ClearFramebulk();  // also zeroes viewAnalog
  engine->SetAngles(Slot(), angles);
  return angles;
}

// Body-frame analog move for a relative direction, plus the world-yaw offset
// that direction adds to the player's facing (so the guard probes where the
// player will actually translate). moveAnalog is {x=sidemove(right+),
// y=forwardmove(forward+)}; +side strafes right == facing - 90 deg.
struct MoveDir {
  float side, fwd, yawOffset;
};
bool ParseMoveDir(const std::string& dir, MoveDir* out) {
  if (dir == "forward") return *out = {0, 1, 0}, true;
  if (dir == "back") return *out = {0, -1, 180}, true;
  if (dir == "left") return *out = {-1, 0, 90}, true;
  if (dir == "right") return *out = {1, 0, -90}, true;
  return false;
}

// Set the framebulk to march in body frame, holding the current view (zero view
// delta, no SetAngles). Main thread.
void SetMoveFramebulk(float side, float fwd) {
  TasFramebulk& fb = tasPlayer->playbackInfo.slots[0].framebulks[0];
  fb.moveAnalog = {side, fwd, 0};
  fb.viewAnalog = {0, 0, 0};
  for (int i = 0; i < TAS_CONTROLLER_INPUT_COUNT; i++)
    fb.buttonStates[i] = false;
}

// Pulse +use (drop / grab / activate), HOLDING `view` across the whole pulse.
// +use is edge-triggered (acts on the IN_USE 0->1 tick), so hold it
// kUseHoldTicks rather than 1: a 1-tick press can be cleared before the
// simulated tick reads it. Extra held ticks add no new edge, so it stays ONE
// logical press (can't grab-then-drop). The view is re-asserted every settle
// batch because a single SetAngles drifts -- the engine ratchets pitch to the
// ceiling each tick -- which would swing the held object up and drop it wrong.
// gRPC-thread ONLY: it blocks on the tick condvar, so a main-thread closure
// would self-deadlock.
void PulseUse(int settle, QAngle view) {
  Scheduler::OnMainThread([view]() {
    ApplyAbsoluteView(view);  // clears the framebulk, so arm +use AFTER
    tasPlayer->playbackInfo.slots[0].framebulks[0].buttonStates[Use] = true;
  });
  AdvanceTicksBlocking(kUseHoldTicks);
  // Release +use (the first re-assert's ClearFramebulk drops it) and settle,
  // holding the view each batch so the drop lands where we aimed.
  for (int done = 0; done < settle; done += kGoToTickBatch) {
    int batch = std::min(kGoToTickBatch, settle - done);
    Scheduler::OnMainThread([view]() { ApplyAbsoluteView(view); });
    AdvanceTicksBlocking(batch);
  }
}

// Drop the held object via +use, confirming the hand is actually empty
// afterwards (m_hAttachedObject clears) and re-pulsing if not -- the +use drop
// edge intermittently misses on a single pulse. False if still holding after
// the retries, or the stream dropped. gRPC thread only (advances ticks).
bool DropHeld(grpc::ServerContext* context, QAngle view, int settle) {
  for (int attempt = 0; attempt < kDropTries; ++attempt) {
    PulseUse(settle, view);
    auto holding = std::make_shared<bool>(true);
    if (!RunOnMainThreadSync(context, [holding]() {
          ServerEnt* pl = server->GetPlayer(1);
          if (pl) *holding = (bool)pl->field<CBaseHandle>("m_hAttachedObject");
        }))
      return false;  // cancelled
    if (!*holding) return true;
  }
  return false;
}

// Free the +use grab for a teleport-seat (where the drop spot is thrown away --
// the cube gets teleported next). A seat-aimed steep-down view drives the held
// cube into the floor/button and +use then refuses to release it; sweep a few
// clear-air look directions (up first -- open over a player on a floor button;
// then behind -- we just marched from there) until the hand empties. False if
// none freed it, or the stream dropped. gRPC thread only.
bool FreeGrab(grpc::ServerContext* context, int settle) {
  static const QAngle kFreeViews[] = {
      {-55, 0, 0}, {-80, 0, 0}, {0, 180, 0}, {0, 0, 0}};
  for (const QAngle& fv : kFreeViews) {
    auto view = std::make_shared<QAngle>();
    if (!RunOnMainThreadSync(context, [view, fv]() {
          QAngle cur = engine->GetAngles(Slot());
          *view = ApplyAbsoluteView(QAngle{fv.x, cur.y + fv.y, 0});
        }))
      return false;  // cancelled
    if (DropHeld(context, *view, settle)) return true;
  }
  return false;
}

// Turn the camera to face an entity -- the just-released/interposed cube -- so
// its outcome stays visible after the player is teleported off the seat. Best
// effort: a vanished entity or no-player leaves the view as-is. One settle tick
// so the commanded view rides back on the next Observe. Main thread.
void LookBackAt(grpc::ServerContext* context, uint32_t entKey) {
  if (!RunOnMainThreadSync(context, [entKey]() {
        Vector eye;
        ServerEnt* ent = EntFromKey(entKey);
        if (ent && PlayerEye(&eye))
          ApplyAbsoluteView(AimAnglesTo(eye, EntityCenter(ent)));
      }))
    return;
  AdvanceTicksBlocking(1);
}

// "EDGE" if the floor drops away kStepAhead in front of the player, else "".
// Walls aren't guarded -- the march slides off them. Main thread.
std::string CheckEdge(void* player, const Vector& feet, float worldYaw) {
  CTraceFilterSimple filter;
  filter.SetPassEntity(player);
  QAngle fwdAng{0, worldYaw, 0};
  Vector fwdDir;
  Math::AngleVectors(fwdAng, &fwdDir);
  Vector aheadStart = feet + fwdDir * kStepAhead + Vector{0, 0, kProbeHeight};
  QAngle downAng{90, 0, 0};
  CGameTrace floorTr;
  if (!engine->Trace(aheadStart, downAng, kProbeHeight + kStepDownMax,
                     MASK_PLAYERSOLID, filter, floorTr)) {
    return "EDGE";
  }
  return "";
}

// A NavSkeleton projection reason as a word, for a go_to detail string.
const char* NavReasonWord(uint8_t reason) {
  switch (reason) {
    case NavSkeleton::SEVERED:
      return "severed";
    case NavSkeleton::ABOVE_REACH:
      return "above reach";
    case NavSkeleton::BELOW_REACH:
      return "below reach";
    case NavSkeleton::NO_FLOOR:
      return "no floor";
    default:
      return "none";
  }
}

// The result of one FollowTo: where the body ended up and why it stopped.
// The codes are the NavSkeleton plan codes plus NO_PLAYER; a plan that reaches
// the real goal is SUCCESS+reached, the nearest-reachable projection is
// REACHED_PROJECTION, a stalled follow that never arrives is STUCK.
struct FollowOutcome {
  std::string code = "NO_ROUTE";  // SUCCESS/REACHED_PROJECTION/NO_ROUTE/STUCK/
                                  // NO_PLAYER
  bool reached = false;           // arrived AND the plan reached the real goal
  bool cancelled = false;     // stream dropped; caller skips its own cleanup
  float dist = 0;             // final 2D distance to the goal target
  Vector finalFeet{0, 0, 0};  // for moved-distance telemetry
  uint8_t blockReason = NavSkeleton::NONE;  // why a projection, for the detail
};

// Walk the body to `dest` over the NavSkeleton flood. Build + Plan a cell route
// from the live feet, then follow its waypoints in a straight line -- no local
// avoidance, because the flood already carved a path around every solid (props
// included). A leg that stops making progress re-Builds and re-Plans, up to
// kMaxReplans times, before giving up as STUCK. Arrival is a 3D test against
// the plan's standPos (the goal cell, or the nearest reachable projection when
// the goal is off the graph). Owns the terminal stop: clears input, zeroes walk
// velocity, settles. gRPC thread only (it advances ticks).
FollowOutcome FollowTo(grpc::ServerContext* context, const Vector& dest,
                       float reachRadius, int tickBudget) {
  FollowOutcome out;
  int budget = tickBudget;  // ticks shared across re-plans

  for (int attempt = 0; attempt <= kMaxReplans; ++attempt) {
    // Flood + plan at the live pose: movers/props are wherever they are now.
    auto plan = std::make_shared<NavSkeleton::PlanResult>();
    auto startFeet = std::make_shared<Vector>();
    auto havePlayer = std::make_shared<bool>(false);
    bool ran =
        RunOnMainThreadSync(context, [plan, startFeet, havePlayer, dest]() {
          ServerEnt* pl = server->GetPlayer(1);
          if (!pl) return;
          *havePlayer = true;
          *startFeet = pl->abs_origin();
          NavSkeleton nav;
          nav.Build(engine->GetCurrentMapName());
          *plan = nav.Plan(*startFeet, dest);
        });
    if (!ran) {
      out.cancelled = true;
      return out;
    }
    if (!*havePlayer) {
      out.code = "NO_PLAYER";
      break;
    }
    if (attempt == 0) out.finalFeet = *startFeet;  // honest moved=0 on a bail
    out.blockReason = plan->blockReason;
    if (plan->code == NavSkeleton::NO_ROUTE) {
      out.code = "NO_ROUTE";
      break;
    }

    Vector stand = plan->standPos;
    size_t wp = 0;  // next unreached waypoint in plan->steps
    int stallBatches = 0;
    Vector prevFeet{0, 0, 0};
    bool havePrev = false;
    bool arrived = false, noPlayer = false, stalled = false;

    for (; budget > 0; budget -= kGoToTickBatch) {
      struct Step {
        bool noPlayer = false;
        bool arrived = false;
        bool stuck = false;
        size_t wp = 0;
        Vector feet{0, 0, 0};
      };
      auto step = std::make_shared<Step>();
      step->wp = wp;
      bool ok = RunOnMainThreadSync(
          context, [step, plan, stand, dest, reachRadius, prevFeet, havePrev,
                    budget, tickBudget]() {
            ServerEnt* pl = server->GetPlayer(1);
            if (!pl) {
              step->noPlayer = true;
              return;
            }
            Vector feet = pl->abs_origin();
            step->feet = feet;
            if (Vector{feet.x - stand.x, feet.y - stand.y, feet.z - stand.z}
                    .Length() <= reachRadius) {
              step->arrived = true;
              return;
            }
            // No-progress detector: the flood proved this walkable, so feet
            // that won't move mean we're wedged on something dynamic ->
            // re-plan.
            if (havePrev &&
                Vector{feet.x - prevFeet.x, feet.y - prevFeet.y, 0}.Length2D() <
                    kFollowStallEps)
              step->stuck = true;
            // Advance past any waypoint we're already on top of, then steer at
            // the next one (or straight at standPos once past the last).
            size_t w = step->wp;
            const auto& steps = plan->steps;
            while (w < steps.size() &&
                   Vector{steps[w].pos.x - feet.x, steps[w].pos.y - feet.y, 0}
                           .Length2D() <= kFollowAdvance)
              w++;
            step->wp = w;
            Vector aim = (w < steps.size()) ? steps[w].pos : stand;
            Vector fwd{aim.x - feet.x, aim.y - feet.y, 0};
            Vector up{0, 0, 1};
            QAngle a{0, 0, 0};
            Math::VectorAngles(fwd, up, &a);
            ApplyAbsoluteView(QAngle{0, a.y, 0});  // clears the framebulk...
            SetMoveFramebulk(0, 1);                // ...so drive AFTER it
            if (sar_harness_goto_debug.GetBool())
              console->Print(
                  "follow t=%d wp=%zu/%zu hdg=%+.0f dist=%.0f\n",
                  tickBudget - budget, w, steps.size(), a.y,
                  Vector{dest.x - feet.x, dest.y - feet.y, 0}.Length2D());
          });
      if (!ok) {
        out.cancelled = true;
        return out;
      }
      if (step->noPlayer) {
        noPlayer = true;
        break;
      }
      if (step->arrived) {
        arrived = true;
        break;
      }
      wp = step->wp;
      if (step->stuck) {
        if (++stallBatches >= kFollowStallBatches) {
          stalled = true;
          break;
        }
      } else {
        stallBatches = 0;
      }
      prevFeet = step->feet;
      havePrev = true;
      AdvanceTicksBlocking(kGoToTickBatch);
    }

    if (noPlayer) {
      out.code = "NO_PLAYER";
      break;
    }
    if (arrived) {
      out.reached = (plan->code == NavSkeleton::SUCCESS);
      out.code = out.reached ? "SUCCESS" : "REACHED_PROJECTION";
      break;
    }
    if (budget <= 0) {  // spent the whole budget without arriving
      out.code = "STUCK";
      break;
    }
    // stalled -> the loop re-plans; the last attempt falls through to STUCK.
    if (stalled && attempt == kMaxReplans) out.code = "STUCK";
  }

  // Terminal stop (unconditional): kill input + walk velocity, then settle, so
  // no drive latches into the next verb and any inherited momentum (e.g. a
  // coast out of pass_through) is shed even on an immediate arrival.
  // Player-guarded; the framebulk clear still scrubs a latched drive with no
  // player.
  Scheduler::OnMainThread([]() {
    ClearFramebulk();
    ServerEnt* pl = server->GetPlayer(1);
    if (pl) pl->field<Vector>("m_vecVelocity") = {0, 0, 0};
  });
  AdvanceTicksBlocking(kGoToSettle);
  auto feet = std::make_shared<Vector>(out.finalFeet);
  auto dist = std::make_shared<float>(out.dist);
  bool finRan = RunOnMainThreadSync(context, [feet, dist, dest]() {
    ServerEnt* pl = server->GetPlayer(1);
    if (!pl) return;
    *feet = pl->abs_origin();
    *dist = Vector{dest.x - feet->x, dest.y - feet->y, 0}.Length2D();
  });
  if (!finRan) {
    out.cancelled = true;
    return out;
  }
  out.dist = *dist;
  out.finalFeet = *feet;
  return out;
}

// interpose seat+reachability gates on already-resolved entities (shared by the
// verb and its dryrun recon). Fills *seat/*beamLen and returns "SEAT_OK", else
// the first failing reject code. Main thread only (traces + the planner).
std::string InterposeGate(void* emitter, void* cube, float percent,
                          Vector* seat, float* beamLen) {
  if (percent < 0.0f) percent = 0.0f;
  if (percent > 1.0f) percent = 1.0f;
  const char* cls = server->GetEntityClassName(emitter);
  if (!cls || std::strcmp(cls, "env_portal_laser")) return "NOT_EMITTER";
  if (!SE(emitter)->field<bool>("m_bLaserOn")) return "NO_BEAM";

  ServerEnt* pl = server->GetPlayer(1);
  if (!pl) return "NO_PLAYER";

  // Skip the player + held cube so a player standing in the beam doesn't
  // shorten it and pull the seat back onto the emitter housing.
  Vector E, F, hit;
  float len;
  if (!ComputeBeamSegment(emitter, &E, &F, &hit, &len, pl, cube) || len <= 0.0f)
    return "NO_BEAM";
  *beamLen = len;
  Vector P = E + F * (percent * len);

  if (!DownTraceRest(P, cube, seat)) return "NO_FLOOR";
  // A seat in slime/goo wrongly passes NO_FLOOR -- the down-trace lands on the
  // goo-bottom brush. Needs a point-contents read to catch.

  // Reachability is the carry's job: interpose follows the flood route to the
  // seat (same backend as go_to) and reports BLOCKED if it can't get there.
  return "SEAT_OK";
}

// True if the seated cube actually catches the beam: re-trace and check the
// beam now terminates within the cube's hull (the authoritative interception
// test, not pre-placement math). Main thread only.
bool ConfirmInterception(void* emitter, void* cube) {
  constexpr float kInterceptSlack =
      8.0f;  // beam end this close to cube = a hit
  Vector E, F, hit;
  float len;
  ComputeBeamSegment(emitter, &E, &F, &hit, &len);
  ICollideable& cc = SE(cube)->collision();
  Vector cmin = cc.OBBMins(), cmax = cc.OBBMaxs();
  float cubeR =
      0.5f * Vector{cmax.x - cmin.x, cmax.y - cmin.y, cmax.z - cmin.z}.Length();
  // Against the cube's ACTUAL position, never a computed seat -- a cube that
  // drifted or never reached the beam must read a miss even when the seat sat
  // near the beam's far terminus.
  return (hit - SE(cube)->abs_origin()).Length() < cubeR + kInterceptSlack;
}

// True if `cube` is currently catching any live emitter's beam (the seated gate
// for redirect_to). Scans emitters, skipping the transient (0,0,0) re-emit
// segments. Main thread only.
bool CubeOnAnyBeam(void* cube) {
  for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
    CEntInfo* info = entityList->GetEntityInfoByIndex(i);
    if (!info || !info->m_pEntity || info->m_pEntity == cube) continue;
    void* em = info->m_pEntity;
    const char* cls = server->GetEntityClassName(em);
    if (!cls || std::strcmp(cls, "env_portal_laser")) continue;
    Vector eo = SE(em)->abs_origin();
    if (eo.x == 0 && eo.y == 0 && eo.z == 0) continue;  // transient re-emit seg
    if (!SE(em)->field<bool>("m_bLaserOn")) continue;
    if (ConfirmInterception(em, cube)) return true;
  }
  return false;
}

}  // namespace

// Hands start empty each episode; a stale key would match the reloaded cube.
ON_EVENT(SESSION_START) { g_heldEntityKey = 0; }

portal2_harness::MacroResult MacroExecutor::Execute(
    const portal2_harness::MacroRequest& req) {
  portal2_harness::MacroResult r;
  switch (req.cmd_case()) {
    case portal2_harness::MacroRequest::kGoto:
    case portal2_harness::MacroRequest::kMove:
    case portal2_harness::MacroRequest::kLook:
    case portal2_harness::MacroRequest::kWait:
    case portal2_harness::MacroRequest::kUse:
    case portal2_harness::MacroRequest::kPlace:
    case portal2_harness::MacroRequest::kShoot:
    case portal2_harness::MacroRequest::kTraverse:
    case portal2_harness::MacroRequest::CMD_NOT_SET:
      break;
  }
  r.set_ok(false);
  r.set_code(portal2_harness::CANCELLED);
  r.set_detail("not implemented");
  return r;
}
