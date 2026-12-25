#include "Harness.hpp"

#include <grpc/impl/channel_arg_names.h>

#include <array>
#include <climits>
#include <string>

#include "EntitySnapshotter.hpp"
#include "Event.hpp"
#include "Features/Session.hpp"
#include "Features/Tas/TasController.hpp"
#include "Features/Tas/TasPlayer.hpp"
#include "Features/Tas/TasScript.hpp"
#include "MarkTable.hpp"
#include "Modules/Client.hpp"
#include "Modules/Console.hpp"
#include "Modules/Engine.hpp"
#include "Modules/Server.hpp"
#include "PuzzleAnnotate.hpp"
#include "SAR.hpp"
#include "Scheduler.hpp"
#include "Utils/SDK.hpp"

void** g_harness_videomode_ptr = nullptr;

void Portal2Harness_InitVideoMode(void** videomode) {
  g_harness_videomode_ptr = videomode;
}

Harness* harness;

const int HARNESS_WARMUP_TICKS = 256;

// ================================================================
// Helpers
// ================================================================

// Two framebulks: a default at tick 0 (the one we update), and a sentinel at a
// very high tick so lastTick stays huge and TasPlayer::Update never auto-stops.
static TasPlaybackInfo BuildHarnessPlaybackInfo() {
  TasPlaybackInfo info;

  // Start immediately, no map change.
  info.slots[0].header.version = 5;
  info.slots[0].header.startInfo.isNext = false;
  info.slots[0].header.startInfo.type = StartImmediately;
  info.slots[0].header.startInfo.param = "";
  info.slots[0].header.rngManipFile = "";

  // Raw playback: skip TAS tool processing.
  info.slots[0].forceRawPlayback = true;
  info.slots[0].loadedFromFile = false;
  info.slots[0].name = "harness";

  // Default framebulk at tick 0 (do nothing)
  TasFramebulk fb0;
  fb0.tick = 0;
  fb0.moveAnalog = {0, 0, 0};
  fb0.viewAnalog = {0, 0, 0};
  for (int i = 0; i < TAS_CONTROLLER_INPUT_COUNT; i++) {
    fb0.buttonStates[i] = false;
  }
  info.slots[0].framebulks.push_back(fb0);

  // Sentinel framebulk at a very high tick to prevent auto-stop
  TasFramebulk fbSentinel;
  fbSentinel.tick = INT_MAX / 2;
  fbSentinel.moveAnalog = {0, 0, 0};
  fbSentinel.viewAnalog = {0, 0, 0};
  for (int i = 0; i < TAS_CONTROLLER_INPUT_COUNT; i++) {
    fbSentinel.buttonStates[i] = false;
  }
  info.slots[0].framebulks.push_back(fbSentinel);

  // Slot 1 unused (single player)
  info.coopControlSlot = -1;

  return info;
}

// ================================================================
// Harness implementation
// ================================================================

static void ActivateHarnessTasPlayer() {
  if (!tasPlayer || !tasControllers[0]) {
    console->Warning("Harness: TasPlayer or TasController not initialized!\n");
    return;
  }

  console->Print("Harness: Activating TasPlayer with harness framebulks...\n");
  TasPlaybackInfo info = BuildHarnessPlaybackInfo();
  tasPlayer->Activate(info);
  // TasPlayer::Update() calls Start()/PostStart() on later frames, which set
  // in_forceuser and enable the controller.
}

void Harness::ForceAlternateTicksOff() {
  if (!this->IsEnabled() || !sv_alternateticks) return;
  if (this->savedAlternateTicks < 0) {
    this->savedAlternateTicks = sv_alternateticks.GetInt();
  }
  if (sv_alternateticks.GetBool()) {
    sv_alternateticks.SetValue(0);
  }
}

void Harness::RestoreAlternateTicks() {
  if (!sv_alternateticks || this->savedAlternateTicks < 0) return;
  sv_alternateticks.SetValue(this->savedAlternateTicks);
  this->savedAlternateTicks = -1;
}

static void sar_harness_callback(void* var, const char* pOldValue,
                                 float flOldValue) {
  if (harness->IsEnabled()) {
    console->Print("Harness enabled. Initializing gRPC server thread...\n");
    harness->ForceAlternateTicksOff();
    harness->StartServer();

    // Harness enabled mid-game: activate TasPlayer and start warmup now.
    if (session->isRunning) {
      ActivateHarnessTasPlayer();
      harness->warmupTicksRemaining = HARNESS_WARMUP_TICKS;
      harness->harnessControlActive = false;
    }
  } else {
    console->Print("Harness disabled. Shutting down gRPC server...\n");
    {
      std::lock_guard<std::mutex> lock(harness->tickMutex);
      harness->harnessControlActive = false;
      harness->warmupTicksRemaining = 0;
      harness->ticksRemaining = 0;
      harness->tickCV.notify_all();
    }
    if (tasPlayer && tasPlayer->IsActive()) {
      Scheduler::OnMainThread([]() { tasPlayer->Stop(true); });
    }
    harness->StopServer();
    harness->RestoreAlternateTicks();
  }
}

Harness::Harness()
    : enabled("sar_harness", "0", "Enables the Harness feature.\n", 0,
              sar_harness_callback),
      instanceId("sar_harness_instance", "0",
                 "Instance index N for multi-instance eval.\n"
                 "Derives gRPC port as 50000+N and SHM name as\n"
                 "portal2_harness_framebuffer_N.\n") {
  this->hasLoaded = true;
  this->entitySnapshotter = new EntitySnapshotter();
}

Harness::~Harness() {
  this->RestoreAlternateTicks();
  harness = nullptr;

  if (tasPlayer && tasPlayer->IsActive()) {
    tasPlayer->Stop(true);
  }

  this->StopServer();
  delete this->entitySnapshotter;
}

