#include <array>
#include <atomic>
#include <cmath>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <utility>

#include "Cheats.hpp"
#include "Event.hpp"
#include "Features/Session.hpp"
#include "Features/Tas/TasPlayer.hpp"
#include "Features/Tas/TasScript.hpp"
#include "Harness.hpp"
#include "HarnessRaycast.hpp"
#include "HarnessThread.hpp"
#include "MacroExecutor.hpp"
#include "Modules/Console.hpp"
#include "Modules/Engine.hpp"
#include "Modules/EngineDemoRecorder.hpp"
#include "Offsets.hpp"
#include "PuzzleAnnotate.hpp"
#include "SAR.hpp"
#include "SaveState.hpp"
#include "Scheduler.hpp"
#include "Utils/Memory.hpp"
#include "Utils/SDK.hpp"

extern void** g_harness_videomode_ptr;
#define g_harness_videomode g_harness_videomode_ptr

namespace {
constexpr int kFrameSyncTicks = 1;
constexpr float kGrabRange = 96.0f;
constexpr float kPlayerEyeZ = 64.0f;

std::atomic<bool> g_mainThreadRecorded{false};
std::thread::id g_mainThreadId;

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
}  // namespace

bool IsHarnessOffMainThread() {
  return g_mainThreadRecorded.load(std::memory_order_acquire) &&
         std::this_thread::get_id() != g_mainThreadId;
}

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
        *ok = ExecuteHarnessRaycast(yaw, pitch, ignoreTransparent, out.get());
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

bool Portal2HarnessImpl::ExecuteRawAction(
    const portal2_harness::ActionRequest& request, std::string* error) {
  if (!session->isRunning) {
    *error = "No session running";
    return false;
  }
  if (!harness->harnessControlActive) {
    *error = "Harness control not active (warmup may not be complete)";
    return false;
  }
  if (!tasPlayer || !tasPlayer->IsActive()) {
    *error = "TasPlayer not active";
    return false;
  }

  int numTicks = request.num_ticks();
  if (numTicks <= 0) numTicks = 1;

  float moveX = 0.0f;
  float moveY = 0.0f;
  if (request.key_forward()) moveY += 1.0f;
  if (request.key_backward()) moveY -= 1.0f;
  if (request.key_right()) moveX += 1.0f;
  if (request.key_left()) moveX -= 1.0f;

  float viewX = request.mouse_dx();
  float viewY = request.mouse_dy();

  std::array<bool, TAS_CONTROLLER_INPUT_COUNT> buttons = {false};
  if (request.key_jump()) buttons[Jump] = true;
  if (request.key_crouch()) buttons[Crouch] = true;
  if (request.key_use()) buttons[Use] = true;
  if (request.key_zoomin()) buttons[Zoom] = true;
  if (request.key_zoomout()) buttons[Zoom] = true;
  if (request.portal_primary()) buttons[FireBlue] = true;
  if (request.portal_secondary()) buttons[FireOrange] = true;

  Scheduler::OnMainThread([=]() {
    TasFramebulk& fb = tasPlayer->playbackInfo.slots[0].framebulks[0];
    fb.moveAnalog = {moveX, moveY, 0};
    fb.viewAnalog = {viewX, viewY, 0};
    for (int i = 0; i < TAS_CONTROLLER_INPUT_COUNT; i++) {
      fb.buttonStates[i] = buttons[i];
    }
  });

  AdvanceTicksBlocking(numTicks);
  return true;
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

  Scheduler::OnMainThread(
      [cmd]() { engine->ExecuteCommand(cmd.c_str(), true); });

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

  harness->harnessControlActive = false;
  harness->warmupTicksRemaining = 0;
  harness->ticksRemaining = 0;

  {
    std::lock_guard<std::mutex> lock(harness->tickMutex);
    harness->tickCV.notify_all();
  }

  Scheduler::OnMainThread([mapName]() {
    engine->SetAdvancing(false);

    if (engine && engine->demorecorder) {
      if (sar_autorecord.GetInt() != 0) {
        sar_autorecord.SetValue(0);
      }
      bool activeRec = engine->demorecorder->isRecordingDemo ||
                       (engine->demorecorder->m_bRecording &&
                        *engine->demorecorder->m_bRecording);
      if (activeRec && engine->demorecorder->s_ClientDemoRecorder) {
        engine->demorecorder->Stop();
      }
    }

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
        *g_harness_videomode, 0, 0, sw, sh, shm.GetBuffer(), 2);
  });
}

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

  this->ResetObserveState();

  portal2_harness::AgentMessage req;
  while (stream->Read(&req)) {
    portal2_harness::EnvironmentMessage env_msg;
    env_msg.set_success(true);

    if (req.has_macro()) {
      this->ExecuteMacro(context, &req.macro(), env_msg.mutable_macro_result());
    } else {
      std::string err;
      if (!this->ExecuteRawAction(req.action(), &err)) {
        env_msg.set_success(false);
        env_msg.set_error_message(err);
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
