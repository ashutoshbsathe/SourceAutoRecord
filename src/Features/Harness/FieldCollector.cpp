#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include "Entity.hpp"
#include "Features/EntityList.hpp"
#include "LaserGeometry.hpp"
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

void* ReadEntityField(void* ent, const char* fieldName,
                      const std::vector<void*>& validPtrs) {
  if (!ent || !entityList) return nullptr;
  auto off = EntField::getServerOffset(ent, fieldName);
  if (off.second == EntField::Type::HANDLE ||
      off.second == EntField::Type::ANY_INT) {
    CBaseHandle h = *reinterpret_cast<CBaseHandle*>(
        reinterpret_cast<uintptr_t>(ent) + off.first);
    return h ? entityList->LookupEntity(h) : nullptr;
  }
  if (off.second == EntField::Type::POINTER) {
    void* ptr = *reinterpret_cast<void**>(
        reinterpret_cast<uintptr_t>(ent) + off.first);
    if (!ptr) return nullptr;
    for (void* v : validPtrs) {
      if (v == ptr) return ptr;
    }
  }
  return nullptr;
}

bool ReadBoolField(void* ent, const char* fieldName, bool defVal = false) {
  if (!ent) return defVal;
  auto off = EntField::getServerOffset(ent, fieldName);
  if (off.second == EntField::Type::BOOL ||
      off.second == EntField::Type::ANY_INT) {
    return *reinterpret_cast<bool*>(reinterpret_cast<uintptr_t>(ent) +
                                    off.first);
  }
  return defVal;
}

bool ReadVecField(void* ent, const char* fieldName, Vector* out) {
  if (!ent || !out) return false;
  auto off = EntField::getServerOffset(ent, fieldName);
  if (off.second == EntField::Type::VECTOR ||
      off.second == EntField::Type::ARRAY) {
    *out = *reinterpret_cast<Vector*>(reinterpret_cast<uintptr_t>(ent) +
                                      off.first);
    return true;
  }
  return false;
}

bool RayIntersectsPortalMouth(const LivePortal& lp, const Vector& origin,
                              const Vector& dir, float maxDist, float* outT) {
  if (!lp.active || !lp.linked || !lp.hasMatrix || !lp.ent) return false;
  float denom = dir.Dot(lp.normal);
  if (denom >= -1e-4f) return false;
  float t = (lp.center - origin).Dot(lp.normal) / denom;
  if (t <= 0.25f || t >= maxDist - 0.25f) return false;
  Vector rel = (origin + dir * t) - lp.center;
  Vector right, up;
  Math::AngleVectors(SE(lp.ent)->abs_angles(), nullptr, &right, &up);
  float u = rel.Dot(right) / 33.0f;
  float v = rel.Dot(up) / 57.0f;
  if (u * u + v * v > 1.0f) return false;
  *outT = t;
  return true;
}

struct UnfoldedSeg {
  int source;
  Vector origin;
  Vector dir;
  Vector endpoint;
  void* skipEnt;
};

// Portal 2's CPortalLaser traces across linked portals via UTIL_Portal_TraceRay
// and stores one unfolded virtual endpoint past the entry portal plane. Split
// it across portal mouths into true world-space segments.
std::vector<UnfoldedSeg> UnfoldLaserAcrossPortals(
    const Vector& origin, const Vector& endpoint, int initSource,
    void* initSkipEnt, const LivePortal& blue, const LivePortal& orange) {
  std::vector<UnfoldedSeg> segs;
  Vector diff = endpoint - origin;
  float remLen = diff.Length();
  if (remLen < 1.0f) return segs;
  Vector curStart = origin;
  Vector curDir = diff * (1.0f / remLen);
  int curSource = initSource;
  void* curSkip = initSkipEnt;

  for (int hop = 0; hop < 8 && remLen >= 1.0f; ++hop) {
    const LivePortal* hitPortal = nullptr;
    float hitT = remLen;
    float tBlue = 0.0f;
    if (RayIntersectsPortalMouth(blue, curStart, curDir, remLen, &tBlue) &&
        tBlue < hitT) {
      hitT = tBlue;
      hitPortal = &blue;
    }
    float tOrange = 0.0f;
    if (RayIntersectsPortalMouth(orange, curStart, curDir, remLen, &tOrange) &&
        tOrange < hitT) {
      hitT = tOrange;
      hitPortal = &orange;
    }
    if (!hitPortal) {
      segs.push_back(
          {curSource, curStart, curDir, curStart + curDir * remLen, curSkip});
      remLen = 0.0f;
      break;
    }
    Vector segEnd = curStart + curDir * hitT;
    segs.push_back({curSource, curStart, curDir, segEnd, curSkip});
    VMatrix mat{};
    std::memcpy(mat.m, hitPortal->matrixToLinked, sizeof(mat.m));
    Vector nextDir = mat.VectorTransform(curDir);
    float dirLen = nextDir.Length();
    if (dirLen < 1e-4f) {
      remLen = 0.0f;
      break;
    }
    curStart = mat.PointTransform(segEnd);
    curDir = nextDir * (1.0f / dirLen);
    remLen -= hitT;
    curSource = (hitPortal == &blue) ? portal2_harness::SOURCE_PORTAL_ORANGE
                                     : portal2_harness::SOURCE_PORTAL_BLUE;
    curSkip = nullptr;
  }
  if (remLen >= 1.0f) {
    segs.push_back(
        {curSource, curStart, curDir, curStart + curDir * remLen, curSkip});
  }
  return segs;
}
}  // namespace

