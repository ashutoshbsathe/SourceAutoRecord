#include "PuzzleAnnotate.hpp"

#include <algorithm>
#include <cctype>
#include <cstring>
#include <limits>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include "Entity.hpp"
#include "Event.hpp"
#include "Features/EntityList.hpp"
#include "Features/OverlayRender.hpp"
#include "LaserGeometry.hpp"
#include "MarkTable.hpp"
#include "Modules/Engine.hpp"
#include "Modules/Server.hpp"
#include "Offsets.hpp"
#include "PortalRead.hpp"
#include "SeenTracker.hpp"
#include "SurfaceMarkTable.hpp"
#include "Utils/Math.hpp"
#include "Variable.hpp"

Variable sar_harness_annotate(
    "sar_harness_annotate", "0", 0, 1,
    "Draw wireframe annotation boxes around harness puzzle entities.\n");

Variable sar_harness_annotate_los(
    "sar_harness_annotate_los", "1", 0, 1,
    "Cull annotation boxes/marks for entities the camera can't see (LOS).\n");

static constexpr float kMarkHeight = 4.0f;

static const std::unordered_map<std::string, Color> kClassColors = {
    {"prop_portal", {64, 160, 255}},
    {"prop_weighted_cube", {255, 215, 0}},
    {"prop_monster_box", {255, 215, 0}},
    {"prop_button", {64, 220, 64}},
    {"func_weight_button", {64, 220, 64}},
    {"prop_floor_button", {64, 220, 64}},
    {"prop_under_floor_button", {64, 220, 64}},
    {"prop_floor_cube_button", {64, 220, 64}},
    {"prop_floor_ball_button", {64, 220, 64}},
    {"prop_testchamber_door", {255, 255, 255}},
    {"env_portal_laser", {255, 40, 40}},
    {"point_laser_target", {255, 0, 255}},
    {"npc_portal_turret_floor", {180, 60, 220}},
    {"trigger_portal_cleanser", {0, 210, 160}},
    {"trigger_catapult", {255, 105, 180}},
    {"prop_tractor_beam", {180, 255, 60}},
    {"prop_wall_projector", {0, 220, 255}},
    {"func_movelinear", {255, 165, 0}},
    {"info_paint_sprayer", {80, 200, 255}},
};

bool IsHarnessMarkedClass(const char* className) {
  return className && kClassColors.find(className) != kClassColors.end();
}

static bool EndsWith(const char* s, const char* suffix) {
  size_t sl = std::strlen(s), fl = std::strlen(suffix);
  return sl >= fl && std::memcmp(s + sl - fl, suffix, fl) == 0;
}

static bool EndsWithPistDigits(const char* name) {
  size_t len = std::strlen(name), end = len;
  while (end > 0 && std::isdigit(static_cast<unsigned char>(name[end - 1]))) {
    --end;
  }
  return end < len && end >= 4 && std::memcmp(name + end - 4, "pist", 4) == 0;
}

static bool IsMarkedMoveLinear(void* ent, const char* name) {
  if (!name || !*name) return false;
  if (std::strstr(name, "elevator_door") || std::strstr(name, "lift_door") ||
      std::strstr(name, "lower_clip") ||
      std::strstr(name, "collision_stairs") ||
      std::strncmp(name, "rbut", 4) == 0 ||
      (std::strncmp(name, "mon", 3) == 0 &&
       std::isdigit(static_cast<unsigned char>(name[3]))) ||
      (std::strncmp(name, "cp", 2) == 0 &&
       std::isdigit(static_cast<unsigned char>(name[2])))) {
    return false;
  }
  if (!EndsWith(name, "lift_platform") &&
      !EndsWith(name, "track_lift_movelinear") && !EndsWithPistDigits(name)) {
    return false;
  }
  if (entityList && server) {
    for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
      auto info = entityList->GetEntityInfoByIndex(i);
      if (!info || !info->m_pEntity || info->m_pEntity == ent) continue;
      const char* oc = server->GetEntityClassName(info->m_pEntity);
      if (!oc || std::strcmp(oc, "func_movelinear") != 0) continue;
      if (entityList->LookupEntity(
              SE(info->m_pEntity)->field<CBaseHandle>("m_hMoveParent")) ==
          ent) {
        return false;
      }
    }
  }
  return true;
}

