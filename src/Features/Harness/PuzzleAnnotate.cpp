#include "PuzzleAnnotate.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstring>
#include <limits>
#include <mutex>
#include <string>
#include <unordered_map>
#include <unordered_set>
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
#include "SurfaceMarkTable.hpp"
#include "Utils/Math.hpp"
#include "Utils/SDK/Trace.hpp"
#include "Variable.hpp"
#include "harness.pb.h"

Variable sar_harness_annotate(
    "sar_harness_annotate", "0", 0, 1,
    "Draw wireframe annotation boxes around harness puzzle entities.\n");

Variable sar_harness_annotate_los(
    "sar_harness_annotate_los", "1", 0, 1,
    "Cull annotation boxes/marks for entities the camera can't see (LOS).\n");

// x_height of the mark label; kept small so labels don't collide and stack.
static constexpr float kMarkHeight = 4.0f;

// classname -> annotation color; membership also decides whether we annotate
// the class. Portals are recolored blue/orange at runtime via m_bIsPortal2.
static const std::unordered_map<std::string, Color> kClassColors = {
    // Core puzzle objects.
    {"prop_portal", {64, 160, 255}},        // blue primary; orange if Portal2
    {"prop_weighted_cube", {255, 215, 0}},  // gold
    {"prop_monster_box", {255, 215, 0}},    // gold (cube variant)
    {"prop_button", {64, 220, 64}},         // green - pedestal push button
    {"func_weight_button", {64, 220, 64}},
    // Floor / weighted buttons -- the big red pedestal button and its variants.
    {"prop_floor_button", {64, 220, 64}},        // big red 1500kg floor button
    {"prop_under_floor_button", {64, 220, 64}},  // flush variant
    {"prop_floor_cube_button", {64, 220, 64}},   // cube-only
    {"prop_floor_ball_button", {64, 220, 64}},   // ball-only
    {"prop_testchamber_door", {255, 255, 255}},  // white
    {"env_portal_laser", {255, 40, 40}},         // red - laser emitter
    {"point_laser_target", {255, 0, 255}},       // magenta - the goal surface
    // Laser catcher/relay unmarked: the goal bit m_bPowered reads off
    // point_laser_target, so they'd be noise. The player is unmarked: it's the
    // agent, not a target.
    // Hazards + brush-trigger volumes. Trigger volumes are invisible playspace
    // -- their OBB reads as a slab, not a tight object box.
    {"npc_portal_turret_floor", {180, 60, 220}},  // turret - violet
    {"trigger_portal_cleanser", {0, 210, 160}},   // fizzler - teal
    {"trigger_catapult", {255, 105, 180}},        // faith plate - pink
    {"prop_tractor_beam", {180, 255, 60}},        // funnel - lime
    {"prop_wall_projector", {0, 220, 255}},       // light bridge - cyan
    {"func_movelinear", {255, 165, 0}},           // moving platform - orange
    {"info_paint_sprayer", {80, 200, 255}},       // gel sprayer - sky blue
};

// Whether this class is annotated/marked; MarkTable consults this too so the
// marked set matches the annotated set.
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
        entityList &&
        entityList->LookupEntity(se->field<CBaseHandle>("m_hLaunchTarget")) !=
            nullptr;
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

// True if a ray from the eye to `target` is unobstructed by world geometry,
// with the player and the tested entity skipped so neither self-occludes the
// ray.
static bool MarkVisible(const Vector& eye, void* player, void* ent,
                        const Vector& target) {
  Vector d = target - eye;
  Ray_t ray;
  ray.m_IsRay = true;
  ray.m_IsSwept = true;
  ray.m_Start = VectorAligned(eye.x, eye.y, eye.z);
  ray.m_Delta = VectorAligned(d.x, d.y, d.z);
  ray.m_StartOffset = VectorAligned();
  ray.m_Extents = VectorAligned();
  SkipTwoEntities filter;
  filter.a = player;
  filter.b = ent;
  CGameTrace tr;
  engine->TraceRay(engine->engineTrace->ThisPtr(), ray, MASK_OPAQUE, &filter,
                   &tr);
  return tr.fraction > 0.97f;
}

