#include "ObservationRoom.hpp"

#include "Command.hpp"
#include "Event.hpp"
#include "Features/Hud/Toasts.hpp"
#include "Features/Session.hpp"
#include "Modules/Client.hpp"
#include "Modules/Console.hpp"
#include "Modules/Engine.hpp"
#include "Modules/EngineDemoRecorder.hpp"
#include "Modules/FileSystem.hpp"
#include "SAR.hpp"
#include "Scheduler.hpp"
#include "Utils.hpp"

#include <cstring>

ObservationRoom *observationRoom = nullptr;

ObservationRoom::ObservationRoom() {
	this->hasLoaded = true;
}

ObservationRoom::~ObservationRoom() {
	this->hasLoaded = false;
}

double ObservationRoom::GetTickrate() const {
	if (sar.game) {
		float tr = sar.game->Tickrate();
		if (tr > 1.0f) return static_cast<double>(tr);
	}
	return 60.0;
}

double ObservationRoom::CurrentChamberActiveSeconds() const {
	if (state.active.active && state.active.order_index >= 0 &&
	    state.active.order_index < static_cast<int>(state.schedule.size())) {
		const auto &cp = state.schedule[state.active.order_index];
		double prior = (cp.outcome == "solved") ? 0.0 : cp.cum_active_s;
		return prior + state.active.attempt_active_s;
	}
	if (const auto *cp = state.CurrentChamber()) return cp->cum_active_s;
	return 0.0;
}

bool ObservationRoom::IsOnActiveChamberMap() const {
	if (!engine || !engine->hasLoaded || active_map_name_.empty()) return false;
	std::string cur = engine->GetCurrentMapName();
	if (cur.empty()) return false;
	return Utils::ICompare(cur, active_map_name_);
}

void ObservationRoom::Init() {
	if (initialized_ || !engine || !engine->hasLoaded) return;
	initialized_ = true;

	const char *gameDir = engine->GetGameDirectory();
	if (!gameDir || !gameDir[0]) return;

	if (!state.Load(gameDir)) {
		status_banner = "Failed to initialize Observation Room state.";
		return;
	}

	if (state.pending_checkin.active) {
		draft_checkin = ObsRoom::CheckinAnswers{};
		screen = ObsRoom::Screen::CHECKIN_SEEN;
	} else if (!state.onboarding_done) {
		screen = ObsRoom::Screen::ONBOARD_CONSENT;
	} else {
		screen = ObsRoom::Screen::LOBBY;
	}

	bool execCfg = state.InheritConfigIfNeeded();
	auto videoMode = state.InheritVideoIfNeeded();

	Scheduler::InHostTicks(1, [execCfg, videoMode]() {
		if (!engine || !engine->hasLoaded) return;
		engine->ExecuteCommand("sar_toast_tag_set_color or F0C040; sar_toast_tag_set_duration or 8");
		if (execCfg) {
			engine->ExecuteCommand("exec config.cfg");
		}
		if (videoMode) {
			auto applyVideo = [videoMode]() {
				if (!engine || !engine->hasLoaded) return;
				int curW = 0, curH = 0;
				engine->GetScreenSize(nullptr, curW, curH);
				if (curW != videoMode->width || curH != videoMode->height) {
					std::string cmd = videoMode->windowed
						? Utils::ssprintf("mat_setvideomode %d %d 1 %d",
							videoMode->width, videoMode->height, videoMode->no_border ? 1 : 0)
						: Utils::ssprintf("mat_setvideomode %d %d 0",
							videoMode->width, videoMode->height);
					engine->ExecuteCommand(cmd.c_str());
				}
				if (videoMode->save_changes) {
					Scheduler::InHostTicks(10, []() {
						if (engine && engine->hasLoaded) engine->ExecuteCommand("mat_savechanges");
					});
				}
			};
			applyVideo();
			// Defensive retry once the menu loop is ticking in case tick-1 mode switch was ignored.
			Scheduler::InHostTicks(20, [applyVideo]() { applyVideo(); });
		}
	});

	if (console) {
		console->PrintActive("ObservationRoom: Ready (participant=%s, order=%s, idx=%d/%zu)\n",
			state.participant_id.c_str(), state.block_order.c_str(), state.current_index, state.schedule.size());
	}

	uploader.Start(state.manifest.upload_url, state.manifest.cohort_token, state.participant_id, state.submissions_dir);
	SyncUploads(true);
}

