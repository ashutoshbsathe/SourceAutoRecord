#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <unordered_set>
#include <utility>
#include <vector>

#include "Entity.hpp"
#include "Features/EntityList.hpp"
#include "MarkTable.hpp"
#include "Modules/Engine.hpp"
#include "Modules/Server.hpp"
#include "Offsets.hpp"
#include "PortalRead.hpp"
#include "PuzzleAnnotate.hpp"
#include "SeenTracker.hpp"
#include "Utils/Math.hpp"
#include "harness.pb.h"

namespace {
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

  std::unordered_set<int> curVis, curSeen;
  SeenTracker::CommitFunnelVisibility(canTrack, std::move(frameVisible),
                                      &curVis, &curSeen);
  for (auto& seg : out) {
    if (!canTrack) seg.visible = curVis.count(seg.seenKey) > 0;
    seg.seen = curSeen.count(seg.seenKey) > 0;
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
      seg.source =
          ResolvePortalSource(srcPortal, se->field<Vector>("m_vecStartPoint"));
    }

    seg.seenKey = FieldSeenKey(seg.emitterMark, seg.segment, seg.corners[0],
                               seg.corners[2]);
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

  std::unordered_set<int> curVis, curSeen;
  SeenTracker::CommitBridgeVisibility(canTrack, std::move(frameVisible),
                                      &curVis, &curSeen);
  for (auto& seg : out) {
    if (!canTrack) seg.visible = curVis.count(seg.seenKey) > 0;
    seg.seen = curSeen.count(seg.seenKey) > 0;
  }
  return out;
}