// Visible if any of the box's sample points (center + 8 OBB corners) has a
// clear line to the eye -- robust to a thin occluder that happens to cross one
// ray.
static bool EntityVisible(const Vector& eye, void* player, void* ent,
                          const Vector& origin, const Vector& mins,
                          const Vector& maxs, const QAngle& angles) {
  auto rot = Math::AngleMatrix(angles);
  if (MarkVisible(eye, player, ent, origin + rot * ((mins + maxs) * 0.5f)))
    return true;
  for (int i = 0; i < 8; ++i) {
    Vector corner{(i & 1) ? maxs.x : mins.x, (i & 2) ? maxs.y : mins.y,
                  (i & 4) ? maxs.z : mins.z};
    if (MarkVisible(eye, player, ent, origin + rot * corner)) return true;
  }
  return false;
}

struct CameraFrustum {
  Vector eye{0, 0, 0};
  Vector fwd{1, 0, 0};
  Vector right{0, -1, 0};
  Vector up{0, 0, 1};
  float tanHalfH = 1.0f;
  float tanHalfV = 0.75f;
};

static bool GetLiveCamera(CameraFrustum* out, void** outPlayer) {
  if (!server || !engine) return false;
  int slot = GET_SLOT();
  ServerEnt* pl = server->GetPlayer(slot + 1);
  if (!pl) return false;
  out->eye = pl->abs_origin() + server->GetViewOffset(pl) +
             server->GetPortalLocal(pl).m_vEyeOffset;
  QAngle eyeAng = engine->GetAngles(slot);
  Math::AngleVectors(eyeAng, &out->fwd, &out->right, &out->up);
  int sw = 0, sh = 0;
  if (engine->GetScreenSize) engine->GetScreenSize(nullptr, sw, sh);
  float aspect = (sw > 0 && sh > 0)
                     ? static_cast<float>(sw) / static_cast<float>(sh)
                     : (4.0f / 3.0f);
  out->tanHalfV = 0.75f;
  out->tanHalfH = out->tanHalfV * aspect;
  if (outPlayer) *outPlayer = pl;
  return true;
}

static bool PointInFrame(const Vector& p, const CameraFrustum& cam) {
  Vector d = p - cam.eye;
  float depth = d.Dot(cam.fwd);
  if (depth <= 1.0f) return false;
  return std::fabs(d.Dot(cam.right)) <= depth * cam.tanHalfH &&
         std::fabs(d.Dot(cam.up)) <= depth * cam.tanHalfV;
}

static bool InFrame(const Vector& origin, const Vector& mins,
                    const Vector& maxs, const QAngle& angles,
                    const CameraFrustum& cam) {
  auto rot = Math::AngleMatrix(angles);
  Vector center = origin + rot * ((mins + maxs) * 0.5f);
  for (int i = 0; i <= 8; ++i) {
    Vector p = center;
    if (i < 8) {
      Vector c{(i & 1) ? maxs.x : mins.x, (i & 2) ? maxs.y : mins.y,
               (i & 4) ? maxs.z : mins.z};
      p = origin + rot * c;
    }
    if (PointInFrame(p, cam)) return true;
  }
  return false;
}

static bool PanelVisible(const CameraFrustum& cam, void* player,
                         const PanelDesc& panel, Vector* outVisPt = nullptr) {
  if ((cam.eye - panel.center).Dot(panel.planeNormal) <= 0.0f) return false;
  auto testPt = [&](const Vector& pt) {
    if (!PointInFrame(pt, cam)) return false;
    if (!MarkVisible(cam.eye, player, nullptr, pt)) return false;
    if (outVisPt) *outVisPt = pt;
    return true;
  };
  Vector nOff = panel.planeNormal * 2.0f;
  if (testPt(panel.center + nOff)) return true;
  for (int c = 0; c < 4; ++c) {
    Vector d = panel.center - panel.corners[c];
    float len = d.Length();
    Vector inset = (len > 1e-3f) ? d * (std::min(2.0f, len * 0.25f) / len)
                                 : Vector{0, 0, 0};
    if (testPt(panel.corners[c] + inset + nOff)) return true;
  }
  return false;
}