void ObservationRoom::StopRecordingAndDisarm() {
	if (engine && engine->demorecorder && engine->demorecorder->isRecordingDemo) {
		engine->demorecorder->Stop();
	}
	if (engine && engine->hasLoaded) {
		engine->ExecuteCommand("sar_record_at -1; sar_autorecord 0", true);
	}
	record_disarmed_ = true;
}

void ObservationRoom::LaunchCurrentChamber() {
	LaunchChamberAt(state.current_index);
}

void ObservationRoom::LaunchChamberAt(int index) {
	if (!initialized_ || !engine || !engine->hasLoaded) return;
	if (!state.onboarding_done || state.pending_checkin.active) return;
	if (lobby_entered_wall_.time_since_epoch().count() != 0) {
		auto sinceLobby = std::chrono::duration<double>(std::chrono::steady_clock::now() - lobby_entered_wall_).count();
		if (sinceLobby < 0.35) return;
	}
	if (index < 0 || index >= static_cast<int>(state.schedule.size())) {
		status_banner = "All scheduled chambers are already complete — thank you!";
		return;
	}
	const auto &cp = state.schedule[index];

	std::string mapName = state.manifest.ResolveMap(cp.code);
	if (fileSystem && fileSystem->hasLoaded && !fileSystem->MapExists(mapName)) {
		status_banner = Utils::ssprintf("Map not found: maps/%s.bsp", mapName.c_str());
		toastHud.AddToast("or", status_banner);
		return;
	}

	if (index == state.current_index && state.IsAtPart1Break()) {
		state.part1_break_shown = true;
	}

	status_banner.clear();
	double priorS = (cp.outcome == "solved") ? 0.0 : cp.cum_active_s;
	state.BeginAttempt(index);

	active_map_name_ = mapName;
	map_entered_ = false;
	solve_latched_ = false;
	record_disarmed_ = false;

	warn_2m_sent_ = priorS >= (state.manifest.time_cap_s - state.manifest.warn_before_cap_s);
	warn_cap_sent_ = priorS >= state.manifest.time_cap_s;

	attempt_start_wall_ = std::chrono::steady_clock::now();
	last_flush_wall_ = attempt_start_wall_;
	screen = ObsRoom::Screen::PLAYING;

	std::string cmds = Utils::ssprintf(
		"sv_cheats 0; "
		"sar_record_prefix \"demos/\"; "
		"sar_record_mkdir 1; "
		"sar_demo_overwrite_bak 1; "
		"sar_autorecord 1; "
		"sar_record_at_increment 0; "
		"sar_record_at 0; "
		"sar_record_at_demo_name \"%s\"; "
		"map \"%s\"",
		state.active.demo_stem.c_str(),
		mapName.c_str());
	engine->ExecuteCommand(cmds.c_str());
}

void ObservationRoom::OpenPauseModal() {
	if (screen != ObsRoom::Screen::PLAYING || !state.active.active || solve_latched_) return;
	screen = ObsRoom::Screen::PAUSE_MODAL;
	if (engine && engine->hasLoaded) engine->ExecuteCommand("setpause", true);
	if (client && client->hasLoaded) client->SetMouseActivated(false);
}

void ObservationRoom::ResumeFromPauseModal() {
	if (screen != ObsRoom::Screen::PAUSE_MODAL && screen != ObsRoom::Screen::GIVEUP_CONFIRM) return;
	screen = ObsRoom::Screen::PLAYING;
	if (engine && engine->hasLoaded) engine->ExecuteCommand("unpause", true);
	if (client && client->hasLoaded) client->SetMouseActivated(true);
}

void ObservationRoom::PauseForLater() {
	if (!state.active.active || solve_latched_) return;
	auto now = std::chrono::steady_clock::now();
	state.active.attempt_wall_s = std::chrono::duration<double>(now - attempt_start_wall_).count();

	StopRecordingAndDisarm();
	state.FinalizePausedOrCrashed("paused", GetTickrate());
	SyncUploads(false);
	map_entered_ = false;
	active_map_name_.clear();
	screen = ObsRoom::Screen::LOBBY;
	status_banner = "Chamber paused. Your time and demo are saved.";
	if (engine && engine->hasLoaded) engine->ExecuteCommand("unpause; disconnect", true);
}

