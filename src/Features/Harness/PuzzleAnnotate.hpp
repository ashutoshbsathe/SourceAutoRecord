#pragma once

#include <vector>

#include "Utils/SDK/Math.hpp"

namespace portal2_harness {
class SeenState;
}

struct LiveFunnelSeg {
  int emitterMark = 0;
  int segment = 0;
  int source = 0;
  int seenKey = 0;
  Vector origin{0, 0, 0};
  Vector endpoint{0, 0, 0};
  float speed = 0.0f;
  bool visible = false;
  bool seen = false;
};

struct LiveBridgeSeg {
  int emitterMark = 0;
  int segment = 0;
  int source = 0;
  int seenKey = 0;
  Vector corners[4];
  bool visible = false;
  bool seen = false;
};

bool IsHarnessMarkedClass(const char* className);
bool IsHarnessMarkedEntity(void* ent, const char* className);
bool IsScaffoldingFizzler(const char* name);
bool GetFizzlerUnionBounds(void* ent, Vector* outMins, Vector* outMaxs);
int ResolveCanonicalFizzlerMark(void* ent);
bool IsBeamSegmentVisible(const Vector& origin, const Vector& mid,
                          const Vector& endpoint, void* emitter);
std::vector<LiveFunnelSeg> CollectAndUpdateFunnels();
std::vector<LiveBridgeSeg> CollectAndUpdateBridges();
void UpdateHarnessVisibility();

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
}  // namespace SeenTracker
