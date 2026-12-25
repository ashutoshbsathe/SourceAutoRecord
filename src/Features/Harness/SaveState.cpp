#include "SaveState.hpp"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <utility>

#include "Entity.hpp"
#include "Features/Session.hpp"
#include "Features/Tas/TasPlayer.hpp"
#include "Harness.hpp"
#include "HarnessThread.hpp"
#include "MarkTable.hpp"
#include "Modules/Engine.hpp"
#include "Modules/FileSystem.hpp"
#include "Modules/Server.hpp"
#include "PuzzleAnnotate.hpp"
#include "PuzzleExit.hpp"
#include "Scheduler.hpp"

namespace HarnessSave {
namespace {

constexpr uint32_t kSaveFormatVersion = 1;
constexpr int kTickTimeoutMs = 5000;
constexpr int kSaveFlushTimeoutMs = 3000;
constexpr int kLoadTimeoutMs = 30000;

bool IsValidTag(const std::string& tag) {
  if (tag.empty()) return false;
  for (unsigned char c : tag) {
    bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
              (c >= '0' && c <= '9') || c == '_' || c == '-';
    if (!ok) return false;
  }
  return true;
}

std::filesystem::path ResolveSaveDir() {
  if (!engine || !engine->GetGameDirectory) return {};
  const char* gameDir = engine->GetGameDirectory();
  if (!gameDir || !*gameDir) return {};

  std::filesystem::path base(gameDir);
  if (engine->GetSaveDirName) {
    const char* raw = engine->GetSaveDirName();
    if (fileSystem && raw && std::strlen(raw) >= 4) {
      std::string sub = fileSystem->GetSaveDirectory();
      if (!sub.empty()) return base / sub;
    }
    if (raw && *raw) return base / raw;
  }

  std::error_code ec;
  if (std::filesystem::is_directory(base / "SAVE", ec)) return base / "SAVE";
  if (std::filesystem::is_directory(base / "save", ec)) return base / "save";
  return base / "SAVE";
}

struct TempSaveGuard {
  std::filesystem::path stem;

  void Cleanup() {
    if (stem.empty()) return;
    std::error_code ec;
    for (const char* ext : {".sav", ".tga", ".jpg"}) {
      std::filesystem::path p = stem;
      p += ext;
      std::filesystem::remove(p, ec);
    }
  }

  void Reset(std::filesystem::path nextStem) {
    if (nextStem == stem) return;
    Cleanup();
    stem = std::move(nextStem);
  }

  ~TempSaveGuard() { Cleanup(); }
};

bool AdvanceNeutralTick(grpc::ServerContext* context) {
  harness->ticksRemaining = 1;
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
    if (!harness || !harness->IsEnabled()) return;
    harness->ForceAlternateTicksOff();
    engine->AdvanceTick();
  });

  auto deadline = std::chrono::steady_clock::now() +
                  std::chrono::milliseconds(kTickTimeoutMs);
  std::unique_lock<std::mutex> lock(harness->tickMutex);
  while (harness->ticksRemaining > 0) {
    if ((context && context->IsCancelled()) || !harness->harnessControlActive) {
      harness->ticksRemaining = 0;
      return false;
    }
    auto now = std::chrono::steady_clock::now();
    if (now >= deadline) {
      harness->ticksRemaining = 0;
      return false;
    }
    auto nextWake = std::min(deadline, now + std::chrono::milliseconds(50));
    harness->tickCV.wait_until(lock, nextWake, []() {
      return harness->ticksRemaining <= 0 || !harness->harnessControlActive;
    });
  }
  return true;
}

bool ReadAllBytes(const std::filesystem::path& path, std::string* out,
                  std::string* err) {
  std::ifstream in(path, std::ios::binary | std::ios::ate);
  if (!in.is_open()) {
    *err = "Failed to open file: " + path.string();
    return false;
  }
  std::streamsize sz = in.tellg();
  if (sz <= 0) {
    *err = "File is empty: " + path.string();
    return false;
  }
  out->resize(static_cast<size_t>(sz));
  in.seekg(0, std::ios::beg);
  if (!in.read(out->data(), sz)) {
    *err = "Failed to read file: " + path.string();
    return false;
  }
  return true;
}

bool WriteAllBytes(const std::filesystem::path& path, const std::string& data,
                   std::string* err) {
  std::ofstream out(path, std::ios::binary | std::ios::trunc);
  if (!out.is_open()) {
    *err = "Failed to open file for writing: " + path.string();
    return false;
  }
  out.write(data.data(), static_cast<std::streamsize>(data.size()));
  out.flush();
  if (!out.good()) {
    *err = "Failed to write file: " + path.string();
    return false;
  }
  out.close();
  return true;
}