void ObservationRoom::RequestGiveUp() {
	if (!state.active.active || solve_latched_) return;
	double cumActiveS = CurrentChamberActiveSeconds();
	if (cumActiveS < state.manifest.early_giveup_confirm_s) {
		screen = ObsRoom::Screen::GIVEUP_CONFIRM;
		if (engine && engine->hasLoaded && !engine->IsGamePaused()) {
			engine->ExecuteCommand("setpause", true);
		}
		if (client && client->hasLoaded) client->SetMouseActivated(false);
		return;
	}
	ConfirmGiveUp();
}

void ObservationRoom::ConfirmGiveUp() {
	if (!state.active.active || solve_latched_) return;
	auto now = std::chrono::steady_clock::now();
	state.active.attempt_wall_s = std::chrono::duration<double>(now - attempt_start_wall_).count();

	double cumActiveS = CurrentChamberActiveSeconds();
	std::string outcome = (cumActiveS >= state.manifest.time_cap_s) ? "time_cap" : "gave_up";
	bool early = cumActiveS < state.manifest.early_giveup_confirm_s;

	StopRecordingAndDisarm();
	state.FinishAttemptForCheckin(outcome, "", early, GetTickrate());
	SyncUploads(false);
	map_entered_ = false;
	active_map_name_.clear();
	draft_checkin = ObsRoom::CheckinAnswers{};
	screen = ObsRoom::Screen::CHECKIN_SEEN;
	if (engine && engine->hasLoaded) engine->ExecuteCommand("unpause; disconnect", true);
}

void ObservationRoom::SkipBonus() {
	if (screen != ObsRoom::Screen::LOBBY || !state.IsOnBonus()) return;
	state.SkipBonus();
	status_banner = "Bonus chamber skipped. Study complete — thank you!";
}

void ObservationRoom::OpenSubmissionsFolder() {
	if (!state.onboarding_done || state.pending_checkin.active) return;
	if (state.OpenSubmissionsAndDropUrl()) {
		status_banner = "Opened local submissions folder.";
	}
}

void ObservationRoom::CompleteOnboardingFlow() {
	state.CompleteOnboarding();
	SyncUploads(false);
	lobby_entered_wall_ = std::chrono::steady_clock::now();
	screen = ObsRoom::Screen::LOBBY;
	status_banner.clear();
}

void ObservationRoom::SubmitCheckin() {
	state.CommitCheckin(draft_checkin);
	SyncUploads(false);
	draft_checkin = ObsRoom::CheckinAnswers{};
	lobby_entered_wall_ = std::chrono::steady_clock::now();
	screen = ObsRoom::Screen::LOBBY;
	status_banner.clear();
}

void ObservationRoom::SyncUploads(bool resetBackoff) {
	uploader.DrainCompletions(state);
	uploader.Notify(state.pending_uploads, resetBackoff);
}

void ObservationRoom::DrainUploaderCompletions() {
	uploader.DrainCompletions(state);
}

void ObservationRoom::OnPreTick(bool simulating, int tick) {
	(void)tick;
	if (!initialized_ || !state.active.active) return;

	// Disarm sar_record_at once segment 1 starts so death reloads don't spam `record`.
	if (!record_disarmed_ && engine && engine->demorecorder && engine->demorecorder->isRecordingDemo) {
		record_disarmed_ = true;
		engine->ExecuteCommand("sar_record_at -1", true);
	}

	auto now = std::chrono::steady_clock::now();
	state.active.attempt_wall_s = std::chrono::duration<double>(now - attempt_start_wall_).count();

	if (session && session->isRunning && IsOnActiveChamberMap()) {
		map_entered_ = true;
		if (simulating && !engine->IsGamePaused() && !solve_latched_) {
			state.active.attempt_active_ticks += 1;
			state.active.attempt_active_s = state.active.attempt_active_ticks / GetTickrate();

			double cumS = CurrentChamberActiveSeconds();
			if (!warn_2m_sent_ && cumS >= (state.manifest.time_cap_s - state.manifest.warn_before_cap_s)) {
				warn_2m_sent_ = true;
				toastHud.AddToast("or", "2 minutes left in the 30-minute cap. Press [F9] anytime to pause or move on.");
			}
			if (!warn_cap_sent_ && cumS >= state.manifest.time_cap_s) {
				warn_cap_sent_ = true;
				toastHud.AddToast("or", "30-minute time cap reached. Press [F9] when ready to move on (or finish up).");
			}
		}
	}

	if (std::chrono::duration<double>(now - last_flush_wall_).count() >= 30.0) {
		last_flush_wall_ = now;
		state.SaveAtomic();
	}
}

