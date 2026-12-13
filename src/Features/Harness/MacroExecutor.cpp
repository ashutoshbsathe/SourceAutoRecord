#include "MacroExecutor.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <string>

#include "Entity.hpp"
#include "Features/EntityList.hpp"
#include "Features/Session.hpp"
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
#include "PuzzleExit.hpp"
#include "Scheduler.hpp"
#include "Utils.hpp"
#include "Utils/Math.hpp"
#include "Utils/SDK/EntityEdict.hpp"
#include "Utils/SDK/Trace.hpp"
#include "Variable.hpp"

Variable sar_harness_goto_debug(
    "sar_harness_goto_debug", "0",
    "Log per-batch go_to flood-follow steering (waypoint, heading, dist).\n");

namespace {

namespace p2h = portal2_harness;

constexpr int kMaxWaitTicks = 600;
constexpr int kMaxMoveTicks = 400;
constexpr int kTickBatch = 4;
constexpr float kPitchLimit = 89.0f;

constexpr int kGoToMaxTicks = 400;
constexpr int kGoToSettle = 24;
constexpr float kReachRadius = 48.0f;
constexpr float kGoToReach = 12.0f;
constexpr int kMaxReplans = 2;
constexpr float kFollowAdvance = 24.0f;
constexpr float kFollowStallEps = 2.0f;
constexpr int kFollowStallBatches = 8;

constexpr int kSettle = 20;
constexpr int kUseHoldTicks = 3;
constexpr float kGrabRange = 96.0f;
constexpr int kReleaseDropSettle = 4;
constexpr int kDropTries = 3;
constexpr int kSeatSettle = 32;
constexpr int kSeatDwellGap = 16;
constexpr int kButtonRiseTicks = 12;

constexpr float kSeatBias = 1.0f;
constexpr float kStandoffMargin = 8.0f;
constexpr int kStandoffBearings = 16;
constexpr float kStandoffLift = 2.0f;
constexpr float kProbeHeight = 18.0f;
constexpr float kStepDownMax = 64.0f;
constexpr float kPressNormalMin = 0.7f;
constexpr float kCorridorSlack = 8.0f;
constexpr float kEyeLineSlack = 8.0f;
constexpr float kOccupancyLift = 2.0f;

constexpr float kShootLosTol = 64.0f;

constexpr float kMouthStandoff = 28.0f;
constexpr float kMouthReach = 80.0f;
constexpr int kPassMaxTicks = 160;
constexpr float kPassJump = 48.0f;
constexpr float kEmergeRadius = 128.0f;
constexpr float kFloorNormalZ = 0.7f;
constexpr int kJumpHold = 2;
constexpr int kJumpMaxTicks = 200;
constexpr float kJumpApproach = 40.0f;
constexpr int kJumpRunTicks = 120;
constexpr float kJumpMoveSpeed = 0.5f;
constexpr float kDropStandoff = 64.0f;
constexpr float kRimNavThreshold = 160.0f;

int Slot() { return GET_SLOT(); }

uint32_t PackEntKey(int index, uint16_t serial) {
  return (static_cast<uint32_t>(index) << 16) | serial;
}

Vector FromProto(const p2h::Vector3& v) { return Vector{v.x(), v.y(), v.z()}; }

void ToProto(const Vector& v, p2h::Vector3* out) {
  out->set_x(v.x);
  out->set_y(v.y);
  out->set_z(v.z);
}

float NormalizeYaw(float yaw) {
  yaw = std::fmod(yaw, 360.0f);
  if (yaw > 180.0f) yaw -= 360.0f;
  if (yaw < -180.0f) yaw += 360.0f;
  return yaw;
}

bool PlayerAlive(ServerEnt* pl) {
  return pl && pl->field<int>("m_iHealth") > 0;
}

bool PlayerEye(Vector* outEye) {
  ServerEnt* pl = server->GetPlayer(1);
  if (!pl) return false;
  *outEye = pl->abs_origin() + server->GetViewOffset(pl) +
            server->GetPortalLocal(pl).m_vEyeOffset;
  return true;
}

bool ResolveMarkInfo(int mark, CEntInfo** outInfo, uint32_t* outKey = nullptr) {
  if (mark <= 0) return false;
  auto [index, serial] = markTable.GetEntityFromMark(mark);
  if (index < 0) return false;
  CEntInfo* info = entityList->GetEntityInfoByIndex(index);
  if (!info || !info->m_pEntity ||
      static_cast<uint16_t>(info->m_SerialNumber) != serial)
    return false;
  *outInfo = info;
  if (outKey) *outKey = PackEntKey(index, serial);
  return true;
}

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

struct HeldInfo {
  ServerEnt* ent = nullptr;
  uint32_t key = 0;
  int mark = 0;
};

HeldInfo GetHeldEntity(ServerEnt* pl) {
  HeldInfo out;
  if (!pl) return out;
  CBaseHandle h = pl->field<CBaseHandle>("m_hAttachedObject");
  if (!h) return out;
  int idx = h.GetEntryIndex();
  uint16_t ser = static_cast<uint16_t>(h.GetSerialNumber());
  CEntInfo* info = entityList->GetEntityInfoByIndex(idx);
  if (!info || !info->m_pEntity ||
      static_cast<uint16_t>(info->m_SerialNumber) != ser)
    return out;
  out.ent = SE(info->m_pEntity);
  out.key = PackEntKey(idx, ser);
  out.mark = markTable.GetMark(idx, ser);
  return out;
}

bool IsGrabbableClass(const char* cls) {
  if (!cls) return false;
  return !std::strcmp(cls, "prop_weighted_cube") ||
         !std::strcmp(cls, "prop_monster_box") ||
         !std::strcmp(cls, "npc_portal_turret_floor");
}

bool IsButtonClass(const char* cls) {
  if (!cls) return false;
  return !std::strcmp(cls, "prop_floor_button") ||
         !std::strcmp(cls, "prop_floor_cube_button") ||
         !std::strcmp(cls, "prop_floor_ball_button") ||
         !std::strcmp(cls, "prop_under_floor_button");
}

Vector EntityCenter(ServerEnt* se) {
  ICollideable& coll = se->collision();
  return se->abs_origin() + (coll.OBBMins() + coll.OBBMaxs()) * 0.5f;
}

float HalfWidthXY(ServerEnt* e) {
  ICollideable& c = e->collision();
  Vector mn = c.OBBMins(), mx = c.OBBMaxs();
  return 0.5f * Vector{mx.x - mn.x, mx.y - mn.y, 0}.Length2D();
}

QAngle AimAnglesTo(const Vector& eye, const Vector& target) {
  Vector forward = target - eye;
  if (forward.Length() < 1e-3f) return engine->GetAngles(Slot());
  Vector up{0, 0, 1};
  QAngle a{0, 0, 0};
  Math::VectorAngles(forward, up, &a);
  a.z = 0;
  return a;
}

void ClearFramebulk() {
  TasFramebulk& fb = tasPlayer->playbackInfo.slots[0].framebulks[0];
  fb.moveAnalog = {0, 0, 0};
  fb.viewAnalog = {0, 0, 0};
  for (int i = 0; i < TAS_CONTROLLER_INPUT_COUNT; ++i)
    fb.buttonStates[i] = false;
}

QAngle ApplyAbsoluteView(QAngle angles) {
  angles.x = std::clamp(angles.x, -kPitchLimit, kPitchLimit);
  angles.y = NormalizeYaw(angles.y);
  angles.z = 0;
  ClearFramebulk();
  engine->SetAngles(Slot(), angles);
  return angles;
}

struct MoveAxes {
  float side;
  float fwd;
};

MoveAxes AxesForDir(p2h::MoveDir dir) {
  switch (dir) {
    case p2h::FORWARD:
      return {0.0f, 1.0f};
    case p2h::BACK:
      return {0.0f, -1.0f};
    case p2h::LEFT:
      return {-1.0f, 0.0f};
    case p2h::RIGHT:
      return {1.0f, 0.0f};
    default:
      return {0.0f, 1.0f};
  }
}

void SetMoveFramebulk(float side, float fwd, bool jump = false,
                      bool crouch = false) {
  TasFramebulk& fb = tasPlayer->playbackInfo.slots[0].framebulks[0];
  fb.moveAnalog = {side, fwd, 0};
  fb.viewAnalog = {0, 0, 0};
  for (int i = 0; i < TAS_CONTROLLER_INPUT_COUNT; ++i)
    fb.buttonStates[i] = false;
  fb.buttonStates[Jump] = jump;
  fb.buttonStates[Crouch] = crouch;
}

struct ExecCtx {
  grpc::ServerContext* grpc = nullptr;
  int ticks = 0;

  void Step(int n) {
    if (n <= 0) return;
    AdvanceTicksBlocking(n);
    ticks += n;
  }

  template <class F>
  bool OnMain(F&& fn) {
    return RunOnMainThreadSync(grpc, std::forward<F>(fn));
  }

  p2h::MacroResult Make(bool ok, p2h::ResultCode code,
                        const std::string& detail = "") const {
    p2h::MacroResult r;
    r.set_ok(ok);
    r.set_code(code);
    if (!detail.empty()) r.set_detail(detail);
    r.set_ticks_elapsed(ticks);
    return r;
  }

  p2h::MacroResult MakeAt(bool ok, p2h::ResultCode code, const Vector& pt,
                          const std::string& detail = "", float residual = 0.0f,
                          float moved = 0.0f) const {
    p2h::MacroResult r = Make(ok, code, detail);
    ToProto(pt, r.mutable_resolved_point());
    if (residual != 0.0f) r.set_residual(residual);
    if (moved != 0.0f) r.set_moved_dist(moved);
    return r;
  }

