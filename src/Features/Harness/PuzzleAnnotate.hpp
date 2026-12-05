#pragma once

struct Vector;

namespace portal2_harness {
class SeenState;
}

bool IsHarnessMarkedClass(const char* className);
bool IsHarnessMarkedEntity(void* ent, const char* className);
bool IsScaffoldingFizzler(const char* name);
bool GetFizzlerUnionBounds(void* ent, Vector* outMins, Vector* outMaxs);
int ResolveCanonicalFizzlerMark(void* ent);
bool IsBeamSegmentVisible(const Vector& origin, const Vector& mid,
                          const Vector& endpoint, void* emitter);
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
