#pragma once

#include <vector>

#include "SeenTracker.hpp"
#include "Utils/SDK/Math.hpp"

struct LiveBeamSeg {
  int emitterMark = 0;
  int segment = 0;
  int source = 0;
  int seenKey = 0;
  Vector origin{0, 0, 0};
  Vector forward{1, 0, 0};
  Vector endpoint{0, 0, 0};
  bool visible = false;
  bool seen = false;
};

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
std::vector<LiveBeamSeg> CollectAndUpdateBeams();
std::vector<LiveFunnelSeg> CollectAndUpdateFunnels();
std::vector<LiveBridgeSeg> CollectAndUpdateBridges();
void UpdateHarnessVisibility();
