#include "SeenTracker.hpp"

#include <algorithm>
#include <cmath>
#include <mutex>
#include <utility>
#include <vector>

#include "Entity.hpp"
#include "LaserGeometry.hpp"
#include "Modules/Engine.hpp"
#include "Modules/Server.hpp"
#include "Utils/Math.hpp"
#include "Utils/SDK/Trace.hpp"
#include "harness.pb.h"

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

void CommitFieldSets(bool canTrack, std::unordered_set<int> frameVisible,
                     std::unordered_set<int>& visSet,
                     std::unordered_set<int>& seenSet,
                     std::unordered_set<int>* outVisible,
                     std::unordered_set<int>* outSeen) {
  std::lock_guard<std::mutex> lock(g_seenMutex);
  if (canTrack) {
    visSet = std::move(frameVisible);
    seenSet.insert(visSet.begin(), visSet.end());
  }
  if (outVisible) *outVisible = visSet;
  if (outSeen) *outSeen = seenSet;
}
}  // namespace

bool MarkVisible(const Vector& eye, void* player, void* ent,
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

bool EntityVisible(const Vector& eye, void* player, void* ent,
                   const Vector& origin, const Vector& mins, const Vector& maxs,
                   const QAngle& angles) {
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

bool GetLiveCamera(CameraFrustum* out, void** outPlayer) {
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

bool PointInFrame(const Vector& p, const CameraFrustum& cam) {
  Vector d = p - cam.eye;
  float depth = d.Dot(cam.fwd);
  if (depth <= 1.0f) return false;
  return std::fabs(d.Dot(cam.right)) <= depth * cam.tanHalfH &&
         std::fabs(d.Dot(cam.up)) <= depth * cam.tanHalfV;
}

bool InFrame(const Vector& origin, const Vector& mins, const Vector& maxs,
             const QAngle& angles, const CameraFrustum& cam) {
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

bool PanelVisible(const CameraFrustum& cam, void* player,
                  const PanelDesc& panel, Vector* outVisPt) {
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

bool BeamPointsVisible(const CameraFrustum& cam, void* player, void* emitter,
                       const Vector& origin, const Vector& mid,
                       const Vector& endpoint) {
  const Vector pts[3] = {origin, mid, endpoint};
  for (const Vector& p : pts) {
    if (PointInFrame(p, cam) && MarkVisible(cam.eye, player, emitter, p)) {
      return true;
    }
  }
  return false;
}

bool IsBeamSegmentVisible(const Vector& origin, const Vector& mid,
                          const Vector& endpoint, void* emitter) {
  CameraFrustum cam;
  void* player = nullptr;
  if (!GetLiveCamera(&cam, &player)) return false;
  return BeamPointsVisible(cam, player, emitter, origin, mid, endpoint);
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

void CommitFrameVisibility(std::unordered_set<int> marks,
                           std::unordered_set<int> panels,
                           std::unordered_set<int> beams) {
  std::lock_guard<std::mutex> lock(g_seenMutex);
  g_visibleMarks = std::move(marks);
  g_seenMarks.insert(g_visibleMarks.begin(), g_visibleMarks.end());
  g_visiblePanels = std::move(panels);
  g_seenPanels.insert(g_visiblePanels.begin(), g_visiblePanels.end());
  g_visibleBeams = std::move(beams);
  g_seenBeams.insert(g_visibleBeams.begin(), g_visibleBeams.end());
}

void CommitFunnelVisibility(bool canTrack, std::unordered_set<int> frameVisible,
                            std::unordered_set<int>* outVisible,
                            std::unordered_set<int>* outSeen) {
  CommitFieldSets(canTrack, std::move(frameVisible), g_visibleFunnels,
                  g_seenFunnels, outVisible, outSeen);
}

void CommitBridgeVisibility(bool canTrack, std::unordered_set<int> frameVisible,
                            std::unordered_set<int>* outVisible,
                            std::unordered_set<int>* outSeen) {
  CommitFieldSets(canTrack, std::move(frameVisible), g_visibleBridges,
                  g_seenBridges, outVisible, outSeen);
}
}  // namespace SeenTracker
