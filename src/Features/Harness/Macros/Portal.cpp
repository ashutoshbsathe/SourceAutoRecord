#include "Context.hpp"

#include <cmath>
#include <cstdio>
#include <memory>
#include <string>

#include "Features/EntityList.hpp"
#include "Features/Harness/PortalRead.hpp"
#include "Features/Harness/PuzzleExit.hpp"
#include "Features/Session.hpp"
#include "Modules/Engine.hpp"
#include "Modules/Server.hpp"
#include "Utils.hpp"
#include "Utils/Math.hpp"
#include "Utils/SDK/EntityEdict.hpp"
#include "Utils/SDK/Trace.hpp"

namespace macros {

namespace {

constexpr float kShootLosTol = 64.0f;

constexpr float kMouthStandoff = 28.0f;
constexpr float kMouthReach = 80.0f;
constexpr int kPassMaxTicks = 160;
constexpr float kPassJump = 48.0f;
constexpr float kEmergeRadius = 128.0f;
constexpr int kJumpMaxTicks = 200;
constexpr float kJumpApproach = 40.0f;
constexpr int kJumpRunTicks = 120;
constexpr float kJumpMoveSpeed = 0.5f;
constexpr float kDropStandoff = 64.0f;
constexpr float kRimNavThreshold = 160.0f;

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

}  // namespace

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

}  // namespace macros