bool WaitAndReadSav(grpc::ServerContext* context,
                    const std::filesystem::path& path, std::string* out,
                    std::string* err) {
  auto deadline = std::chrono::steady_clock::now() +
                  std::chrono::milliseconds(kSaveFlushTimeoutMs);
  uintmax_t lastSize = 0;
  int extraTicks = 0;

  while (true) {
    if (context && context->IsCancelled()) {
      *err = "Cancelled while waiting for save flush";
      return false;
    }

    std::error_code ec;
    uintmax_t sz = std::filesystem::exists(path, ec)
                       ? std::filesystem::file_size(path, ec)
                       : 0;
    if (!ec && sz >= 16) {
      if (sz == lastSize) {
        if (ReadAllBytes(path, out, err) && out->size() >= 4 &&
            std::memcmp(out->data(), "JSAV", 4) == 0) {
          return true;
        }
      }
      lastSize = sz;
    } else if (extraTicks < 3) {
      // Some Source builds flush pending save commands on a subsequent tick.
      AdvanceNeutralTick(context);
      ++extraTicks;
    }

    if (std::chrono::steady_clock::now() >= deadline) {
      if (!ReadAllBytes(path, out, err)) return false;
      if (out->size() < 4 || std::memcmp(out->data(), "JSAV", 4) != 0) {
        *err = "Save file missing JSAV header: " + path.string();
        return false;
      }
      return true;
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(15));
  }
}

void ClearPendingRestore() {
  if (!harness) return;
  std::lock_guard<std::mutex> lock(harness->restoreMutex);
  harness->hasPendingRestore = false;
  harness->pendingRestore.Clear();
}

}  // namespace

