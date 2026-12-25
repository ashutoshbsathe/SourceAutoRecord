#include "HarnessRaycast.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>

#include "Entity.hpp"
#include "Features/EntityList.hpp"
#include "MarkTable.hpp"
#include "Modules/Engine.hpp"
#include "Modules/Server.hpp"
#include "Offsets.hpp"
#include "PuzzleAnnotate.hpp"
#include "Utils/Math.hpp"
#include "Utils/SDK.hpp"
#include "Utils/SDK/Trace.hpp"

namespace {
constexpr float kRaycastMaxDist = 16384.0f;
constexpr float kPortalProbeTol = 16.0f;
constexpr float kPortalPlaneTol = 4.0f;
constexpr float kPortalNormalMinDot = 0.90f;

bool ContainsCaseInsensitive(const char* haystack, const char* needle) {
  if (!haystack || !needle || !*needle) return false;
  size_t nlen = std::strlen(needle);
  for (const char* p = haystack; *p; ++p) {
    size_t k = 0;
    while (k < nlen && p[k] &&
           std::tolower(static_cast<unsigned char>(p[k])) ==
               std::tolower(static_cast<unsigned char>(needle[k]))) {
      ++k;
    }
    if (k == nlen) return true;
  }
  return false;
}

bool IsWhiteTileMaterial(const char* name) {
  return ContainsCaseInsensitive(name, "white") &&
         ContainsCaseInsensitive(name, "tile");
}

const char* SafeEntityClass(void* ent) {
  if (!ent || !server || !entityList) return nullptr;
  const CBaseHandle& h =
      static_cast<const IHandleEntity*>(ent)->GetRefEHandle();
  if (!h) return nullptr;
  int idx = h.GetEntryIndex();
  if (idx < 0 || idx >= Offsets::NUM_ENT_ENTRIES) return nullptr;
  auto info = entityList->GetEntityInfoByIndex(idx);
  if (!info || info->m_pEntity != ent) return nullptr;
  return server->GetEntityClassName(ent);
}

class RaycastFilter : public CTraceFilterSimple {
 public:
  const void* passEnt = nullptr;
  std::vector<const void*> skipEnts;
  bool ShouldHitEntity(void* e, int) override {
    if (e == passEnt) return false;
    return std::find(skipEnts.begin(), skipEnts.end(), e) == skipEnts.end();
  }
};

bool RayIntersectObb(const Vector& eye, const Vector& dir, float maxDist,
                     const Vector& origin, const QAngle& angles,
                     const Vector& bmin, const Vector& bmax, float* outDist,
                     Vector* outNormal) {
  if (bmax.x <= bmin.x || bmax.y <= bmin.y || bmax.z <= bmin.z) return false;
  Matrix rot = Math::AngleMatrix(angles);
  auto toLocal = [&](const Vector& v) -> Vector {
    return Vector{
        static_cast<float>(rot(0, 0) * v.x + rot(1, 0) * v.y + rot(2, 0) * v.z),
        static_cast<float>(rot(0, 1) * v.x + rot(1, 1) * v.y + rot(2, 1) * v.z),
        static_cast<float>(rot(0, 2) * v.x + rot(1, 2) * v.y + rot(2, 2) * v.z),
    };
  };
  Vector lp = toLocal(eye - origin);
  Vector ld = toLocal(dir);
  float tmin = 0.0f;
  float tmax = maxDist;
  int hitAxis = -1;
  float hitSign = 0.0f;
  for (int a = 0; a < 3; ++a) {
    if (std::fabs(ld[a]) < 1e-6f) {
      if (lp[a] < bmin[a] || lp[a] > bmax[a]) return false;
    } else {
      float inv = 1.0f / ld[a];
      float t1 = (bmin[a] - lp[a]) * inv;
      float t2 = (bmax[a] - lp[a]) * inv;
      float s = -1.0f;
      if (t1 > t2) {
        std::swap(t1, t2);
        s = 1.0f;
      }
      if (t1 > tmin) {
        tmin = t1;
        hitAxis = a;
        hitSign = s;
      }
      if (t2 < tmax) tmax = t2;
      if (tmin > tmax) return false;
    }
  }
  if (tmax <= 0.0f || tmin >= maxDist) return false;
  *outDist = tmin;
  if (hitAxis >= 0) {
    Vector ln{hitAxis == 0 ? hitSign : 0.0f, hitAxis == 1 ? hitSign : 0.0f,
              hitAxis == 2 ? hitSign : 0.0f};
    *outNormal = rot * ln;
  } else {
    *outNormal = -dir;
  }
  return true;
}

bool EvaluatePortalableAtHit(ServerEnt* pl, const Vector& eye,
                             const Vector& dir, const CGameTrace& tr,
                             bool ignoreTransparent) {
  auto wpn = pl->active_weapon();
  uintptr_t gun =
      entityList ? reinterpret_cast<uintptr_t>(entityList->LookupEntity(wpn))
                 : 0;
  if (gun && entityList->IsPortalGun(wpn) && server->TraceFirePortal &&
      server->FindPortal) {
    uint8_t linkage = SE(gun)->field<unsigned char>("m_iPortalLinkageGroupID");
    if (!entityList->LookupEntity(
            SE(gun)->field<CBaseHandle>("m_hPrimaryPortal"))) {
      auto b = server->FindPortal(linkage, false, true);
      if (b) {
        SE(gun)->field<CBaseHandle>("m_hPrimaryPortal") =
            reinterpret_cast<IHandleEntity*>(b)->GetRefEHandle();
      }
    }
    if (!entityList->LookupEntity(
            SE(gun)->field<CBaseHandle>("m_hSecondaryPortal"))) {
      auto o = server->FindPortal(linkage, true, true);
      if (o) {
        SE(gun)->field<CBaseHandle>("m_hSecondaryPortal") =
            reinterpret_cast<IHandleEntity*>(o)->GetRefEHandle();
      }
    }

    auto matchesHitSurface = [&](const TracePortalPlacementInfo_t& pinfo) {
      if ((pinfo.finalPos - tr.endpos).Length() > kPortalProbeTol) {
        return false;
      }
      if (tr.plane.normal.SquaredLength() >= 0.25f) {
        Vector pNorm;
        Math::AngleVectors(pinfo.finalAngle, &pNorm);
        if (pNorm.Dot(tr.plane.normal) < kPortalNormalMinDot) return false;
        if (std::fabs((pinfo.finalPos - tr.endpos).Dot(tr.plane.normal)) >
            kPortalPlaneTol) {
          return false;
        }
      }
      return true;
    };

    auto probe = [&](Vector origin, Vector rayDir) -> bool {
      TracePortalPlacementInfo_t pinfo{};
      pinfo.ePlacementResult = PORTAL_PLACEMENT_INVALID_SURFACE;
      int ret = server->TraceFirePortal(gun, origin, rayDir, false, 2, pinfo);
      auto res = pinfo.ePlacementResult;
      if (res == PORTAL_PLACEMENT_OVERLAP_PARTNER_PORTAL) {
        pinfo = TracePortalPlacementInfo_t{};
        pinfo.ePlacementResult = PORTAL_PLACEMENT_INVALID_SURFACE;
        ret = server->TraceFirePortal(gun, origin, rayDir, true, 2, pinfo);
        res = pinfo.ePlacementResult;
      }
      if (res == PORTAL_PLACEMENT_OVERLAP_LINKED) {
        return matchesHitSurface(pinfo);
      }
      return ret != 0 && res >= PORTAL_PLACEMENT_SUCCESS &&
             res <= PORTAL_PLACEMENT_BUMPED && matchesHitSurface(pinfo);
    };

    // Match Portal 2's portal placement trace directly when not piercing glass
    // (captures angled func_brush and studio-backed panels), requiring tight
    // agreement with the hit surface so neighboring tiles cannot bleed over.
    if (!ignoreTransparent && probe(eye, dir)) {
      return true;
    }
    if (tr.plane.normal.SquaredLength() >= 0.25f) {
      Vector probeOrigin = tr.endpos + tr.plane.normal * 4.0f;
      Vector probeDir = -tr.plane.normal;
      if (probe(probeOrigin, probeDir)) {
        return true;
      }
    }
    return false;
  }
  return !(tr.surface.flags & SURF_NOPORTAL) &&
         IsWhiteTileMaterial(tr.surface.name) &&
         !(tr.contents & (CONTENTS_WINDOW | CONTENTS_GRATE | CONTENTS_WATER |
                          CONTENTS_SLIME));
}
}  // namespace

