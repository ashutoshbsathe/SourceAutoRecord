#include <algorithm>
#include <array>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "Entity.hpp"
#include "EntitySnapshotter.hpp"
#include "Event.hpp"
#include "Features/Demo/Demo.hpp"
#include "Features/Demo/DemoParser.hpp"
#include "Features/EntityList.hpp"
#include "Features/Session.hpp"
#include "Features/Tas/TasPlayer.hpp"
#include "Features/Tas/TasScript.hpp"
#include "Harness.hpp"
#include "HarnessThread.hpp"
#include "HdemReader.hpp"
#include "LaserGeometry.hpp"
#include "MacroExecutor.hpp"
#include "MarkTable.hpp"
#include "Modules/Client.hpp"
#include "Modules/Console.hpp"
#include "Modules/Engine.hpp"
#include "Modules/FileSystem.hpp"
#include "Modules/Server.hpp"
#include "PortalRead.hpp"
#include "PuzzleAnnotate.hpp"
#include "PuzzleExit.hpp"
#include "RolloutRecorder.hpp"
#include "SAR.hpp"
#include "SaveState.hpp"
#include "Scheduler.hpp"
#include "SurfaceMarkTable.hpp"
#include "Utils/Math.hpp"
#include "Utils/Memory.hpp"
#include "Utils/SDK.hpp"
#include "Utils/SDK/Trace.hpp"

extern void** g_harness_videomode_ptr;
#define g_harness_videomode g_harness_videomode_ptr

namespace {
constexpr int kFrameSyncTicks = 1;
constexpr float kGrabRange = 96.0f;
constexpr float kPlayerEyeZ = 64.0f;
constexpr float kRaycastMaxDist = 16384.0f;

std::atomic<bool> g_mainThreadRecorded{false};
std::thread::id g_mainThreadId;

bool IsMainThread() {
  return g_mainThreadRecorded.load(std::memory_order_acquire) &&
         std::this_thread::get_id() == g_mainThreadId;
}

void AdvanceFrameSyncTicks() {
  if (!harness || !harness->harnessControlActive.load() || !session ||
      !session->isRunning ||
      (engine && engine->demoplayer && engine->demoplayer->IsPlaying())) {
    return;
  }
  Scheduler::OnMainThread([]() {
    if (tasPlayer && tasPlayer->IsActive() &&
        !tasPlayer->playbackInfo.slots[0].framebulks.empty()) {
      TasFramebulk& fb = tasPlayer->playbackInfo.slots[0].framebulks[0];
      fb.moveAnalog = {0, 0, 0};
      fb.viewAnalog = {0, 0, 0};
      for (int i = 0; i < TAS_CONTROLLER_INPUT_COUNT; ++i) {
        fb.buttonStates[i] = false;
      }
    }
  });
  AdvanceTicksBlocking(kFrameSyncTicks);
}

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

bool EvaluatePortalableAtHit(ServerEnt* pl, const CGameTrace& tr) {
  auto wpn = pl->active_weapon();
  uintptr_t gun =
      entityList ? reinterpret_cast<uintptr_t>(entityList->LookupEntity(wpn))
                 : 0;
  if (gun && entityList->IsPortalGun(wpn) && server->TraceFirePortal &&
      server->FindPortal) {
    if (tr.plane.normal.SquaredLength() < 0.25f) return false;
    uint8_t linkage =
        SE(gun)->field<unsigned char>("m_iPortalLinkageGroupID");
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
    Vector probeOrigin = tr.endpos + tr.plane.normal * 8.0f;
    Vector probeDir = -tr.plane.normal;
    TracePortalPlacementInfo_t pinfo{};
    pinfo.ePlacementResult = PORTAL_PLACEMENT_INVALID_SURFACE;
    int ret =
        server->TraceFirePortal(gun, probeOrigin, probeDir, false, 2, pinfo);
    auto res = pinfo.ePlacementResult;
    return (ret != 0 && res >= PORTAL_PLACEMENT_SUCCESS &&
            res <= PORTAL_PLACEMENT_BUMPED &&
            (pinfo.finalPos - tr.endpos).Length() <= 16.0f) ||
           res == PORTAL_PLACEMENT_OVERLAP_LINKED ||
           res == PORTAL_PLACEMENT_OVERLAP_PARTNER_PORTAL;
  }
  return !(tr.surface.flags & SURF_NOPORTAL) &&
         IsWhiteTileMaterial(tr.surface.name) &&
         !(tr.contents & (CONTENTS_WINDOW | CONTENTS_GRATE | CONTENTS_WATER |
                          CONTENTS_SLIME));
}
}  // namespace

ON_EVENT(FRAME) {
  if (!g_mainThreadRecorded.load(std::memory_order_relaxed)) {
    g_mainThreadId = std::this_thread::get_id();
    g_mainThreadRecorded.store(true, std::memory_order_release);
  }
}

Portal2HarnessImpl::Portal2HarnessImpl() {}

grpc::Status Portal2HarnessImpl::InitialHandshake(
    grpc::ServerContext* context,
    const portal2_harness::HandshakeRequest* request,
    portal2_harness::HandshakeResponse* response) {
  std::string version = sar.game->Version();
  std::string map = engine->GetCurrentMapName();

  // Derive SHM name from instance ID (sar_harness_instance N)
  int instanceN = harness ? harness->GetInstanceId() : 0;
  std::string shmName =
      "/portal2_harness_framebuffer_" + std::to_string(instanceN);

  int sw = 854;
  int sh = 480;
  if (engine && engine->GetScreenSize) {
    engine->GetScreenSize(nullptr, sw, sh);
  }

  size_t shmWidth = sw;
  size_t shmHeight = sh;
  size_t shmSize = shmWidth * shmHeight * 3;
  shm.Init(shmName, shmSize);

  console->Print(
      "Harness: InitialHandshake called. Responding with: version=%s, map=%s, "
      "shm=%s (%dx%d)\n",
      version.c_str(), map.c_str(), shmName.c_str(), sw, sh);
  response->set_game_version(version);
  response->set_map_name(map);
  response->set_shm_width(shmWidth);
  response->set_shm_height(shmHeight);
  response->set_shm_size(shmSize);
  // Strip leading '/' — POSIX shm_open needs it, but Python SharedMemory does
  // not
  response->set_shm_name(shmName.substr(1));

  auto* phys = response->mutable_physics();
  float ipt = engine ? engine->GetIPT() : 0.0f;
  float tickrate = (ipt > 0.0f) ? (1.0f / ipt) : 60.0f;
  float gravity = (!sv_gravity || sv_gravity.GetFloat() <= 0.0f)
                      ? 600.0f
                      : sv_gravity.GetFloat();
  float walkSpeed = (!cl_forwardspeed || cl_forwardspeed.GetFloat() <= 0.0f)
                        ? 175.0f
                        : cl_forwardspeed.GetFloat();
  phys->set_tickrate(tickrate);
  phys->set_gravity(gravity);
  phys->set_walk_speed(walkSpeed);
  phys->set_jump_speed(std::sqrt(2.0f * gravity * GAMEMOVEMENT_JUMP_HEIGHT));
  phys->set_player_eye_z(kPlayerEyeZ);
  phys->set_grab_range(kGrabRange);
  return grpc::Status::OK;
}