static void ExpandBounds(Vector& bmin, Vector& bmax, const Vector& p) {
  bmin.x = std::min(bmin.x, p.x);
  bmin.y = std::min(bmin.y, p.y);
  bmin.z = std::min(bmin.z, p.z);
  bmax.x = std::max(bmax.x, p.x);
  bmax.y = std::max(bmax.y, p.y);
  bmax.z = std::max(bmax.z, p.z);
}

static CEntInfo* FindLowerSibling(void* ent, const char* className,
                                  const char* name, int* outIdx = nullptr) {
  if (!ent || !className || !name || !*name || !server || !entityList)
    return nullptr;
  const CBaseHandle& h =
      static_cast<const IHandleEntity*>(ent)->GetRefEHandle();
  if (!h) return nullptr;
  int limit = std::min(h.GetEntryIndex(), Offsets::NUM_ENT_ENTRIES);
  for (int j = 0; j < limit; ++j) {
    auto info = entityList->GetEntityInfoByIndex(j);
    if (!info || !info->m_pEntity) continue;
    const char* oc = server->GetEntityClassName(info->m_pEntity);
    if (!oc || std::strcmp(oc, className) != 0) continue;
    const char* on = server->GetEntityName(info->m_pEntity);
    if (on && !std::strcmp(on, name)) {
      if (outIdx) *outIdx = j;
      return info;
    }
  }
  return nullptr;
}

bool IsScaffoldingFizzler(const char* name) {
  if (!name || !*name) return false;
  return !std::strcmp(name, "@exit_elevator_cleanser") ||
         EndsWith(name, "-fizz_invis") || EndsWith(name, "-dn_fizz") ||
         EndsWith(name, "-lift_fizzler");
}

bool GetFizzlerUnionBounds(void* ent, Vector* outMins, Vector* outMaxs) {
  if (!ent || !outMins || !outMaxs) return false;
  auto se = SE(ent);
  Vector o0 = se->abs_origin();
  Vector mins0 = se->collision().OBBMins();
  Vector maxs0 = se->collision().OBBMaxs();
  const char* name = server ? server->GetEntityName(ent) : nullptr;
  if (!name || !*name || !entityList) {
    *outMins = mins0;
    *outMaxs = maxs0;
    return true;
  }

  const float kMax = std::numeric_limits<float>::max();
  Vector wMin{kMax, kMax, kMax}, wMax{-kMax, -kMax, -kMax};
  int count = 0;
  for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
    auto info = entityList->GetEntityInfoByIndex(i);
    if (!info || !info->m_pEntity) continue;
    const char* cls = server->GetEntityClassName(info->m_pEntity);
    if (!cls || std::strcmp(cls, "trigger_portal_cleanser") != 0) continue;
    const char* on = server->GetEntityName(info->m_pEntity);
    if (!on || std::strcmp(on, name) != 0) continue;
    auto sse = SE(info->m_pEntity);
    Vector so = sse->abs_origin();
    Vector smin = sse->collision().OBBMins(), smax = sse->collision().OBBMaxs();
    Matrix srot = Math::AngleMatrix(sse->abs_angles());
    for (int k = 0; k < 8; ++k) {
      Vector c{(k & 1) ? smax.x : smin.x, (k & 2) ? smax.y : smin.y,
               (k & 4) ? smax.z : smin.z};
      ExpandBounds(wMin, wMax, so + srot * c);
    }
    ++count;
  }
  if (count <= 1) {
    *outMins = mins0;
    *outMaxs = maxs0;
    return true;
  }

  Matrix rot0 = Math::AngleMatrix(se->abs_angles());
  Vector lMin{kMax, kMax, kMax}, lMax{-kMax, -kMax, -kMax};
  for (int k = 0; k < 8; ++k) {
    Vector d{((k & 1) ? wMax.x : wMin.x) - o0.x,
             ((k & 2) ? wMax.y : wMin.y) - o0.y,
             ((k & 4) ? wMax.z : wMin.z) - o0.z};
    Vector loc{
        static_cast<float>(rot0(0, 0) * d.x + rot0(1, 0) * d.y +
                           rot0(2, 0) * d.z),
        static_cast<float>(rot0(0, 1) * d.x + rot0(1, 1) * d.y +
                           rot0(2, 1) * d.z),
        static_cast<float>(rot0(0, 2) * d.x + rot0(1, 2) * d.y +
                           rot0(2, 2) * d.z),
    };
    ExpandBounds(lMin, lMax, loc);
  }
  *outMins = lMin;
  *outMaxs = lMax;
  return true;
}