static bool BeamPointsVisible(const CameraFrustum& cam, void* player,
                              void* emitter, const Vector& origin,
                              const Vector& mid, const Vector& endpoint) {
  const Vector pts[3] = {origin, mid, endpoint};
  for (const Vector& p : pts) {
    if (PointInFrame(p, cam) && MarkVisible(cam.eye, player, emitter, p)) {
      return true;
    }
  }
  return false;
}

namespace {
std::mutex g_seenMutex;
std::unordered_set<int> g_visibleMarks;
std::unordered_set<int> g_seenMarks;
std::unordered_set<int> g_visiblePanels;
std::unordered_set<int> g_seenPanels;
std::unordered_set<int> g_visibleBeams;
std::unordered_set<int> g_seenBeams;
std::unordered_set<int> g_visibleFunnels;
std::unordered_set<int> g_seenFunnels;
std::unordered_set<int> g_visibleBridges;
std::unordered_set<int> g_seenBridges;

int ResolveEntityMark(void* ent) {
  if (!ent) return 0;
  const CBaseHandle& h =
      static_cast<const IHandleEntity*>(ent)->GetRefEHandle();
  if (!h) return 0;
  return markTable.GetMark(h.GetEntryIndex(),
                           static_cast<uint16_t>(h.GetSerialNumber()));
}

int FieldSeenKey(int emitterMark, int segment, const Vector& a,
                 const Vector& b) {
  if (emitterMark > 0) {
    return (emitterMark << 4) | (segment & 0xF);
  }
  auto q = [](float v) -> uint32_t {
    return static_cast<uint32_t>(std::lround(v / 8.0f));
  };
  uint32_t h = 2166136261u;
  auto mix = [&](uint32_t v) {
    h ^= v;
    h *= 16777619u;
  };
  mix(q(a.x));
  mix(q(a.y));
  mix(q(a.z));
  mix(q(b.x));
  mix(q(b.y));
  mix(q(b.z));
  return -static_cast<int>((h & 0x7FFFFFFEu) | 1u);
}

int ResolveProjectedSegmentIndex(void* segEnt, void* emitter) {
  int segIdx = 1;
  if (emitter && entityList &&
      EntField::getServerOffset(emitter, "m_hFirstChild").second !=
          EntField::Type::NONE) {
    void* cur = entityList->LookupEntity(
        SE(emitter)->field<CBaseHandle>("m_hFirstChild"));
    for (int hop = 0; cur && hop < 16; ++hop) {
      if (cur == segEnt) {
        segIdx = hop;
        break;
      }
      if (EntField::getServerOffset(cur, "m_hChildSegment").second ==
          EntField::Type::NONE)
        break;
      cur = entityList->LookupEntity(
          SE(cur)->field<CBaseHandle>("m_hChildSegment"));
    }
  }
  return segIdx < 1 ? 1 : segIdx;
}

int ResolvePortalSource(void* srcPortal, const Vector& startPt) {
  if (srcPortal && server) {
    const char* pcls = server->GetEntityClassName(srcPortal);
    if (pcls && std::strcmp(pcls, "prop_portal") == 0) {
      return SE(srcPortal)->field<bool>("m_bIsPortal2")
                 ? portal2_harness::SOURCE_PORTAL_ORANGE
                 : portal2_harness::SOURCE_PORTAL_BLUE;
    }
  }
  LivePortal blue = ReadPortal(false);
  LivePortal orange = ReadPortal(true);
  float dBlue = blue.active ? (startPt - blue.center).Length() : 1e9f;
  float dOrange = orange.active ? (startPt - orange.center).Length() : 1e9f;
  if (dBlue <= 64.0f && dBlue <= dOrange)
    return portal2_harness::SOURCE_PORTAL_BLUE;
  if (dOrange <= 64.0f) return portal2_harness::SOURCE_PORTAL_ORANGE;
  return portal2_harness::SOURCE_EMITTER;
}

bool BuildBridgeCorners(void* ent, Vector outCorners[4]) {
  auto se = SE(ent);
  Vector start = se->field<Vector>("m_vecStartPoint");
  Vector end = se->field<Vector>("m_vecEndPoint");
  if ((end - start).SquaredLength() < 1.0f) return false;
  float width = se->field<float>("m_flWidth");
  float halfW = (width > 1.0f) ? (width * 0.5f) : 32.0f;
  Vector right, up;
  Math::AngleVectors(se->abs_angles(), nullptr, &right, &up);
  if (right.SquaredLength() < 0.25f) {
    Vector dir = (end - start).Normalize();
    Vector ref = (std::fabs(dir.z) < 0.9f) ? Vector{0, 0, 1} : Vector{1, 0, 0};
    right = dir.Cross(ref).Normalize();
  } else if (up.z < -0.9f) {
    right = -right;
  }
  outCorners[0] = start + right * halfW;
  outCorners[1] = end + right * halfW;
  outCorners[2] = end - right * halfW;
  outCorners[3] = start - right * halfW;
  return true;
}

bool BridgeVisible(const CameraFrustum& cam, void* player, void* ent,
                   const Vector corners[4]) {
  Vector center = (corners[0] + corners[1] + corners[2] + corners[3]) * 0.25f;
  if (PointInFrame(center, cam) && MarkVisible(cam.eye, player, ent, center))
    return true;
  for (int c = 0; c < 4; ++c) {
    Vector d = center - corners[c];
    float len = d.Length();
    Vector pt = (len > 1e-3f)
                    ? corners[c] + d * (std::min(2.0f, len * 0.25f) / len)
                    : corners[c];
    if (PointInFrame(pt, cam) && MarkVisible(cam.eye, player, ent, pt))
      return true;
  }
  return false;
}
}  // namespace