  p2h::MacroResult Cancelled() const { return Make(false, p2h::CANCELLED); }
};

// Re-asserts view across settle batches because SetAngles drifts pitch upward.
bool PulseUse(ExecCtx& ctx, int settle, QAngle view) {
  if (!ctx.OnMain([view]() {
        ApplyAbsoluteView(view);
        tasPlayer->playbackInfo.slots[0].framebulks[0].buttonStates[Use] = true;
      }))
    return false;
  ctx.Step(kUseHoldTicks);
  for (int done = 0; done < settle; done += kTickBatch) {
    int batch = std::min(kTickBatch, settle - done);
    if (!ctx.OnMain([view]() { ApplyAbsoluteView(view); })) return false;
    ctx.Step(batch);
  }
  return true;
}

enum class DropStatus { DROPPED, STILL_HELD, CANCELLED };

DropStatus DropHeld(ExecCtx& ctx, QAngle view, int settle) {
  for (int attempt = 0; attempt < kDropTries; ++attempt) {
    if (!PulseUse(ctx, settle, view)) return DropStatus::CANCELLED;
    auto holding = std::make_shared<bool>(true);
    if (!ctx.OnMain([holding]() {
          *holding = GetHeldEntity(server->GetPlayer(1)).ent != nullptr;
        }))
      return DropStatus::CANCELLED;
    if (!*holding) return DropStatus::DROPPED;
  }
  return DropStatus::STILL_HELD;
}

// Steep-down views wedge a held prop into the floor so +use refuses release.
DropStatus FreeGrab(ExecCtx& ctx, int settle) {
  static constexpr QAngle kFreeViews[] = {
      {-55, 0, 0}, {-80, 0, 0}, {0, 180, 0}, {0, 0, 0}};
  for (const QAngle& fv : kFreeViews) {
    auto view = std::make_shared<QAngle>();
    if (!ctx.OnMain([view, fv]() {
          QAngle cur = engine->GetAngles(Slot());
          *view = ApplyAbsoluteView(QAngle{fv.x, cur.y + fv.y, 0});
        }))
      return DropStatus::CANCELLED;
    DropStatus st = DropHeld(ctx, *view, settle);
    if (st != DropStatus::STILL_HELD) return st;
  }
  return DropStatus::STILL_HELD;
}

void LookBackAt(ExecCtx& ctx, uint32_t entKey) {
  if (!ctx.OnMain([entKey]() {
        Vector eye;
        ServerEnt* ent = EntFromKey(entKey);
        if (ent && PlayerEye(&eye))
          ApplyAbsoluteView(AimAnglesTo(eye, EntityCenter(ent)));
      }))
    return;
  ctx.Step(1);
}

void SeatEntity(void* ent, const Vector& origin, const QAngle& angles,
                const Vector& vel = Vector{0, 0, 0}) {
  using _Teleport =
      void(__rescall*)(void* ent, const Vector* pos, const QAngle* ang,
                       const Vector* vel, bool slowAccurate);
  _Teleport Teleport = Memory::VMT<_Teleport>(ent, Offsets::StartTouch + 11);
  Teleport(ent, &origin, &angles, &vel, true);
  IPhysicsObject* phys = SE(ent)->collision().GetVPhysicsObject();
  if (phys) {
    Vector zero{0, 0, 0};
    using _SetVelocity = void(__rescall*)(void*, const Vector*, const Vector*);
    _SetVelocity SetVelocity =
        Memory::VMT<_SetVelocity>(phys, Offsets::SetVelocity);
    SetVelocity(phys, &vel, &zero);
  }
}

bool FindPlayerStandoff(const Vector& ringCenter, float footprintHalfW,
                        ServerEnt* player, Vector* out,
                        bool hasAvoidYaw = false, float avoidYaw = 0.0f) {
  ICollideable& pcoll = player->collision();
  Vector pmin = pcoll.OBBMins(), pmax = pcoll.OBBMaxs();
  float ringR = footprintHalfW + HalfWidthXY(player) + kStandoffMargin;
  Vector curPos = player->abs_origin();
  float feetZ = curPos.z;

  CTraceFilterSimple filter;
  filter.SetPassEntity(player);
  auto findBest = [&](bool respectAvoid) -> bool {
    bool found = false;
    float bestDistSq = 1e30f;
    Vector bestPos{0, 0, 0};
    for (int i = 0; i < kStandoffBearings; ++i) {
      float deg = (360.0f / kStandoffBearings) * i;
      if (respectAvoid && hasAvoidYaw &&
          std::fabs(NormalizeYaw(deg - avoidYaw)) < 35.0f)
        continue;
      QAngle a{0, deg, 0};
      Vector dir;
      Math::AngleVectors(a, &dir);
      float cx = ringCenter.x + dir.x * ringR;
      float cy = ringCenter.y + dir.y * ringR;

      Vector top{cx, cy, feetZ + kProbeHeight};
      QAngle down{90, 0, 0};
      CGameTrace floorTr;
      if (!engine->Trace(top, down, kProbeHeight + kStepDownMax,
                         MASK_PLAYERSOLID, filter, floorTr))
        continue;

      Vector at{cx, cy, floorTr.endpos.z + kStandoffLift};
      CGameTrace hullTr;
      if (engine->TraceHull(at, at, pmin, pmax, MASK_PLAYERSOLID, filter,
                            hullTr))
        continue;

      float dx = cx - curPos.x;
      float dy = cy - curPos.y;
      float d2 = dx * dx + dy * dy;
      if (d2 < bestDistSq) {
        bestDistSq = d2;
        bestPos = Vector{cx, cy, floorTr.endpos.z};
        found = true;
      }
    }
    if (found) *out = bestPos;
    return found;
  };

  if (hasAvoidYaw && findBest(true)) return true;
  return findBest(false);
}

struct TraceSkip2 : public CTraceFilterSimple {
  const void* skip2 = nullptr;
  bool ShouldHitEntity(void* ent, int mask) override {
    return CTraceFilterSimple::ShouldHitEntity(ent, mask) && ent != skip2;
  }
};

struct Fairness {
  bool reach = false;
  bool pressNormal = false;
  bool corridor = false;
  bool eyeLine = false;
  bool seatClear = false;
  bool selfOnSeat = false;
  bool fair = false;
  float reachDist = 0;
};

Fairness CheckFairness(void* supportButton, ServerEnt* cube, ServerEnt* player,
                       const Vector& seatOrigin, const Vector& seatCenter,
                       float normalZ, const Vector& surface) {
  Fairness f;
  Vector eye;
  PlayerEye(&eye);

  f.reachDist = (seatCenter - eye).Length();
  f.reach = f.reachDist <= kGrabRange;
  f.pressNormal = normalZ > kPressNormalMin;

  ICollideable& ccoll = cube->collision();
  Vector cmin = ccoll.OBBMins(), cmax = ccoll.OBBMaxs();
  float cubeH = cmax.z - cmin.z;

  {
    TraceSkip2 filter;
    filter.SetPassEntity(player);
    filter.skip2 = cube;
    Vector bot{seatOrigin.x, seatOrigin.y, surface.z - cmin.z};
    Vector top = bot + Vector{0, 0, cubeH};
    CGameTrace tr;
    engine->TraceHull(top, bot, cmin, cmax, MASK_PLAYERSOLID, filter, tr);
    f.corridor = !tr.startsolid && (tr.endpos.z - bot.z) <= kCorridorSlack;
  }

  {
    TraceSkip2 filter;
    filter.SetPassEntity(supportButton);
    filter.skip2 = cube;
    Vector occ{seatOrigin.x, seatOrigin.y, surface.z - cmin.z + kOccupancyLift};
    CGameTrace tr;
    engine->TraceHull(occ, occ, cmin, cmax, MASK_PLAYERSOLID, filter, tr);
    if (!tr.startsolid) {
      f.seatClear = true;
    } else {
      const char* oc =
          tr.m_pEnt ? server->GetEntityClassName(tr.m_pEnt) : "world";
      f.selfOnSeat = oc && !std::strcmp(oc, "player");
    }
  }

  {
    Vector d = seatCenter - eye;
    float dist = d.Length();
    if (dist < 1e-4f) {
      f.eyeLine = true;
    } else {
      TraceSkip2 filter;
      filter.SetPassEntity(player);
      filter.skip2 = cube;
      Vector up{0, 0, 1};
      QAngle ang{0, 0, 0};
      Math::VectorAngles(d, up, &ang);
      Vector from = eye;
      CGameTrace tr;
      bool hit = engine->Trace(from, ang, dist, MASK_PLAYERSOLID, filter, tr);
      f.eyeLine = !hit || (1.0f - tr.fraction) * dist <= kEyeLineSlack;
    }
  }

  f.fair = f.reach && f.pressNormal && f.corridor && f.eyeLine &&
           (f.seatClear || f.selfOnSeat);
  return f;
}

const char* FairnessFailReason(const Fairness& f) {
  if (!f.reach) return "out-of-reach";
  if (!f.pressNormal) return "not-flat";
  if (!f.corridor) return "blocked-corridor";
  if (!f.eyeLine) return "blocked-sightline";
  if (!f.seatClear && !f.selfOnSeat) return "seat-occupied";
  return "";
}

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

bool PlayerInFunnel(ServerEnt* pl) {
  if (!pl || !server) return false;
  const auto& local = server->GetPortalLocal(pl);
  bool hasHandle =
      local.m_hTractorBeam != 0 &&
      local.m_hTractorBeam !=
          static_cast<uint32_t>(Offsets::INVALID_EHANDLE_INDEX);
  return hasHandle || local.m_nTractorBeamCount > 0;
}

struct FollowOutcome {
  p2h::ResultCode code = p2h::NO_ROUTE;
  bool reached = false;
  bool cancelled = false;
  bool exited = false;
  bool dead = false;
  bool launched = false;
  Vector launchVel{0, 0, 0};
  float dist2d = 0;
  float dist3d = 0;
  Vector finalFeet{0, 0, 0};
  uint8_t blockReason = NavSkeleton::NONE;
};

FollowOutcome FollowTo(ExecCtx& ctx, const Vector& dest, float reachRadius,
                       int tickBudget) {
  FollowOutcome out;
  int budget = tickBudget;

  for (int attempt = 0; attempt <= kMaxReplans; ++attempt) {
    auto plan = std::make_shared<NavSkeleton::PlanResult>();
    auto startFeet = std::make_shared<Vector>();
    auto alive = std::make_shared<bool>(false);
    auto exited = std::make_shared<bool>(false);
    if (!ctx.OnMain([plan, startFeet, alive, exited, dest]() {
          ServerEnt* pl = server->GetPlayer(1);
          if (pl) *startFeet = pl->abs_origin();
          if (PuzzleExit::Get()) {
            *exited = true;
            return;
          }
          if (!PlayerAlive(pl) || !session->isRunning) return;
          *alive = true;
          NavSkeleton nav;
          nav.Build(engine->GetCurrentMapName());
          *plan = nav.Plan(*startFeet, dest);
        })) {
      out.cancelled = true;
      out.code = p2h::CANCELLED;
      return out;
    }
    if (attempt == 0) out.finalFeet = *startFeet;
    if (*exited) {
      out.exited = true;
      out.reached = true;
      out.code = p2h::OK;
      break;
    }
    if (!*alive) {
      out.dead = true;
      out.code = p2h::CANCELLED;
      break;
    }
    out.blockReason = plan->blockReason;
    if (plan->code == NavSkeleton::NO_ROUTE) {
      out.code = p2h::NO_ROUTE;
      break;
    }

    auto stand = std::make_shared<Vector>(plan->standPos);
    auto lastSupport = std::make_shared<Vector>(plan->standSupportOrigin);
    size_t wp = 0;
    int stallBatches = 0;
    Vector prevFeet{0, 0, 0};
    bool havePrev = false;
    bool arrived = false, stalled = false;

    for (; budget > 0; budget -= kTickBatch) {
      struct StepState {
        bool dead = false;
        bool exited = false;
        bool launched = false;
        bool arrived = false;
        bool stuck = false;
        size_t wp = 0;
        Vector feet{0, 0, 0};
        Vector vel{0, 0, 0};
      };
      auto step = std::make_shared<StepState>();
      step->wp = wp;
      if (!ctx.OnMain([step, plan, stand, lastSupport, dest, reachRadius,
                       prevFeet, havePrev, budget, tickBudget]() {
            ServerEnt* pl = server->GetPlayer(1);
            if (pl) {
              step->feet = pl->abs_origin();
              step->vel = pl->abs_velocity();
            }
            if (PuzzleExit::Get()) {
              step->exited = true;
              return;
            }
            if (!PlayerAlive(pl) || !session->isRunning) {
              step->dead = true;
              return;
            }
            if (!pl->ground_entity() &&
                (step->vel.z > 200.0f || step->vel.Length2D() > 300.0f)) {
              step->launched = true;
              return;
            }
            if (plan->standSupportKey != 0) {
              if (ServerEnt* sup = EntFromKey(plan->standSupportKey)) {
                Vector cur = sup->abs_origin();
                Vector delta = cur - *lastSupport;
                if (delta.SquaredLength() > 1e-6f) {
                  *stand += delta;
                  for (size_t k = step->wp; k < plan->steps.size(); ++k) {
                    plan->steps[k].pos += delta;
                  }
                  *lastSupport = cur;
                }
              }
            }
            Vector feet = step->feet;
            float stepMoved2D =
                havePrev
                    ? Vector{feet.x - prevFeet.x, feet.y - prevFeet.y, 0}
                          .Length2D()
                    : 0.0f;
            float effReach = std::max(reachRadius, stepMoved2D * 0.6f);
            if (Vector{feet.x - stand->x, feet.y - stand->y, 0}.Length2D() <=
                    effReach &&
                std::fabs(feet.z - stand->z) <= 24.0f) {
              step->arrived = true;
              return;
            }
            if (havePrev && stepMoved2D < kFollowStallEps) step->stuck = true;

            size_t w = step->wp;
            const auto& steps = plan->steps;
            while (w < steps.size() &&
                   Vector{steps[w].pos.x - feet.x, steps[w].pos.y - feet.y, 0}
                           .Length2D() <= kFollowAdvance)
              ++w;
            step->wp = w;
            Vector aim = (w < steps.size()) ? steps[w].pos : *stand;
            Vector fwd{aim.x - feet.x, aim.y - feet.y, 0};
            Vector up{0, 0, 1};
            QAngle a{0, 0, 0};
            if (fwd.Length() > 1e-3f) Math::VectorAngles(fwd, up, &a);
            ApplyAbsoluteView(QAngle{0, a.y, 0});
            SetMoveFramebulk(0, 1);
            if (sar_harness_goto_debug.GetBool())
              console->Print(
                  "follow t=%d wp=%zu/%zu hdg=%+.0f dist=%.0f\n",
                  tickBudget - budget, w, steps.size(), a.y,
                  Vector{dest.x - feet.x, dest.y - feet.y, 0}.Length2D());
          })) {
        out.cancelled = true;
        out.code = p2h::CANCELLED;
        return out;
      }
      if (step->exited) {
        out.exited = true;
        out.reached = true;
        out.code = p2h::OK;
        out.finalFeet = step->feet;
        break;
      }
      if (step->dead) {
        out.dead = true;
        out.code = p2h::CANCELLED;
        break;
      }
      if (step->launched) {
        out.launched = true;
        out.launchVel = step->vel;
        out.reached = true;
        out.code = p2h::OK;
        out.finalFeet = step->feet;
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
      ctx.Step(kTickBatch);
    }

    if (out.exited || out.dead || out.launched) break;
    if (arrived) {
      out.reached = (plan->code == NavSkeleton::SUCCESS);
      out.code = out.reached ? p2h::OK : p2h::REACHED_PROJECTION;
      break;
    }
    if (budget <= 0 || (stalled && attempt == kMaxReplans)) {
      out.code = p2h::STUCK;
      break;
    }
  }

  bool keepMomentum = out.launched || out.code == p2h::NO_ROUTE;
  auto airborne = std::make_shared<bool>(false);
  if (!ctx.OnMain([keepMomentum, airborne]() {
        ClearFramebulk();
        ServerEnt* pl = server->GetPlayer(1);
        if (!pl) return;
        *airborne = !pl->ground_entity();
        if (!keepMomentum && !*airborne) {
          pl->field<Vector>("m_vecVelocity") = {0, 0, 0};
        }
      })) {
    out.cancelled = true;
    out.code = p2h::CANCELLED;
    return out;
  }
  if (!out.exited && !out.dead && !keepMomentum && !*airborne) {
    ctx.Step(kGoToSettle);
  }

  auto feet = std::make_shared<Vector>(out.finalFeet);
  auto d2 = std::make_shared<float>(0.0f);
  auto d3 = std::make_shared<float>(0.0f);
  if (!ctx.OnMain([feet, d2, d3, dest]() {
        ServerEnt* pl = server->GetPlayer(1);
        if (!pl) return;
        *feet = pl->abs_origin();
        *d2 = Vector{dest.x - feet->x, dest.y - feet->y, 0}.Length2D();
        *d3 = (dest - *feet).Length();
      })) {
    out.cancelled = true;
    out.code = p2h::CANCELLED;
    return out;
  }
  out.finalFeet = *feet;
  out.dist2d = *d2;
  out.dist3d = *d3;
  return out;
}

p2h::ResultCode PortalRejectCode(int res) {
  switch (res) {
    case PORTAL_PLACEMENT_CANT_FIT:
      return p2h::CANT_FIT;
    case PORTAL_PLACEMENT_CLEANSER:
      return p2h::FIZZLED;
    case PORTAL_PLACEMENT_OVERLAP_LINKED:
    case PORTAL_PLACEMENT_OVERLAP_PARTNER_PORTAL:
      return p2h::OVERLAP;
    default:
      return p2h::NOT_PORTALABLE;
  }
}

p2h::MacroResult HandleGoTo(ExecCtx& ctx, const p2h::GoToCmd& cmd) {
  Vector dest = FromProto(cmd.target());

  auto startFeet = std::make_shared<Vector>();
  auto alive = std::make_shared<bool>(false);
  auto inFunnelAir = std::make_shared<bool>(false);
  if (!ctx.OnMain([startFeet, alive, inFunnelAir]() {
        ServerEnt* pl = server->GetPlayer(1);
        if (!PlayerAlive(pl)) return;
        *startFeet = pl->abs_origin();
        *alive = true;
        *inFunnelAir = PlayerInFunnel(pl) && !pl->ground_entity();
      }))
    return ctx.Cancelled();
  if (!*alive) return ctx.Make(false, p2h::CANCELLED, "no player");
  if (*inFunnelAir)
    return ctx.MakeAt(false, p2h::NOT_GROUND, *startFeet, "floating in funnel");

  FollowOutcome m = FollowTo(ctx, dest, kGoToReach, kGoToMaxTicks);
  if (m.cancelled) return ctx.Cancelled();

  if (cmd.reaim_on_stop() && !m.dead && !m.exited && !m.launched) {
    if (!ctx.OnMain([dest]() {
          Vector eye;
          if (PlayerEye(&eye)) ApplyAbsoluteView(AimAnglesTo(eye, dest));
        }))
      return ctx.Cancelled();
    ctx.Step(1);
  }

  float moved = m.dead ? 0.0f
                       : Vector{m.finalFeet.x - startFeet->x,
                                m.finalFeet.y - startFeet->y, 0}
                             .Length2D();
  bool ok = m.code == p2h::OK || m.code == p2h::REACHED_PROJECTION;
  std::string detail;
  if (m.exited)
    detail = "chamber complete";
  else if (m.dead)
    detail = "player died";
  else if (m.launched)
    detail = Utils::ssprintf("launched vel=(%.0f, %.0f, %.0f)", m.launchVel.x,
                             m.launchVel.y, m.launchVel.z);
  else if (m.code == p2h::REACHED_PROJECTION)
    detail = Utils::ssprintf("nearest reachable point (%s), %.0fu to go",
                             NavReasonWord(m.blockReason), m.dist3d);
  else
    detail = Utils::ssprintf("dist=%.0fu", m.dist3d);

  return ctx.MakeAt(ok, m.code, m.finalFeet, detail, m.dist3d, moved);
}

bool PlayerBounceActive(ServerEnt* pl) {
  if (!pl) return false;
  const auto& cached =
      server->GetPortalLocal(pl).m_cachedPaintPowerChoiceResults[BOUNCE_POWER];
  if (cached.wasValid) return true;
  if (Offsets::GetPaintPower <= 0) return false;
  using _GetPaintPower =
      const PaintPowerInfo_t&(__rescall*)(void* thisptr, unsigned paintId);
  auto getPaint = Memory::VMT<_GetPaintPower>(pl, Offsets::GetPaintPower);
  return getPaint(pl, BOUNCE_POWER).m_State == 1;
}

bool ShouldEdgeJump(ServerEnt* pl, MoveAxes axes, bool crouch) {
  Vector feet = pl->abs_origin();
  CTraceFilterSimple filter;
  filter.SetPassEntity(pl);
  Vector hmin{-16.0f, -16.0f, 0.0f};
  Vector hmax{16.0f, 16.0f, crouch ? 36.0f : 72.0f};
  Vector groundFrom{feet.x, feet.y, feet.z + 8.0f};
  Vector groundTo{feet.x, feet.y, feet.z - 16.0f};
  CGameTrace groundTr;
  if (!engine->TraceHull(groundFrom, groundTo, hmin, hmax, MASK_PLAYERSOLID,
                         filter, groundTr) ||
      groundTr.startsolid || groundTr.allsolid ||
      groundTr.plane.normal.z < kFloorNormalZ) {
    return false;
  }
  float z0 = groundTr.endpos.z;
  Vector n0 = groundTr.plane.normal;

  Vector vel = pl->abs_velocity();
  float speed2d = vel.Length2D();
  Vector u{0.0f, 0.0f, 0.0f};
  if (speed2d >= 40.0f) {
    u = Vector{vel.x / speed2d, vel.y / speed2d, 0.0f};
  } else {
    Vector camFwd, camRight;
    Math::AngleVectors(QAngle{0.0f, engine->GetAngles(Slot()).y, 0.0f}, &camFwd,
                       &camRight, nullptr);
    u = camFwd * axes.fwd + camRight * axes.side;
    u.z = 0.0f;
    float len = u.Length2D();
    if (len < 1e-3f) return false;
    u.x /= len;
    u.y /= len;
  }

  float horizStep = std::clamp(speed2d * 0.05f, 18.0f, 36.0f);
  float expectedZ = z0 - (n0.x * u.x + n0.y * u.y) / n0.z * horizStep;
  float px = feet.x + u.x * horizStep;
  float py = feet.y + u.y * horizStep;
  Vector probeTop{px, py, expectedZ + 32.0f};
  Vector probeBot{px, py, expectedZ - 40.0f};
  CGameTrace probeTr;
  bool hit = engine->TraceHull(probeTop, probeBot, hmin, hmax, MASK_PLAYERSOLID,
                               filter, probeTr);
  if (probeTr.startsolid || probeTr.allsolid) return false;
  if (!hit || probeTr.fraction >= 1.0f ||
      probeTr.plane.normal.z < kFloorNormalZ ||
      expectedZ - probeTr.endpos.z > 28.0f) {
    return true;
  }

  QAngle downAng{90.0f, 0.0f, 0.0f};
  CGameTrace liq;
  bool liqHit =
      engine->Trace(probeTop, downAng, 72.0f, MASK_WATER, filter, liq);
  return liq.startsolid ||
         (liqHit && liq.fraction < 1.0f && liq.endpos.z > probeTr.endpos.z);
}

int EdgeJumpTrigger(ServerEnt* pl, MoveAxes axes, bool crouch) {
  if (!pl || !pl->ground_entity()) return 0;
  if (!crouch && PlayerBounceActive(pl)) return 2;
  return ShouldEdgeJump(pl, axes, crouch) ? 1 : 0;
}

p2h::MacroResult HandleMove(ExecCtx& ctx, const p2h::MoveCmd& cmd) {
  int ticks = std::clamp(cmd.ticks(), 1, kMaxMoveTicks);
  MoveAxes axes = AxesForDir(cmd.dir());
  bool jump = cmd.jump();
  bool crouch = cmd.crouch();
  p2h::MoveStop stopOn = cmd.stop_on();

  auto startFeet = std::make_shared<Vector>();
  auto alive = std::make_shared<bool>(false);
  auto alreadyExited = std::make_shared<bool>(false);
  auto startGrounded = std::make_shared<bool>(true);
  auto initTrig = std::make_shared<int>(0);
  if (!ctx.OnMain([startFeet, alive, alreadyExited, startGrounded, initTrig,
                   axes, jump, crouch, stopOn]() {
        ServerEnt* pl = server->GetPlayer(1);
        if (pl) *startFeet = pl->abs_origin();
        if (PuzzleExit::Get()) {
          *alreadyExited = true;
          return;
        }
        if (!PlayerAlive(pl) || !session->isRunning) return;
        *alive = true;
        *startGrounded = static_cast<bool>(pl->ground_entity());
        if (stopOn == p2h::MOVE_STOP_EDGE_JUMP && *startGrounded) {
          *initTrig = EdgeJumpTrigger(pl, axes, crouch);
        }
        SetMoveFramebulk(axes.side, axes.fwd,
                         (*initTrig != 0) ? true : jump, crouch);
      }))
    return ctx.Cancelled();
  if (*alreadyExited)
    return ctx.MakeAt(true, p2h::OK, *startFeet, "chamber complete");
  if (!*alive) return ctx.Make(false, p2h::CANCELLED, "no player");

  struct TickState {
    bool alive = false;
    bool exited = false;
    bool grounded = false;
    bool bounced = false;
    int trig = 0;
    Vector feet{0, 0, 0};
    Vector vel{0, 0, 0};
  };

  if (stopOn == p2h::MOVE_STOP_EDGE_JUMP && !*startGrounded) {
    ctx.Step(1);
    auto st = std::make_shared<TickState>();
    if (!ctx.OnMain([st]() {
          ClearFramebulk();
          st->exited = PuzzleExit::Get();
          ServerEnt* pl = server->GetPlayer(1);
          st->alive = session->isRunning && PlayerAlive(pl);
          if (pl) {
            st->feet = pl->abs_origin();
            st->vel = pl->abs_velocity();
          }
        }))
      return ctx.Cancelled();
    float moved = (st->feet - *startFeet).Length();
    if (!st->alive)
      return ctx.MakeAt(false, p2h::CANCELLED, st->feet, "player died", 0.0f,
                        moved);
    std::string detail =
        st->exited ? "chamber complete"
                   : Utils::ssprintf("already airborne vel=(%.0f, %.0f, %.0f)",
                                     st->vel.x, st->vel.y, st->vel.z);
    return ctx.MakeAt(true, p2h::OK, st->feet, detail, 0.0f, moved);
  }

  bool dead = false;
  bool exited = false;
  std::string stopDetail;

  if (stopOn == p2h::MOVE_STOP_NONE) {
    for (int done = 0; done < ticks;) {
      int batch = std::min(kTickBatch, ticks - done);
      ctx.Step(batch);
      done += batch;
      if (ctx.grpc && ctx.grpc->IsCancelled()) {
        Scheduler::OnMainThread([]() { ClearFramebulk(); });
        return ctx.Cancelled();
      }
      if (PuzzleExit::Get()) {
        exited = true;
        break;
      }
      auto stillAlive = std::make_shared<bool>(false);
      if (!ctx.OnMain([stillAlive]() {
            *stillAlive =
                session->isRunning && PlayerAlive(server->GetPlayer(1));
          })) {
        Scheduler::OnMainThread([]() { ClearFramebulk(); });
        return ctx.Cancelled();
      }
      if (!*stillAlive) {
        dead = true;
        break;
      }
    }
  } else {
    bool sawAirborne = !*startGrounded;
    bool jumping = (*initTrig != 0);
    bool jumpWasBounce = (*initTrig == 2);
    int jumpHeld = 0;
    for (int done = 0; done < ticks;) {
      ctx.Step(1);
      ++done;
      if (jumping) ++jumpHeld;
      if (ctx.grpc && ctx.grpc->IsCancelled()) {
        Scheduler::OnMainThread([]() { ClearFramebulk(); });
        return ctx.Cancelled();
      }
      if (PuzzleExit::Get()) {
        exited = true;
        break;
      }
      auto st = std::make_shared<TickState>();
      if (!ctx.OnMain([st, stopOn, axes, crouch, jumping,
                       canJump = (done < ticks)]() {
            ServerEnt* pl = server->GetPlayer(1);
            st->alive = session->isRunning && PlayerAlive(pl);
            if (!st->alive) return;
            st->feet = pl->abs_origin();
            st->vel = pl->abs_velocity();
            st->grounded = static_cast<bool>(pl->ground_entity());
            st->bounced =
                server->GetPortalLocal(pl).m_inAirState == IN_AIR_BOUNCED;
            if (stopOn == p2h::MOVE_STOP_EDGE_JUMP && st->grounded &&
                !jumping && canJump) {
              st->trig = EdgeJumpTrigger(pl, axes, crouch);
              if (st->trig != 0)
                SetMoveFramebulk(axes.side, axes.fwd, true, crouch);
            }
          })) {
        Scheduler::OnMainThread([]() { ClearFramebulk(); });
        return ctx.Cancelled();
      }
      if (!st->alive) {
        dead = true;
        break;
      }
      if (stopOn == p2h::MOVE_STOP_AIRBORNE) {
        if (!st->grounded) {
          stopDetail = Utils::ssprintf("airborne vel=(%.0f, %.0f, %.0f)",
                                       st->vel.x, st->vel.y, st->vel.z);
          break;
        }
      } else if (stopOn == p2h::MOVE_STOP_LANDED) {
        if (!st->grounded) {
          sawAirborne = true;
        } else if (sawAirborne) {
          stopDetail = Utils::ssprintf("landed at (%.0f, %.0f, %.0f)",
                                       st->feet.x, st->feet.y, st->feet.z);
          break;
        }
      } else if (stopOn == p2h::MOVE_STOP_EDGE_JUMP) {
        if (!st->grounded) {
          const char* tag = (jumpWasBounce || st->bounced) ? "bounce_jump"
                            : jumping                      ? "edge_jump"
                                                           : "airborne";
          stopDetail = Utils::ssprintf("%s vel=(%.0f, %.0f, %.0f)", tag,
                                       st->vel.x, st->vel.y, st->vel.z);
          break;
        }
        if (jumping && jumpHeld >= kJumpHold) {
          stopDetail = Utils::ssprintf(
              "%s vel=(%.0f, %.0f, %.0f)",
              jumpWasBounce ? "bounce_jump" : "edge_jump", st->vel.x, st->vel.y,
              st->vel.z);
          break;
        }
        if (st->trig != 0) {
          jumping = true;
          jumpWasBounce = (st->trig == 2);
          jumpHeld = 0;
        }
      }
    }
  }

  auto finalFeet = std::make_shared<Vector>(*startFeet);
  if (!ctx.OnMain([finalFeet]() {
        ClearFramebulk();
        ServerEnt* pl = server->GetPlayer(1);
        if (pl) *finalFeet = pl->abs_origin();
      }))
    return ctx.Cancelled();

  float moved = (*finalFeet - *startFeet).Length();
  if (dead)
    return ctx.MakeAt(false, p2h::CANCELLED, *finalFeet, "player died", 0.0f,
                      moved);

  std::string detail =
      exited              ? "chamber complete"
      : !stopDetail.empty() ? stopDetail
                          : Utils::ssprintf("moved %.0fu in %d ticks", moved,
                                            ctx.ticks);
  return ctx.MakeAt(true, p2h::OK, *finalFeet, detail, 0.0f, moved);
}

p2h::MacroResult HandleLook(ExecCtx& ctx, const p2h::LookCmd& cmd) {
  if (cmd.mode_case() == p2h::LookCmd::kPoint) {
    Vector target = FromProto(cmd.point());
    auto ok = std::make_shared<bool>(false);
    auto applied = std::make_shared<QAngle>();
    if (!ctx.OnMain([ok, applied, target]() {
          Vector eye;
          if (!PlayerEye(&eye)) return;
          *applied = ApplyAbsoluteView(AimAnglesTo(eye, target));
          *ok = true;
        }))
      return ctx.Cancelled();
    if (!*ok) return ctx.Make(false, p2h::CANCELLED, "no player");
    ctx.Step(1);
    return ctx.MakeAt(
        true, p2h::OK, target,
        Utils::ssprintf("pitch=%.1f yaw=%.1f", applied->x, applied->y));
  }

  if (cmd.mode_case() == p2h::LookCmd::kAngles) {
    const auto& a = cmd.angles();
    auto applied = std::make_shared<QAngle>();
    auto clamped = std::make_shared<bool>(false);
    if (!ctx.OnMain([applied, clamped, yaw = a.yaw(), pitch = a.pitch(),
                     rel = a.relative()]() {
          QAngle cur = engine->GetAngles(Slot());
          float reqPitch = rel ? (cur.x + pitch) : pitch;
          float reqYaw = rel ? (cur.y + yaw) : yaw;
          *applied = ApplyAbsoluteView(QAngle{reqPitch, reqYaw, 0.0f});
          *clamped = (applied->x != reqPitch);
        }))
      return ctx.Cancelled();
    ctx.Step(1);
    return ctx.Make(true, p2h::OK,
                    Utils::ssprintf("pitch=%.1f yaw=%.1f%s", applied->x,
                                    applied->y, *clamped ? " (clamped)" : ""));
  }

  return ctx.Make(false, p2h::CANCELLED, "look: mode not set");
}

p2h::MacroResult HandleWait(ExecCtx& ctx, const p2h::WaitCmd& cmd) {
  int ticks = std::clamp(cmd.ticks(), 1, kMaxWaitTicks);
  for (int done = 0; done < ticks;) {
    if (ctx.grpc && ctx.grpc->IsCancelled()) return ctx.Cancelled();
    if (PuzzleExit::Get()) return ctx.Make(true, p2h::OK, "chamber complete");

    auto alive = std::make_shared<bool>(false);
    bool first = (done == 0);
    if (!ctx.OnMain([alive, first]() {
          if (first) ClearFramebulk();
          *alive = session->isRunning && PlayerAlive(server->GetPlayer(1));
        }))
      return ctx.Cancelled();
    if (!*alive)
      return ctx.Make(false, p2h::CANCELLED, "player died or session ended");

    int batch = std::min(kTickBatch, ticks - done);
    ctx.Step(batch);
    done += batch;
  }
  return ctx.Make(true, p2h::OK, Utils::ssprintf("waited %d ticks", ctx.ticks));
}

p2h::MacroResult HandleUse(ExecCtx& ctx, const p2h::UseCmd& cmd) {
  int mark = cmd.target_mark();
  bool expectGrab = cmd.expect_grab();
  if (mark < 0) return ctx.Make(false, p2h::BAD_MARK, "bad mark");

  if (mark == 0) {
    auto code = std::make_shared<p2h::ResultCode>(p2h::OK);
    auto view = std::make_shared<QAngle>();
    auto airborne = std::make_shared<bool>(false);
    if (!ctx.OnMain([code, view, airborne, expectGrab]() {
          ServerEnt* pl = server->GetPlayer(1);
          if (!PlayerAlive(pl)) {
            *code = p2h::CANCELLED;
            return;
          }
          if (expectGrab && GetHeldEntity(pl).ent != nullptr) {
            *code = p2h::HANDS_FULL;
            return;
          }
          *airborne = !pl->ground_entity();
          *view = ApplyAbsoluteView(engine->GetAngles(Slot()));
        }))
      return ctx.Cancelled();
    if (*code != p2h::OK)
      return ctx.Make(false, *code,
                      *code == p2h::HANDS_FULL ? "hands full" : "no player");

    if (!PulseUse(ctx, *airborne ? 1 : kSettle, *view)) return ctx.Cancelled();
    if (!expectGrab) return ctx.Make(true, p2h::OK, "pulsed +use");

    auto held = std::make_shared<bool>(false);
    auto heldMark = std::make_shared<int>(0);
    auto center = std::make_shared<Vector>();
    if (!ctx.OnMain([held, heldMark, center]() {
          HeldInfo h = GetHeldEntity(server->GetPlayer(1));
          if (!h.ent) return;
          *held = true;
          *heldMark = h.mark;
          *center = EntityCenter(h.ent);
        }))
      return ctx.Cancelled();
    if (!*held) return ctx.Make(false, p2h::GRAB_FAILED, "nothing grabbed");
    return ctx.MakeAt(true, p2h::OK, *center,
                      Utils::ssprintf("grabbed mark %d", *heldMark));
  }

  struct Pre {
    p2h::ResultCode code = p2h::OK;
    uint32_t targetKey = 0;
    Vector center{0, 0, 0};
    float reach = 0;
    QAngle view{0, 0, 0};
    bool airborne = false;
  };
  auto pre = std::make_shared<Pre>();
  if (!ctx.OnMain([pre, mark, expectGrab]() {
        CEntInfo* info = nullptr;
        if (!ResolveMarkInfo(mark, &info, &pre->targetKey)) {
          pre->code = p2h::BAD_MARK;
          return;
        }
        ServerEnt* pl = server->GetPlayer(1);
        Vector eye;
        if (!PlayerAlive(pl) || !PlayerEye(&eye)) {
          pre->code = p2h::CANCELLED;
          return;
        }
        if (expectGrab) {
          if (GetHeldEntity(pl).ent != nullptr) {
            pre->code = p2h::HANDS_FULL;
            return;
          }
          if (!IsGrabbableClass(server->GetEntityClassName(info->m_pEntity))) {
            pre->code = p2h::WRONG_KIND;
            return;
          }
        }
        pre->center = EntityCenter(SE(info->m_pEntity));
        pre->reach = (pre->center - eye).Length();
        if (pre->reach > kGrabRange) {
          pre->code = p2h::OUT_OF_REACH;
          return;
        }
        pre->airborne = !pl->ground_entity();
        pre->view = ApplyAbsoluteView(AimAnglesTo(eye, pre->center));
      }))
    return ctx.Cancelled();

  if (pre->code != p2h::OK) {
    if (pre->code == p2h::OUT_OF_REACH)
      return ctx.MakeAt(false, p2h::OUT_OF_REACH, pre->center,
                        Utils::ssprintf("mark %d %.0fu away (max %.0fu)", mark,
                                        pre->reach, kGrabRange),
                        pre->reach);
    return ctx.Make(false, pre->code);
  }

  ctx.Step(1);
  if (!PulseUse(ctx, pre->airborne ? 1 : kSettle, pre->view))
    return ctx.Cancelled();
  if (!expectGrab)
    return ctx.MakeAt(true, p2h::OK, pre->center,
                      Utils::ssprintf("used mark %d", mark));

  auto held = std::make_shared<bool>(false);
  auto center = std::make_shared<Vector>(pre->center);
  auto dist = std::make_shared<float>(0.0f);
  if (!ctx.OnMain([held, center, dist, key = pre->targetKey]() {
        HeldInfo h = GetHeldEntity(server->GetPlayer(1));
        if (h.ent && h.key == key) {
          *held = true;
          *center = EntityCenter(h.ent);
          return;
        }
        ServerEnt* ent = EntFromKey(key);
        Vector eye;
        if (ent && PlayerEye(&eye)) {
          *center = EntityCenter(ent);
          *dist = (*center - eye).Length();
        }
      }))
    return ctx.Cancelled();

  if (!*held)
    return ctx.MakeAt(false, p2h::GRAB_FAILED, *center,
                      Utils::ssprintf("grab unconfirmed for mark %d", mark),
                      *dist);
  return ctx.MakeAt(true, p2h::OK, *center,
                    Utils::ssprintf("grabbed mark %d", mark));
}

p2h::MacroResult OrientProp(ExecCtx& ctx, const p2h::PlaceCmd& cmd) {
  int propMark = cmd.prop_mark();
  struct Gate {
    p2h::ResultCode code = p2h::OK;
    uint32_t propKey = 0;
    Vector center{0, 0, 0};
    float reach = 0;
    float targetYaw = 0;
  };
  auto g = std::make_shared<Gate>();
  if (!ctx.OnMain([g, propMark, hasYaw = cmd.has_yaw(), reqYaw = cmd.yaw()]() {
        CEntInfo* info = nullptr;
        if (!ResolveMarkInfo(propMark, &info, &g->propKey)) {
          g->code = p2h::BAD_MARK;
          return;
        }
        if (!IsGrabbableClass(server->GetEntityClassName(info->m_pEntity))) {
          g->code = p2h::WRONG_KIND;
          return;
        }
        ServerEnt* pl = server->GetPlayer(1);
        Vector eye;
        if (!PlayerAlive(pl) || !PlayerEye(&eye)) {
          g->code = p2h::CANCELLED;
          return;
        }
        if (GetHeldEntity(pl).key == g->propKey) {
          g->code = p2h::STILL_HELD;
          return;
        }
        ServerEnt* prop = SE(info->m_pEntity);
        g->center = EntityCenter(prop);
        g->reach = (g->center - eye).Length();
        if (g->reach > kGrabRange) {
          g->code = p2h::OUT_OF_REACH;
          return;
        }
        g->targetYaw = NormalizeYaw(hasYaw ? reqYaw : prop->abs_angles().y);
        SeatEntity(prop, prop->abs_origin(), QAngle{0.0f, g->targetYaw, 0.0f});
      }))
    return ctx.Cancelled();

  if (g->code != p2h::OK) {
    if (g->code == p2h::OUT_OF_REACH)
      return ctx.MakeAt(false, p2h::OUT_OF_REACH, g->center,
                        Utils::ssprintf("mark %d %.0fu away (max %.0fu)",
                                        propMark, g->reach, kGrabRange),
                        g->reach);
    return ctx.Make(false, g->code);
  }

  ctx.Step(kSeatSettle);

  auto alive = std::make_shared<bool>(false);
  auto pos = std::make_shared<Vector>();
  auto yaw = std::make_shared<float>(0.0f);
  auto err = std::make_shared<float>(0.0f);
  if (!ctx.OnMain([alive, pos, yaw, err, g]() {
        ServerEnt* prop = EntFromKey(g->propKey);
        if (!prop) return;
        *alive = true;
        *pos = prop->abs_origin();
        *yaw = NormalizeYaw(prop->abs_angles().y);
        *err = std::fabs(NormalizeYaw(*yaw - g->targetYaw));
      }))
    return ctx.Cancelled();

  LookBackAt(ctx, g->propKey);
  if (!*alive) return ctx.Make(false, p2h::NOT_SEATED, "prop vanished");

  return ctx.MakeAt(true, p2h::OK, *pos,
                    Utils::ssprintf("oriented mark %d yaw=%.1f (err=%.1f deg)",
                                    propMark, *yaw, *err),
                    *err);
}

p2h::MacroResult PlaceHeldProp(ExecCtx& ctx, const p2h::PlaceCmd& cmd) {
  Vector targetPos = FromProto(cmd.pos());
  const bool hasYaw = cmd.has_yaw();
  struct Pre {
    p2h::ResultCode code = p2h::OK;
    std::string detail;
    uint32_t heldKey = 0;
    uint32_t supportKey = 0;
    bool onButton = false;
    bool selfOnSeat = false;
    float clearR = 0;
    float targetYaw = 0;
    float reachDist = 0;
    Vector seatOrigin{0, 0, 0};
    Vector seatCenter{0, 0, 0};
    Vector supportOrigin{0, 0, 0};
  };
  auto pre = std::make_shared<Pre>();
  if (!ctx.OnMain([pre, targetPos, hasYaw = cmd.has_yaw(),
                   reqYaw = cmd.yaw()]() {
        ServerEnt* pl = server->GetPlayer(1);
        Vector eye;
        if (!PlayerAlive(pl) || !PlayerEye(&eye)) {
          pre->code = p2h::CANCELLED;
          return;
        }
        HeldInfo held = GetHeldEntity(pl);
        if (!held.ent) {
          pre->code = p2h::NOT_HOLDING;
          pre->detail = "not holding a prop";
          return;
        }
        pre->heldKey = held.key;
        pre->targetYaw =
            NormalizeYaw(hasYaw ? reqYaw : held.ent->abs_angles().y);

        Vector seatOrigin{0, 0, 0};
        float normalZ = 0;
        Vector surface{0, 0, 0};
        void* hitEnt = nullptr;
        if (!DownTraceRest(targetPos, held.ent, &seatOrigin, pl, &normalZ,
                           &surface, &hitEnt)) {
          pre->reachDist = (targetPos - eye).Length();
          pre->seatCenter = targetPos;
          pre->code =
              pre->reachDist > kGrabRange ? p2h::OUT_OF_REACH : p2h::NOT_FAIR;
          pre->detail = pre->code == p2h::OUT_OF_REACH
                            ? Utils::ssprintf("target %.0fu away (max %.0fu)",
                                              pre->reachDist, kGrabRange)
                            : "no floor under target";
          return;
        }

        if (hitEnt && entityList) {
          const CBaseHandle& h =
              static_cast<const IHandleEntity*>(hitEnt)->GetRefEHandle();
          int idx = h ? h.GetEntryIndex() : 0;
          if (idx > 0 && idx < Offsets::NUM_ENT_ENTRIES) {
            auto info = entityList->GetEntityInfoByIndex(idx);
            if (info && info->m_pEntity == hitEnt) {
              pre->supportKey =
                  PackEntKey(idx, static_cast<uint16_t>(h.GetSerialNumber()));
              pre->supportOrigin = SE(hitEnt)->abs_origin();
            }
          }
        }
        pre->onButton =
            hitEnt && IsButtonClass(server->GetEntityClassName(hitEnt));
        float sink = pre->onButton ? kSeatBias : 0.0f;
        ICollideable& ccoll = held.ent->collision();
        Vector localCenter = (ccoll.OBBMins() + ccoll.OBBMaxs()) * 0.5f;
        pre->seatOrigin =
            Vector{seatOrigin.x, seatOrigin.y, seatOrigin.z - sink};
        pre->seatCenter = pre->seatOrigin + localCenter;

        Fairness f =
            CheckFairness(pre->onButton ? hitEnt : nullptr, held.ent, pl,
                          pre->seatOrigin, pre->seatCenter, normalZ, surface);
        pre->reachDist = f.reachDist;
        pre->selfOnSeat = f.selfOnSeat;
        if (!f.reach) {
          pre->code = p2h::OUT_OF_REACH;
          pre->detail = Utils::ssprintf("seat %.0fu away (max %.0fu)",
                                        f.reachDist, kGrabRange);
          return;
        }
        if (!f.fair) {
          pre->code = p2h::NOT_FAIR;
          pre->detail = FairnessFailReason(f);
          return;
        }
        pre->clearR = pre->onButton
                          ? std::max(std::min(HalfWidthXY(SE(hitEnt)), 52.0f),
                                     HalfWidthXY(held.ent))
                          : HalfWidthXY(held.ent);
      }))
    return ctx.Cancelled();

  if (pre->code != p2h::OK) {
    if (pre->code == p2h::OUT_OF_REACH || pre->code == p2h::NOT_FAIR)
      return ctx.MakeAt(false, pre->code, pre->seatCenter, pre->detail,
                        pre->code == p2h::OUT_OF_REACH ? pre->reachDist : 0.0f);
    return ctx.Make(false, pre->code, pre->detail);
  }

  DropStatus drop = FreeGrab(ctx, kReleaseDropSettle);
  if (drop == DropStatus::CANCELLED) return ctx.Cancelled();
  if (drop == DropStatus::STILL_HELD)
    return ctx.Make(false, p2h::STILL_HELD, "could not release held prop");

  struct SeatStep {
    bool placed = false;
    bool displacedForButton = false;
    bool noStandoff = false;
    Vector seatedOrigin{0, 0, 0};
    Vector seatSupportOrigin{0, 0, 0};
  };
  auto step = std::make_shared<SeatStep>();
  if (!ctx.OnMain([step, pre, hasYaw]() {
        ServerEnt* cube = EntFromKey(pre->heldKey);
        ServerEnt* pl = server->GetPlayer(1);
        if (!cube || !pl) return;

        Vector supportDelta{0, 0, 0};
        Vector curSupOrigin = pre->supportOrigin;
        Vector supVel{0, 0, 0};
        if (pre->supportKey != 0) {
          if (ServerEnt* sup = EntFromKey(pre->supportKey)) {
            curSupOrigin = sup->abs_origin();
            supportDelta = curSupOrigin - pre->supportOrigin;
            supVel = sup->abs_velocity();
          }
        }
        Vector seatOrigin = pre->seatOrigin + supportDelta;
        Vector seatCenter = pre->seatCenter + supportDelta;

        Vector pf = pl->abs_origin();
        float gapXY = Vector{seatCenter.x - pf.x, seatCenter.y - pf.y, 0}
                          .Length2D();
        float overlapR = HalfWidthXY(pl) + HalfWidthXY(cube) + kStandoffMargin;
        if (pre->selfOnSeat || gapXY < overlapR) {
          Vector standoff;
          if (!FindPlayerStandoff(seatOrigin, pre->clearR, pl, &standoff,
                                  hasYaw, pre->targetYaw)) {
            step->noStandoff = true;
            return;
          }
          SeatEntity(pl, standoff, pl->abs_angles());
          if (pre->onButton) {
            step->displacedForButton = true;
            return;
          }
        }
        SeatEntity(cube, seatOrigin, QAngle{0.0f, pre->targetYaw, 0.0f}, supVel);
        step->seatedOrigin = seatOrigin;
        step->seatSupportOrigin = curSupOrigin;
        step->placed = true;
      }))
    return ctx.Cancelled();

  if (step->noStandoff) {
    ctx.Step(kSettle);
    return ctx.Make(false, p2h::NOT_SEATED,
                    "player blocks seat with no standoff");
  }

  if (step->displacedForButton) {
    ctx.Step(kButtonRiseTicks);
    if (!ctx.OnMain([step, pre, targetPos]() {
          ServerEnt* cube = EntFromKey(pre->heldKey);
          ServerEnt* pl = server->GetPlayer(1);
          if (!cube || !pl) return;
          Vector supportDelta{0, 0, 0};
          Vector curSupOrigin = pre->supportOrigin;
          Vector supVel{0, 0, 0};
          if (pre->supportKey != 0) {
            if (ServerEnt* sup = EntFromKey(pre->supportKey)) {
              curSupOrigin = sup->abs_origin();
              supportDelta = curSupOrigin - pre->supportOrigin;
              supVel = sup->abs_velocity();
            }
          }
          Vector seatOrigin{0, 0, 0};
          if (!DownTraceRest(targetPos + supportDelta, cube, &seatOrigin, pl))
            return;
          seatOrigin.z -= kSeatBias;
          SeatEntity(cube, seatOrigin, QAngle{0.0f, pre->targetYaw, 0.0f},
                     supVel);
          step->seatedOrigin = seatOrigin;
          step->seatSupportOrigin = curSupOrigin;
          step->placed = true;
        }))
      return ctx.Cancelled();
  }

  if (!step->placed)
    return ctx.Make(false, p2h::NOT_SEATED, "could not seat prop");

  ctx.Step(kSeatSettle);
  if (pre->onButton) ctx.Step(kSeatDwellGap);

  if (hasYaw) {
    auto resnapped = std::make_shared<bool>(false);
    if (!ctx.OnMain([resnapped, pre, step]() {
          ServerEnt* cube = EntFromKey(pre->heldKey);
          if (!cube) return;
          Vector pos = cube->abs_origin();
          Vector expected = step->seatedOrigin;
          Vector supVel{0, 0, 0};
          if (pre->supportKey != 0) {
            if (ServerEnt* sup = EntFromKey(pre->supportKey)) {
              expected += sup->abs_origin() - step->seatSupportOrigin;
              supVel = sup->abs_velocity();
            }
          }
          float tol = HalfWidthXY(cube);
          float driftXY =
              Vector{pos.x - expected.x, pos.y - expected.y, 0}.Length2D();
          if (driftXY > tol) return;
          QAngle cur = cube->abs_angles();
          if (std::fabs(NormalizeYaw(cur.y - pre->targetYaw)) > 0.5f ||
              std::fabs(cur.x) > 1.0f || std::fabs(cur.z) > 1.0f) {
            SeatEntity(cube, pos, QAngle{0.0f, pre->targetYaw, 0.0f}, supVel);
            *resnapped = true;
          }
        }))
      return ctx.Cancelled();
    if (*resnapped) ctx.Step(12);
  }

  struct Final {
    bool settled = false;
    bool stillHeld = false;
    Vector pos{0, 0, 0};
    float drift = 0;
  };
  auto fin = std::make_shared<Final>();
  if (!ctx.OnMain([fin, pre, step]() {
        if (GetHeldEntity(server->GetPlayer(1)).key == pre->heldKey) {
          fin->stillHeld = true;
          return;
        }
        ServerEnt* cube = EntFromKey(pre->heldKey);
        if (!cube) return;
        fin->pos = cube->abs_origin();
        Vector expected = step->seatedOrigin;
        if (pre->supportKey != 0) {
          if (ServerEnt* sup = EntFromKey(pre->supportKey)) {
            expected += sup->abs_origin() - step->seatSupportOrigin;
          }
        }
        float driftXY =
            Vector{fin->pos.x - expected.x, fin->pos.y - expected.y, 0}
                .Length2D();
        float driftZ = std::fabs(fin->pos.z - expected.z);
        fin->drift = (fin->pos - expected).Length();
        float tol = HalfWidthXY(cube);
        fin->settled = driftXY <= tol && driftZ <= tol;
      }))
    return ctx.Cancelled();

  LookBackAt(ctx, pre->heldKey);
  if (fin->stillHeld)
    return ctx.Make(false, p2h::STILL_HELD, "prop still held");

  return ctx.MakeAt(
      fin->settled, fin->settled ? p2h::OK : p2h::NOT_SEATED, fin->pos,
      Utils::ssprintf("placed at (%.0f %.0f %.0f) drift=%.1fu", fin->pos.x,
                      fin->pos.y, fin->pos.z, fin->drift),
      fin->drift);
}

p2h::MacroResult HandlePlace(ExecCtx& ctx, const p2h::PlaceCmd& cmd) {
  if (cmd.prop_mark() < 0) return ctx.Make(false, p2h::BAD_MARK, "bad mark");
  return cmd.prop_mark() > 0 ? OrientProp(ctx, cmd) : PlaceHeldProp(ctx, cmd);
}

p2h::MacroResult HandleShoot(ExecCtx& ctx, const p2h::ShootPortalCmd& cmd) {
  bool orange = (cmd.color() == p2h::ORANGE);
  Vector target = FromProto(cmd.target());

  struct Shot {
    p2h::ResultCode code = p2h::OK;
    std::string detail;
    unsigned char linkage = 0;
    bool airborne = false;
    bool usedHelper = false;
    Vector placed{0, 0, 0};
    float residual = 0;
  };
  auto shot = std::make_shared<Shot>();
  if (!ctx.OnMain([shot, orange, target]() {
        ServerEnt* pl = server->GetPlayer(1);
        Vector eye;
        if (!PlayerAlive(pl) || !PlayerEye(&eye)) {
          shot->code = p2h::CANCELLED;
          shot->detail = "no player";
          return;
        }
        shot->airborne = !pl->ground_entity();

        float targetDist = (target - eye).Length();
        if (targetDist < 1e-3f) {
          shot->code = p2h::NO_LOS;
          shot->detail = "target coincides with eye";
          return;
        }

        QAngle view = ApplyAbsoluteView(AimAnglesTo(eye, target));
        if (!server->TraceFirePortal || !server->FindPortal) {
          shot->code = p2h::CANCELLED;
          shot->detail = "portal hooks unavailable";
          return;
        }

        auto wpn = pl->active_weapon();
        uintptr_t gun =
            reinterpret_cast<uintptr_t>(entityList->LookupEntity(wpn));
        if (!gun || !entityList->IsPortalGun(wpn)) {
          shot->code = p2h::NOT_PORTALABLE;
          shot->detail = "no portal gun";
          return;
        }

        shot->linkage =
            SE(gun)->field<unsigned char>("m_iPortalLinkageGroupID");
        if (!entityList->LookupEntity(
                SE(gun)->field<CBaseHandle>("m_hPrimaryPortal"))) {
          auto b = server->FindPortal(shot->linkage, false, true);
          if (b)
            SE(gun)->field<CBaseHandle>("m_hPrimaryPortal") =
                reinterpret_cast<IHandleEntity*>(b)->GetRefEHandle();
        }
        if (!entityList->LookupEntity(
                SE(gun)->field<CBaseHandle>("m_hSecondaryPortal"))) {
          auto o = server->FindPortal(shot->linkage, true, true);
          if (o)
            SE(gun)->field<CBaseHandle>("m_hSecondaryPortal") =
                reinterpret_cast<IHandleEntity*>(o)->GetRefEHandle();
        }

        Vector dir;
        Math::AngleVectors(view, &dir);
        TracePortalPlacementInfo_t pinfo{};
        pinfo.ePlacementResult = static_cast<PortalPlacementResult_t>(-1);
        int ret = server->TraceFirePortal(gun, eye, dir, orange, 2, pinfo);
        int res = static_cast<int>(pinfo.ePlacementResult);

        if (res == static_cast<int>(PORTAL_PLACEMENT_CLEANSER)) {
          shot->code = p2h::FIZZLED;
          shot->detail = "fizzled";
          return;
        }
        if (res > static_cast<int>(PORTAL_PLACEMENT_BUMPED)) {
          CTraceFilterSimple filter;
          filter.SetPassEntity(pl);
          CGameTrace losTr;
          Vector from = eye;
          QAngle aim = view;
          if (engine->Trace(from, aim, targetDist, MASK_SHOT_PORTAL, filter,
                            losTr) &&
              (1.0f - losTr.fraction) * targetDist > kShootLosTol) {
            shot->code = p2h::NO_LOS;
            shot->placed = losTr.endpos;
            shot->residual = (1.0f - losTr.fraction) * targetDist;
            shot->detail = Utils::ssprintf("occluded %.0fu short of target",
                                           shot->residual);
            return;
          }
          shot->code = PortalRejectCode(res);
          shot->detail = "portal placement rejected";
          return;
        }
        if (ret == 0 || res < 0) {
          shot->code = p2h::NO_LOS;
          shot->detail = "shot missed";
          return;
        }

        Vector toPlaced = pinfo.finalPos - eye;
        float alongPlaced =
            toPlaced.x * dir.x + toPlaced.y * dir.y + toPlaced.z * dir.z;
        if (alongPlaced < targetDist - kShootLosTol) {
          shot->code = p2h::NO_LOS;
          shot->placed = pinfo.finalPos;
          shot->residual = targetDist - alongPlaced;
          shot->detail =
              Utils::ssprintf("occluded %.0fu short of target", shot->residual);
          return;
        }

        char cmdBuf[160];
        std::snprintf(cmdBuf, sizeof(cmdBuf),
                      "portal_place %d %d %.6f %.6f %.6f %.6f %.6f %.6f",
                      static_cast<int>(shot->linkage), orange ? 1 : 0,
                      pinfo.finalPos.x, pinfo.finalPos.y, pinfo.finalPos.z,
                      pinfo.finalAngle.x, pinfo.finalAngle.y,
                      pinfo.finalAngle.z);
        engine->ExecuteCommand(cmdBuf, true);
        shot->placed = pinfo.finalPos;
        shot->usedHelper =
            (res == static_cast<int>(PORTAL_PLACEMENT_USED_HELPER));
        float dist = (pinfo.finalPos - target).Length();
        shot->residual = (std::isfinite(dist) && dist > 0.0f) ? dist : 0.0f;
      }))
    return ctx.Cancelled();

  if (shot->code != p2h::OK) {
    if (!shot->airborne && shot->code != p2h::CANCELLED) ctx.Step(1);
    if (shot->code == p2h::NO_LOS && shot->residual > 0.0f)
      return ctx.MakeAt(false, shot->code, shot->placed, shot->detail,
                        shot->residual);
    return ctx.Make(false, shot->code, shot->detail);
  }

  ctx.Step(shot->airborne ? 1 : kSettle);

  auto active = std::make_shared<bool>(false);
  if (!ctx.OnMain([active, shot, orange]() {
        void* portal = reinterpret_cast<void*>(
            server->FindPortal(shot->linkage, orange, false));
        if (portal) *active = SE(portal)->field<bool>("m_bActivated");
      }))
    return ctx.Cancelled();

  if (!*active)
    return ctx.MakeAt(false, p2h::NOT_PORTALABLE, shot->placed,
                      "portal failed to activate", shot->residual);

  return ctx.MakeAt(
      true, p2h::OK, shot->placed,
      Utils::ssprintf("%s at (%.0f %.0f %.0f) residual=%.1fu%s",
                      orange ? "orange" : "blue", shot->placed.x,
                      shot->placed.y, shot->placed.z, shot->residual,
                      shot->usedHelper ? " (helper)" : ""),
      shot->residual);
}

Vector FloorRimStandoff(const Vector& startFeet, const Vector& center) {
  Vector fromPortal{startFeet.x - center.x, startFeet.y - center.y, 0.0f};
  float horiz = fromPortal.Length2D();
  Vector dir = horiz > 1e-3f
                   ? Vector{fromPortal.x / horiz, fromPortal.y / horiz, 0.0f}
                   : Vector{1.0f, 0.0f, 0.0f};
  return Vector{center.x + dir.x * kDropStandoff,
                center.y + dir.y * kDropStandoff, center.z};
}

enum class TransitEvent { NONE, TRANSITED, DEAD, EXITED, CANCELLED };

TransitEvent StepDetectTransit(ExecCtx& ctx, std::shared_ptr<Vector> prev,
                               std::shared_ptr<Vector> exitPos) {
  ctx.Step(1);
  auto ev = std::make_shared<TransitEvent>(TransitEvent::NONE);
  if (!ctx.OnMain([prev, exitPos, ev]() {
        if (PuzzleExit::Get()) {
          *ev = TransitEvent::EXITED;
          return;
        }
        ServerEnt* pl = server->GetPlayer(1);
        if (!PlayerAlive(pl) || !session->isRunning) {
          *ev = TransitEvent::DEAD;
          return;
        }
        Vector p = pl->abs_origin();
        if ((p - *prev).Length() > kPassJump) {
          *exitPos = p;
          *ev = TransitEvent::TRANSITED;
        }
        *prev = p;
      }))
    return TransitEvent::CANCELLED;
  return *ev;
}

// Clear input without touching m_vecVelocity so emergence stays frozen.
bool FreezeEmergence(ExecCtx& ctx, Vector* pos, Vector* vel) {
  auto outPos = std::make_shared<Vector>(*pos);
  auto outVel = std::make_shared<Vector>();
  if (!ctx.OnMain([outPos, outVel]() {
        ClearFramebulk();
        ServerEnt* pl = server->GetPlayer(1);
        if (pl) {
          *outPos = pl->abs_origin();
          *outVel = pl->field<Vector>("m_vecVelocity");
        }
      }))
    return false;
  *pos = *outPos;
  *vel = *outVel;
  return true;
}

struct PortalSetup {
  p2h::ResultCode code = p2h::OK;
  std::string detail;
  Vector center{0, 0, 0};
  Vector normal{0, 0, 0};
  Vector partnerCenter{0, 0, 0};
  Vector startFeet{0, 0, 0};
  bool isFloor = false;
  uint32_t objKey = 0;
};

p2h::MacroResult TraverseDropProp(ExecCtx& ctx, const PortalSetup& s) {
  FollowOutcome m = FollowTo(ctx, FloorRimStandoff(s.startFeet, s.center),
                             kReachRadius, kGoToMaxTicks);
  if (m.cancelled) return ctx.Cancelled();
  if (m.exited)
    return ctx.MakeAt(true, p2h::OK, m.finalFeet, "chamber complete");
  if (m.dead) return ctx.Make(false, p2h::CANCELLED, "player died");
  if (!m.reached && m.dist2d > kMouthReach)
    return ctx.MakeAt(false, p2h::NOT_AT_MOUTH, m.finalFeet,
                      "could not reach portal rim");

  auto view = std::make_shared<QAngle>();
  if (!ctx.OnMain([view, center = s.center]() {
        Vector eye;
        if (PlayerEye(&eye)) *view = AimAnglesTo(eye, center);
      }))
    return ctx.Cancelled();

  DropStatus drop = DropHeld(ctx, *view, kReleaseDropSettle);
  if (drop == DropStatus::CANCELLED) return ctx.Cancelled();
  if (drop == DropStatus::STILL_HELD)
    return ctx.Make(false, p2h::STILL_HELD, "could not release held prop");

  auto prevObj = std::make_shared<Vector>();
  auto prevFeet = std::make_shared<Vector>();
  if (!ctx.OnMain([prevObj, prevFeet, key = s.objKey]() {
        ServerEnt* obj = EntFromKey(key);
        ServerEnt* pl = server->GetPlayer(1);
        if (obj) *prevObj = obj->abs_origin();
        if (pl) *prevFeet = pl->abs_origin();
      }))
    return ctx.Cancelled();

  auto exitObj = std::make_shared<Vector>(*prevObj);
  auto exitVel = std::make_shared<Vector>();
  int outcome = 0;  // 1=transited, 2=fellThrough, 3=vanished/dead
  for (int t = 0; outcome == 0 && t < kJumpMaxTicks; ++t) {
    ctx.Step(1);
    auto ev = std::make_shared<int>(0);
    if (!ctx.OnMain(
            [prevObj, prevFeet, exitObj, exitVel, key = s.objKey, ev]() {
              ServerEnt* obj = EntFromKey(key);
              ServerEnt* pl = server->GetPlayer(1);
              if (!PlayerAlive(pl) || !obj) {
                *ev = 3;
                return;
              }
              Vector f = pl->abs_origin();
              if ((f - *prevFeet).Length() > kPassJump) *ev = 2;
              *prevFeet = f;
              Vector p = obj->abs_origin();
              if (*ev == 0 && (p - *prevObj).Length() > kPassJump) {
                *ev = 1;
                *exitObj = p;
                *exitVel = obj->field<Vector>("m_vecVelocity");
              }
              *prevObj = p;
            }))
      return ctx.Cancelled();
    outcome = *ev;
  }

  if (!ctx.OnMain([]() { ClearFramebulk(); })) return ctx.Cancelled();
  if (outcome == 2)
    return ctx.Make(false, p2h::NOT_AT_MOUTH, "player fell through portal");
  if (outcome != 1)
    return ctx.MakeAt(false, p2h::NOT_AT_MOUTH, *prevObj,
                      "prop did not enter portal");

  bool emerged =
      Vector{exitObj->x - s.partnerCenter.x, exitObj->y - s.partnerCenter.y, 0}
          .Length2D() < kEmergeRadius;
  LookBackAt(ctx, s.objKey);
  return ctx.MakeAt(
      emerged, emerged ? p2h::OK : p2h::NOT_AT_MOUTH, *exitObj,
      Utils::ssprintf("prop at (%.0f %.0f %.0f) vel=(%.0f %.0f %.0f)",
                      exitObj->x, exitObj->y, exitObj->z, exitVel->x,
                      exitVel->y, exitVel->z));
}

p2h::MacroResult TraverseFloor(ExecCtx& ctx, const PortalSetup& s, bool jump) {
  float startHoriz =
      Vector{s.startFeet.x - s.center.x, s.startFeet.y - s.center.y, 0}
          .Length2D();
  if (startHoriz > kRimNavThreshold) {
    FollowOutcome m = FollowTo(ctx, FloorRimStandoff(s.startFeet, s.center),
                               kReachRadius, kGoToMaxTicks);
    if (m.cancelled) return ctx.Cancelled();
    if (m.exited)
      return ctx.MakeAt(true, p2h::OK, m.finalFeet, "chamber complete");
    if (m.dead) return ctx.Make(false, p2h::CANCELLED, "player died");
    if (!m.reached && m.dist2d > kMouthReach)
      return ctx.MakeAt(false, p2h::NOT_AT_MOUTH, m.finalFeet,
                        "could not reach portal rim");
  }

  auto prev = std::make_shared<Vector>();
  auto exitPos = std::make_shared<Vector>();
  if (!ctx.OnMain([prev]() {
        ServerEnt* pl = server->GetPlayer(1);
        if (pl) *prev = pl->abs_origin();
      }))
    return ctx.Cancelled();

  TransitEvent ev = TransitEvent::NONE;
  Vector center = s.center;

  if (jump) {
    for (int t = 0; ev == TransitEvent::NONE && t < kJumpRunTicks; ++t) {
      auto h = std::make_shared<float>(-1.0f);
      if (!ctx.OnMain([center, h]() {
            ServerEnt* pl = server->GetPlayer(1);
            if (!pl) return;
            Vector f = pl->abs_origin();
            *h = Vector{f.x - center.x, f.y - center.y, 0}.Length2D();
            if (*h <= kJumpApproach) return;
            Vector eye;
            if (PlayerEye(&eye)) ApplyAbsoluteView(AimAnglesTo(eye, center));
            SetMoveFramebulk(0, kJumpMoveSpeed);
          }))
        return ctx.Cancelled();
      if (*h >= 0.0f && *h <= kJumpApproach) break;
      ev = StepDetectTransit(ctx, prev, exitPos);
    }

    if (ev == TransitEvent::NONE) {
      if (!ctx.OnMain([center]() {
            Vector eye;
            if (!PlayerEye(&eye)) return;
            ApplyAbsoluteView(AimAnglesTo(eye, center));
            SetMoveFramebulk(0, kJumpMoveSpeed, true, false);
          }))
        return ctx.Cancelled();
      for (int i = 0; ev == TransitEvent::NONE && i < kJumpHold; ++i)
        ev = StepDetectTransit(ctx, prev, exitPos);
    }

    for (int t = 0; ev == TransitEvent::NONE && t < kJumpMaxTicks; ++t) {
      if (!ctx.OnMain([center]() {
            Vector eye;
            if (PlayerEye(&eye)) ApplyAbsoluteView(AimAnglesTo(eye, center));
          }))
        return ctx.Cancelled();
      ev = StepDetectTransit(ctx, prev, exitPos);
    }
  } else {
    for (int t = 0; ev == TransitEvent::NONE && t < kJumpRunTicks; ++t) {
      if (!ctx.OnMain([center]() {
            Vector eye;
            if (PlayerEye(&eye)) ApplyAbsoluteView(AimAnglesTo(eye, center));
            SetMoveFramebulk(0, kJumpMoveSpeed);
          }))
        return ctx.Cancelled();
      ev = StepDetectTransit(ctx, prev, exitPos);
    }
  }

  if (ev == TransitEvent::CANCELLED) return ctx.Cancelled();
  Vector pos = (ev == TransitEvent::TRANSITED) ? *exitPos : *prev;
  Vector vel{0, 0, 0};
  if (!FreezeEmergence(ctx, &pos, &vel)) return ctx.Cancelled();

  if (ev == TransitEvent::EXITED)
    return ctx.MakeAt(true, p2h::OK, pos, "chamber complete");
  if (ev == TransitEvent::DEAD)
    return ctx.MakeAt(false, p2h::CANCELLED, pos, "player died");
  if (ev != TransitEvent::TRANSITED)
    return ctx.MakeAt(false, p2h::NOT_AT_MOUTH, pos,
                      "never entered floor portal");

  return ctx.MakeAt(
      true, p2h::OK, pos,
      Utils::ssprintf("%s to (%.0f %.0f %.0f) vel=(%.0f %.0f %.0f)",
                      jump ? "flung" : "transited", pos.x, pos.y, pos.z, vel.x,
                      vel.y, vel.z));
}

p2h::MacroResult TraverseWall(ExecCtx& ctx, const PortalSetup& s) {
  Vector front = s.center + s.normal * kMouthStandoff;
  FollowOutcome m = FollowTo(ctx, front, kReachRadius, kGoToMaxTicks);
  if (m.cancelled) return ctx.Cancelled();
  if (m.exited)
    return ctx.MakeAt(true, p2h::OK, m.finalFeet, "chamber complete");
  if (m.dead) return ctx.Make(false, p2h::CANCELLED, "player died");
  if (!m.reached && m.dist2d > kMouthReach)
    return ctx.MakeAt(false, p2h::NOT_AT_MOUTH, m.finalFeet,
                      "could not reach portal mouth");

  auto prev = std::make_shared<Vector>(m.finalFeet);
  auto exitPos = std::make_shared<Vector>(m.finalFeet);
  Vector pushFallback{-s.normal.x, -s.normal.y, 0.0f};
  TransitEvent ev = TransitEvent::NONE;

  for (int t = 0; ev == TransitEvent::NONE && t < kPassMaxTicks; ++t) {
    if (!ctx.OnMain([center = s.center, pushFallback]() {
          ServerEnt* pl = server->GetPlayer(1);
          if (!pl) return;
          Vector feet = pl->abs_origin();
          Vector toMouth{center.x - feet.x, center.y - feet.y, 0.0f};
          Vector push = toMouth.Length2D() > 1e-3f ? toMouth : pushFallback;
          Vector up{0, 0, 1};
          QAngle a{0, 0, 0};
          if (push.Length2D() > 1e-3f) Math::VectorAngles(push, up, &a);
          ApplyAbsoluteView(QAngle{0, a.y, 0});
          SetMoveFramebulk(0, 1);
        }))
      return ctx.Cancelled();
    ev = StepDetectTransit(ctx, prev, exitPos);
  }

  if (ev == TransitEvent::CANCELLED) return ctx.Cancelled();
  Vector pos = (ev == TransitEvent::TRANSITED) ? *exitPos : *prev;
  Vector vel{0, 0, 0};
  if (!FreezeEmergence(ctx, &pos, &vel)) return ctx.Cancelled();

  if (ev == TransitEvent::EXITED)
    return ctx.MakeAt(true, p2h::OK, pos, "chamber complete");
  if (ev == TransitEvent::DEAD)
    return ctx.MakeAt(false, p2h::CANCELLED, pos, "player died");
  if (ev != TransitEvent::TRANSITED)
    return ctx.MakeAt(false, p2h::NOT_AT_MOUTH, pos,
                      "never entered portal mouth");

  bool nearPartner =
      Vector{pos.x - s.partnerCenter.x, pos.y - s.partnerCenter.y, 0}
          .Length2D() < kEmergeRadius;
  return ctx.MakeAt(
      nearPartner, nearPartner ? p2h::OK : p2h::NOT_AT_MOUTH, pos,
      Utils::ssprintf("%s at (%.0f %.0f %.0f) vel=(%.0f %.0f %.0f)",
                      nearPartner ? "transited" : "emerged off-partner", pos.x,
                      pos.y, pos.z, vel.x, vel.y, vel.z));
}

p2h::MacroResult HandleTraverse(ExecCtx& ctx, const p2h::TraverseCmd& cmd) {
  bool orange = (cmd.color() == p2h::ORANGE);
  int dropMark = cmd.drop_mark();
  if (dropMark < 0) return ctx.Make(false, p2h::BAD_MARK, "bad drop_mark");

  auto s = std::make_shared<PortalSetup>();
  if (!ctx.OnMain([s, orange, dropMark, jump = cmd.jump()]() {
        LivePortal lp = ReadPortal(orange);
        LivePortal partner = ReadPortal(!orange);
        if (!lp.active || !lp.linked || !partner.active) {
          s->code = p2h::UNLINKED;
          s->detail = "portal inactive or unlinked";
          return;
        }
        ServerEnt* pl = server->GetPlayer(1);
        if (!PlayerAlive(pl)) {
          s->code = p2h::CANCELLED;
          s->detail = "no player";
          return;
        }
        s->center = lp.center;
        s->normal = lp.normal;
        s->partnerCenter = partner.center;
        s->startFeet = pl->abs_origin();
        s->isFloor = (lp.normal.z >= kFloorNormalZ);

        if ((dropMark > 0 || jump) && !s->isFloor) {
          s->code = p2h::NOT_GROUND;
          s->detail = "portal is not on a floor";
          return;
        }
        if (dropMark > 0) {
          CEntInfo* info = nullptr;
          uint32_t markKey = 0;
          if (!ResolveMarkInfo(dropMark, &info, &markKey)) {
            s->code = p2h::BAD_MARK;
            s->detail = "bad drop_mark";
            return;
          }
          if (!IsGrabbableClass(server->GetEntityClassName(info->m_pEntity))) {
            s->code = p2h::WRONG_KIND;
            s->detail = "drop_mark is not a prop";
            return;
          }
          HeldInfo held = GetHeldEntity(pl);
          if (!held.ent || held.key != markKey) {
            s->code = p2h::NOT_HOLDING;
            s->detail = "not holding drop_mark";
            return;
          }
          s->objKey = held.key;
        }
      }))
    return ctx.Cancelled();

  if (s->code != p2h::OK) return ctx.Make(false, s->code, s->detail);
  if (dropMark > 0) return TraverseDropProp(ctx, *s);
  return s->isFloor ? TraverseFloor(ctx, *s, cmd.jump())
                    : TraverseWall(ctx, *s);
}

}  // namespace

portal2_harness::MacroResult MacroExecutor::Execute(
    const portal2_harness::MacroRequest& req) {
  ExecCtx ctx{context_, 0};
  if (!harness || !harness->harnessControlActive || !tasPlayer ||
      !tasPlayer->IsActive()) {
    return ctx.Make(false, p2h::CANCELLED, "harness control not active");
  }

  switch (req.cmd_case()) {
    case p2h::MacroRequest::kGoto:
      return HandleGoTo(ctx, req.goto_());
    case p2h::MacroRequest::kMove:
      return HandleMove(ctx, req.move());
    case p2h::MacroRequest::kLook:
      return HandleLook(ctx, req.look());
    case p2h::MacroRequest::kWait:
      return HandleWait(ctx, req.wait());
    case p2h::MacroRequest::kUse:
      return HandleUse(ctx, req.use());
    case p2h::MacroRequest::kPlace:
      return HandlePlace(ctx, req.place());
    case p2h::MacroRequest::kShoot:
      return HandleShoot(ctx, req.shoot());
    case p2h::MacroRequest::kTraverse:
      return HandleTraverse(ctx, req.traverse());
    case p2h::MacroRequest::CMD_NOT_SET:
      break;
  }
  return ctx.Make(false, p2h::CANCELLED, "empty macro request");
}
