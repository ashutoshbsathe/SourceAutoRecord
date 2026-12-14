#include "Context.hpp"

#include <algorithm>
#include <cmath>
#include <memory>
#include <string>

#include "Features/Harness/PuzzleExit.hpp"
#include "Features/Session.hpp"
#include "Modules/Console.hpp"
#include "Modules/Engine.hpp"
#include "Modules/Server.hpp"
#include "Offsets.hpp"
#include "Scheduler.hpp"
#include "Utils.hpp"
#include "Utils/Math.hpp"
#include "Utils/Memory.hpp"
#include "Utils/SDK/Trace.hpp"
#include "Variable.hpp"

Variable sar_harness_goto_debug(
    "sar_harness_goto_debug", "0",
    "Log per-batch go_to flood-follow steering (waypoint, heading, dist).\n");

namespace macros {

namespace {

constexpr int kMaxWaitTicks = 600;
constexpr int kMaxMoveTicks = 400;
constexpr int kGoToSettle = 24;
constexpr float kGoToReach = 12.0f;
constexpr int kMaxReplans = 2;
constexpr float kFollowAdvance = 24.0f;
constexpr float kFollowStallEps = 2.0f;
constexpr int kFollowStallBatches = 8;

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

}  // namespace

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
        SetMoveFramebulk(axes.side, axes.fwd, (*initTrig != 0) ? true : jump,
                         crouch);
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
      exited                ? "chamber complete"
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

}  // namespace macros