std::vector<LiveFunnelSeg> CollectAndUpdateFunnels() {
  std::vector<LiveFunnelSeg> out;
  if (!server || !entityList || !engine) return out;

  CameraFrustum cam;
  void* player = nullptr;
  bool canTrack = GetLiveCamera(&cam, &player);

  std::unordered_set<int> frameVisible;
  for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
    auto info = entityList->GetEntityInfoByIndex(i);
    if (!info || !info->m_pEntity) continue;
    void* ent = info->m_pEntity;
    const char* cls = server->GetEntityClassName(ent);
    if (!cls || std::strcmp(cls, "projected_tractor_beam_entity") != 0)
      continue;

    auto se = SE(ent);
    Vector origin = se->field<Vector>("m_vecStartPoint");
    Vector endpoint = se->field<Vector>("m_vecEndPoint");
    if ((endpoint - origin).SquaredLength() < 1.0f) continue;

    void* emitter =
        entityList->LookupEntity(se->field<CBaseHandle>("m_hOwnerEntity"));
    int emitterMark = ResolveEntityMark(emitter);

    void* srcPortal =
        entityList->LookupEntity(se->field<CBaseHandle>("m_hSourcePortal"));
    int segment = 0;
    int source = portal2_harness::SOURCE_EMITTER;
    if (srcPortal) {
      segment = ResolveProjectedSegmentIndex(ent, emitter);
      source = ResolvePortalSource(srcPortal, origin);
    }

    float speed = 0.0f;
    if (emitter &&
        EntField::getServerOffset(emitter, "m_flLinearForce").second !=
            EntField::Type::NONE) {
      speed = SE(emitter)->field<float>("m_flLinearForce");
    }
    if (std::fabs(speed) < 1e-3f) {
      void* trig = entityList->LookupEntity(
          se->field<CBaseHandle>("m_hTractorBeamTrigger"));
      if (trig) {
        auto tse = SE(trig);
        float mag = std::fabs(tse->field<float>("m_linearForce"));
        speed = tse->field<bool>("m_bReversed") ? -mag : mag;
      }
    }

    int key = FieldSeenKey(emitterMark, segment, origin, endpoint);
    bool vis = false;
    if (canTrack) {
      Vector mid = (origin + endpoint) * 0.5f;
      void* skipEnt = (segment == 0) ? emitter : nullptr;
      vis = BeamPointsVisible(cam, player, skipEnt, origin, mid, endpoint);
      if (vis) frameVisible.insert(key);
    }

    out.push_back({emitterMark, segment, source, key, origin, endpoint, speed,
                   vis, false});
  }

  std::sort(out.begin(), out.end(),
            [](const LiveFunnelSeg& a, const LiveFunnelSeg& b) {
              if (a.emitterMark != b.emitterMark)
                return a.emitterMark < b.emitterMark;
              if (a.segment != b.segment) return a.segment < b.segment;
              return a.seenKey < b.seenKey;
            });

  {
    std::lock_guard<std::mutex> lock(g_seenMutex);
    if (canTrack) {
      g_visibleFunnels = std::move(frameVisible);
      g_seenFunnels.insert(g_visibleFunnels.begin(), g_visibleFunnels.end());
    }
    for (auto& seg : out) {
      if (!canTrack) seg.visible = g_visibleFunnels.count(seg.seenKey) > 0;
      seg.seen = g_seenFunnels.count(seg.seenKey) > 0;
    }
  }
  return out;
}

