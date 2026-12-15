#include "Context.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <memory>
#include <string>

#include "Features/EntityList.hpp"
#include "Features/Harness/LaserGeometry.hpp"
#include "Modules/Engine.hpp"
#include "Modules/Server.hpp"
#include "Offsets.hpp"
#include "Utils.hpp"
#include "Utils/Math.hpp"
#include "Utils/SDK/EntityEdict.hpp"
#include "Utils/SDK/Trace.hpp"

namespace macros {

namespace {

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

struct TraceSkip2 : public CTraceFilterSimple {
  const void* skip2 = nullptr;
  bool ShouldHitEntity(void* ent, int mask) override {
    return CTraceFilterSimple::ShouldHitEntity(ent, mask) && ent != skip2;
  }
};

bool FindPlayerStandoff(const Vector& ringCenter, float footprintHalfW,
                        ServerEnt* player, const void* skipProp, Vector* out,
                        bool hasAvoidYaw = false, float avoidYaw = 0.0f) {
  ICollideable& pcoll = player->collision();
  Vector pmin = pcoll.OBBMins(), pmax = pcoll.OBBMaxs();
  float ringR = footprintHalfW + HalfWidthXY(player) + kStandoffMargin;
  Vector curPos = player->abs_origin();
  float feetZ = curPos.z;

  TraceSkip2 filter;
  filter.SetPassEntity(player);
  filter.skip2 = skipProp;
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
        Vector pf = pl->abs_origin();
        float gapXY = Vector{pre->seatCenter.x - pf.x, pre->seatCenter.y - pf.y,
                             0}
                          .Length2D();
        float overlapR =
            HalfWidthXY(pl) + HalfWidthXY(held.ent) + kStandoffMargin;
        if (pre->selfOnSeat || gapXY < overlapR) {
          Vector standoff;
          if (!FindPlayerStandoff(pre->seatOrigin, pre->clearR, pl, held.ent,
                                  &standoff, hasYaw, pre->targetYaw)) {
            pre->code = p2h::NOT_SEATED;
            pre->detail = "player blocks seat with no standoff";
            return;
          }
        }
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
          if (!FindPlayerStandoff(seatOrigin, pre->clearR, pl, cube, &standoff,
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

}  // namespace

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

p2h::MacroResult HandlePlace(ExecCtx& ctx, const p2h::PlaceCmd& cmd) {
  if (cmd.prop_mark() < 0) return ctx.Make(false, p2h::BAD_MARK, "bad mark");
  return cmd.prop_mark() > 0 ? OrientProp(ctx, cmd) : PlaceHeldProp(ctx, cmd);
}

}  // namespace macros