void ObservationRoom::OnFrame() {
	if (!initialized_ || !state.active.active || !map_entered_ || solve_latched_) return;
	if (!engine || !engine->hoststate) return;

	// If the user manually disconnected to main menu mid-chamber, finalize cleanly as paused.
	if (!engine->hoststate->m_activeGame &&
	    (screen == ObsRoom::Screen::PLAYING || screen == ObsRoom::Screen::PAUSE_MODAL || screen == ObsRoom::Screen::GIVEUP_CONFIRM)) {
		PauseForLater();
	}
}

void ObservationRoom::HandleEntityInput(const char *entName, const char *className, const char *inputName, const char *param) {
	(void)className;
	if (!initialized_ || !state.active.active || solve_latched_) return;
	if (screen != ObsRoom::Screen::PLAYING) return;
	if (!IsOnActiveChamberMap()) return;
	if (!entName || !inputName) return;

	// Match chamber solve triggers (explicitly excluding @exit_airlock_door.Open).
	std::string trigger;
	if (!strcasecmp(inputName, "Trigger") && !strcmp(entName, "@relay_pti_level_end")) {
		trigger = "@relay_pti_level_end.Trigger";
	} else if (!strcasecmp(inputName, "Trigger") && !strcmp(entName, "@transition_from_map")) {
		trigger = "@transition_from_map.Trigger";
	} else if (!strcasecmp(inputName, "RunScriptCode") && param && std::strstr(param, "ReadyForTransition")) {
		trigger = "RunScriptCode(ReadyForTransition)";
	} else if (!strcasecmp(inputName, "OnLevelEnd")) {
		trigger = "OnLevelEnd";
	} else if (!strcasecmp(inputName, "ChangeLevel") || !strcasecmp(inputName, "ChangeLevelPostFade")) {
		trigger = inputName;
	} else {
		return;
	}

	solve_latched_ = true;
	auto now = std::chrono::steady_clock::now();
	state.active.attempt_wall_s = std::chrono::duration<double>(now - attempt_start_wall_).count();

	// Wait ~1.5s (90 host ticks) for elevator doors to close, then flush .dem and disconnect cleanly.
	Scheduler::InHostTicks(90, [trigger]() {
		if (!observationRoom || !observationRoom->hasLoaded || !observationRoom->state.active.active) return;
		observationRoom->StopRecordingAndDisarm();
		observationRoom->state.FinishAttemptForCheckin("solved", trigger, false, observationRoom->GetTickrate());
		observationRoom->SyncUploads(false);
		observationRoom->map_entered_ = false;
		observationRoom->active_map_name_.clear();
		observationRoom->draft_checkin = ObsRoom::CheckinAnswers{};
		observationRoom->screen = ObsRoom::Screen::CHECKIN_SEEN;
		if (engine && engine->hasLoaded) engine->ExecuteCommand("disconnect", true);
	});
}

void ObservationRoom::OnEntityInput(const char *entName, const char *className, const char *inputName, const char *param) {
	if (observationRoom && observationRoom->hasLoaded) {
		observationRoom->HandleEntityInput(entName, className, inputName, param);
	}
}

void ObservationRoom::OnUnload() {
	if (!initialized_) return;
	uploader.Stop();
	uploader.DrainCompletions(state);
	if (state.active.active) {
		auto now = std::chrono::steady_clock::now();
		state.active.attempt_wall_s = std::chrono::duration<double>(now - attempt_start_wall_).count();
	}
	state.SaveAtomic();
}

ON_INIT {
	if (observationRoom) observationRoom->Init();
}

