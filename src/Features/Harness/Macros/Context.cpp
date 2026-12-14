#include "Context.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <memory>

#include "Features/EntityList.hpp"
#include "Features/Harness/MarkTable.hpp"
#include "Features/Tas/TasController.hpp"
#include "Features/Tas/TasPlayer.hpp"
#include "Features/Tas/TasScript.hpp"
#include "Modules/Engine.hpp"
#include "Modules/Server.hpp"
#include "Offsets.hpp"
#include "Utils/Math.hpp"
#include "Utils/Memory.hpp"
#include "Utils/SDK/EntityEdict.hpp"

namespace macros {

namespace {
constexpr int kUseHoldTicks = 3;
constexpr int kDropTries = 3;
}  // namespace

int Slot() { return GET_SLOT(); }

uint32_t PackEntKey(int index, uint16_t serial) {
  return (static_cast<uint32_t>(index) << 16) | serial;
}

Vector FromProto(const p2h::Vector3& v) { return Vector{v.x(), v.y(), v.z()}; }

void ToProto(const Vector& v, p2h::Vector3* out) {
  out->set_x(v.x);
  out->set_y(v.y);
  out->set_z(v.z);
}

float NormalizeYaw(float yaw) {
  yaw = std::fmod(yaw, 360.0f);
  if (yaw > 180.0f) yaw -= 360.0f;
  if (yaw < -180.0f) yaw += 360.0f;
  return yaw;
}

bool PlayerAlive(ServerEnt* pl) {
  return pl && pl->field<int>("m_iHealth") > 0;
}

bool PlayerEye(Vector* outEye) {
  ServerEnt* pl = server->GetPlayer(1);
  if (!pl) return false;
  *outEye = pl->abs_origin() + server->GetViewOffset(pl) +
            server->GetPortalLocal(pl).m_vEyeOffset;
  return true;
}

bool ResolveMarkInfo(int mark, CEntInfo** outInfo, uint32_t* outKey) {
  if (mark <= 0) return false;
  auto [index, serial] = markTable.GetEntityFromMark(mark);
  if (index < 0) return false;
  CEntInfo* info = entityList->GetEntityInfoByIndex(index);
  if (!info || !info->m_pEntity ||
      static_cast<uint16_t>(info->m_SerialNumber) != serial)
    return false;
  *outInfo = info;
  if (outKey) *outKey = PackEntKey(index, serial);
  return true;
}

ServerEnt* EntFromKey(uint32_t key) {
  if (!key) return nullptr;
  int index = static_cast<int>(key >> 16);
  uint16_t serial = static_cast<uint16_t>(key & 0xFFFF);
  CEntInfo* info = entityList->GetEntityInfoByIndex(index);
  if (!info || !info->m_pEntity ||
      static_cast<uint16_t>(info->m_SerialNumber) != serial)
    return nullptr;
  return SE(info->m_pEntity);
}

HeldInfo GetHeldEntity(ServerEnt* pl) {
  HeldInfo out;
  if (!pl) return out;
  CBaseHandle h = pl->field<CBaseHandle>("m_hAttachedObject");
  if (!h) return out;
  int idx = h.GetEntryIndex();
  uint16_t ser = static_cast<uint16_t>(h.GetSerialNumber());
  CEntInfo* info = entityList->GetEntityInfoByIndex(idx);
  if (!info || !info->m_pEntity ||
      static_cast<uint16_t>(info->m_SerialNumber) != ser)
    return out;
  out.ent = SE(info->m_pEntity);
  out.key = PackEntKey(idx, ser);
  out.mark = markTable.GetMark(idx, ser);
  return out;
}

bool IsGrabbableClass(const char* cls) {
  if (!cls) return false;
  return !std::strcmp(cls, "prop_weighted_cube") ||
         !std::strcmp(cls, "prop_monster_box") ||
         !std::strcmp(cls, "npc_portal_turret_floor");
}

bool IsButtonClass(const char* cls) {
  if (!cls) return false;
  return !std::strcmp(cls, "prop_floor_button") ||
         !std::strcmp(cls, "prop_floor_cube_button") ||
         !std::strcmp(cls, "prop_floor_ball_button") ||
         !std::strcmp(cls, "prop_under_floor_button");
}

Vector EntityCenter(ServerEnt* se) {
  ICollideable& coll = se->collision();
  return se->abs_origin() + (coll.OBBMins() + coll.OBBMaxs()) * 0.5f;
}

float HalfWidthXY(ServerEnt* e) {
  ICollideable& c = e->collision();
  Vector mn = c.OBBMins(), mx = c.OBBMaxs();
  return 0.5f * Vector{mx.x - mn.x, mx.y - mn.y, 0}.Length2D();
}

QAngle AimAnglesTo(const Vector& eye, const Vector& target) {
  Vector forward = target - eye;
  if (forward.Length() < 1e-3f) return engine->GetAngles(Slot());
  Vector up{0, 0, 1};
  QAngle a{0, 0, 0};
  Math::VectorAngles(forward, up, &a);
  a.z = 0;
  return a;
}

void ClearFramebulk() {
  TasFramebulk& fb = tasPlayer->playbackInfo.slots[0].framebulks[0];
  fb.moveAnalog = {0, 0, 0};
  fb.viewAnalog = {0, 0, 0};
  for (int i = 0; i < TAS_CONTROLLER_INPUT_COUNT; ++i)
    fb.buttonStates[i] = false;
}

QAngle ApplyAbsoluteView(QAngle angles) {
  angles.x = std::clamp(angles.x, -kPitchLimit, kPitchLimit);
  angles.y = NormalizeYaw(angles.y);
  angles.z = 0;
  ClearFramebulk();
  engine->SetAngles(Slot(), angles);
  return angles;
}

void SetMoveFramebulk(float side, float fwd, bool jump, bool crouch) {
  TasFramebulk& fb = tasPlayer->playbackInfo.slots[0].framebulks[0];
  fb.moveAnalog = {side, fwd, 0};
  fb.viewAnalog = {0, 0, 0};
  for (int i = 0; i < TAS_CONTROLLER_INPUT_COUNT; ++i)
    fb.buttonStates[i] = false;
  fb.buttonStates[Jump] = jump;
  fb.buttonStates[Crouch] = crouch;
}

// Re-asserts view across settle batches because SetAngles drifts pitch upward.
bool PulseUse(ExecCtx& ctx, int settle, QAngle view) {
  if (!ctx.OnMain([view]() {
        ApplyAbsoluteView(view);
        tasPlayer->playbackInfo.slots[0].framebulks[0].buttonStates[Use] = true;
      }))
    return false;
  ctx.Step(kUseHoldTicks);
  for (int done = 0; done < settle; done += kTickBatch) {
    int batch = std::min(kTickBatch, settle - done);
    if (!ctx.OnMain([view]() { ApplyAbsoluteView(view); })) return false;
    ctx.Step(batch);
  }
  return true;
}

DropStatus DropHeld(ExecCtx& ctx, QAngle view, int settle) {
  for (int attempt = 0; attempt < kDropTries; ++attempt) {
    if (!PulseUse(ctx, settle, view)) return DropStatus::CANCELLED;
    auto holding = std::make_shared<bool>(true);
    if (!ctx.OnMain([holding]() {
          *holding = GetHeldEntity(server->GetPlayer(1)).ent != nullptr;
        }))
      return DropStatus::CANCELLED;
    if (!*holding) return DropStatus::DROPPED;
  }
  return DropStatus::STILL_HELD;
}

// Steep-down views wedge a held prop into the floor so +use refuses release.
DropStatus FreeGrab(ExecCtx& ctx, int settle) {
  static constexpr QAngle kFreeViews[] = {
      {-55, 0, 0}, {-80, 0, 0}, {0, 180, 0}, {0, 0, 0}};
  for (const QAngle& fv : kFreeViews) {
    auto view = std::make_shared<QAngle>();
    if (!ctx.OnMain([view, fv]() {
          QAngle cur = engine->GetAngles(Slot());
          *view = ApplyAbsoluteView(QAngle{fv.x, cur.y + fv.y, 0});
        }))
      return DropStatus::CANCELLED;
    DropStatus st = DropHeld(ctx, *view, settle);
    if (st != DropStatus::STILL_HELD) return st;
  }
  return DropStatus::STILL_HELD;
}

void LookBackAt(ExecCtx& ctx, uint32_t entKey) {
  if (!ctx.OnMain([entKey]() {
        Vector eye;
        ServerEnt* ent = EntFromKey(entKey);
        if (ent && PlayerEye(&eye))
          ApplyAbsoluteView(AimAnglesTo(eye, EntityCenter(ent)));
      }))
    return;
  ctx.Step(1);
}

void SeatEntity(void* ent, const Vector& origin, const QAngle& angles,
                const Vector& vel) {
  using _Teleport =
      void(__rescall*)(void* ent, const Vector* pos, const QAngle* ang,
                       const Vector* vel, bool slowAccurate);
  _Teleport Teleport = Memory::VMT<_Teleport>(ent, Offsets::StartTouch + 11);
  Teleport(ent, &origin, &angles, &vel, true);
  IPhysicsObject* phys = SE(ent)->collision().GetVPhysicsObject();
  if (phys) {
    Vector zero{0, 0, 0};
    using _SetVelocity = void(__rescall*)(void*, const Vector*, const Vector*);
    _SetVelocity SetVelocity =
        Memory::VMT<_SetVelocity>(phys, Offsets::SetVelocity);
    SetVelocity(phys, &vel, &zero);
  }
}

}  // namespace macros
