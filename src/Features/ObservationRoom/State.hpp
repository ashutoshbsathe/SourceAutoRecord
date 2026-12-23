#pragma once

#include <cstdint>
#include <map>
#include <optional>
#include <string>
#include <vector>

namespace ObsRoom {

struct Manifest {
	std::string suite_id = "suite_v1";
	std::string version = "0.1.0";
	int time_cap_s = 1800;
	int warn_before_cap_s = 120;
	int early_giveup_confirm_s = 300;
	std::string upload_url;
	std::string cohort_token;
	std::string fallback_drop_url;
	std::string gate = "c00";
	std::vector<std::string> block_a = {"c01", "c03", "c04", "c07", "c10"};
	std::vector<std::string> block_b = {"c02", "c05", "c06", "c08", "c09", "c11"};
	std::string bonus = "c12";
	std::map<std::string, std::string> map_overrides;

	std::string ResolveMap(const std::string &code) const {
		auto it = map_overrides.find(code);
		return (it != map_overrides.end() && !it->second.empty()) ? it->second : code;
	}
};

struct ChamberProgress {
	std::string code;
	std::string phase;  // "gate" | "part1" | "part2" | "bonus"
	int64_t cum_active_ticks = 0;
	double cum_active_s = 0.0;
	double cum_wall_s = 0.0;
	int attempts = 0;
	std::string outcome;  // "" | "solved" | "gave_up" | "time_cap" | "skipped"
};

struct ActiveAttempt {
	bool active = false;
	int order_index = 0;
	std::string chamber;
	std::string phase;
	int attempt = 0;
	std::string demo_stem;
	std::string started_utc;
	int64_t attempt_active_ticks = 0;
	double attempt_active_s = 0.0;
	double attempt_wall_s = 0.0;
};

struct PendingCheckin {
	bool active = false;
	int order_index = 0;
	std::string chamber;
	std::string phase;
	int attempt = 0;
	std::string outcome;  // "solved" | "gave_up" | "time_cap"
	bool early_give_up = false;
	std::string solve_trigger;
	int64_t attempt_active_ticks = 0;
	double attempt_active_s = 0.0;
	double attempt_wall_s = 0.0;
	int64_t cum_active_ticks = 0;
	double cum_active_s = 0.0;
	double cum_wall_s = 0.0;
	double tickrate = 60.0;
	std::string started_utc;
	std::string ended_utc;
	std::vector<std::string> segments;
};

struct CheckinAnswers {
	bool seen_before = false;
	int difficulty = 3;  // 1..5
	std::string primary_blocker;
};

struct PendingUpload {
	std::string kind;  // "participant" | "attempt" | "dem"
	std::string path;  // filename inside submissions/<pid>/
	std::string chamber;
	int attempt = 0;
	int segment = 0;
	std::string sha256;
	uint64_t bytes = 0;
	int retries = 0;
};

struct ParticipantProfile {
	bool consent_given = false;
	bool consent_playtime_vdf = false;
	bool has_steam_p2_hours = false;
	double steam_p2_hours = 0.0;
	std::string p2_experience;    // "novice" | "casual" | "veteran"
	std::string fps_familiarity;  // "low" | "medium" | "high"
	std::string input_device;     // "mouse_kb" | "trackpad" | "controller"
	std::string created_utc;
};

struct VideoMode {
	int width = 0;
	int height = 0;
	bool windowed = false;
	bool no_border = false;
	bool save_changes = false;
};

class State {
public:
	std::string mod_dir;
	std::string submissions_dir;
	std::string state_path;

	bool manifest_loaded = false;
	std::string manifest_error;
	Manifest manifest;

	std::string participant_id;
	std::string steam_id_hash;
	std::string block_order = "AB";
	int part1_len = 5;
	int current_index = 0;

	bool onboarding_done = false;
	bool config_inherited = false;
	bool video_inherited = false;
	bool part1_break_shown = false;

	ParticipantProfile profile;
	std::vector<ChamberProgress> schedule;
	ActiveAttempt active;
	PendingCheckin pending_checkin;
	std::vector<PendingUpload> pending_uploads;

	bool Load(const std::string &modDir);
	bool SaveAtomic() const;

	void CompleteOnboarding();
	bool InheritConfigIfNeeded();
	std::optional<VideoMode> InheritVideoIfNeeded();
	bool TryReadSteamPlaytimeHours(double &outHours) const;

	void BeginAttempt(int index);
	void FinishAttemptForCheckin(
		const std::string &outcome,
		const std::string &solveTrigger,
		bool earlyGiveUp,
		double tickrate);
	void CommitCheckin(const CheckinAnswers &answers);
	void FinalizePausedOrCrashed(const std::string &outcome, double tickrate);
	void SkipBonus();

	bool IsAtPart1Break() const;
	bool IsOnBonus() const;
	bool IsAllComplete() const;
	const ChamberProgress *CurrentChamber() const;

	bool OpenSubmissionsAndDropUrl() const;

	static std::string Sha256Bytes(const uint8_t *data, size_t len);
	static std::string Sha256String(const std::string &s);
	static std::string Sha256File(const std::string &path, uint64_t *outBytes = nullptr);
	static std::string UtcNowIso();

private:
	bool LoadManifest();
	bool LoadOrCreateState();
	void BuildSchedule();
	void RefreshSteamIdHash();
	void RecoverCrashIfNeeded();
	std::vector<std::string> StageDemoSegments(const ActiveAttempt &att);
	void WriteAttemptRecord(const PendingCheckin &rec, const CheckinAnswers *answers);
	void EnqueueUpload(const PendingUpload &item);
	std::string ResolveSteamAccountDir() const;
	static bool WriteFileAtomic(const std::string &path, const std::string &content);
};

}  // namespace ObsRoom