bool ExecuteHarnessRaycast(float yaw, float pitch, bool ignoreTransparent,
                           portal2_harness::RaycastResponse* out) {
  if (!server || !engine || !out) return false;
  ServerEnt* pl = server->GetPlayer(1);
  if (!pl) return false;

  Vector eye = pl->abs_origin() + server->GetViewOffset(pl) +
               server->GetPortalLocal(pl).m_vEyeOffset;
  QAngle ang{pitch, yaw, 0.0f};
  Vector dir;
  Math::AngleVectors(ang, &dir);

  int sw = 0, sh = 0;
  if (engine->GetScreenSize) {
    engine->GetScreenSize(nullptr, sw, sh);
  }
  if (sw > 0 && sh > 0) {
    Vector screen;
    int behind = engine->PointToScreen(eye + dir * 64.0f, screen);
    if (behind != 0 || screen.x < 0.0f || screen.x >= sw || screen.y < 0.0f ||
        screen.y >= sh) {
      out->set_hit(false);
      out->set_out_of_fov(true);
      out->set_surface_kind(portal2_harness::SURFACE_UNKNOWN);
      return true;
    }
  }

  out->set_out_of_fov(false);
  RaycastFilter filter;
  filter.passEnt = pl;
  if (ignoreTransparent && entityList) {
    for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
      auto info = entityList->GetEntityInfoByIndex(i);
      if (!info || !info->m_pEntity) continue;
      const char* cls = server->GetEntityClassName(info->m_pEntity);
      if (cls && std::strcmp(cls, "projected_wall_entity") == 0) {
        filter.skipEnts.push_back(info->m_pEntity);
      }
    }
  }

  int mask = ignoreTransparent ? MASK_OPAQUE : (MASK_SOLID | MASK_WATER);
  CGameTrace tr;
  bool hasHit = engine->Trace(eye, ang, kRaycastMaxDist, mask, filter, tr);

  Vector hitPos = hasHit ? tr.endpos : Vector{0, 0, 0};
  Vector hitNormal = hasHit ? tr.plane.normal : Vector{0, 0, 0};
  float hitDist = hasHit ? (tr.endpos - eye).Length() : kRaycastMaxDist;
  int hitMark = 0;
  bool hitIsGratingClip = false;
  bool hitIsFizzler = false;

  if (!ignoreTransparent) {
    CGameTrace clipTr;
    if (engine->Trace(eye, ang, kRaycastMaxDist, MASK_PLAYERSOLID, filter,
                      clipTr) &&
        !clipTr.startsolid && (clipTr.contents & CONTENTS_PLAYERCLIP) &&
        !ContainsCaseInsensitive(clipTr.surface.name, "glass")) {
      float clipDist = (clipTr.endpos - eye).Length();
      bool isClipBacking =
          hasHit && (clipTr.plane.normal.Dot(tr.plane.normal) > 0.9f) &&
          (std::fabs((tr.endpos - clipTr.endpos).Dot(clipTr.plane.normal)) <=
           6.0f);
      if (!hasHit || (clipDist + 6.0f < hitDist && !isClipBacking)) {
        hasHit = true;
        hitPos = clipTr.endpos;
        hitNormal = clipTr.plane.normal;
        hitDist = clipDist;
        hitIsGratingClip = true;
      }
    }

    if (entityList) {
      for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
        auto info = entityList->GetEntityInfoByIndex(i);
        if (!info || !info->m_pEntity) continue;
        void* ent = info->m_pEntity;
        const char* cls = server->GetEntityClassName(ent);
        if (!cls || std::strcmp(cls, "trigger_portal_cleanser") != 0) continue;
        if (IsScaffoldingFizzler(server->GetEntityName(ent))) continue;
        auto se = SE(ent);
        if (se->field<bool>("m_bDisabled")) continue;
        float fDist = 0.0f;
        Vector fNorm;
        if (RayIntersectObb(eye, dir, hitDist, se->abs_origin(),
                            se->abs_angles(), se->collision().OBBMins(),
                            se->collision().OBBMaxs(), &fDist, &fNorm)) {
          hasHit = true;
          hitDist = fDist;
          hitPos = eye + dir * fDist;
          hitNormal = fNorm;
          hitMark = ResolveCanonicalFizzlerMark(ent);
          hitIsFizzler = true;
          hitIsGratingClip = false;
        }
      }
    }
  }

  if (!hasHit) {
    out->set_hit(false);
    out->set_surface_kind(portal2_harness::SURFACE_UNKNOWN);
    return true;
  }

  bool portalable = false;
  portal2_harness::SurfaceKind surfaceKind = portal2_harness::SURFACE_UNKNOWN;

  if (hitIsFizzler) {
    surfaceKind = portal2_harness::SURFACE_FIZZLER;
  } else if (hitIsGratingClip) {
    surfaceKind = portal2_harness::SURFACE_GRATING;
  } else {
    if (tr.m_pEnt) {
      const CBaseHandle& h =
          static_cast<const IHandleEntity*>(tr.m_pEnt)->GetRefEHandle();
      if (h) {
        hitMark = markTable.GetMark(h.GetEntryIndex(),
                                    static_cast<uint16_t>(h.GetSerialNumber()));
      }
    }
    const char* hitCls = SafeEntityClass(tr.m_pEnt);
    const char* surfName = tr.surface.name;
    if (hitCls && std::strcmp(hitCls, "projected_wall_entity") == 0) {
      surfaceKind = portal2_harness::SURFACE_BRIDGE;
    } else if ((tr.contents & (CONTENTS_WATER | CONTENTS_SLIME)) ||
               ContainsCaseInsensitive(surfName, "slime") ||
               ContainsCaseInsensitive(surfName, "goo")) {
      surfaceKind = portal2_harness::SURFACE_GOO;
    } else if (ContainsCaseInsensitive(surfName, "fizzler")) {
      surfaceKind = portal2_harness::SURFACE_FIZZLER;
    } else if ((tr.contents & CONTENTS_GRATE) ||
               ContainsCaseInsensitive(surfName, "grate")) {
      surfaceKind = portal2_harness::SURFACE_GRATING;
    } else if ((tr.contents & CONTENTS_WINDOW) ||
               ContainsCaseInsensitive(surfName, "glass")) {
      surfaceKind = portal2_harness::SURFACE_GLASS;
    } else if (surfName && std::strcmp(surfName, "**studio**") == 0) {
      if (hitMark == 0 &&
          EvaluatePortalableAtHit(pl, eye, dir, tr, ignoreTransparent)) {
        portalable = true;
        surfaceKind = portal2_harness::SURFACE_PORTALABLE;
      } else {
        surfaceKind = portal2_harness::SURFACE_ENTITY;
      }
    } else {
      portalable = EvaluatePortalableAtHit(pl, eye, dir, tr, ignoreTransparent);
      if (portalable) {
        bool nonTile = (tr.surface.flags & SURF_NOPORTAL) ||
                       !IsWhiteTileMaterial(surfName);
        surfaceKind = nonTile ? portal2_harness::SURFACE_PORTAL_GEL
                              : portal2_harness::SURFACE_PORTALABLE;
      } else {
        surfaceKind = portal2_harness::SURFACE_NOPORTAL;
      }
    }
  }

  out->set_hit(true);
  out->mutable_pos()->set_x(hitPos.x);
  out->mutable_pos()->set_y(hitPos.y);
  out->mutable_pos()->set_z(hitPos.z);
  out->mutable_normal()->set_x(hitNormal.x);
  out->mutable_normal()->set_y(hitNormal.y);
  out->mutable_normal()->set_z(hitNormal.z);
  out->set_dist(hitDist);
  out->set_portalable(portalable);
  out->set_hit_mark(hitMark);
  out->set_surface_kind(surfaceKind);
  return true;
}
