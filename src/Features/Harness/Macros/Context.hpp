#pragma once

#include <grpcpp/grpcpp.h>

#include <cstdint>
#include <string>
#include <utility>

#include "Entity.hpp"
#include "Features/Harness/HarnessThread.hpp"
#include "Features/Harness/NavSkeleton.hpp"
#include "Features/Harness/harness.pb.h"
#include "Utils/SDK.hpp"

struct CEntInfo;

namespace macros {

namespace p2h = portal2_harness;

constexpr int kTickBatch = 4;
constexpr float kPitchLimit = 89.0f;
constexpr int kGoToMaxTicks = 400;
constexpr float kReachRadius = 48.0f;
constexpr int kSettle = 20;
constexpr int kReleaseDropSettle = 4;
constexpr float kGrabRange = 96.0f;
constexpr float kFloorNormalZ = 0.7f;
constexpr int kJumpHold = 2;

struct HeldInfo {
  ServerEnt* ent = nullptr;
  uint32_t key = 0;
  int mark = 0;
};

enum class DropStatus { DROPPED, STILL_HELD, CANCELLED };

struct FollowOutcome {
  p2h::ResultCode code = p2h::NO_ROUTE;
  bool reached = false;
  bool cancelled = false;
  bool exited = false;
  bool dead = false;
  bool launched = false;
  Vector launchVel{0, 0, 0};
  float dist2d = 0;
  float dist3d = 0;
  Vector finalFeet{0, 0, 0};
  uint8_t blockReason = NavSkeleton::NONE;
};

int Slot();
uint32_t PackEntKey(int index, uint16_t serial);
Vector FromProto(const p2h::Vector3& v);
void ToProto(const Vector& v, p2h::Vector3* out);
float NormalizeYaw(float yaw);

bool PlayerAlive(ServerEnt* pl);
bool PlayerEye(Vector* outEye);
bool ResolveMarkInfo(int mark, CEntInfo** outInfo, uint32_t* outKey = nullptr);
ServerEnt* EntFromKey(uint32_t key);
HeldInfo GetHeldEntity(ServerEnt* pl);
bool IsGrabbableClass(const char* cls);
bool IsButtonClass(const char* cls);
Vector EntityCenter(ServerEnt* se);
float HalfWidthXY(ServerEnt* e);
QAngle AimAnglesTo(const Vector& eye, const Vector& target);

void ClearFramebulk();
QAngle ApplyAbsoluteView(QAngle angles);
void SetMoveFramebulk(float side, float fwd, bool jump = false,
                      bool crouch = false);

struct ExecCtx {
  grpc::ServerContext* grpc = nullptr;
  int ticks = 0;

  void Step(int n) {
    if (n <= 0) return;
    AdvanceTicksBlocking(n);
    ticks += n;
  }

  template <class F>
  bool OnMain(F&& fn) {
    return RunOnMainThreadSync(grpc, std::forward<F>(fn));
  }

  p2h::MacroResult Make(bool ok, p2h::ResultCode code,
                        const std::string& detail = "") const {
    p2h::MacroResult r;
    r.set_ok(ok);
    r.set_code(code);
    if (!detail.empty()) r.set_detail(detail);
    r.set_ticks_elapsed(ticks);
    return r;
  }

  p2h::MacroResult MakeAt(bool ok, p2h::ResultCode code, const Vector& pt,
                          const std::string& detail = "", float residual = 0.0f,
                          float moved = 0.0f) const {
    p2h::MacroResult r = Make(ok, code, detail);
    ToProto(pt, r.mutable_resolved_point());
    if (residual != 0.0f) r.set_residual(residual);
    if (moved != 0.0f) r.set_moved_dist(moved);
    return r;
  }

  p2h::MacroResult Cancelled() const { return Make(false, p2h::CANCELLED); }
};

bool PulseUse(ExecCtx& ctx, int settle, QAngle view);
DropStatus DropHeld(ExecCtx& ctx, QAngle view, int settle);
DropStatus FreeGrab(ExecCtx& ctx, int settle);
void LookBackAt(ExecCtx& ctx, uint32_t entKey);
void SeatEntity(void* ent, const Vector& origin, const QAngle& angles,
                const Vector& vel = Vector{0, 0, 0});

FollowOutcome FollowTo(ExecCtx& ctx, const Vector& dest, float reachRadius,
                       int tickBudget);

p2h::MacroResult HandleGoTo(ExecCtx& ctx, const p2h::GoToCmd& cmd);
p2h::MacroResult HandleMove(ExecCtx& ctx, const p2h::MoveCmd& cmd);
p2h::MacroResult HandleLook(ExecCtx& ctx, const p2h::LookCmd& cmd);
p2h::MacroResult HandleWait(ExecCtx& ctx, const p2h::WaitCmd& cmd);
p2h::MacroResult HandleUse(ExecCtx& ctx, const p2h::UseCmd& cmd);
p2h::MacroResult HandlePlace(ExecCtx& ctx, const p2h::PlaceCmd& cmd);
p2h::MacroResult HandleShoot(ExecCtx& ctx, const p2h::ShootPortalCmd& cmd);
p2h::MacroResult HandleTraverse(ExecCtx& ctx, const p2h::TraverseCmd& cmd);

}  // namespace macros