ON_EVENT(PRE_TICK) {
	if (observationRoom) observationRoom->OnPreTick(event.simulating, event.tick);
}

ON_EVENT(FRAME) {
	if (observationRoom) observationRoom->OnFrame();
}

// Run after EngineDemoRecorder's priority-0 SAR_UNLOAD stops and checksums any open .dem.
ON_EVENT_P(SAR_UNLOAD, -10) {
	if (observationRoom) observationRoom->OnUnload();
}

CON_COMMAND_F(or_play, "Launch the next scheduled Observation Room chamber.\n", FCVAR_DONTRECORD | FCVAR_CLIENTCMD_CAN_EXECUTE) {
	if (observationRoom) observationRoom->LaunchCurrentChamber();
}

CON_COMMAND_F(or_pause_later, "Pause the active Observation Room chamber and return to Lobby.\n", FCVAR_DONTRECORD | FCVAR_CLIENTCMD_CAN_EXECUTE) {
	if (observationRoom) observationRoom->PauseForLater();
}

CON_COMMAND_F(or_give_up, "Give up on the active Observation Room chamber.\n", FCVAR_DONTRECORD | FCVAR_CLIENTCMD_CAN_EXECUTE) {
	if (observationRoom) observationRoom->RequestGiveUp();
}

CON_COMMAND_F(or_skip_bonus, "Skip the optional bonus chamber.\n", FCVAR_DONTRECORD | FCVAR_CLIENTCMD_CAN_EXECUTE) {
	if (observationRoom) observationRoom->SkipBonus();
}

CON_COMMAND_F(or_open_folder, "Open the local Observation Room submissions folder.\n", FCVAR_DONTRECORD | FCVAR_CLIENTCMD_CAN_EXECUTE) {
	if (observationRoom) observationRoom->OpenSubmissionsFolder();
}

// Native ESC menu (ingamemainmenu.res) Give Up bridge: Portal 2's InGameMainMenu::OnCommand("GoIdle")
// runs `gameui_hide` then `go_away_from_keyboard` (unused L4D2 command). Defer 2 host ticks so
// vgui->IsUIVisible() is false before GIVEUP_CONFIRM draws.
CON_COMMAND_F(go_away_from_keyboard, "Observation Room in-game menu Give Up bridge.\n", FCVAR_DONTRECORD | FCVAR_CLIENTCMD_CAN_EXECUTE | FCVAR_HIDDEN) {
	Scheduler::InHostTicks(2, []() {
		if (observationRoom && observationRoom->hasLoaded) {
			observationRoom->RequestGiveUp();
		}
	});
}

CON_COMMAND_F(or_sync_retry, "Retry pending Observation Room background uploads immediately.\n", FCVAR_DONTRECORD | FCVAR_CLIENTCMD_CAN_EXECUTE) {
	if (!observationRoom) return;
	if (!observationRoom->uploader.IsEnabled()) {
		console->Print("ObservationRoom: Upload endpoint not configured (local-only mode).\n");
		return;
	}
	observationRoom->SyncUploads(true);
	console->Print("ObservationRoom: Triggered upload retry (%zu pending).\n", observationRoom->state.pending_uploads.size());
}

CON_COMMAND_F(or_status, "Print Observation Room session status.\n", FCVAR_DONTRECORD) {
	if (!observationRoom) return;
	const auto &st = observationRoom->state;
	auto sync = observationRoom->uploader.GetSyncStatus();
	const char *syncName = "local_only";
	if (sync.state == ObsRoom::SyncState::ALL_SYNCED) syncName = "all_synced";
	else if (sync.state == ObsRoom::SyncState::UPLOADING) syncName = "uploading";
	else if (sync.state == ObsRoom::SyncState::OFFLINE) syncName = "offline";
	console->Print("ObservationRoom: pid=%s order=%s idx=%d/%zu pending_uploads=%zu sync=%s\n",
		st.participant_id.c_str(), st.block_order.c_str(), st.current_index, st.schedule.size(), st.pending_uploads.size(), syncName);
	if (st.active.active) {
		console->Print("  active: %s (a%d) active=%.1fs wall=%.1fs\n",
			st.active.chamber.c_str(), st.active.attempt, st.active.attempt_active_s, st.active.attempt_wall_s);
	}
}
