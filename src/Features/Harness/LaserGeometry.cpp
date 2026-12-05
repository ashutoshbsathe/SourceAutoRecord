#include "LaserGeometry.hpp"

#include <cstring>

#include "Entity.hpp"
#include "Features/EntityList.hpp"
#include "Modules/Engine.hpp"
#include "Modules/Server.hpp"
#include "Offsets.hpp"
#include "Utils/Math.hpp"
#include "Utils/SDK/Class.hpp"
#include "Utils/SDK/Trace.hpp"

namespace {

constexpr float kBeamMax = 16384.0f;
constexpr float kRestProbeUp = 64.0f;
constexpr float kRestProbeUpFallback = 24.0f;
constexpr float kRestProbeDist = 256.0f;

class SkipEntities : public CTraceFilterSimple {
 public:
  const void* a = nullptr;
  const void* b = nullptr;
  const void* c = nullptr;
  bool skipBeamPassthrough = false;
  bool ShouldHitEntity(void* e, int) override {
    if (e == a || e == b || e == c) return false;
    if (skipBeamPassthrough && e && server && entityList) {
      const CBaseHandle& h =
          static_cast<const IHandleEntity*>(e)->GetRefEHandle();
      if (h) {
        int idx = h.GetEntryIndex();
        if (idx >= 0 && idx < Offsets::NUM_ENT_ENTRIES) {
          auto info = entityList->GetEntityInfoByIndex(idx);
          if (info && info->m_pEntity == e) {
            const char* cls = server->GetEntityClassName(e);
            if (cls && (!std::strcmp(cls, "prop_laser_relay") ||
                        !std::strcmp(cls, "projected_wall_entity"))) {
              return false;
            }
          }
        }
      }
    }
    return true;
  }
};

}  // namespace

bool ComputeBeamSegment(void* emitter, Vector* E, Vector* fwd, Vector* hit,
                        float* length, void* skipA, void* skipB) {
  *E = SE(emitter)->abs_origin();
  QAngle ea = SE(emitter)->abs_angles();
  Math::AngleVectors(ea, fwd);
  SkipEntities filter;
  filter.a = emitter;
  filter.b = skipA;
  filter.c = skipB;
  filter.skipBeamPassthrough = true;
  CGameTrace tr;
  if (!engine->Trace(*E, ea, kBeamMax, MASK_OPAQUE, filter, tr)) {
    *hit = *E + *fwd * kBeamMax;
    *length = kBeamMax;
    return false;
  }
  *hit = tr.endpos;
  *length = (*hit - *E).Length();
  return true;
}

bool DownTraceRest(const Vector& P, void* object, Vector* seatOrigin,
                   void* skipExtra, float* outNormalZ, Vector* outSurface,
                   void** outHitEnt) {
  ICollideable& cc = SE(object)->collision();
  SkipEntities filter;
  filter.a = object;
  filter.b = skipExtra;
  QAngle down{90, 0, 0};
  CGameTrace tr;
  Vector dStart{P.x, P.y, P.z + kRestProbeUp};
  if (!engine->Trace(dStart, down, kRestProbeDist, MASK_PLAYERSOLID, filter,
                     tr) ||
      tr.startsolid) {
    dStart = Vector{P.x, P.y, P.z + kRestProbeUpFallback};
    if (!engine->Trace(dStart, down, kRestProbeDist, MASK_PLAYERSOLID, filter,
                       tr) ||
        tr.startsolid)
      return false;
  }
  *seatOrigin = Vector{P.x, P.y, tr.endpos.z - cc.OBBMins().z};
  if (outNormalZ) *outNormalZ = tr.plane.normal.z;
  if (outSurface) *outSurface = tr.endpos;
  if (outHitEnt) *outHitEnt = tr.m_pEnt;
  return true;
}