grpc::Status Portal2HarnessImpl::Observe(
    grpc::ServerContext* context,
    const portal2_harness::ObserveRequest* request,
    portal2_harness::GameState* response) {
  if (!session || !session->isRunning) {
    return grpc::Status(grpc::StatusCode::INTERNAL, "Failed to observe state");
  }
  const bool copyPixels = request && request->copy_pixels_to_shm();
  if (copyPixels) {
    AdvanceFrameSyncTicks();
  }
  auto state = std::make_shared<portal2_harness::GameState>();
  auto ok = std::make_shared<bool>(false);
  if (!RunOnMainThreadSync(context, [this, state, ok]() {
        *ok = this->InternalObserve(state.get());
      })) {
    return grpc::Status::CANCELLED;
  }
  if (!*ok) {
    return grpc::Status(grpc::StatusCode::INTERNAL, "Failed to observe state");
  }
  *response = std::move(*state);
  if (copyPixels) {
    if (!this->CopyPixelsToShm(context)) return grpc::Status::CANCELLED;
  }
  return grpc::Status::OK;
}

grpc::Status Portal2HarnessImpl::Raycast(
    grpc::ServerContext* context,
    const portal2_harness::RaycastRequest* request,
    portal2_harness::RaycastResponse* response) {
  if (!session || !session->isRunning) {
    return grpc::Status(grpc::StatusCode::FAILED_PRECONDITION,
                        "No session running");
  }
  float yaw = request->yaw();
  float pitch = request->pitch();
  bool ignoreTransparent = request->ignore_transparent();
  auto out = std::make_shared<portal2_harness::RaycastResponse>();
  auto ok = std::make_shared<bool>(false);
  if (!RunOnMainThreadSync(context, [yaw, pitch, ignoreTransparent, out, ok]() {
        if (!server || !engine) return;
        ServerEnt* pl = server->GetPlayer(1);
        if (!pl) return;
        *ok = true;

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
          if (behind != 0 || screen.x < 0.0f || screen.x >= sw ||
              screen.y < 0.0f || screen.y >= sh) {
            out->set_hit(false);
            out->set_out_of_fov(true);
            out->set_surface_kind(portal2_harness::SURFACE_UNKNOWN);
            return;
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
                (std::fabs((tr.endpos - clipTr.endpos)
                               .Dot(clipTr.plane.normal)) <= 6.0f);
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
              if (!cls || std::strcmp(cls, "trigger_portal_cleanser") != 0)
                continue;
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
          return;
        }

        bool portalable = false;
        portal2_harness::SurfaceKind surfaceKind =
            portal2_harness::SURFACE_UNKNOWN;

        if (hitIsFizzler) {
          surfaceKind = portal2_harness::SURFACE_FIZZLER;
        } else if (hitIsGratingClip) {
          surfaceKind = portal2_harness::SURFACE_GRATING;
        } else {
          if (tr.m_pEnt) {
            const CBaseHandle& h =
                static_cast<const IHandleEntity*>(tr.m_pEnt)->GetRefEHandle();
            if (h) {
              hitMark = markTable.GetMark(
                  h.GetEntryIndex(),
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
            surfaceKind = portal2_harness::SURFACE_ENTITY;
          } else {
            portalable = EvaluatePortalableAtHit(pl, tr);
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
      })) {
    return grpc::Status::CANCELLED;
  }
  if (!*ok) {
    return grpc::Status(grpc::StatusCode::INTERNAL, "Player not available");
  }
  *response = std::move(*out);
  return grpc::Status::OK;
}

grpc::Status Portal2HarnessImpl::SaveState(
    grpc::ServerContext* context, const portal2_harness::SaveRequest* request,
    portal2_harness::SaveResponse* response) {
  return HarnessSave::SaveState(this, context, request, response);
}

grpc::Status Portal2HarnessImpl::LoadState(
    grpc::ServerContext* context, const portal2_harness::LoadRequest* request,
    portal2_harness::LoadResponse* response) {
  return HarnessSave::LoadState(this, context, request, response);
}

template <typename T>
static inline T GetFieldValue(const uint8_t* buf, const ClassLayout& layout,
                              uint16_t fieldId) {
  for (const auto& fs : layout.fields) {
    if (fs.fieldId == fieldId) {
      T val;
      std::memcpy(&val, buf + fs.dstOffset, sizeof(T));
      return val;
    }
  }
  return T{};
}

static void PopulateEntityStateProto(
    portal2_harness::EntityState* protoState, int entityIndex,
    const EntitySlot& slot, const ClassLayout& layout,
    const std::vector<HdemFieldDef>& allFields,
    const std::vector<uint8_t>* lastFieldValues, int mark, bool visible,
    bool seen) {
  protoState->set_entity_index(entityIndex);
  protoState->set_serial_number(slot.serial);
  protoState->set_class_name(slot.className);
  protoState->set_target_name(slot.targetName);
  protoState->set_mark(mark);
  protoState->set_visible(visible);
  protoState->set_seen(seen);

  const uint8_t* currentBuf = slot.fieldBuf.get();

  Vector position =
      GetFieldValue<Vector>(currentBuf, layout, HDEM_FIELD_ORIGIN);
  protoState->mutable_position()->set_x(position.x);
  protoState->mutable_position()->set_y(position.y);
  protoState->mutable_position()->set_z(position.z);

  QAngle angles = GetFieldValue<QAngle>(currentBuf, layout, HDEM_FIELD_ANGLES);
  protoState->mutable_angles()->set_x(angles.x);
  protoState->mutable_angles()->set_y(angles.y);
  protoState->mutable_angles()->set_z(angles.z);

  Vector velocity =
      GetFieldValue<Vector>(currentBuf, layout, HDEM_FIELD_VELOCITY);
  protoState->mutable_velocity()->set_x(velocity.x);
  protoState->mutable_velocity()->set_y(velocity.y);
  protoState->mutable_velocity()->set_z(velocity.z);

  bool hasObb = false;
  for (const auto& fs : layout.fields) {
    if (fs.fieldId == HDEM_FIELD_MINS) {
      hasObb = true;
      break;
    }
  }
  Vector obbMins{0, 0, 0};
  Vector obbMaxs{0, 0, 0};
  bool gotUnion = false;
  if (slot.className == "trigger_portal_cleanser" && entityList) {
    auto info = entityList->GetEntityInfoByIndex(entityIndex);
    if (info && info->m_pEntity &&
        static_cast<uint16_t>(info->m_SerialNumber) == slot.serial) {
      gotUnion = GetFizzlerUnionBounds(info->m_pEntity, &obbMins, &obbMaxs);
    }
  }
  if (!gotUnion) {
    if (hasObb) {
      obbMins = GetFieldValue<Vector>(currentBuf, layout, HDEM_FIELD_MINS);
      obbMaxs = GetFieldValue<Vector>(currentBuf, layout, HDEM_FIELD_MAXS);
    } else if (entityList) {
      auto info = entityList->GetEntityInfoByIndex(entityIndex);
      if (info && info->m_pEntity &&
          static_cast<uint16_t>(info->m_SerialNumber) == slot.serial) {
        ICollideable& coll = SE(info->m_pEntity)->collision();
        obbMins = coll.OBBMins();
        obbMaxs = coll.OBBMaxs();
      }
    }
  }
  protoState->mutable_obb_mins()->set_x(obbMins.x);
  protoState->mutable_obb_mins()->set_y(obbMins.y);
  protoState->mutable_obb_mins()->set_z(obbMins.z);
  protoState->mutable_obb_maxs()->set_x(obbMaxs.x);
  protoState->mutable_obb_maxs()->set_y(obbMaxs.y);
  protoState->mutable_obb_maxs()->set_z(obbMaxs.z);

  for (const auto& fs : layout.fields) {
    if (fs.fieldId == HDEM_FIELD_ORIGIN || fs.fieldId == HDEM_FIELD_ANGLES ||
        fs.fieldId == HDEM_FIELD_VELOCITY) {
      continue;
    }

    const uint8_t* bytes = currentBuf + fs.dstOffset;

    if (lastFieldValues && lastFieldValues->size() == slot.fieldBufSize) {
      if (std::memcmp(bytes, lastFieldValues->data() + fs.dstOffset, fs.size) ==
          0) {
        continue;
      }
    }

    auto* fieldProto = protoState->add_fields();
    if (fs.fieldId < allFields.size()) {
      fieldProto->set_name(allFields[fs.fieldId].name);

      switch (allFields[fs.fieldId].type) {
        case HDEM_FLOAT: {
          float val = 0.0f;
          std::memcpy(&val, bytes, sizeof(float));
          fieldProto->set_float_val(val);
          break;
        }
        case HDEM_INT32: {
          int32_t val = 0;
          std::memcpy(&val, bytes, sizeof(int32_t));
          fieldProto->set_int_val(val);
          break;
        }
        case HDEM_VEC3: {
          Vector val;
          std::memcpy(&val, bytes, sizeof(Vector));
          fieldProto->mutable_vec3_val()->set_x(val.x);
          fieldProto->mutable_vec3_val()->set_y(val.y);
          fieldProto->mutable_vec3_val()->set_z(val.z);
          break;
        }
        case HDEM_BOOL: {
          bool val = false;
          std::memcpy(&val, bytes, sizeof(bool));
          fieldProto->set_bool_val(val);
          break;
        }
        case HDEM_STRING: {
          std::string val(reinterpret_cast<const char*>(bytes), fs.size);
          size_t len = std::strlen(val.c_str());
          if (len < val.size()) {
            val.resize(len);
          }
          fieldProto->set_string_val(val);
          break;
        }
        case HDEM_HANDLE: {
          int32_t val = 0;
          std::memcpy(&val, bytes, sizeof(int32_t));
          fieldProto->set_handle_val(val);
          break;
        }
        case HDEM_BYTE: {
          int32_t val = 0;
          val = bytes[0];
          fieldProto->set_int_val(val);
          break;
        }
        case HDEM_SHORT: {
          int16_t val = 0;
          std::memcpy(&val, bytes, sizeof(int16_t));
          fieldProto->set_int_val(val);
          break;
        }
        default:
          break;
      }
    }
  }

  if (entityList &&
      (slot.className == "trigger_catapult" ||
       slot.className == "func_movelinear")) {
    auto info = entityList->GetEntityInfoByIndex(entityIndex);
    if (info && info->m_pEntity &&
        static_cast<uint16_t>(info->m_SerialNumber) == slot.serial) {
      auto emitVec3Field = [&](const char* fieldName, const Vector& v) {
        auto* fp = protoState->add_fields();
        fp->set_name(fieldName);
        fp->mutable_vec3_val()->set_x(v.x);
        fp->mutable_vec3_val()->set_y(v.y);
        fp->mutable_vec3_val()->set_z(v.z);
      };
      if (slot.className == "trigger_catapult") {
        void* tgt = entityList->LookupEntity(
            SE(info->m_pEntity)->field<CBaseHandle>("m_hLaunchTarget"));
        if (tgt) emitVec3Field("launch_target_pos", SE(tgt)->abs_origin());
      } else {
        Vector worldPos1{0, 0, 0}, worldPos2{0, 0, 0};
        void* cur = info->m_pEntity;
        for (int hop = 0; cur && hop < 8; ++hop) {
          const char* cls = server ? server->GetEntityClassName(cur) : nullptr;
          if (cls && std::strcmp(cls, "func_movelinear") == 0) {
            auto cse = SE(cur);
            worldPos1 += cse->field<Vector>("m_vecPosition1");
            worldPos2 += cse->field<Vector>("m_vecPosition2");
            cur = entityList->LookupEntity(
                cse->field<CBaseHandle>("m_hMoveParent"));
          } else {
            Vector po = SE(cur)->abs_origin();
            worldPos1 += po;
            worldPos2 += po;
            break;
          }
        }
        emitVec3Field("world_pos1", worldPos1);
        emitVec3Field("world_pos2", worldPos2);
      }
    }
  }
}

static portal2_harness::PaintPower ReadActivePaintPower(ServerEnt* pl) {
  if (!pl) return portal2_harness::PAINT_NONE;
  const auto& cached =
      server->GetPortalLocal(pl).m_cachedPaintPowerChoiceResults;
  using _GetPaintPower =
      const PaintPowerInfo_t&(__rescall*)(void* thisptr, unsigned paintId);
  _GetPaintPower getPaint =
      Offsets::GetPaintPower > 0
          ? Memory::VMT<_GetPaintPower>(pl, Offsets::GetPaintPower)
          : nullptr;
  auto active = [&](PaintPowerType pt) {
    return cached[pt].wasValid || (getPaint && getPaint(pl, pt).m_State == 1);
  };
  if (active(BOUNCE_POWER)) return portal2_harness::PAINT_BOUNCE;
  if (active(SPEED_POWER)) return portal2_harness::PAINT_SPEED;
  if (active(PORTAL_POWER)) return portal2_harness::PAINT_PORTAL;
  return portal2_harness::PAINT_NONE;
}

bool Portal2HarnessImpl::InternalObserve(portal2_harness::GameState* response) {
  if (!IsMainThread() && g_mainThreadRecorded.load(std::memory_order_acquire)) {
    bool ok = false;
    RunOnMainThreadSync(nullptr,
                        [&]() { ok = this->InternalObserve(response); });
    return ok;
  }

  if (!session->isRunning) return false;

  // Set here so both observe return paths carry it.
  response->set_chamber_complete(PuzzleExit::Get());
  response->set_exit_signal_mask(PuzzleExit::GetMask());

  const bool egocentric =
      harness && harness->obsMode.load() == portal2_harness::OBS_EGOCENTRIC;

  auto setVec = [](auto* v, const Vector& s) {
    v->set_x(s.x);
    v->set_y(s.y);
    v->set_z(s.z);
  };
  for (const auto& panel : surfaceMarkTable.Panels()) {
    bool vis = SeenTracker::IsPanelVisible(panel.mark);
    bool seen = SeenTracker::IsPanelSeen(panel.mark);
    if (egocentric && !seen) continue;
    auto* sm = response->add_surface_marks();
    sm->set_mark(panel.mark);
    setVec(sm->mutable_plane_normal(), panel.planeNormal);
    setVec(sm->mutable_center(), panel.center);
    setVec(sm->mutable_mins(), panel.mins);
    setVec(sm->mutable_maxs(), panel.maxs);
    sm->set_anchor_flags(panel.anchorFlags);
    sm->set_visible(vis);
    sm->set_seen(seen);
    for (int c = 0; c < 4; ++c) {
      setVec(sm->add_corners(), panel.corners[c]);
    }
  }

  // The placed portal pair, by color (two fixed slots, not the mark table).
  auto fillPortal = [&](portal2_harness::PortalInfo* pi, bool orange) {
    LivePortal lp = ReadPortal(orange);
    pi->set_active(lp.active);
    pi->set_linked(lp.linked);
    setVec(pi->mutable_mouth_center(), lp.center);
    setVec(pi->mutable_mouth_normal(), lp.normal);
    if (lp.hasMatrix) {
      for (int k = 0; k < 16; ++k) {
        pi->add_matrix_to_linked(lp.matrixToLinked[k]);
      }
    }
  };
  fillPortal(response->mutable_blue_portal(), false);
  fillPortal(response->mutable_orange_portal(), true);

  Vector position;
  Vector velocity;
  QAngle angles = engine->GetAngles(0);
  int health = 100;
  bool crouching = false;
  int serverTick = 0;

  if (engine->demoplayer->IsPlaying()) {
    serverTick = engine->demoplayer->GetTick();
    response->set_server_tick(serverTick);

    // Use the HDEM sidecar if available
    if (harness && harness->hdemReader && harness->hdemReader->IsOpen()) {
      harness->hdemReader->AdvanceToTick(serverTick);
      harness->hdemReader->GetSnapshot(response->mutable_entity_snapshot(),
                                       serverTick);

      // Find the player entity (index 1) in the HDEM snapshot to extract exact
      // server-side state
      bool foundPlayer = false;
      for (const auto& ent : response->entity_snapshot().entities()) {
        if (ent.entity_index() == 1) {
          response->mutable_position()->CopyFrom(ent.position());
          response->mutable_velocity()->CopyFrom(ent.velocity());

          for (const auto& f : ent.fields()) {
            if (f.name() == "m_iHealth") {
              health = f.int_val();
            } else if (f.name() == "m_bDucked") {
              crouching = f.bool_val();
            }
          }
          response->set_health(health);
          response->set_is_crouching(crouching);
          foundPlayer = true;
          break;
        }
      }

      if (!foundPlayer) {
        response->mutable_position()->set_x(0);
        response->mutable_position()->set_y(0);
        response->mutable_position()->set_z(0);
        response->mutable_velocity()->set_x(0);
        response->mutable_velocity()->set_y(0);
        response->mutable_velocity()->set_z(0);
        response->set_health(100);
        response->set_is_crouching(false);
      }
    } else {
      // Fallback to client-side entity when HDEM is not present
      void* player = client->GetPlayer(1);
      if (!player) return false;
      ClientEnt* pl = (ClientEnt*)player;
      position = pl->abs_origin();
      velocity = pl->abs_velocity();
      crouching = pl->ducked();

      response->mutable_position()->set_x(position.x);
      response->mutable_position()->set_y(position.y);
      response->mutable_position()->set_z(position.z);
      response->mutable_velocity()->set_x(velocity.x);
      response->mutable_velocity()->set_y(velocity.y);
      response->mutable_velocity()->set_z(velocity.z);
      response->set_health(100);
      response->set_is_crouching(crouching);
    }

    response->mutable_camera()->set_x(angles.x);
    response->mutable_camera()->set_y(angles.y);
    response->mutable_camera()->set_z(angles.z);
    return true;
  }

  // Server-side live play branch
  void* player = server->GetPlayer(1);
  if (!player) return false;

  ServerEnt* pl = (ServerEnt*)player;
  position = pl->abs_origin();
  velocity = pl->abs_velocity();
  Vector eyePos = position + server->GetViewOffset(pl) +
                  server->GetPortalLocal(pl).m_vEyeOffset;
  health = pl->field<int>("m_iHealth");
  crouching = pl->ducked();
  serverTick = server->gpGlobals->tickcount;

  response->mutable_position()->set_x(position.x);
  response->mutable_position()->set_y(position.y);
  response->mutable_position()->set_z(position.z);

  setVec(response->mutable_eye_pos(), eyePos);

  response->mutable_velocity()->set_x(velocity.x);
  response->mutable_velocity()->set_y(velocity.y);
  response->mutable_velocity()->set_z(velocity.z);

  response->mutable_camera()->set_x(angles.x);
  response->mutable_camera()->set_y(angles.y);
  response->mutable_camera()->set_z(angles.z);

  response->set_health(health);
  response->set_is_crouching(crouching);
  response->set_server_tick(serverTick);

  // Held-cube mark from the player's m_hAttachedObject handle (0 = empty hands
  // or unmarked). The grab handle lives on the player, not as a flag on the
  // prop.
  CBaseHandle held = pl->field<CBaseHandle>("m_hAttachedObject");
  if (held)
    response->set_held_mark(markTable.GetMark(
        held.GetEntryIndex(), (uint16_t)held.GetSerialNumber()));

  const auto& pLocal = server->GetPortalLocal(pl);
  bool inFunnel = (pLocal.m_hTractorBeam != 0 &&
                   pLocal.m_hTractorBeam !=
                       static_cast<uint32_t>(Offsets::INVALID_EHANDLE_INDEX)) ||
                  pLocal.m_nTractorBeamCount > 0;
  response->set_in_funnel(inFunnel);
  response->set_paint_power(ReadActivePaintPower(pl));
  response->set_on_ground(static_cast<bool>(pl->ground_entity()));

  if (entityList) {
    struct BeamRec {
      int emitterMark;
      bool visible;
      bool seen;
      Vector origin;
      Vector forward;
      Vector endpoint;
    };
    std::vector<BeamRec> beams;
    for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
      auto info = entityList->GetEntityInfoByIndex(i);
      if (!info || !info->m_pEntity) continue;
      void* ent = info->m_pEntity;
      const char* cls = server->GetEntityClassName(ent);
      if (!cls || std::strcmp(cls, "env_portal_laser") != 0) continue;
      int emitterMark =
          markTable.GetMark(i, static_cast<uint16_t>(info->m_SerialNumber));
      if (emitterMark <= 0) continue;
      if (!SE(ent)->field<bool>("m_bLaserOn")) {
        SeenTracker::MarkBeamVisibility(emitterMark, false);
        continue;
      }
      Vector origin, forward, endpoint;
      float length = 0.0f;
      ComputeBeamSegment(ent, &origin, &forward, &endpoint, &length);
      Vector mid = (origin + endpoint) * 0.5f;
      bool vis = IsBeamSegmentVisible(origin, mid, endpoint, ent);
      SeenTracker::MarkBeamVisibility(emitterMark, vis);
      bool seen = SeenTracker::IsBeamSeen(emitterMark);
      if (egocentric && !seen) continue;
      beams.push_back({emitterMark, vis, seen, origin, forward, endpoint});
    }
    std::sort(beams.begin(), beams.end(),
              [](const BeamRec& a, const BeamRec& b) {
                return a.emitterMark < b.emitterMark;
              });
    for (const auto& b : beams) {
      auto* bi = response->add_beams();
      bi->set_emitter_mark(b.emitterMark);
      bi->set_visible(b.visible);
      bi->set_seen(b.seen);
      setVec(bi->mutable_origin(), b.origin);
      setVec(bi->mutable_forward(), b.forward);
      setVec(bi->mutable_endpoint(), b.endpoint);
      bi->set_segment(0);
      bi->set_source(portal2_harness::SOURCE_EMITTER);
    }

    for (const auto& f : CollectAndUpdateFunnels()) {
      if (egocentric && !f.seen) continue;
      auto* fi = response->add_funnels();
      fi->set_emitter_mark(f.emitterMark);
      fi->set_segment(f.segment);
      fi->set_source(static_cast<portal2_harness::FieldSource>(f.source));
      fi->set_visible(f.visible);
      fi->set_seen(f.seen);
      setVec(fi->mutable_origin(), f.origin);
      setVec(fi->mutable_endpoint(), f.endpoint);
      fi->set_speed(f.speed);
    }

    for (const auto& br : CollectAndUpdateBridges()) {
      if (egocentric && !br.seen) continue;
      auto* bi = response->add_bridges();
      bi->set_emitter_mark(br.emitterMark);
      bi->set_segment(br.segment);
      bi->set_source(static_cast<portal2_harness::FieldSource>(br.source));
      bi->set_visible(br.visible);
      bi->set_seen(br.seen);
      for (int c = 0; c < 4; ++c) {
        setVec(bi->add_corners(), br.corners[c]);
      }
    }
  }

  if (harness && harness->entitySnapshotter) {
    auto& visMap = observeLastVis;
    if (observeLastVersion.size() != (size_t)Offsets::NUM_ENT_ENTRIES) {
      observeLastVersion.assign(Offsets::NUM_ENT_ENTRIES, 0);
      observeLastSerial.assign(Offsets::NUM_ENT_ENTRIES, 0);
      observeLastState.clear();
      observeLastState.resize(Offsets::NUM_ENT_ENTRIES);
      visMap.clear();
    }

    auto* snapshotProto = response->mutable_entity_snapshot();
    snapshotProto->set_tick(serverTick);

    bool sendFull = observeIsFirst || (serverTick < observeLastTick);
    snapshotProto->set_is_full_snapshot(sendFull);

    const auto& allFields = harness->entitySnapshotter->GetFields();

    if (sendFull) {
      for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
        observeLastVersion[i] = 0;
        observeLastSerial[i] = 0;
        observeLastState[i].clear();
      }
      visMap.clear();
      observeIsFirst = false;
    }

    for (int i = 0; i < Offsets::NUM_ENT_ENTRIES; ++i) {
      const auto& slot = harness->entitySnapshotter->GetSlot(i);
      uint16_t oldSerial = observeLastSerial[i];
      bool wasSent = (oldSerial != 0);
      bool isAlive = slot.alive;

      // 1. Detect and write records for deleted/reused entities
      if (wasSent && (!isAlive || slot.serial != oldSerial)) {
        auto* protoState = snapshotProto->add_entities();
        protoState->set_entity_index(i);
        protoState->set_serial_number(oldSerial);
        protoState->set_deleted(true);

        observeLastSerial[i] = 0;
        observeLastVersion[i] = 0;
        observeLastState[i].clear();
        visMap.erase(i);
        wasSent = false;
      }

      // 2. Detect and write records for new/modified entities
      if (isAlive) {
        int mark = markTable.GetMark(i, slot.serial);
        bool visible = (mark > 0) ? SeenTracker::IsEntityVisible(mark) : false;
        bool seen = (mark > 0) ? SeenTracker::IsEntitySeen(mark) : false;
        if (egocentric && !seen) {
          continue;
        }
        uint32_t curVis = (static_cast<uint32_t>(mark) << 2) |
                          (visible ? 2u : 0u) | (seen ? 1u : 0u);
        auto vit = visMap.find(i);
        uint32_t prevVis = (vit == visMap.end()) ? 0u : vit->second;
        bool visChanged = (curVis != prevVis);
        uint32_t currentVersion = slot.changeVersion;
        if (!wasSent || currentVersion != observeLastVersion[i] || visChanged) {
          bool isNew = !wasSent;
          const auto& layout =
              harness->entitySnapshotter->GetClassLayout(slot.classId);

          auto* protoState = snapshotProto->add_entities();
          PopulateEntityStateProto(protoState, i, slot, layout, allFields,
                                   isNew ? nullptr : &observeLastState[i], mark,
                                   visible, seen);

          observeLastState[i].assign(slot.fieldBuf.get(),
                                     slot.fieldBuf.get() + slot.fieldBufSize);
          observeLastSerial[i] = slot.serial;
          observeLastVersion[i] = currentVersion;
          if (curVis != 0u) {
            visMap[i] = curVis;
          } else {
            visMap.erase(i);
          }
        }
      }
    }
    observeLastTick = serverTick;
  }

  return true;
}

void Portal2HarnessImpl::ResetObserveState() {
  observeLastVersion.clear();
  observeLastSerial.clear();
  observeLastState.clear();
  observeLastVis.clear();
  observeIsFirst = true;
  observeLastTick = -1;
}

grpc::Status Portal2HarnessImpl::Act(
    grpc::ServerContext* context, const portal2_harness::ActionRequest* request,
    portal2_harness::ActionResponse* response) {
  if (!session->isRunning) {
    response->set_success(false);
    response->set_error_message("No session running");
    return grpc::Status::OK;
  }

  if (!harness->harnessControlActive) {
    response->set_success(false);
    response->set_error_message(
        "Harness control not active (warmup may not be complete)");
    return grpc::Status::OK;
  }

  if (!tasPlayer || !tasPlayer->IsActive()) {
    response->set_success(false);
    response->set_error_message("TasPlayer not active");
    return grpc::Status::OK;
  }

  int numTicks = request->num_ticks();
  if (numTicks <= 0) numTicks = 1;

  // Build the framebulk from the ActionRequest
  float moveX = 0.0f;
  float moveY = 0.0f;
  if (request->key_forward()) moveY += 1.0f;
  if (request->key_backward()) moveY -= 1.0f;
  if (request->key_right()) moveX += 1.0f;
  if (request->key_left()) moveX -= 1.0f;

  float viewX = request->mouse_dx();
  float viewY = request->mouse_dy();

  std::array<bool, TAS_CONTROLLER_INPUT_COUNT> buttons = {false};
  if (request->key_jump()) buttons[Jump] = true;
  if (request->key_crouch()) buttons[Crouch] = true;
  if (request->key_use()) buttons[Use] = true;
  if (request->key_zoomin()) buttons[Zoom] = true;
  if (request->key_zoomout()) buttons[Zoom] = true;
  if (request->portal_primary()) buttons[FireBlue] = true;
  if (request->portal_secondary()) buttons[FireOrange] = true;

  // Queue the framebulk first so it lands before the AdvanceTick burst below;
  // FetchInputs always reads framebulk[0] for any tick > 0.
  Scheduler::OnMainThread([=]() {
    TasFramebulk& fb = tasPlayer->playbackInfo.slots[0].framebulks[0];
    fb.moveAnalog = {moveX, moveY, 0};
    fb.viewAnalog = {viewX, viewY, 0};
    for (int i = 0; i < TAS_CONTROLLER_INPUT_COUNT; i++) {
      fb.buttonStates[i] = buttons[i];
    }
  });

  AdvanceTicksBlocking(numTicks);

  response->set_success(true);
  return grpc::Status::OK;
}

grpc::Status Portal2HarnessImpl::ExecuteCommand(
    grpc::ServerContext* context,
    const portal2_harness::CommandRequest* request,
    portal2_harness::CommandResponse* response) {
  std::string cmd = request->command();
  if (cmd.empty()) {
    response->set_success(false);
    response->set_error_message("Empty command");
    return grpc::Status::OK;
  }

  console->Print("Harness: ExecuteCommand: %s\n", cmd.c_str());

  // Dispatch command to main thread
  Scheduler::OnMainThread(
      [cmd]() { engine->ExecuteCommand(cmd.c_str(), true); });

  // Advance a tick so the command takes effect
  if (harness->harnessControlActive) {
    AdvanceTicksBlocking(1);
  }

  response->set_success(true);
  return grpc::Status::OK;
}

grpc::Status Portal2HarnessImpl::Reset(
    grpc::ServerContext* context, const portal2_harness::ResetRequest* request,
    portal2_harness::ResetResponse* response) {
  if (!harness || !harness->IsEnabled()) {
    response->set_success(false);
    response->set_error_message("Harness not enabled");
    return grpc::Status::OK;
  }

  std::string mapName = request->map_name();
  harness->obsMode.store(request->obs_mode());
  console->Print("Harness: Reset called (map=%s)\n",
                 mapName.empty() ? "<current>" : mapName.c_str());

  // Deactivate harness control so the game can run freely during load
  harness->harnessControlActive = false;
  harness->warmupTicksRemaining = 0;
  harness->ticksRemaining = 0;

  // Wake up any in-flight Act() call (e.g. from a cancelled AgentLoop stream)
  // so it can return and free tickMutex for the next episode.
  {
    std::lock_guard<std::mutex> lock(harness->tickMutex);
    harness->tickCV.notify_all();
  }

  // Dispatch the restart to the main thread
  Scheduler::OnMainThread([mapName]() {
    // Unpause the game so it can actually load
    engine->SetAdvancing(false);

    // Stop TasPlayer (will be re-activated by SESSION_START handler)
    if (tasPlayer && tasPlayer->IsActive()) {
      tasPlayer->Stop(true);
    }

    if (mapName.empty()) {
      engine->ExecuteCommand("restart_level", true);
    } else {
      std::string cmd = "map " + mapName;
      engine->ExecuteCommand(cmd.c_str(), true);
    }
  });

  // Wait for the warmup to complete (signaled from PRE_TICK when warmup hits 0)
  {
    std::unique_lock<std::mutex> lock(harness->resetMutex);
    harness->resetCV.wait(
        lock, []() { return harness->harnessControlActive.load(); });
  }

  console->Print("Harness: Reset complete, harness control re-established\n");
  this->ResetObserveState();
  SeenTracker::Clear();

  const bool copyPixels = request->copy_pixels_to_shm();
  if (copyPixels) {
    AdvanceFrameSyncTicks();
  }

  auto state = std::make_shared<portal2_harness::GameState>();
  auto ok = std::make_shared<bool>(false);
  if (!RunOnMainThreadSync(context, [this, state, ok]() {
        UpdateHarnessVisibility();
        *ok = this->InternalObserve(state.get());
      })) {
    return grpc::Status::CANCELLED;
  }
  if (*ok) {
    *response->mutable_initial_state() = std::move(*state);
  }

  if (copyPixels) {
    if (!this->CopyPixelsToShm(context)) return grpc::Status::CANCELLED;
  }

  response->set_success(true);
  return grpc::Status::OK;
}

// Copy the current (annotated) framebuffer into SHM on the engine main thread,
// reusing the engine's ReadScreenPixels path. Returns false only if the client
// cancelled the stream mid-read; a missing/zero SHM or videomode is a no-op
// (returns true -- not an error).
bool Portal2HarnessImpl::CopyPixelsToShm(grpc::ServerContext* context) {
  if (shm.GetBuffer() == MAP_FAILED || shm.GetSize() == 0 ||
      !g_harness_videomode || !*g_harness_videomode) {
    return true;
  }
  return RunOnMainThreadSync(context, [&]() {
    int sw = 854;
    int sh = 480;
    if (engine && engine->GetScreenSize) {
      engine->GetScreenSize(nullptr, sw, sh);
    }
    Memory::VMT<void(__rescall*)(void*, int, int, int, int, void*, int)>(
        *g_harness_videomode, Offsets::ReadScreenPixels)(
        *g_harness_videomode, 0, 0, sw, sh, shm.GetBuffer(),
        2 /* IMAGE_FORMAT_RGB888 */);
  });
}

// Run one closed semantic verb. The executor dispatches every engine read/write
// to the main thread; unimplemented verbs come back NOT_IMPLEMENTED.
void Portal2HarnessImpl::ExecuteMacro(
    grpc::ServerContext* context, const portal2_harness::MacroRequest* request,
    portal2_harness::MacroResult* result) {
  MacroExecutor executor(context);
  *result = executor.Execute(*request);
}

grpc::Status Portal2HarnessImpl::AgentLoop(
    grpc::ServerContext* context,
    grpc::ServerReaderWriter<portal2_harness::EnvironmentMessage,
                             portal2_harness::AgentMessage>* stream) {
  if (!session->isRunning) {
    return grpc::Status(grpc::StatusCode::FAILED_PRECONDITION,
                        "No session running");
  }

  // Force a full entity snapshot on the first observation of this stream.
  this->ResetObserveState();

  portal2_harness::AgentMessage req;
  while (stream->Read(&req)) {
    portal2_harness::EnvironmentMessage env_msg;
    env_msg.set_success(true);

    if (req.has_macro()) {
      // The refreshed percept rides on the shared Observe below.
      this->ExecuteMacro(context, &req.macro(), env_msg.mutable_macro_result());
    } else {
      portal2_harness::ActionResponse action_resp;
      grpc::Status act_status = this->Act(context, &req.action(), &action_resp);

      if (!act_status.ok()) {
        env_msg.set_success(false);
        env_msg.set_error_message("Act failed: " + act_status.error_message());
        stream->Write(env_msg);
        continue;
      } else if (!action_resp.success()) {
        env_msg.set_success(false);
        env_msg.set_error_message(action_resp.error_message());
        stream->Write(env_msg);
        continue;
      }
    }

    portal2_harness::ObserveRequest obs_req;
    obs_req.set_copy_pixels_to_shm(req.copy_pixels_to_shm());
    grpc::Status obs_status =
        this->Observe(context, &obs_req, env_msg.mutable_state());
    if (!obs_status.ok()) {
      if (obs_status.error_code() == grpc::StatusCode::CANCELLED) {
        return obs_status;
      }
      env_msg.set_success(false);
      env_msg.set_error_message("Observe failed: " +
                                obs_status.error_message());
      stream->Write(env_msg);
      continue;
    }

    stream->Write(env_msg);
  }

  return grpc::Status::OK;
}

grpc::Status Portal2HarnessImpl::RenderDemo(
    grpc::ServerContext* context,
    const portal2_harness::RenderDemoRequest* request,
    portal2_harness::RenderDemoResponse* response) {
  std::string demoPath = request->demo_path();
  std::string outputPath = request->output_path();
  bool capturePixels = request->capture_pixels();

  if (demoPath.empty()) {
    response->set_success(false);
    response->set_error_message("Empty demo_path");
    return grpc::Status::OK;
  }

  if (!Utils::EndsWith(demoPath, ".dem")) demoPath += ".dem";
  if (outputPath.empty())
    outputPath = demoPath + ".rollout";
  else if (!Utils::EndsWith(outputPath, ".rollout"))
    outputPath += ".rollout";

  // Ensure absolute path in the game directory if it is relative
  bool isAbsolute = (outputPath.size() >= 1 && outputPath[0] == '/');
#ifdef _WIN32
  if (outputPath.size() >= 2 && outputPath[1] == ':') isAbsolute = true;
#endif
  if (!isAbsolute) {
    outputPath = std::string(engine->GetGameDirectory()) + "/" + outputPath;
  }

  // Check if demo file exists
  auto fullPath = fileSystem->FindFileSomewhere(demoPath).value_or(demoPath);
  if (!std::filesystem::exists(fullPath)) {
    response->set_success(false);
    response->set_error_message("Demo file not found: " + demoPath);
    return grpc::Status::OK;
  }

  console->Print("Harness: RenderDemo initiating playback for %s\n",
                 demoPath.c_str());

  std::string shmName = std::string("portal2_harness_framebuffer_") +
                        harness->instanceId.GetString();

  std::string targetMapName = engine->GetCurrentMapName();
  {
    DemoParser parser;
    parser.headerOnly = true;
    Demo demoHeader;
    if (parser.Parse(fullPath, &demoHeader)) {
      targetMapName = demoHeader.mapName;
    }
  }

  // Dispatch playdemo execution and recorder start to main thread
  std::atomic<bool> setupDone{false};
  std::atomic<bool> setupSuccess{false};

  Scheduler::OnMainThread([&]() {
    // Unpause the engine so demo playback frames actually advance freely
    engine->SetAdvancing(false);
    harness->harnessControlActive = false;
    harness->warmupTicksRemaining = 0;
    harness->ticksRemaining = 0;

    // Wake up any lingering Act() threads if needed
    {
      std::lock_guard<std::mutex> lk(harness->tickMutex);
      harness->tickCV.notify_all();
    }

    if (harness->hdemReader) {
      delete harness->hdemReader;
      harness->hdemReader = nullptr;
    }

    std::string hdemPath = fullPath.substr(0, fullPath.size() - 4) + ".hdem";
    if (std::filesystem::exists(hdemPath)) {
      harness->hdemReader = new HdemReader();
      if (!harness->hdemReader->Open(hdemPath)) {
        console->Warning("Harness: Failed to open sidecar .hdem file: %s\n",
                         hdemPath.c_str());
        delete harness->hdemReader;
        harness->hdemReader = nullptr;
      } else {
        console->Print(
            "Harness: Opened sidecar .hdem file for rollout overlay: %s\n",
            hdemPath.c_str());
      }
    }

    int sw = 854;
    int sh = 480;
    if (engine && engine->GetScreenSize) {
      engine->GetScreenSize(nullptr, sw, sh);
    }

    if (!harness->rolloutRecorder->Start(outputPath, targetMapName, shmName, sw,
                                         sh, 1.0f / engine->GetIPT(),
                                         capturePixels)) {
      if (harness->hdemReader) {
        delete harness->hdemReader;
        harness->hdemReader = nullptr;
      }
      console->Warning("Harness: Failed to open rollout file for writing!\n");
      setupDone.store(true);
      return;
    }

    {
      std::lock_guard<std::mutex> lock(harness->recordingMutex);
      harness->isRecordingRollout = true;
      harness->wasPlayingDemo = false;
    }

    sv_alternateticks.SetValue(0);

    std::string cmd =
        "sar_disable_challenge_stats_hud -1; hideconsole; playdemo \"" +
        demoPath + "\"";
    engine->ExecuteCommand(cmd.c_str(), false);
    setupSuccess.store(true);
    setupDone.store(true);
  });

  while (!setupDone.load()) {
    if (context->IsCancelled()) return grpc::Status::CANCELLED;
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
  }

  if (!setupSuccess.load()) {
    response->set_success(false);
    response->set_error_message("Failed to initialize rollout file writer");
    return grpc::Status::OK;
  }

  // Sleep cleanly on the server-side condition variable until recording
  // completes end-to-end
  std::unique_lock<std::mutex> lock(harness->recordingMutex);
  while (harness->isRecordingRollout.load()) {
    if (context->IsCancelled()) break;
    harness->recordingCV.wait_for(lock, std::chrono::milliseconds(50));
  }

  if (context->IsCancelled()) {
    // If canceled by client timeout, dispatch Stop to ensure file stream
    // flushes safely
    Scheduler::OnMainThread([]() {
      if (harness && harness->isRecordingRollout) {
        harness->rolloutRecorder->Stop();
        {
          std::lock_guard<std::mutex> lk(harness->recordingMutex);
          harness->isRecordingRollout = false;
          harness->wasPlayingDemo = false;
          harness->recordingCV.notify_all();
        }
        sv_alternateticks.SetValue(1);
      }
    });
    return grpc::Status::CANCELLED;
  }

  response->set_success(true);
  response->set_final_output_path(outputPath);
  response->set_recorded_ticks(harness->rolloutRecorder->recordedTicks);
  response->set_total_bytes(harness->rolloutRecorder->totalBytes);
  return grpc::Status::OK;
}
