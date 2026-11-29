#include "PuzzleAnnotate.hpp"

#include <cstring>
#include <string>
#include <unordered_map>
#include <vector>

#include "Entity.hpp"
#include "Event.hpp"
#include "Features/Camera.hpp"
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
    // Not matchable by classname alone, so omitted: folding panels/stairs
    // (func_brush keyed by targetname) and gels/light bridges (paint surfaces).
};

// Whether this class is annotated/marked; MarkTable consults this too so the
// marked set matches the annotated set.
bool IsHarnessMarkedClass(const char* className) {
  return className && kClassColors.find(className) != kClassColors.end();
}

// Mark gate: class membership, minus two carve-outs. Portals are referenced by
// color (the blue_portal / orange_portal percept slots + a dedicated overlay),
// never a generic integer mark, so they stay out of the mark table entirely.
// Transient laser re-emit segments ghost at (0,0,0) with an identity transform;
// a real emitter always has a true origin.
bool IsHarnessMarkedEntity(void* ent, const char* className) {
  if (!IsHarnessMarkedClass(className)) return false;
  if (!std::strcmp(className, "prop_portal")) return false;
  if (!std::strcmp(className, "env_portal_laser")) {
    Vector o = SE(ent)->abs_origin();
    if (o.x == 0.0f && o.y == 0.0f && o.z == 0.0f) return false;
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
  if (MarkVisible(eye, player, ent, origin)) return true;
  auto rot = Math::AngleMatrix(angles);
  for (int i = 0; i < 8; ++i) {
    Vector corner{(i & 1) ? maxs.x : mins.x, (i & 2) ? maxs.y : mins.y,
                  (i & 4) ? maxs.z : mins.z};
    if (MarkVisible(eye, player, ent, origin + rot * corner)) return true;
  }
  return false;
}

// True if any box sample point projects onto the screen, i.e. the entity is at
// least partly in frame; gates the label clamp so off-screen entities' numbers
// aren't dragged onto a screen edge.
static bool InFrame(const Vector& origin, const Vector& mins,
                    const Vector& maxs, const QAngle& angles) {
  int sw = 0, sh = 0;
  engine->GetScreenSize(nullptr, sw, sh);
  if (sw <= 0 || sh <= 0) return true;
  auto rot = Math::AngleMatrix(angles);
  for (int i = 0; i <= 8; ++i) {
    Vector p = origin;
    if (i < 8) {
      Vector c{(i & 1) ? maxs.x : mins.x, (i & 2) ? maxs.y : mins.y,
               (i & 4) ? maxs.z : mins.z};
      p = origin + rot * c;
    }
    Vector s;
    if (engine->PointToScreen(p, s) != 0) continue;  // behind the camera
    if (s.x >= 0 && s.x < sw && s.y >= 0 && s.y < sh) return true;
  }
  return false;
}

// Box + label every entity whose classname is in kClassColors, colored by
// class, by walking the server entity list directly.
ON_EVENT(RENDER) {
  // Rebuild marks every frame so EntityState.mark telemetry stays correct even
  // when the visual overlay is off; only the drawing below is cvar-gated.
  markTable.RebuildFromWorld();

  if (!sar_harness_annotate.GetBool()) return;
  if (!server || !entityList) return;

  // Eye + camera-right, used for the LOS cull and for placing left/right label
  // candidates beside the box.
  Vector eye;
  QAngle eyeAng;
  bool haveEye = camera && camera->GetEyePos<false>(GET_SLOT(), eye, eyeAng);
  Vector camRight{1, 0, 0};
  if (haveEye) Math::AngleVectors(eyeAng, nullptr, &camRight, nullptr);
  // Skip the player in each trace: the eye sits inside its hull and would
  // otherwise self-occlude at the ray start.
  bool los = sar_harness_annotate_los.GetBool();
  void* player = los ? server->GetPlayer(GET_SLOT() + 1) : nullptr;
  bool doCull = los && player && haveEye;

  for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
    auto info = entityList->GetEntityInfoByIndex(i);
    if (!info || !info->m_pEntity) continue;

    auto ent = info->m_pEntity;
    const char* className = server->GetEntityClassName(ent);
    if (!className || !IsHarnessMarkedEntity(ent, className)) continue;
    auto colorIt = kClassColors.find(className);  // gate above guarantees a hit

    // An unmarked entity (dropper-held, or waiting out the inherit grace)
    // draws nothing -- it is not an affordance.
    int mark =
        markTable.GetMark(i, static_cast<uint16_t>(info->m_SerialNumber));
    if (!mark) continue;

    auto se = SE(ent);

    // A deactivated fizzler has no kill field -- skip its box/number so it does
    // not read as an active hazard. The mark stays assigned (stable number when
    // it powers back on); the percept still lists it with active=false.
    if (!strcmp(className, "trigger_portal_cleanser") &&
        se->field<bool>("m_bDisabled"))
      continue;

    Color color = colorIt->second;

    Vector origin = se->abs_origin();
    Vector mins = se->collision().OBBMins();
    Vector maxs = se->collision().OBBMaxs();
    QAngle angles = se->abs_angles();
    Vector anchor = origin + Vector{0, 0, maxs.z};

    // Box is always drawn and depth-tested, so it occludes against world
    // geometry naturally.
    OverlayRender::addBoxMesh(
        origin, mins, maxs, angles,
        RenderCallback::constant({color.r, color.g, color.b, 5}),
        RenderCallback::constant(color));

    // Skip the number for an off-frame entity (else the clamp drags its label
    // onto a screen edge).
    if (!InFrame(origin, mins, maxs, angles)) continue;

    // The number draws on top via clamp_to_screen, so cull it when the entity
    // is occluded; otherwise marks behind walls float through.
    if (doCull && !EntityVisible(eye, player, ent, origin, mins, maxs, angles))
      continue;

    // Mark label above the box. clamp_to_screen keeps the number in the
    // viewport and on top of geometry.
    // Declutter alternates: box bottom, then either side along the camera-right
    // axis, so a crowded label can move sideways instead of only stacking.
    std::vector<Vector> alts = {origin + Vector{0, 0, mins.z}};
    if (haveEye) {
      auto habs = [](float v) { return v < 0 ? -v : v; };
      float ex = habs(mins.x) > habs(maxs.x) ? habs(mins.x) : habs(maxs.x);
      float ey = habs(mins.y) > habs(maxs.y) ? habs(mins.y) : habs(maxs.y);
      float radius = (ex > ey ? ex : ey) + 6.0f;
      alts.push_back(origin + camRight * radius);
      alts.push_back(origin - camRight * radius);
    }
    OverlayRender::addText(anchor, std::to_string(mark), kMarkHeight,
                           /*visibility_scale*/ true, /*no_depth*/ false,
                           OverlayRender::TextAlign::BOTTOM, color,
                           /*bg_col*/ {0, 0, 0, 200}, /*clamp_to_screen*/ true,
                           /*alts*/ alts);
  }

  for (const auto& panel : surfaceMarkTable.Panels()) {
    Vector anchor = panel.center + panel.planeNormal * 2.0f;
    if (doCull && !MarkVisible(eye, player, nullptr, anchor)) continue;
    int sw = 0, sh = 0;
    engine->GetScreenSize(nullptr, sw, sh);
    Vector s;
    if (sw > 0 && sh > 0 &&
        (engine->PointToScreen(anchor, s) != 0 || s.x < 0 || s.x >= sw ||
         s.y < 0 || s.y >= sh))
      continue;
    OverlayRender::addText(anchor, "S" + std::to_string(panel.mark),
                           kMarkHeight, /*visibility_scale*/ true,
                           /*no_depth*/ false, OverlayRender::TextAlign::CENTER,
                           {210, 210, 210}, /*bg_col*/ {0, 0, 0, 200},
                           /*clamp_to_screen*/ true, /*alts*/ {});
  }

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
    if (doCull && !MarkVisible(eye, player, lp.ent, lp.center)) continue;
    OverlayRender::addText(lp.center, orange ? "Po" : "Pb", kMarkHeight,
                           /*visibility_scale*/ true, /*no_depth*/ false,
                           OverlayRender::TextAlign::CENTER, color,
                           /*bg_col*/ {0, 0, 0, 200}, /*clamp_to_screen*/ true,
                           /*alts*/ {});
  }
}

namespace SeenTracker {
void Clear() {}
void Serialize(portal2_harness::SeenState*) {}
void Restore(const portal2_harness::SeenState&) {}
bool IsEntityVisible(int) { return false; }
bool IsEntitySeen(int) { return false; }
bool IsPanelVisible(int) { return false; }
bool IsPanelSeen(int) { return false; }
bool IsBeamVisible(int) { return false; }
bool IsBeamSeen(int) { return false; }
void MarkBeamVisibility(int, bool) {}
}  // namespace SeenTracker
