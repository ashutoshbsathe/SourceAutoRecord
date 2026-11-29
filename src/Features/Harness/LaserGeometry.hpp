#pragma once
#include "Utils/SDK/Math.hpp"
#include "Utils/SDK/Trace.hpp"

class SkipTwoEntities : public CTraceFilter {
 public:
  const void* a = nullptr;
  const void* b = nullptr;
  bool ShouldHitEntity(void* e, int) override { return e != a && e != b; }
};

bool ComputeBeamSegment(void* emitter, Vector* E, Vector* fwd, Vector* hit,
                        float* length, void* skipA = nullptr,
                        void* skipB = nullptr);

bool DownTraceRest(const Vector& P, void* object, Vector* seatOrigin,
                   void* skipExtra = nullptr, float* outNormalZ = nullptr,
                   Vector* outSurface = nullptr, void** outHitEnt = nullptr);