std::vector<LiveBeamSeg> CollectAndUpdateBeams() {
  std::vector<LiveBeamSeg> out;
  if (!server || !entityList || !engine) return out;

  CameraFrustum cam;
  void* player = nullptr;
  bool canTrack = GetLiveCamera(&cam, &player);

  std::vector<void*> laserEnts;
  for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
    auto info = entityList->GetEntityInfoByIndex(i);
    if (!info || !info->m_pEntity) continue;
    const char* cls = server->GetEntityClassName(info->m_pEntity);
    if (cls && std::strcmp(cls, "env_portal_laser") == 0) {
      laserEnts.push_back(info->m_pEntity);
    }
  }
  if (laserEnts.empty()) {
    std::unordered_set<int> curVis, curSeen;
    SeenTracker::CommitBeamVisibility(canTrack, {}, &curVis, &curSeen);
    return out;
  }

  LivePortal blue = ReadPortal(false);
  LivePortal orange = ReadPortal(true);

  struct RawLaser {
    void* ent = nullptr;
    void* parent = nullptr;
    void* child = nullptr;
    void* reflector = nullptr;
    bool fromCube = false;
    int ownMark = 0;
    int depth = 0;
    int emitterMark = 0;
    void* parentInChain = nullptr;
    std::vector<UnfoldedSeg> segs;
  };

  std::vector<RawLaser> raw;
  raw.reserve(laserEnts.size());
  std::unordered_set<void*> activeLasers;

  for (void* ent : laserEnts) {
    if (!ReadBoolField(ent, "m_bLaserOn", false)) continue;

    RawLaser r;
    r.ent = ent;
    r.parent = ReadEntityField(ent, "m_pParentLaser", laserEnts);
    r.child = ReadEntityField(ent, "m_pChildLaser", laserEnts);
    r.reflector = ReadEntityField(ent, "m_hReflector", {});
    r.fromCube = ReadBoolField(ent, "m_bFromReflectedCube", false);
    r.ownMark = ResolveEntityMark(ent);

    Vector startPt{0, 0, 0}, endPt{0, 0, 0};
    bool hasStart = ReadVecField(ent, "m_vStartPoint", &startPt);
    bool hasEnd = ReadVecField(ent, "m_vEndPoint", &endPt);
    Vector absOrig = SE(ent)->abs_origin();
    bool isRoot = (r.ownMark > 0 && !r.parent && !r.fromCube && !r.reflector);

    Vector origin{0, 0, 0}, endpoint{0, 0, 0};
    if (hasStart && hasEnd && startPt.SquaredLength() > 1e-3f &&
        endPt.SquaredLength() > 1e-3f &&
        (endPt - startPt).SquaredLength() >= 1.0f) {
      origin = startPt;
      endpoint = endPt;
    } else if (isRoot) {
      if (hasEnd && absOrig.SquaredLength() > 1e-3f &&
          endPt.SquaredLength() > 1e-3f &&
          (endPt - absOrig).SquaredLength() >= 1.0f) {
        origin = absOrig;
        endpoint = endPt;
      } else {
        Vector fwd{1, 0, 0};
        float len = 0.0f;
        ComputeBeamSegment(ent, &origin, &fwd, &endpoint, &len);
      }
    } else if (r.reflector && hasEnd && endPt.SquaredLength() > 1e-3f) {
      origin = SE(r.reflector)->abs_origin();
      endpoint = endPt;
    } else {
      continue;
    }

    int initSource = isRoot ? portal2_harness::SOURCE_EMITTER
                            : ((r.fromCube || r.reflector)
                                   ? portal2_harness::SOURCE_CUBE
                                   : ResolvePortalSource(nullptr, origin));
    void* initSkip = isRoot ? r.ent : r.reflector;
    r.segs = UnfoldLaserAcrossPortals(origin, endpoint, initSource, initSkip,
                                      blue, orange);
    if (r.segs.empty()) continue;
    activeLasers.insert(ent);
    raw.push_back(std::move(r));
  }

  std::unordered_map<void*, void*> parentOf;
  for (const auto& r : raw) {
    if (r.parent && activeLasers.count(r.parent)) parentOf[r.ent] = r.parent;
    if (r.child && activeLasers.count(r.child))
      parentOf.emplace(r.child, r.ent);
  }

  // Fallback geometric linking using folded world-space endpoints if engine
  // parent/child pointers are unset on a cube-reflected child laser.
  for (const auto& r : raw) {
    if (parentOf.count(r.ent) || !r.reflector) continue;
    if (r.ownMark > 0 && !r.fromCube) continue;
    Vector reflPos = SE(r.reflector)->abs_origin();
    void* bestParent = nullptr;
    float bestDist = 48.0f;
    for (const auto& cand : raw) {
      if (cand.ent == r.ent || cand.segs.empty()) continue;
      float d = (cand.segs.back().endpoint - reflPos).Length();
      if (d <= bestDist) {
        bestDist = d;
        bestParent = cand.ent;
      }
    }
    if (bestParent) parentOf[r.ent] = bestParent;
  }

  std::vector<RawLaser*> ordered;
  ordered.reserve(raw.size());
  for (auto& r : raw) {
    void* root = r.ent;
    int depth = 0;
    bool validChain = true;
    std::vector<void*> visited{root};
    auto pit = parentOf.find(r.ent);
    r.parentInChain = (pit != parentOf.end()) ? pit->second : nullptr;
    while (depth < 16) {
      auto it = parentOf.find(root);
      if (it == parentOf.end() || !it->second) break;
      void* next = it->second;
      if (!activeLasers.count(next) ||
          std::find(visited.begin(), visited.end(), next) != visited.end()) {
        validChain = false;
        break;
      }
      root = next;
      visited.push_back(root);
      ++depth;
    }
    if (parentOf.count(root)) validChain = false;
    if (!validChain) continue;
    r.emitterMark = ResolveEntityMark(root);
    if (r.emitterMark <= 0) continue;
    r.depth = depth;
    ordered.push_back(&r);
  }

  std::sort(ordered.begin(), ordered.end(),
            [](const RawLaser* a, const RawLaser* b) {
              if (a->depth != b->depth) return a->depth < b->depth;
              return a->emitterMark < b->emitterMark;
            });

  std::unordered_map<void*, int> nextSegAfter;
  std::unordered_set<int> frameVisible;
  for (const RawLaser* r : ordered) {
    int segIdx = 0;
    if (r->parentInChain) {
      auto it = nextSegAfter.find(r->parentInChain);
      segIdx = (it != nextSegAfter.end()) ? it->second : r->depth;
    }
    for (const auto& s : r->segs) {
      int seenKey = FieldSeenKey(r->emitterMark, segIdx, s.origin, s.endpoint);
      bool vis = false;
      if (canTrack) {
        Vector mid = (s.origin + s.endpoint) * 0.5f;
        float segLen = (s.endpoint - s.origin).Length();
        Vector visStart =
            s.skipEnt ? s.origin
                      : (s.origin + s.dir * std::min(2.0f, segLen * 0.25f));
        vis = BeamPointsVisible(cam, player, s.skipEnt, visStart, mid,
                                s.endpoint);
        if (vis) frameVisible.insert(seenKey);
      }
      out.push_back({r->emitterMark, segIdx, s.source, seenKey, s.origin, s.dir,
                     s.endpoint, vis, false});
      ++segIdx;
    }
    nextSegAfter[r->ent] = segIdx;
  }

  std::sort(out.begin(), out.end(),
            [](const LiveBeamSeg& a, const LiveBeamSeg& b) {
              if (a.emitterMark != b.emitterMark)
                return a.emitterMark < b.emitterMark;
              if (a.segment != b.segment) return a.segment < b.segment;
              return a.seenKey < b.seenKey;
            });

  std::unordered_set<int> curVis, curSeen;
  SeenTracker::CommitBeamVisibility(canTrack, std::move(frameVisible), &curVis,
                                    &curSeen);
  for (auto& seg : out) {
    if (!canTrack) seg.visible = curVis.count(seg.seenKey) > 0;
    seg.seen = curSeen.count(seg.seenKey) > 0;
  }
  return out;
}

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
