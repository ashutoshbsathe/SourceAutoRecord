#pragma once

#include <unordered_set>

#include "PanelSource.hpp"
#include "Utils/SDK/Math.hpp"

namespace portal2_harness {
class SeenState;
}

struct CameraFrustum {
  Vector eye{0, 0, 0};
  Vector fwd{1, 0, 0};
  Vector right{0, -1, 0};
  Vector up{0, 0, 1};
  float tanHalfH = 1.0f;
  float tanHalfV = 0.75f;
};

bool GetLiveCamera(CameraFrustum* out, void** outPlayer);
bool PointInFrame(const Vector& p, const CameraFrustum& cam);
bool MarkVisible(const Vector& eye, void* player, void* ent,
                 const Vector& target);
bool EntityVisible(const Vector& eye, void* player, void* ent,
                   const Vector& origin, const Vector& mins, const Vector& maxs,
                   const QAngle& angles);
bool InFrame(const Vector& origin, const Vector& mins, const Vector& maxs,
             const QAngle& angles, const CameraFrustum& cam);
bool PanelVisible(const CameraFrustum& cam, void* player,
                  const PanelDesc& panel, Vector* outVisPt = nullptr);
bool BeamPointsVisible(const CameraFrustum& cam, void* player, void* emitter,
                       const Vector& origin, const Vector& mid,
                       const Vector& endpoint);
bool IsBeamSegmentVisible(const Vector& origin, const Vector& mid,
                          const Vector& endpoint, void* emitter);

namespace SeenTracker {
void Clear();
void Serialize(portal2_harness::SeenState* out);
void Restore(const portal2_harness::SeenState& in);
bool IsEntityVisible(int mark);
bool IsEntitySeen(int mark);
bool IsPanelVisible(int panel_id);
bool IsPanelSeen(int panel_id);
bool IsBeamVisible(int emitter_mark);
bool IsBeamSeen(int emitter_mark);
void MarkBeamVisibility(int emitter_mark, bool visible);
void CommitFrameVisibility(std::unordered_set<int> marks,
                           std::unordered_set<int> panels,
                           std::unordered_set<int> beams);
void CommitFunnelVisibility(bool canTrack, std::unordered_set<int> frameVisible,
                            std::unordered_set<int>* outVisible,
                            std::unordered_set<int>* outSeen);
void CommitBridgeVisibility(bool canTrack, std::unordered_set<int> frameVisible,
                            std::unordered_set<int>* outVisible,
                            std::unordered_set<int>* outSeen);
}  // namespace SeenTracker
