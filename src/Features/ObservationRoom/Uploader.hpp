#pragma once

#include "State.hpp"

#include <atomic>
#include <condition_variable>
#include <cstddef>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace ObsRoom {

enum class SyncState {
	LOCAL_ONLY,
	ALL_SYNCED,
	UPLOADING,
	OFFLINE,
};

struct SyncStatus {
	SyncState state = SyncState::LOCAL_ONLY;
	size_t pending_count = 0;
	std::string last_error;
};

class Uploader {
public:
	Uploader() = default;
	~Uploader();

	Uploader(const Uploader &) = delete;
	Uploader &operator=(const Uploader &) = delete;

	void Start(
		const std::string &uploadUrl,
		const std::string &cohortToken,
		const std::string &participantId,
		const std::string &submissionsDir);
	void Stop();

	// Main-thread API: synchronize queue snapshot from State::pending_uploads and wake worker.
	void Notify(const std::vector<PendingUpload> &pending, bool resetBackoff = false);

	// Main-thread API: apply completed/failed results back into State and persist if changed.
	bool DrainCompletions(State &state);

	// Thread-safe snapshot for Overlay Lobby footer and or_status.
	SyncStatus GetSyncStatus() const;

	bool IsEnabled() const { return enabled_; }

private:
	enum class Outcome {
		UPLOADED,
		PERMANENT_DROP,
		TRANSIENT_FAILURE,
	};

	struct Completion {
		std::string kind;
		std::string path;
		std::string sha256;
		uint64_t bytes = 0;
		Outcome outcome = Outcome::TRANSIENT_FAILURE;
		long http_code = 0;
		std::string error;
	};

	void WorkerLoop();
	Completion PerformUpload(const PendingUpload &item);

	bool enabled_ = false;
	std::string upload_url_;
	std::string cohort_token_;
	std::string participant_id_;
	std::string submissions_dir_;

	mutable std::mutex mu_;
	std::condition_variable cv_;
	std::atomic<bool> stop_{false};
	std::thread worker_;

	std::vector<PendingUpload> queue_;
	std::vector<Completion> completed_;
	bool inflight_ = false;
	std::string inflight_kind_;
	std::string inflight_path_;
	std::string inflight_sha_;

	bool wake_requested_ = false;
	bool offline_ = false;
	int burst_failures_ = 0;
	std::string last_error_;
};

}  // namespace ObsRoom