grpc::Status SaveState(Portal2HarnessImpl* impl, grpc::ServerContext* context,
                       const portal2_harness::SaveRequest* request,
                       portal2_harness::SaveResponse* response) {
  if (!impl || !request || !response) {
    return grpc::Status(grpc::StatusCode::INVALID_ARGUMENT, "Null argument");
  }

  if (request->save_dir().empty()) {
    response->set_ok(false);
    response->set_error("Empty save_dir");
    return grpc::Status::OK;
  }
  const std::string& tag = request->tag();
  if (!IsValidTag(tag)) {
    response->set_ok(false);
    response->set_error("Invalid tag (must match [A-Za-z0-9_-]+)");
    return grpc::Status::OK;
  }
  if (!harness || !harness->IsEnabled()) {
    response->set_ok(false);
    response->set_error("Harness not enabled");
    return grpc::Status::OK;
  }
  if (!session || !session->isRunning) {
    response->set_ok(false);
    response->set_error("No active session");
    return grpc::Status::OK;
  }
  if (!harness->harnessControlActive) {
    response->set_ok(false);
    response->set_error("Harness control not active");
    return grpc::Status::OK;
  }
  if (PuzzleExit::Get()) {
    response->set_ok(false);
    response->set_error("Chamber already solved");
    return grpc::Status::OK;
  }

  struct Preflight {
    bool ok = false;
    std::string error;
    std::filesystem::path saveDir;
  };
  auto preflight = std::make_shared<Preflight>();
  if (!RunOnMainThreadSync(context, [preflight]() {
        if (!session || !session->isRunning) {
          preflight->error = "No active session";
          return;
        }
        if (engine && engine->demoplayer && engine->demoplayer->IsPlaying()) {
          preflight->error = "Cannot save during demo playback";
          return;
        }
        if (PuzzleExit::Get()) {
          preflight->error = "Chamber already solved";
          return;
        }
        ServerEnt* pl = server ? server->GetPlayer(1) : nullptr;
        if (!pl || pl->field<int>("m_iHealth") <= 0) {
          preflight->error = "Player is dead";
          return;
        }
        preflight->saveDir = ResolveSaveDir();
        if (preflight->saveDir.empty()) {
          preflight->error = "Failed to resolve Portal 2 SAVE directory";
          return;
        }
        preflight->ok = true;
      })) {
    return grpc::Status::CANCELLED;
  }
  if (!preflight->ok) {
    response->set_ok(false);
    response->set_error(preflight->error);
    return grpc::Status::OK;
  }

  std::string tempName = "_p2h_tmp_" + std::to_string(harness->GetInstanceId());
  TempSaveGuard guard{preflight->saveDir / tempName};
  guard.Cleanup();

  std::string saveCmd = "save_async 0; save_screenshot 0; save " + tempName +
                        "; save_finish_async";
  Scheduler::OnMainThread(
      [saveCmd]() { engine->ExecuteCommand(saveCmd.c_str(), true); });
  if (!AdvanceNeutralTick(context)) {
    if (context && context->IsCancelled()) return grpc::Status::CANCELLED;
    response->set_ok(false);
    response->set_error("Timed out advancing tick for save");
    return grpc::Status::OK;
  }

  struct Capture {
    std::filesystem::path saveDir;
    std::string mapName;
    int serverTick = 0;
    bool observeOk = false;
    portal2_harness::HarnessSaveState state;
  };
  auto capture = std::make_shared<Capture>();
  if (!RunOnMainThreadSync(context, [capture]() {
        capture->saveDir = ResolveSaveDir();
        capture->mapName = engine ? engine->GetCurrentMapName() : "";
        capture->serverTick =
            (server && server->gpGlobals) ? server->gpGlobals->tickcount : 0;
        markTable.Serialize(capture->state.mutable_mark_table());
        SeenTracker::Serialize(capture->state.mutable_seen_state());
        // Fresh instance emits a full snapshot without mutating live observe
        // deltas.
        Portal2HarnessImpl snapshotImpl;
        capture->observeOk =
            snapshotImpl.InternalObserve(capture->state.mutable_summary());
      })) {
    return grpc::Status::CANCELLED;
  }

  if (!capture->saveDir.empty()) {
    guard.Reset(capture->saveDir / tempName);
  }

  std::filesystem::path tempSavPath = guard.stem;
  tempSavPath += ".sav";
  std::string savBytes;
  std::string ioErr;
  bool readOk = WaitAndReadSav(context, tempSavPath, &savBytes, &ioErr);
  guard.Cleanup();
  if (!readOk) {
    response->set_ok(false);
    response->set_error(ioErr);
    return grpc::Status::OK;
  }
  if (!capture->observeOk) {
    response->set_ok(false);
    response->set_error("Failed to capture GameState summary");
    return grpc::Status::OK;
  }

  auto nowMs = std::chrono::duration_cast<std::chrono::milliseconds>(
                   std::chrono::system_clock::now().time_since_epoch())
                   .count();
  capture->state.set_format_version(kSaveFormatVersion);
  capture->state.set_tag(tag);
  capture->state.set_map_name(capture->mapName);
  capture->state.set_server_tick(capture->serverTick);
  capture->state.set_created_unix_ms(static_cast<int64_t>(nowMs));
  capture->state.set_source_sav_bytes(std::move(savBytes));

  std::string serialized;
  if (!capture->state.SerializeToString(&serialized)) {
    response->set_ok(false);
    response->set_error("Failed to serialize HarnessSaveState");
    return grpc::Status::OK;
  }

  std::filesystem::path dirPath(request->save_dir());
  std::error_code ec;
  std::filesystem::create_directories(dirPath, ec);
  if (ec) {
    response->set_ok(false);
    response->set_error("Failed to create save_dir: " + ec.message());
    return grpc::Status::OK;
  }

  std::filesystem::path tmpPath = dirPath / (tag + ".p2sav.tmp");
  std::filesystem::path finalPath = dirPath / (tag + ".p2sav");
  if (!WriteAllBytes(tmpPath, serialized, &ioErr)) {
    std::filesystem::remove(tmpPath, ec);
    response->set_ok(false);
    response->set_error(ioErr);
    return grpc::Status::OK;
  }

  std::filesystem::rename(tmpPath, finalPath, ec);
  if (ec) {
    std::error_code rmEc;
    std::filesystem::remove(tmpPath, rmEc);
    response->set_ok(false);
    response->set_error("Failed to rename savestate: " + ec.message());
    return grpc::Status::OK;
  }

  response->set_ok(true);
  response->set_path(finalPath.string());
  return grpc::Status::OK;
}

