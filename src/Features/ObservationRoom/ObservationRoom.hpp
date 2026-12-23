#pragma once

#include "Features/Feature.hpp"
#include "State.hpp"
#include "Uploader.hpp"

#include <chrono>
#include <string>

namespace ObsRoom {

enum class Screen {
	ONBOARD_CONSENT,
	ONBOARD_P2_EXP,
	ONBOARD_FPS,
	ONBOARD_INPUT,
	ONBOARD_REFRESHER,
	LOBBY,
	PLAYING,
	PAUSE_MODAL,
	GIVEUP_CONFIRM,
	CHECKIN_SEEN,
	CHECKIN_DIFFICULTY,
	CHECKIN_BLOCKER,
};

}  // namespace ObsRoom

class ObservationRoom : public Feature {
public:
	ObsRoom::State state;
	ObsRoom::Uploader uploader;
	ObsRoom::Screen screen = ObsRoom::Screen::LOBBY;
	ObsRoom::CheckinAnswers draft_checkin;
	std::string status_banner;

	ObservationRoom();
	~ObservationRoom();

	void Init();
	void OnUnload();
	void OnPreTick(bool simulating, int tick);
	void OnFrame();

	void LaunchCurrentChamber();
	void LaunchChamberAt(int index);
	void OpenPauseModal();
	void ResumeFromPauseModal();
	void PauseForLater();
	void RequestGiveUp();
	void ConfirmGiveUp();
	void SkipBonus();
	void OpenSubmissionsFolder();
	void CompleteOnboardingFlow();
	void SubmitCheckin();
	void SyncUploads(bool resetBackoff = false);
	void DrainUploaderCompletions();

	double CurrentChamberActiveSeconds() const;
	double GetTickrate() const;

	static void OnEntityInput(const char *entName, const char *className, const char *inputName, const char *param);

private:
	bool initialized_ = false;
	bool map_entered_ = false;
	bool solve_latched_ = false;
	bool record_disarmed_ = false;
	bool warn_2m_sent_ = false;
	bool warn_cap_sent_ = false;
	std::string active_map_name_;
	std::chrono::steady_clock::time_point attempt_start_wall_;
	std::chrono::steady_clock::time_point last_flush_wall_;
	std::chrono::steady_clock::time_point lobby_entered_wall_{};

	bool IsOnActiveChamberMap() const;
	void StopRecordingAndDisarm();
	void HandleEntityInput(const char *entName, const char *className, const char *inputName, const char *param);
};

extern ObservationRoom *observationRoom;