std::vector<LiveBridgeSeg> CollectAndUpdateBridges() {
  std::vector<LiveBridgeSeg> out;
  if (!server || !entityList || !engine) return out;

  CameraFrustum cam;
  void* player = nullptr;
  bool canTrack = GetLiveCamera(&cam, &player);

  std::unordered_set<int> frameVisible;
  for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
    auto info = entityList->GetEntityInfoByIndex(i);
    if (!info || !info->m_pEntity) continue;
    void* ent = info->m_pEntity;
    const char* cls = server->GetEntityClassName(ent);
    if (!cls || std::strcmp(cls, "projected_wall_entity") != 0) continue;

    LiveBridgeSeg seg;
    if (!BuildBridgeCorners(ent, seg.corners)) continue;

    auto se = SE(ent);
    void* emitter =
        entityList->LookupEntity(se->field<CBaseHandle>("m_hOwnerEntity"));
    seg.emitterMark = ResolveEntityMark(emitter);

    void* srcPortal =
        entityList->LookupEntity(se->field<CBaseHandle>("m_hSourcePortal"));
    seg.segment = 0;
    seg.source = portal2_harness::SOURCE_EMITTER;
    if (srcPortal) {
      seg.segment = ResolveProjectedSegmentIndex(ent, emitter);
      seg.source = ResolvePortalSource(srcPortal,
                                       se->field<Vector>("m_vecStartPoint"));
    }

    seg.seenKey =
        FieldSeenKey(seg.emitterMark, seg.segment, seg.corners[0], seg.corners[2]);
    if (canTrack) {
      seg.visible = BridgeVisible(cam, player, ent, seg.corners);
      if (seg.visible) frameVisible.insert(seg.seenKey);
    }

    out.push_back(seg);
  }

  std::sort(out.begin(), out.end(),
            [](const LiveBridgeSeg& a, const LiveBridgeSeg& b) {
              if (a.emitterMark != b.emitterMark)
                return a.emitterMark < b.emitterMark;
              if (a.segment != b.segment) return a.segment < b.segment;
              return a.seenKey < b.seenKey;
            });

  {
    std::lock_guard<std::mutex> lock(g_seenMutex);
    if (canTrack) {
      g_visibleBridges = std::move(frameVisible);
      g_seenBridges.insert(g_visibleBridges.begin(), g_visibleBridges.end());
    }
    for (auto& seg : out) {
      if (!canTrack) seg.visible = g_visibleBridges.count(seg.seenKey) > 0;
      seg.seen = g_seenBridges.count(seg.seenKey) > 0;
    }
  }
  return out;
}