int ResolveCanonicalFizzlerMark(void* ent) {
  if (!ent || !server || !entityList) return 0;
  const CBaseHandle& h =
      static_cast<const IHandleEntity*>(ent)->GetRefEHandle();
  if (!h) return 0;
  int mark = markTable.GetMark(h.GetEntryIndex(),
                               static_cast<uint16_t>(h.GetSerialNumber()));
  if (mark > 0) return mark;
  int lowerIdx = -1;
  auto* info = FindLowerSibling(ent, "trigger_portal_cleanser",
                                server->GetEntityName(ent), &lowerIdx);
  return info ? markTable.GetMark(lowerIdx,
                                  static_cast<uint16_t>(info->m_SerialNumber))
              : 0;
}

bool IsHarnessMarkedEntity(void* ent, const char* className) {
  if (!IsHarnessMarkedClass(className)) return false;
  if (!std::strcmp(className, "prop_portal")) return false;
  if (!std::strcmp(className, "env_portal_laser")) {
    Vector o = SE(ent)->abs_origin();
    if (o.x == 0.0f && o.y == 0.0f && o.z == 0.0f) return false;
  }
  if (!std::strcmp(className, "prop_testchamber_door")) {
    const char* name = server ? server->GetEntityName(ent) : nullptr;
    if (name && std::strstr(name, "airlock_door")) return false;
  }
  if (!std::strcmp(className, "trigger_portal_cleanser")) {
    const char* name = server ? server->GetEntityName(ent) : nullptr;
    if (IsScaffoldingFizzler(name)) return false;
    if (FindLowerSibling(ent, "trigger_portal_cleanser", name) != nullptr)
      return false;
  }
  if (!std::strcmp(className, "info_paint_sprayer")) {
    const char* name = server ? server->GetEntityName(ent) : nullptr;
    if (name && std::strstr(name, "pre_paint_sprayer")) return false;
    if (FindLowerSibling(ent, "info_paint_sprayer", name) != nullptr)
      return false;
  }
  if (!std::strcmp(className, "prop_tractor_beam")) {
    auto se = SE(ent);
    Vector o = se->abs_origin();
    if (o.x == 0.0f && o.y == 0.0f && o.z == 0.0f) return false;
    if (entityList &&
        entityList->LookupEntity(se->field<CBaseHandle>("m_hMoveParent"))) {
      return false;
    }
  }
  if (!std::strcmp(className, "trigger_catapult")) {
    auto se = SE(ent);
    if (se->field<bool>("m_bOnlyVelocityCheck")) return false;
    const char* name = server ? server->GetEntityName(ent) : nullptr;
    if (name && *name &&
        (std::strstr(name, "-helperTrigger") || std::strstr(name, "tube_") ||
         std::strstr(name, "vel_check") || std::strncmp(name, "fiz", 3) == 0 ||
         std::strncmp(name, "dfizz", 5) == 0)) {
      return false;
    }
    bool hasTarget =
        entityList && entityList->LookupEntity(
                          se->field<CBaseHandle>("m_hLaunchTarget")) != nullptr;
    if (se->field<float>("m_flPlayerVelocity") < 150.0f && !hasTarget) {
      return false;
    }
  }
  if (!std::strcmp(className, "func_movelinear")) {
    const char* name = server ? server->GetEntityName(ent) : nullptr;
    if (!IsMarkedMoveLinear(ent, name)) return false;
  }
  return true;
}