void Harness::StartServer() {
  if (this->shouldRun) return;
  this->shouldRun = true;
  this->serverThread = std::thread([this] {
    int instanceN = this->instanceId.GetInt();
    int port = 50000 + instanceN;
    std::string server_address = "0.0.0.0:" + std::to_string(port);
    console->Print(
        "Harness: gRPC server thread started (instance=%d, port=%d)\n",
        instanceN, port);
    Portal2HarnessImpl service;

    grpc::ServerBuilder builder;
    builder.AddListeningPort(server_address, grpc::InsecureServerCredentials());
    builder.RegisterService(&service);

    // Survive minutes of client think-time: tolerate the client's keepalive
    // pings and never idle- or age-close the connection.
    builder.AddChannelArgument(
        GRPC_ARG_HTTP2_MIN_RECV_PING_INTERVAL_WITHOUT_DATA_MS, 10000);
    builder.AddChannelArgument(GRPC_ARG_MAX_CONNECTION_IDLE_MS, INT_MAX);
    builder.AddChannelArgument(GRPC_ARG_MAX_CONNECTION_AGE_MS, INT_MAX);

    this->server = builder.BuildAndStart();
    if (this->server) {
      console->Print("Harness gRPC server listening on %s\n",
                     server_address.c_str());
      while (this->shouldRun) {
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
      }
      // server->Shutdown() is called by StopServer()
    } else {
      console->Warning("Failed to start Harness gRPC server!\n");
      this->shouldRun = false;
    }
  });
}

void Harness::StopServer() {
  if (!this->shouldRun) return;
  this->shouldRun = false;

  // Wake any threads blocked on the tick/reset condvars (Act, Reset).
  this->harnessControlActive = false;
  this->ticksRemaining = 0;
  this->warmupTicksRemaining = 0;
  {
    std::lock_guard<std::mutex> lock(this->tickMutex);
    this->tickCV.notify_all();
  }
  {
    std::lock_guard<std::mutex> lock(this->restoreMutex);
    this->hasPendingRestore = false;
    this->pendingRestore.Clear();
  }
  {
    std::lock_guard<std::mutex> lock(this->resetMutex);
    this->resetCV.notify_all();
  }

  // Shut down the gRPC server, terminating any in-flight RPCs.
  if (this->server) {
    auto deadline = std::chrono::system_clock::now() + std::chrono::seconds(1);
    this->server->Shutdown(deadline);
    this->server.reset();
  }

  // Detach the server thread — during process exit, joining can hang
  // if gRPC internals are still cleaning up
  if (this->serverThread.joinable()) {
    this->serverThread.detach();
  }
}

// ================================================================
// Event handlers
// ================================================================

ON_EVENT(SESSION_START) {
  bool restoring = false;
  portal2_harness::HarnessSaveState restoreState;
  if (harness) {
    std::lock_guard<std::mutex> lock(harness->restoreMutex);
    if (harness->hasPendingRestore) {
      restoring = true;
      restoreState = std::move(harness->pendingRestore);
      harness->pendingRestore.Clear();
      harness->hasPendingRestore = false;
    }
  }

  if (restoring) {
    if (harness->entitySnapshotter) {
      delete harness->entitySnapshotter;
      harness->entitySnapshotter = new EntitySnapshotter();
      harness->entitySnapshotter->DiscoverSchema();
    }
    markTable.Restore(restoreState.mark_table());
    SeenTracker::Restore(restoreState.seen_state());
  } else {
    if (harness && harness->entitySnapshotter) {
      harness->entitySnapshotter->DiscoverSchema();
    }
    markTable.Clear();
    SeenTracker::Clear();
  }

  if (!harness || !harness->IsEnabled()) return;

  harness->ForceAlternateTicksOff();
  Variable("closecaption").SetValue(0);
  Variable("cc_subtitles").SetValue(0);

  int warmupTicks =
      restoring ? Harness::LOAD_WARMUP_TICKS : HARNESS_WARMUP_TICKS;
  console->Print(
      "Harness: Session started, activating TasPlayer and starting %d warmup "
      "ticks...\n",
      warmupTicks);

  ActivateHarnessTasPlayer();
  harness->warmupTicksRemaining = warmupTicks;
  {
    std::lock_guard<std::mutex> lock(harness->tickMutex);
    harness->harnessControlActive = false;
    harness->ticksRemaining = 0;
    harness->tickCV.notify_all();
  }
}

ON_EVENT(PRE_TICK) {
  if (!harness || !harness->IsEnabled()) return;
  if (!harness->harnessControlActive && harness->warmupTicksRemaining <= 0)
    return;

  if (harness->warmupTicksRemaining > 0) {
    harness->warmupTicksRemaining--;
    if (harness->warmupTicksRemaining == 0) {
      console->Print(
          "Harness: Warmup complete, pausing game and waiting for harness "
          "calls...\n");
      harness->ForceAlternateTicksOff();
      engine->SetAdvancing(true);
      harness->harnessControlActive = true;

      {
        std::lock_guard<std::mutex> lock(harness->resetMutex);
        harness->resetCV.notify_one();
      }
    }
    return;
  }

  if (harness->ticksRemaining > 0) {
    harness->ticksRemaining--;
    if (harness->ticksRemaining <= 0) {
      std::lock_guard<std::mutex> lock(harness->tickMutex);
      harness->tickCV.notify_one();
    }
  }
}

ON_EVENT(POST_TICK) {
  if (!harness || !harness->entitySnapshotter || !harness->IsEnabled()) return;
  if (!engine || !engine->hoststate || !server || !server->gpGlobals) return;
  if (!engine->hoststate->m_activeGame) return;

  harness->entitySnapshotter->Update();
}