bool IsBeamSegmentVisible(const Vector& origin, const Vector& mid,
                          const Vector& endpoint, void* emitter) {
  CameraFrustum cam;
  void* player = nullptr;
  if (!GetLiveCamera(&cam, &player)) return false;
  return BeamPointsVisible(cam, player, emitter, origin, mid, endpoint);
}

static void UpdateVisibilityAndMaybeDraw(bool drawOverlay) {
  // Rebuild marks every frame so EntityState.mark telemetry stays correct even
  // when the visual overlay is off; only the drawing below is cvar-gated.
  markTable.RebuildFromWorld();

  if (!server || !entityList || !engine) return;

  CameraFrustum cam;
  void* player = nullptr;
  bool canTrack = GetLiveCamera(&cam, &player);
  bool los = sar_harness_annotate_los.GetBool();
  bool doCull = los && canTrack;

  std::unordered_set<int> frameVisibleMarks;
  std::unordered_set<int> frameVisiblePanels;
  std::unordered_set<int> frameVisibleBeams;

  for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
    auto info = entityList->GetEntityInfoByIndex(i);
    if (!info || !info->m_pEntity) continue;

    auto ent = info->m_pEntity;
    const char* className = server->GetEntityClassName(ent);
    if (!className || !IsHarnessMarkedEntity(ent, className)) continue;

    // An unmarked entity (dropper-held, or waiting out the inherit grace)
    // draws nothing -- it is not an affordance.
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

    // A deactivated fizzler has no kill field -- skip its box/number so it does
    // not read as an active hazard. The mark stays assigned (stable number when
    // it powers back on); the percept still lists it with active=false.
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
    OverlayRender::addText(anchor, std::to_string(mark), kMarkHeight,
                           /*visibility_scale*/ true, /*no_depth*/ false,
                           OverlayRender::TextAlign::BOTTOM, color,
                           /*bg_col*/ {0, 0, 0, 200}, /*clamp_to_screen*/ true,
                           /*alts*/ alts);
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
                           kMarkHeight, /*visibility_scale*/ true,
                           /*no_depth*/ false, OverlayRender::TextAlign::CENTER,
                           {210, 210, 210}, /*bg_col*/ {0, 0, 0, 200},
                           /*clamp_to_screen*/ true, /*alts*/ {});
  }

  if (canTrack) {
    std::lock_guard<std::mutex> lock(g_seenMutex);
    g_visibleMarks = std::move(frameVisibleMarks);
    g_seenMarks.insert(g_visibleMarks.begin(), g_visibleMarks.end());
    g_visiblePanels = std::move(frameVisiblePanels);
    g_seenPanels.insert(g_visiblePanels.begin(), g_visiblePanels.end());
    g_visibleBeams = std::move(frameVisibleBeams);
    g_seenBeams.insert(g_visibleBeams.begin(), g_visibleBeams.end());
  }

  CollectAndUpdateFunnels();
  CollectAndUpdateBridges();

  if (!drawOverlay) return;

  // The placed portal pair, referenced by color (Pb/Po), never a generic mark.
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
    OverlayRender::addText(lp.center, orange ? "Po" : "Pb", kMarkHeight,
                           /*visibility_scale*/ true, /*no_depth*/ false,
                           OverlayRender::TextAlign::CENTER, color,
                           /*bg_col*/ {0, 0, 0, 200}, /*clamp_to_screen*/ true,
                           /*alts*/ {});
  }
}

void UpdateHarnessVisibility() { UpdateVisibilityAndMaybeDraw(false); }

ON_EVENT(RENDER) {
  UpdateVisibilityAndMaybeDraw(sar_harness_annotate.GetBool());
}

