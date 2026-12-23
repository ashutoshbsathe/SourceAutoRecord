#include "Uploader.hpp"

#include "Modules/Console.hpp"
#include "ObservationRoom.hpp"
#include "Scheduler.hpp"
#include "Version.hpp"

#include <algorithm>
#include <chrono>
#include <cinttypes>
#include <curl/curl.h>
#include <filesystem>
#include <fstream>

namespace fs = std::filesystem;

namespace ObsRoom {

namespace {

constexpr int kBackoffSeconds[3] = {2, 8, 30};
constexpr size_t kMaxRespBody = 4096;

size_t ReadFileCallback(char *buffer, size_t size, size_t nitems, void *userdata) {
	auto *stream = static_cast<std::ifstream *>(userdata);
	if (!stream || !stream->good()) return 0;
	size_t maxBytes = size * nitems;
	if (maxBytes == 0) return 0;
	stream->read(buffer, static_cast<std::streamsize>(maxBytes));
	return static_cast<size_t>(stream->gcount());
}

size_t WriteResponseCallback(char *ptr, size_t size, size_t nmemb, void *userdata) {
	size_t total = size * nmemb;
	auto *out = static_cast<std::string *>(userdata);
	if (out && out->size() < kMaxRespBody) {
		size_t take = std::min(total, kMaxRespBody - out->size());
		out->append(ptr, take);
	}
	return total;
}

int ProgressAbortCallback(void *clientp, curl_off_t, curl_off_t, curl_off_t, curl_off_t) {
	auto *stop = static_cast<const std::atomic<bool> *>(clientp);
	return (stop && stop->load(std::memory_order_relaxed)) ? 1 : 0;
}

bool SameUploadItem(const PendingUpload &a, const std::string &kind, const std::string &path, const std::string &sha) {
	return a.kind == kind && a.path == path && a.sha256 == sha;
}

}  // namespace

Uploader::~Uploader() {
	Stop();
}

void Uploader::Start(
	const std::string &uploadUrl,
	const std::string &cohortToken,
	const std::string &participantId,
	const std::string &submissionsDir) {
	Stop();

	upload_url_ = uploadUrl;
	cohort_token_ = cohortToken;
	participant_id_ = participantId;
	submissions_dir_ = submissionsDir;
	enabled_ = !upload_url_.empty() && !participant_id_.empty() && !submissions_dir_.empty();

	if (!enabled_) return;

	stop_.store(false, std::memory_order_release);
	{
		std::lock_guard<std::mutex> lk(mu_);
		queue_.clear();
		completed_.clear();
		inflight_ = false;
		inflight_kind_.clear();
		inflight_path_.clear();
		inflight_sha_.clear();
		wake_requested_ = false;
		offline_ = false;
		burst_failures_ = 0;
		last_error_.clear();
	}
	worker_ = std::thread(&Uploader::WorkerLoop, this);
}

void Uploader::Stop() {
	stop_.store(true, std::memory_order_release);
	{
		std::lock_guard<std::mutex> lk(mu_);
		wake_requested_ = true;
	}
	cv_.notify_all();
	if (worker_.joinable()) {
		worker_.join();
	}
}

void Uploader::Notify(const std::vector<PendingUpload> &pending, bool resetBackoff) {
	if (!enabled_) return;
	{
		std::lock_guard<std::mutex> lk(mu_);
		queue_.clear();
		for (const auto &item : pending) {
			if (inflight_ && SameUploadItem(item, inflight_kind_, inflight_path_, inflight_sha_)) {
				continue;
			}
			queue_.push_back(item);
		}
		if (resetBackoff || !queue_.empty()) {
			offline_ = false;
			burst_failures_ = 0;
			wake_requested_ = true;
		}
	}
	cv_.notify_one();
}

bool Uploader::DrainCompletions(State &state) {
	std::vector<Completion> batch;
	{
		std::lock_guard<std::mutex> lk(mu_);
		batch.swap(completed_);
	}
	if (batch.empty()) return false;

	bool dirty = false;
	for (const auto &c : batch) {
		auto it = std::find_if(state.pending_uploads.begin(), state.pending_uploads.end(), [&](const PendingUpload &u) {
			return SameUploadItem(u, c.kind, c.path, c.sha256);
		});
		if (c.outcome == Outcome::UPLOADED) {
			if (it != state.pending_uploads.end()) {
				state.pending_uploads.erase(it);
				dirty = true;
			}
			if (console) {
				console->Print("ObservationRoom: Synced %s (%" PRIu64 " bytes)\n", c.path.c_str(), c.bytes);
			}
		} else if (c.outcome == Outcome::PERMANENT_DROP) {
			if (it != state.pending_uploads.end()) {
				state.pending_uploads.erase(it);
				dirty = true;
			}
			if (console) {
				console->Warning("ObservationRoom: Dropped upload %s (HTTP %ld: %s); local copy preserved.\n",
					c.path.c_str(), c.http_code, c.error.c_str());
			}
		} else {
			if (it != state.pending_uploads.end()) {
				it->retries += 1;
				dirty = true;
			}
			if (console) {
				console->Warning("ObservationRoom: Upload deferred for %s (%s)\n", c.path.c_str(), c.error.c_str());
			}
		}
	}

	if (dirty) {
		state.SaveAtomic();
	}
	return dirty;
}

SyncStatus Uploader::GetSyncStatus() const {
	SyncStatus out;
	if (!enabled_) {
		out.state = SyncState::LOCAL_ONLY;
		return out;
	}
	std::lock_guard<std::mutex> lk(mu_);
	out.pending_count = queue_.size() + (inflight_ ? 1 : 0);
	out.last_error = last_error_;
	if (out.pending_count == 0) {
		out.state = SyncState::ALL_SYNCED;
	} else if (offline_) {
		out.state = SyncState::OFFLINE;
	} else {
		out.state = SyncState::UPLOADING;
	}
	return out;
}

Uploader::Completion Uploader::PerformUpload(const PendingUpload &item) {
	Completion res;
	res.kind = item.kind;
	res.path = item.path;
	res.sha256 = item.sha256;
	res.bytes = item.bytes;

	fs::path fullPath = fs::path(submissions_dir_) / item.path;
	std::error_code ec;
	if (!fs::is_regular_file(fullPath, ec)) {
		res.outcome = Outcome::PERMANENT_DROP;
		res.error = "local file missing";
		return res;
	}

	uint64_t fileSize = fs::file_size(fullPath, ec);
	if (ec || fileSize == 0) {
		res.outcome = Outcome::PERMANENT_DROP;
		res.error = "empty or unreadable local file";
		return res;
	}
	res.bytes = fileSize;

	std::string sha = item.sha256;
	if (sha.size() != 64 || fileSize != item.bytes) {
		sha = State::Sha256File(fullPath.string(), &fileSize);
		if (sha.size() != 64) {
			res.outcome = Outcome::PERMANENT_DROP;
			res.error = "failed to hash local file";
			return res;
		}
	}

	std::ifstream stream(fullPath, std::ios::binary);
	if (!stream.is_open()) {
		res.outcome = Outcome::TRANSIENT_FAILURE;
		res.error = "could not open file for reading";
		return res;
	}

	CURL *curl = curl_easy_init();
	if (!curl) {
		res.outcome = Outcome::TRANSIENT_FAILURE;
		res.error = "curl_easy_init failed";
		return res;
	}

	struct curl_slist *headers = nullptr;
	auto addHdr = [&](const std::string &h) {
		headers = curl_slist_append(headers, h.c_str());
	};
	addHdr("Expect:");
	addHdr(item.kind == "dem" ? "Content-Type: application/octet-stream" : "Content-Type: application/json");
	if (!cohort_token_.empty()) {
		addHdr("Authorization: Bearer " + cohort_token_);
	}
	addHdr("X-OR-Participant: " + participant_id_);
	addHdr("X-OR-Kind: " + item.kind);
	if (item.kind == "dem" || item.kind == "attempt") {
		addHdr("X-OR-Chamber: " + item.chamber);
		addHdr("X-OR-Attempt: " + std::to_string(item.attempt));
	}
	if (item.kind == "dem") {
		addHdr("X-OR-Segment: " + std::to_string(item.segment));
	}
	addHdr("X-OR-Sha256: " + sha);

	std::string respBody;
	std::string userAgent = std::string("ObservationRoom/") + SAR_VERSION;

	curl_easy_setopt(curl, CURLOPT_URL, upload_url_.c_str());
	curl_easy_setopt(curl, CURLOPT_HTTPHEADER, headers);
	curl_easy_setopt(curl, CURLOPT_POST, 1L);
	curl_easy_setopt(curl, CURLOPT_POSTFIELDSIZE_LARGE, static_cast<curl_off_t>(fileSize));
	curl_easy_setopt(curl, CURLOPT_READFUNCTION, ReadFileCallback);
	curl_easy_setopt(curl, CURLOPT_READDATA, &stream);
	curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, WriteResponseCallback);
	curl_easy_setopt(curl, CURLOPT_WRITEDATA, &respBody);
	curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT, 15L);
	curl_easy_setopt(curl, CURLOPT_TIMEOUT, 120L);
	curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);
	curl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 0L);
	curl_easy_setopt(curl, CURLOPT_USERAGENT, userAgent.c_str());
	curl_easy_setopt(curl, CURLOPT_NOPROGRESS, 0L);
	curl_easy_setopt(curl, CURLOPT_XFERINFOFUNCTION, ProgressAbortCallback);
	curl_easy_setopt(curl, CURLOPT_XFERINFODATA, &stop_);

	CURLcode code = curl_easy_perform(curl);
	long httpCode = 0;
	curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &httpCode);
	res.http_code = httpCode;

	curl_slist_free_all(headers);
	curl_easy_cleanup(curl);

	if (code == CURLE_ABORTED_BY_CALLBACK && stop_.load(std::memory_order_relaxed)) {
		res.outcome = Outcome::TRANSIENT_FAILURE;
		res.error = "aborted on unload";
		return res;
	}
	if (code != CURLE_OK) {
		res.outcome = Outcome::TRANSIENT_FAILURE;
		res.error = curl_easy_strerror(code);
		return res;
	}
	if (httpCode == 200) {
		res.outcome = Outcome::UPLOADED;
		return res;
	}
	if (httpCode == 400 || httpCode == 401 || httpCode == 413) {
		res.outcome = Outcome::PERMANENT_DROP;
		res.error = respBody.empty() ? ("HTTP " + std::to_string(httpCode)) : respBody;
		return res;
	}
	res.outcome = Outcome::TRANSIENT_FAILURE;
	res.error = "HTTP " + std::to_string(httpCode) + (respBody.empty() ? "" : (": " + respBody));
	return res;
}