grpc::Status LoadState(Portal2HarnessImpl* impl, grpc::ServerContext* context,
                       const portal2_harness::LoadRequest* request,
                       portal2_harness::LoadResponse* response) {
  if (!impl || !request || !response) {
    return grpc::Status(grpc::StatusCode::INVALID_ARGUMENT, "Null argument");
  }

  if (request->save_dir().empty()) {
    response->set_ok(false);
    response->set_error("Empty save_dir");
    return grpc::Status::OK;
  }
  const std::string& tag = request->tag();
  if (!IsValidTag(tag)) {
    response->set_ok(false);
    response->set_error("Invalid tag (must match [A-Za-z0-9_-]+)");
    return grpc::Status::OK;
  }
  if (!harness || !harness->IsEnabled()) {
    response->set_ok(false);
    response->set_error("Harness not enabled");
    return grpc::Status::OK;
  }

  std::filesystem::path filePath =
      std::filesystem::path(request->save_dir()) / (tag + ".p2sav");
  std::string rawBytes;
  std::string ioErr;
  if (!ReadAllBytes(filePath, &rawBytes, &ioErr)) {
    response->set_ok(false);
    response->set_error(ioErr);
    return grpc::Status::OK;
  }

  portal2_harness::HarnessSaveState loaded;
  if (!loaded.ParseFromString(rawBytes)) {
    response->set_ok(false);
    response->set_error("Failed to parse .p2sav protobuf");
    return grpc::Status::OK;
  }
  if (loaded.format_version() != kSaveFormatVersion) {
    response->set_ok(false);
    response->set_error("Unsupported .p2sav format_version: " +
                        std::to_string(loaded.format_version()));
    return grpc::Status::OK;
  }
  if (loaded.source_sav_bytes().empty()) {
    response->set_ok(false);
    response->set_error("Empty source_sav_bytes in .p2sav");
    return grpc::Status::OK;
  }

  auto saveDir = std::make_shared<std::filesystem::path>();
  if (!RunOnMainThreadSync(context,
                           [saveDir]() { *saveDir = ResolveSaveDir(); })) {
    return grpc::Status::CANCELLED;
  }
  if (saveDir->empty()) {
    response->set_ok(false);
    response->set_error("Failed to resolve Portal 2 SAVE directory");
    return grpc::Status::OK;
  }

  std::error_code ec;
  std::filesystem::create_directories(*saveDir, ec);
  if (ec) {
    response->set_ok(false);
    response->set_error("Failed to create SAVE directory: " + ec.message());
    return grpc::Status::OK;
  }

  std::string tempName = "_p2h_tmp_" + std::to_string(harness->GetInstanceId());
  TempSaveGuard guard{*saveDir / tempName};
  guard.Cleanup();

  std::filesystem::path tempSavPath = guard.stem;
  tempSavPath += ".sav";
  if (!WriteAllBytes(tempSavPath, loaded.source_sav_bytes(), &ioErr)) {
    response->set_ok(false);
    response->set_error(ioErr);
    return grpc::Status::OK;
  }

  {
    std::lock_guard<std::mutex> lock(harness->restoreMutex);
    harness->pendingRestore = std::move(loaded);
    harness->hasPendingRestore = true;
  }

  harness->harnessControlActive = false;
  harness->warmupTicksRemaining = 0;
  harness->ticksRemaining = 0;
  {
    std::lock_guard<std::mutex> lock(harness->tickMutex);
    harness->tickCV.notify_all();
  }

  std::string loadCmd = "sar_loads_uncap 1; load " + tempName;
  Scheduler::OnMainThread([loadCmd]() {
    engine->SetAdvancing(false);
    if (tasPlayer && tasPlayer->IsActive()) {
      tasPlayer->Stop(true);
    }
    engine->ExecuteCommand(loadCmd.c_str(), true);
  });

  auto deadline = std::chrono::steady_clock::now() +
                  std::chrono::milliseconds(kLoadTimeoutMs);
  {
    std::unique_lock<std::mutex> lock(harness->resetMutex);
    while (true) {
      if (harness->harnessControlActive.load() &&
          harness->warmupTicksRemaining.load() == 0) {
        bool stillPending = false;
        {
          std::lock_guard<std::mutex> rl(harness->restoreMutex);
          stillPending = harness->hasPendingRestore;
        }
        if (!stillPending) break;
      }
      if (context && context->IsCancelled()) {
        ClearPendingRestore();
        return grpc::Status::CANCELLED;
      }
      if (!harness->IsEnabled()) {
        ClearPendingRestore();
        response->set_ok(false);
        response->set_error("Harness disabled during LoadState");
        return grpc::Status::OK;
      }
      auto now = std::chrono::steady_clock::now();
      if (now >= deadline) {
        ClearPendingRestore();
        response->set_ok(false);
        response->set_error("Timed out waiting for load warmup");
        return grpc::Status::OK;
      }
      auto nextWake = std::min(deadline, now + std::chrono::milliseconds(50));
      harness->resetCV.wait_until(lock, nextWake);
    }
  }

  guard.Cleanup();

  if (request->copy_pixels_to_shm()) {
    if (!AdvanceNeutralTick(context)) {
      if (context && context->IsCancelled()) return grpc::Status::CANCELLED;
      response->set_ok(false);
      response->set_error("Timed out advancing frame-sync tick after load");
      return grpc::Status::OK;
    }
  }

  struct ObserveResult {
    bool ok = false;
    portal2_harness::GameState state;
  };
  auto obs = std::make_shared<ObserveResult>();
  if (!RunOnMainThreadSync(context, [impl, obs]() {
        if (!harness || !harness->IsEnabled()) return;
        impl->ResetObserveState();
        UpdateHarnessVisibility();
        obs->ok = impl->InternalObserve(&obs->state);
      })) {
    return grpc::Status::CANCELLED;
  }
  if (!obs->ok) {
    response->set_ok(false);
    response->set_error("Failed to observe state after load");
    return grpc::Status::OK;
  }

  if (request->copy_pixels_to_shm()) {
    if (!impl->CopyPixelsToShm(context)) return grpc::Status::CANCELLED;
  }

  *response->mutable_state() = std::move(obs->state);
  response->set_ok(true);
  return grpc::Status::OK;
}

}  // namespace HarnessSave