static void UpdateVisibilityAndMaybeDraw(bool drawOverlay) {
  markTable.RebuildFromWorld();
  if (!server || !entityList || !engine) return;

  CameraFrustum cam;
  void* player = nullptr;
  bool canTrack = GetLiveCamera(&cam, &player);
  bool doCull = sar_harness_annotate_los.GetBool() && canTrack;

  std::unordered_set<int> frameVisibleMarks;
  std::unordered_set<int> frameVisiblePanels;
  std::unordered_set<int> frameVisibleBeams;

  for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
    auto info = entityList->GetEntityInfoByIndex(i);
    if (!info || !info->m_pEntity) continue;

    auto ent = info->m_pEntity;
    const char* className = server->GetEntityClassName(ent);
    if (!className || !IsHarnessMarkedEntity(ent, className)) continue;

    int mark =
        markTable.GetMark(i, static_cast<uint16_t>(info->m_SerialNumber));
    if (!mark) continue;

    auto se = SE(ent);
    Vector origin = se->abs_origin();
    Vector mins = se->collision().OBBMins();
    Vector maxs = se->collision().OBBMaxs();
    QAngle angles = se->abs_angles();
    if (!std::strcmp(className, "trigger_portal_cleanser")) {
      GetFizzlerUnionBounds(ent, &mins, &maxs);
    }

    bool inFrame = canTrack ? InFrame(origin, mins, maxs, angles, cam) : true;
    bool visible = false;
    if (canTrack && inFrame) {
      visible = EntityVisible(cam.eye, player, ent, origin, mins, maxs, angles);
      if (visible) frameVisibleMarks.insert(mark);
    }

    if (canTrack && !std::strcmp(className, "env_portal_laser") &&
        se->field<bool>("m_bLaserOn")) {
      Vector bOrigin, bFwd, bEnd;
      float bLen = 0.0f;
      ComputeBeamSegment(ent, &bOrigin, &bFwd, &bEnd, &bLen);
      Vector bMid = (bOrigin + bEnd) * 0.5f;
      if (BeamPointsVisible(cam, player, ent, bOrigin, bMid, bEnd)) {
        frameVisibleBeams.insert(mark);
      }
    }

    if (!drawOverlay) continue;

    if (!std::strcmp(className, "trigger_portal_cleanser") &&
        se->field<bool>("m_bDisabled"))
      continue;

    Color color = kClassColors.find(className)->second;
    Vector anchor = origin + Vector{0, 0, maxs.z};

    OverlayRender::addBoxMesh(
        origin, mins, maxs, angles,
        RenderCallback::constant({color.r, color.g, color.b, 5}),
        RenderCallback::constant(color));

    if (!inFrame) continue;
    if (doCull && !visible) continue;

    std::vector<Vector> alts = {origin + Vector{0, 0, mins.z}};
    if (canTrack) {
      auto habs = [](float v) { return v < 0 ? -v : v; };
      float ex = habs(mins.x) > habs(maxs.x) ? habs(mins.x) : habs(maxs.x);
      float ey = habs(mins.y) > habs(maxs.y) ? habs(mins.y) : habs(maxs.y);
      float radius = (ex > ey ? ex : ey) + 6.0f;
      alts.push_back(origin + cam.right * radius);
      alts.push_back(origin - cam.right * radius);
    }
    OverlayRender::addText(anchor, std::to_string(mark), kMarkHeight, true,
                           false, OverlayRender::TextAlign::BOTTOM, color,
                           {0, 0, 0, 200}, true, alts);
  }

  for (const auto& panel : surfaceMarkTable.Panels()) {
    Vector visAnchor = panel.center + panel.planeNormal * 2.0f;
    bool panelVis = false;
    if (canTrack) {
      panelVis = PanelVisible(cam, player, panel, &visAnchor);
      if (panelVis) frameVisiblePanels.insert(panel.mark);
    }
    if (!drawOverlay) continue;
    if (doCull) {
      if (!panelVis) continue;
    } else if (canTrack && !PointInFrame(visAnchor, cam)) {
      continue;
    }
    OverlayRender::addText(visAnchor, "S" + std::to_string(panel.mark),
                           kMarkHeight, true, false,
                           OverlayRender::TextAlign::CENTER, {210, 210, 210},
                           {0, 0, 0, 200}, true, {});
  }

  if (canTrack) {
    SeenTracker::CommitFrameVisibility(std::move(frameVisibleMarks),
                                       std::move(frameVisiblePanels),
                                       std::move(frameVisibleBeams));
  }

  CollectAndUpdateFunnels();
  CollectAndUpdateBridges();

  if (!drawOverlay) return;

  for (bool orange : {false, true}) {
    LivePortal lp = ReadPortal(orange);
    if (!lp.active) continue;
    auto se = SE(lp.ent);
    Color color = orange ? Color{255, 128, 0} : Color{64, 160, 255};
    OverlayRender::addBoxMesh(
        lp.center, se->collision().OBBMins(), se->collision().OBBMaxs(),
        se->abs_angles(),
        RenderCallback::constant({color.r, color.g, color.b, 5}),
        RenderCallback::constant(color));
    if (doCull && !MarkVisible(cam.eye, player, lp.ent, lp.center)) continue;
    OverlayRender::addText(lp.center, orange ? "Po" : "Pb", kMarkHeight, true,
                           false, OverlayRender::TextAlign::CENTER, color,
                           {0, 0, 0, 200}, true, {});
  }
}

void UpdateHarnessVisibility() { UpdateVisibilityAndMaybeDraw(false); }

ON_EVENT(RENDER) {
  UpdateVisibilityAndMaybeDraw(sar_harness_annotate.GetBool());
}