void Uploader::WorkerLoop() {
	while (!stop_.load(std::memory_order_acquire)) {
		PendingUpload job;
		{
			std::unique_lock<std::mutex> lk(mu_);
			cv_.wait(lk, [&]() {
				if (stop_.load(std::memory_order_acquire)) return true;
				if (wake_requested_) return true;
				return !queue_.empty() && !offline_;
			});
			wake_requested_ = false;
			if (stop_.load(std::memory_order_acquire)) break;
			if (queue_.empty() || offline_) continue;

			job = std::move(queue_.front());
			queue_.erase(queue_.begin());
			inflight_ = true;
			inflight_kind_ = job.kind;
			inflight_path_ = job.path;
			inflight_sha_ = job.sha256;
		}

		Completion res = PerformUpload(job);
		bool stopping = stop_.load(std::memory_order_acquire);

		int sleepSecs = 0;
		bool scheduleDrain = false;
		{
			std::lock_guard<std::mutex> lk(mu_);
			inflight_ = false;
			inflight_kind_.clear();
			inflight_path_.clear();
			inflight_sha_.clear();

			if (res.outcome == Outcome::UPLOADED || res.outcome == Outcome::PERMANENT_DROP) {
				burst_failures_ = 0;
				offline_ = false;
				if (res.outcome == Outcome::UPLOADED) last_error_.clear();
				else last_error_ = res.error;
				completed_.push_back(std::move(res));
				scheduleDrain = true;
			} else if (!stopping) {
				// Requeue at front so ordering stays deterministic; apply 2s / 8s / 30s backoff.
				queue_.insert(queue_.begin(), job);
				last_error_ = res.error;
				completed_.push_back(std::move(res));
				scheduleDrain = true;

				burst_failures_ += 1;
				if (burst_failures_ <= 3) {
					sleepSecs = kBackoffSeconds[burst_failures_ - 1];
				} else {
					offline_ = true;
				}
			}
		}

		if (scheduleDrain && !stopping) {
			Scheduler::OnMainThread([]() {
				if (observationRoom && observationRoom->hasLoaded) {
					observationRoom->DrainUploaderCompletions();
				}
			});
		}

		if (sleepSecs > 0 && !stopping) {
			std::unique_lock<std::mutex> lk(mu_);
			cv_.wait_for(lk, std::chrono::seconds(sleepSecs), [&]() {
				return stop_.load(std::memory_order_acquire) || wake_requested_;
			});
		}
	}
}

}  // namespace ObsRoom
