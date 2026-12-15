#include <algorithm>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

#include "Entity.hpp"
#include "EntitySnapshotter.hpp"
#include "Features/EntityList.hpp"
#include "Features/Session.hpp"
#include "Harness.hpp"
#include "HarnessThread.hpp"
#include "LaserGeometry.hpp"
#include "MarkTable.hpp"
#include "Modules/Client.hpp"
#include "Modules/Engine.hpp"
#include "Modules/Server.hpp"
#include "Offsets.hpp"
#include "PortalRead.hpp"
#include "PuzzleAnnotate.hpp"
#include "PuzzleExit.hpp"
#include "SurfaceMarkTable.hpp"
#include "Utils/Memory.hpp"
#include "Utils/SDK.hpp"

namespace {
template <typename T>
inline T GetFieldValue(const uint8_t* buf, const ClassLayout& layout,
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

void PopulateEntityStateProto(portal2_harness::EntityState* protoState,
                              int entityIndex, const EntitySlot& slot,
                              const ClassLayout& layout,
                              const std::vector<HdemFieldDef>& allFields,
                              const std::vector<uint8_t>* lastFieldValues,
                              int mark, bool visible, bool seen) {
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
          if (len < val.size()) val.resize(len);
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
          fieldProto->set_int_val(static_cast<int32_t>(bytes[0]));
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

  if (entityList && (slot.className == "trigger_catapult" ||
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

portal2_harness::PaintPower ReadActivePaintPower(ServerEnt* pl) {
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
}  // namespace

bool Portal2HarnessImpl::InternalObserve(portal2_harness::GameState* response) {
  if (IsHarnessOffMainThread()) {
    bool ok = false;
    RunOnMainThreadSync(nullptr,
                        [&]() { ok = this->InternalObserve(response); });
    return ok;
  }

  if (!session->isRunning) return false;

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

  QAngle angles = engine->GetAngles(0);

  if (engine->demoplayer->IsPlaying()) {
    int serverTick = engine->demoplayer->GetTick();
    response->set_server_tick(serverTick);
    void* player = client->GetPlayer(1);
    if (!player) return false;
    ClientEnt* pl = static_cast<ClientEnt*>(player);
    setVec(response->mutable_position(), pl->abs_origin());
    setVec(response->mutable_velocity(), pl->abs_velocity());
    response->set_health(100);
    response->set_is_crouching(pl->ducked());
    response->mutable_camera()->set_x(angles.x);
    response->mutable_camera()->set_y(angles.y);
    response->mutable_camera()->set_z(angles.z);
    return true;
  }

  void* player = server->GetPlayer(1);
  if (!player) return false;

  ServerEnt* pl = static_cast<ServerEnt*>(player);
  Vector position = pl->abs_origin();
  Vector eyePos = position + server->GetViewOffset(pl) +
                  server->GetPortalLocal(pl).m_vEyeOffset;
  int serverTick = server->gpGlobals->tickcount;

  setVec(response->mutable_position(), position);
  setVec(response->mutable_eye_pos(), eyePos);
  setVec(response->mutable_velocity(), pl->abs_velocity());
  response->mutable_camera()->set_x(angles.x);
  response->mutable_camera()->set_y(angles.y);
  response->mutable_camera()->set_z(angles.z);
  response->set_health(pl->field<int>("m_iHealth"));
  response->set_is_crouching(pl->ducked());
  response->set_server_tick(serverTick);

  CBaseHandle held = pl->field<CBaseHandle>("m_hAttachedObject");
  if (held) {
    response->set_held_mark(markTable.GetMark(
        held.GetEntryIndex(), static_cast<uint16_t>(held.GetSerialNumber())));
  }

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
    if (observeLastVersion.size() !=
        static_cast<size_t>(Offsets::NUM_ENT_ENTRIES)) {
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

      if (isAlive) {
        int mark = markTable.GetMark(i, slot.serial);
        bool visible = (mark > 0) ? SeenTracker::IsEntityVisible(mark) : false;
        bool seen = (mark > 0) ? SeenTracker::IsEntitySeen(mark) : false;
        if (egocentric && !seen) continue;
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