namespace SeenTracker {
void Clear() {
  std::lock_guard<std::mutex> lock(g_seenMutex);
  g_visibleMarks.clear();
  g_seenMarks.clear();
  g_visiblePanels.clear();
  g_seenPanels.clear();
  g_visibleBeams.clear();
  g_seenBeams.clear();
  g_visibleFunnels.clear();
  g_seenFunnels.clear();
  g_visibleBridges.clear();
  g_seenBridges.clear();
}

void Serialize(portal2_harness::SeenState* out) {
  if (!out) return;
  out->Clear();
  std::vector<int> marks, panels, beams, funnels, bridges;
  {
    std::lock_guard<std::mutex> lock(g_seenMutex);
    marks.assign(g_seenMarks.begin(), g_seenMarks.end());
    panels.assign(g_seenPanels.begin(), g_seenPanels.end());
    beams.assign(g_seenBeams.begin(), g_seenBeams.end());
    funnels.assign(g_seenFunnels.begin(), g_seenFunnels.end());
    bridges.assign(g_seenBridges.begin(), g_seenBridges.end());
  }
  std::sort(marks.begin(), marks.end());
  std::sort(panels.begin(), panels.end());
  std::sort(beams.begin(), beams.end());
  std::sort(funnels.begin(), funnels.end());
  std::sort(bridges.begin(), bridges.end());
  for (int m : marks) out->add_seen_entity_marks(m);
  for (int p : panels) out->add_seen_panel_ids(p);
  for (int b : beams) out->add_seen_beam_emitters(b);
  for (int f : funnels) out->add_seen_funnels(f);
  for (int br : bridges) out->add_seen_bridges(br);
}

void Restore(const portal2_harness::SeenState& in) {
  std::lock_guard<std::mutex> lock(g_seenMutex);
  g_visibleMarks.clear();
  g_seenMarks.clear();
  g_visiblePanels.clear();
  g_seenPanels.clear();
  g_visibleBeams.clear();
  g_seenBeams.clear();
  g_visibleFunnels.clear();
  g_seenFunnels.clear();
  g_visibleBridges.clear();
  g_seenBridges.clear();
  for (int m : in.seen_entity_marks()) g_seenMarks.insert(m);
  for (int p : in.seen_panel_ids()) g_seenPanels.insert(p);
  for (int b : in.seen_beam_emitters()) g_seenBeams.insert(b);
  for (int f : in.seen_funnels()) g_seenFunnels.insert(f);
  for (int br : in.seen_bridges()) g_seenBridges.insert(br);
}

bool IsEntityVisible(int mark) {
  std::lock_guard<std::mutex> lock(g_seenMutex);
  return g_visibleMarks.count(mark) > 0;
}

bool IsEntitySeen(int mark) {
  std::lock_guard<std::mutex> lock(g_seenMutex);
  return g_seenMarks.count(mark) > 0;
}

bool IsPanelVisible(int panel_id) {
  std::lock_guard<std::mutex> lock(g_seenMutex);
  return g_visiblePanels.count(panel_id) > 0;
}

bool IsPanelSeen(int panel_id) {
  std::lock_guard<std::mutex> lock(g_seenMutex);
  return g_seenPanels.count(panel_id) > 0;
}

bool IsBeamVisible(int emitter_mark) {
  std::lock_guard<std::mutex> lock(g_seenMutex);
  return g_visibleBeams.count(emitter_mark) > 0;
}

bool IsBeamSeen(int emitter_mark) {
  std::lock_guard<std::mutex> lock(g_seenMutex);
  return g_seenBeams.count(emitter_mark) > 0;
}

void MarkBeamVisibility(int emitter_mark, bool visible) {
  std::lock_guard<std::mutex> lock(g_seenMutex);
  if (visible) {
    g_visibleBeams.insert(emitter_mark);
    g_seenBeams.insert(emitter_mark);
  } else {
    g_visibleBeams.erase(emitter_mark);
  }
}
}  // namespace SeenTracker
