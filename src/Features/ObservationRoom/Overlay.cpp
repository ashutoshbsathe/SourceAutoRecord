#include "Overlay.hpp"

#include "Modules/Engine.hpp"
#include "Modules/InputSystem.hpp"
#include "Modules/Scheme.hpp"
#include "Modules/Surface.hpp"
#include "Modules/VGui.hpp"
#include "ObservationRoom.hpp"
#include "Utils.hpp"

#include <array>
#include <string>
#include <vector>

namespace {

enum KeySlot {
	K_1 = 0,
	K_2,
	K_3,
	K_4,
	K_5,
	K_ENTER,
	K_PAD_ENTER,
	K_F9,
	K_O,
	K_Q,
	K_S,
	K_COUNT
};

constexpr std::array<ButtonCode_t, K_COUNT> kPollCodes = {
	KEY_1,
	KEY_2,
	KEY_3,
	KEY_4,
	KEY_5,
	KEY_ENTER,
	KEY_PAD_ENTER,
	KEY_F9,
	KEY_O,
	KEY_Q,
	KEY_S,
};

struct KeyState {
	std::array<bool, K_COUNT> prev{};
	std::array<bool, K_COUNT> pressed{};

	void Poll(bool allowInput) {
		pressed.fill(false);
		if (!inputSystem || !inputSystem->hasLoaded) return;
		for (int i = 0; i < K_COUNT; ++i) {
			bool down = inputSystem->IsKeyDown(kPollCodes[i]);
			if (allowInput && down && !prev[i]) pressed[i] = true;
			prev[i] = down;
		}
	}

	bool Hit(KeySlot k) const { return pressed[k]; }
	bool Enter() const { return pressed[K_ENTER] || pressed[K_PAD_ENTER]; }
};

KeyState g_keys;

struct Fonts {
	bool ready = false;
	Surface::HFont title = 0;
	Surface::HFont body = 0;
	Surface::HFont small = 0;

	void Ensure() {
		if (ready || !scheme || !scheme->hasLoaded) return;
		auto pick = [](int sz) -> Surface::HFont {
			Surface::HFont def = scheme->GetDefaultFont();
			Surface::HFont f = scheme->FindFont("Trebuchet MS", sz);
			if (f == def) f = scheme->FindFont("DejaVu Sans", sz);
			if (f == def) f = scheme->GetFontByID(6);
			return f;
		};
		title = pick(28);
		body = pick(19);
		small = pick(15);
		ready = true;
	}
};

Fonts g_fonts;

struct Line {
	std::string text;
	Color color;
	bool small = false;
};

const Color kBgDim{8, 10, 14, 195};
const Color kCardBg{16, 20, 28, 240};
const Color kBorder{56, 72, 92, 230};
const Color kAccentCyan{64, 196, 255, 255};
const Color kAccentAmber{245, 192, 64, 255};
const Color kTextMain{238, 242, 248, 255};
const Color kTextMuted{168, 180, 198, 255};
const Color kTextGreen{110, 232, 140, 255};

void DrawCard(int x, int y, int w, Color accent, const std::string &title, const std::string &subtitle, const std::vector<Line> &lines, const std::string &footer, bool dimFullScreen, int sw, int sh) {
	g_fonts.Ensure();
	const int padX = 26;
	const int padY = 22;
	const int titleH = surface->GetFontHeight(g_fonts.title);
	const int bodyH = surface->GetFontHeight(g_fonts.body);
	const int smallH = surface->GetFontHeight(g_fonts.small);

	int h = padY * 2 + titleH + 8;
	if (!subtitle.empty()) h += smallH + 10;
	for (const auto &ln : lines) {
		if (ln.text.empty()) {
			h += 10;
		} else {
			h += (ln.small ? smallH : bodyH) + 7;
		}
	}
	if (!footer.empty()) h += 16 + smallH;

	if (y < 0) y = (sh - h) / 2;
	if (x < 0) x = (sw - w) / 2;

	if (dimFullScreen) {
		surface->DrawRect(kBgDim, 0, 0, sw, sh);
	}

	// Card border + background + top accent strip.
	surface->DrawRect(kBorder, x - 1, y - 1, x + w + 1, y + h + 1);
	surface->DrawRect(kCardBg, x, y, x + w, y + h);
	surface->DrawRect(accent, x, y, x + w, y + 4);

	int curY = y + padY;
	surface->DrawTxt(g_fonts.title, x + padX, curY, kTextMain, "%s", title.c_str());
	curY += titleH + 8;

	if (!subtitle.empty()) {
		surface->DrawTxt(g_fonts.small, x + padX, curY, accent, "%s", subtitle.c_str());
		curY += smallH + 10;
	}

	for (const auto &ln : lines) {
		if (ln.text.empty()) {
			curY += 10;
			continue;
		}
		Surface::HFont f = ln.small ? g_fonts.small : g_fonts.body;
		surface->DrawTxt(f, x + padX, curY, ln.color, "%s", ln.text.c_str());
		curY += (ln.small ? smallH : bodyH) + 7;
	}

	if (!footer.empty()) {
		curY += 10;
		surface->DrawRect(kBorder, x + padX, curY - 5, x + w - padX, curY - 4);
		surface->DrawTxt(g_fonts.small, x + padX, curY + 2, kTextMuted, "%s", footer.c_str());
	}
}

std::string FormatMmSs(double secs) {
	int s = static_cast<int>(secs);
	if (s < 0) s = 0;
	return Utils::ssprintf("%dm %02ds", s / 60, s % 60);
}

std::string DescribeCurrentChamber(const ObsRoom::State &st) {
	const auto *cp = st.CurrentChamber();
	if (!cp) return "All chambers complete";
	if (cp->phase == "gate") return "Warmup Gate (Chamber 0)";
	if (cp->phase == "bonus") return "Optional Bonus Chamber (#13)";

	int posInPhase = 0;
	int totalInPhase = 0;
	for (size_t i = 0; i < st.schedule.size(); ++i) {
		if (st.schedule[i].phase == cp->phase) {
			totalInPhase += 1;
			if (static_cast<int>(i) <= st.current_index) posInPhase += 1;
		}
	}
	const char *label = (cp->phase == "part1") ? "Part 1" : "Part 2";
	return Utils::ssprintf("%s — Chamber %d of %d", label, posInPhase, totalInPhase);
}

void HandleInput(ObservationRoom &obs, bool inGame, bool gameUiOpen) {
	using S = ObsRoom::Screen;
	bool allow = engine->IsGameFocused() && !engine->ConsoleVisible();

	// Never hijack native ESC pause menu while in-game.
	if (inGame && gameUiOpen) {
		if (obs.screen == S::PAUSE_MODAL || obs.screen == S::GIVEUP_CONFIRM) {
			obs.screen = S::PLAYING;
		}
		g_keys.Poll(false);
		return;
	}

	g_keys.Poll(allow);
	if (!allow) return;

	switch (obs.screen) {
		case S::ONBOARD_CONSENT:
			if (g_keys.Hit(K_1)) {
				obs.state.profile.consent_given = true;
				obs.state.profile.consent_playtime_vdf = true;
				obs.screen = S::ONBOARD_P2_EXP;
			} else if (g_keys.Hit(K_2)) {
				obs.state.profile.consent_given = true;
				obs.state.profile.consent_playtime_vdf = false;
				obs.screen = S::ONBOARD_P2_EXP;
			} else if (g_keys.Hit(K_3)) {
				engine->ExecuteCommand("quit");
			}
			break;

		case S::ONBOARD_P2_EXP:
			if (g_keys.Hit(K_1)) {
				obs.state.profile.p2_experience = "novice";
				obs.screen = S::ONBOARD_FPS;
			} else if (g_keys.Hit(K_2)) {
				obs.state.profile.p2_experience = "casual";
				obs.screen = S::ONBOARD_FPS;
			} else if (g_keys.Hit(K_3)) {
				obs.state.profile.p2_experience = "veteran";
				obs.screen = S::ONBOARD_FPS;
			}
			break;

		case S::ONBOARD_FPS:
			if (g_keys.Hit(K_1)) {
				obs.state.profile.fps_familiarity = "low";
				obs.screen = S::ONBOARD_INPUT;
			} else if (g_keys.Hit(K_2)) {
				obs.state.profile.fps_familiarity = "medium";
				obs.screen = S::ONBOARD_INPUT;
			} else if (g_keys.Hit(K_3)) {
				obs.state.profile.fps_familiarity = "high";
				obs.screen = S::ONBOARD_INPUT;
			}
			break;

		case S::ONBOARD_INPUT:
			if (g_keys.Hit(K_1)) {
				obs.state.profile.input_device = "mouse_kb";
				obs.screen = S::ONBOARD_REFRESHER;
			} else if (g_keys.Hit(K_2)) {
				obs.state.profile.input_device = "trackpad";
				obs.screen = S::ONBOARD_REFRESHER;
			} else if (g_keys.Hit(K_3)) {
				obs.state.profile.input_device = "controller";
				obs.screen = S::ONBOARD_REFRESHER;
			}
			break;

		case S::ONBOARD_REFRESHER:
			if (g_keys.Hit(K_1) || g_keys.Enter()) {
				obs.CompleteOnboardingFlow();
			}
			break;

		case S::LOBBY:
			if (inGame) break;
			if (g_keys.Enter() && !obs.state.IsAllComplete()) {
				obs.LaunchCurrentChamber();
			} else if (g_keys.Hit(K_O)) {
				obs.OpenSubmissionsFolder();
			} else if (g_keys.Hit(K_S) && obs.state.IsOnBonus()) {
				obs.SkipBonus();
			} else if (g_keys.Hit(K_Q)) {
				engine->ExecuteCommand("quit");
			}
			break;

		case S::PLAYING:
			if (inGame && g_keys.Hit(K_F9)) {
				obs.OpenPauseModal();
			}
			break;

		case S::PAUSE_MODAL:
			if (g_keys.Hit(K_1) || g_keys.Hit(K_F9)) {
				obs.ResumeFromPauseModal();
			} else if (g_keys.Hit(K_2)) {
				obs.PauseForLater();
			} else if (g_keys.Hit(K_3)) {
				obs.RequestGiveUp();
			}
			break;

		case S::GIVEUP_CONFIRM:
			if (g_keys.Hit(K_1)) {
				obs.ConfirmGiveUp();
			} else if (g_keys.Hit(K_2) || g_keys.Hit(K_F9)) {
				obs.ResumeFromPauseModal();
			}
			break;

		case S::CHECKIN_SEEN:
			if (g_keys.Hit(K_1)) {
				obs.draft_checkin.seen_before = false;
				obs.screen = S::CHECKIN_DIFFICULTY;
			} else if (g_keys.Hit(K_2)) {
				obs.draft_checkin.seen_before = true;
				obs.screen = S::CHECKIN_DIFFICULTY;
			}
			break;

		case S::CHECKIN_DIFFICULTY: {
			int diff = 0;
			if (g_keys.Hit(K_1)) diff = 1;
			else if (g_keys.Hit(K_2)) diff = 2;
			else if (g_keys.Hit(K_3)) diff = 3;
			else if (g_keys.Hit(K_4)) diff = 4;
			else if (g_keys.Hit(K_5)) diff = 5;
			if (diff > 0) {
				obs.draft_checkin.difficulty = diff;
				if (obs.state.pending_checkin.outcome == "solved") {
					obs.draft_checkin.primary_blocker.clear();
					obs.SubmitCheckin();
				} else {
					obs.screen = S::CHECKIN_BLOCKER;
				}
			}
			break;
		}

		case S::CHECKIN_BLOCKER: {
			const char *blocker = nullptr;
			if (g_keys.Hit(K_1)) blocker = "core_trick";
			else if (g_keys.Hit(K_2)) blocker = "execution";
			else if (g_keys.Hit(K_3)) blocker = "missed_element";
			else if (g_keys.Hit(K_4)) blocker = "too_many_steps";
			else if (g_keys.Hit(K_5)) blocker = "other";
			if (blocker) {
				obs.draft_checkin.primary_blocker = blocker;
				obs.SubmitCheckin();
			}
			break;
		}
	}
}

void DrawCurrentScreen(const ObservationRoom &obs, int sw, int sh, bool inGame) {
	using S = ObsRoom::Screen;
	const auto &st = obs.state;
	int cardW = (sw < 900) ? (sw - 60) : 640;

	switch (obs.screen) {
		case S::ONBOARD_CONSENT:
			DrawCard(-1, -1, cardW, kAccentCyan,
				"OBSERVATION ROOM — WELCOME (1/4)",
				"Test Chambers Human Benchmark  |  Participant " + st.participant_id,
				{
					{"Gameplay is recorded locally as pseudonymous .dem replays.", kTextMain, true},
					{"No raw SteamID or personal info is saved. 30-min cap per chamber.", kTextMuted, true},
					{"You can pause [F9] or stop at any time.", kTextMuted, true},
					{"", kTextMain, false},
					{"[1]  I consent + auto-read my Portal 2 hours from Steam", kTextGreen, false},
					{"[2]  I consent (skip reading Steam playtime)", kTextMain, false},
					{"[3]  Decline and quit", kTextMuted, false},
				},
				"Press 1, 2, or 3 on your keyboard", true, sw, sh);
			break;

		case S::ONBOARD_P2_EXP:
			DrawCard(-1, -1, cardW, kAccentCyan,
				"PORTAL 2 EXPERIENCE (2/4)",
				"Used only for anonymous cohort grouping",
				{
					{"Roughly how much Portal 2 have you played?", kTextMain, false},
					{"", kTextMain, false},
					{"[1]  Novice     (under 2 hours / new to Portal 2)", kTextMain, false},
					{"[2]  Casual     (2 - 50 hours / finished campaign)", kTextMain, false},
					{"[3]  Veteran    (50+ hours / workshop puzzles or mods)", kTextMain, false},
				},
				"Press 1, 2, or 3", true, sw, sh);
			break;

		case S::ONBOARD_FPS:
			DrawCard(-1, -1, cardW, kAccentCyan,
				"3D / FPS FAMILIARITY (3/4)",
				"Helps separate puzzle reasoning from camera controls",
				{
					{"How comfortable are you with first-person 3D controls?", kTextMain, false},
					{"", kTextMain, false},
					{"[1]  Low        (rarely play first-person games)", kTextMain, false},
					{"[2]  Medium     (comfortable with WASD + camera)", kTextMain, false},
					{"[3]  High       (play FPS / 3D action games regularly)", kTextMain, false},
				},
				"Press 1, 2, or 3", true, sw, sh);
			break;

		case S::ONBOARD_INPUT:
			DrawCard(-1, -1, cardW, kAccentCyan,
				"INPUT DEVICE (3B/4)",
				"Select what you are playing with right now",
				{
					{"[1]  Mouse + Keyboard", kTextMain, false},
					{"[2]  Laptop Trackpad + Keyboard", kTextMain, false},
					{"[3]  Controller / Gamepad", kTextMain, false},
				},
				"Press 1, 2, or 3", true, sw, sh);
			break;

		case S::ONBOARD_REFRESHER:
			DrawCard(-1, -1, cardW + 60, kAccentCyan,
				"PORTAL 2 MECHANICS QUICK REFRESHER (4/4)",
				"Everything you might encounter in the chambers",
				{
					{"* Fizzlers: lasers pass through; portals blocked; clears carried cubes.", kTextMain, true},
					{"* Reflector cubes: redirect lasers horizontally (use portals to change height).", kTextMain, true},
					{"* Gels: Blue = bounce (hold crouch to stop); Orange = speed; White = portalable.", kTextMain, true},
					{"* Funnels & Bridges: funnels carry player/cubes; bridges pass lasers & portals.", kTextMain, true},
					{"* Faith plates: preserve momentum; steer mid-air with WASD.", kTextMain, true},
					{"* Turrets: held cubes shield fire; tip over to disable.", kTextMain, true},
					{"* Controls: native [ESC] for Options; [F9] anytime to Pause or Give Up.", kAccentAmber, true},
					{"", kTextMain, false},
					{"[1] or [ENTER]  Ready — go to Lobby", kTextGreen, false},
				},
				"Tip: your Portal 2 sensitivity & keybinds were inherited automatically", true, sw, sh);
			break;

		case S::LOBBY: {
			if (inGame) break;
			int doneCount = 0;
			for (const auto &cp : st.schedule) {
				if (!cp.outcome.empty()) doneCount += 1;
			}
			std::vector<Line> lines;
			lines.push_back({Utils::ssprintf("Progress: %d / %zu chambers completed", doneCount, st.schedule.size()), kTextMain, false});

			if (st.IsAtPart1Break()) {
				lines.push_back({"", kTextMain, false});
				lines.push_back({"Part 1 Complete! Great spot to take a break.", kTextGreen, false});
				lines.push_back({"Your progress is saved — quit safely or continue to Part 2.", kTextMuted, true});
			}

			lines.push_back({"", kTextMain, false});
			if (st.IsAllComplete()) {
				lines.push_back({"All scheduled chambers complete — thank you!", kTextGreen, false});
			} else {
				lines.push_back({"Next: " + DescribeCurrentChamber(st), kAccentCyan, false});
				if (const auto *cp = st.CurrentChamber(); cp && cp->cum_active_s > 1.0) {
					lines.push_back({"Resuming chamber (" + FormatMmSs(cp->cum_active_s) + " active so far)", kAccentAmber, true});
				}
			}

			lines.push_back({"", kTextMain, false});
			if (!st.IsAllComplete()) {
				lines.push_back({"[ENTER]  Launch Next Chamber", kTextGreen, false});
			}
			if (st.IsOnBonus()) {
				lines.push_back({"[S]      Skip Optional Bonus & Finish", kTextMuted, false});
			}
			lines.push_back({"[O]      Open Local Submissions Folder", kTextMain, false});
			lines.push_back({"[Q]      Quit Game", kTextMuted, false});

			if (!obs.status_banner.empty()) {
				lines.push_back({"", kTextMain, false});
				lines.push_back({obs.status_banner, kAccentAmber, true});
			}

			std::string syncFooter = Utils::ssprintf("Saved locally: %zu file(s) in submissions/%s/",
				st.pending_uploads.size(), st.participant_id.c_str());

			// Anchor cleanly on the right side so it pairs naturally with Portal 2's left-side menu buttons.
			int lobbyW = (sw < 1100) ? (cardW - 40) : 540;
			int lobbyX = (sw >= 1000) ? (sw - lobbyW - 60) : -1;
			DrawCard(lobbyX, -1, lobbyW, kAccentCyan,
				"OBSERVATION ROOM",
				"Participant " + st.participant_id + "  |  Suite " + st.manifest.suite_id,
				lines, syncFooter, false, sw, sh);
			break;
		}

		case S::PLAYING:
			// Hidden timer in-chamber per spec §5.3 (only gentle toasts at T-2m and T=30m).
			break;

		case S::PAUSE_MODAL: {
			double activeS = obs.CurrentChamberActiveSeconds();
			DrawCard(-1, -1, 540, kAccentAmber,
				"CHAMBER PAUSED",
				DescribeCurrentChamber(st) + "  |  Active: " + FormatMmSs(activeS) + " / 30m 00s",
				{
					{"[1] or [F9]  Resume Chamber", kTextGreen, false},
					{"[2]          Pause for Later (save & return to Lobby)", kTextMain, false},
					{"[3]          Give Up on This Chamber", kAccentAmber, false},
				},
				"Need Audio / Mouse / Video settings? Press [ESC] for native Options.", true, sw, sh);
			break;
		}

		case S::GIVEUP_CONFIRM: {
			double activeS = obs.CurrentChamberActiveSeconds();
			DrawCard(-1, -1, 560, kAccentAmber,
				"CONFIRM GIVE UP?",
				"Active time so far: " + FormatMmSs(activeS) + " (under 5 minutes)",
				{
					{"You can also choose Pause for Later if you just want a break.", kTextMuted, true},
					{"", kTextMain, false},
					{"[1]  Yes, Give Up and move on", kAccentAmber, false},
					{"[2]  Cancel and Resume Chamber", kTextGreen, false},
				},
				"Press 1 or 2", true, sw, sh);
			break;
		}

		case S::CHECKIN_SEEN: {
			std::string outcomeTitle = (st.pending_checkin.outcome == "solved")
				? "CHAMBER SOLVED!"
				: (st.pending_checkin.outcome == "time_cap" ? "TIME CAP REACHED" : "CHAMBER ENDED");
			Color accent = (st.pending_checkin.outcome == "solved") ? kTextGreen : kAccentAmber;
			DrawCard(-1, -1, 580, accent,
				outcomeTitle + " — QUICK CHECK-IN (1/2)",
				"Active time: " + FormatMmSs(st.pending_checkin.cum_active_s),
				{
					{"Have you played or seen this puzzle before today?", kTextMain, false},
					{"", kTextMain, false},
					{"[1]  No — first time seeing it", kTextGreen, false},
					{"[2]  Yes — I recognized / played it before", kTextMain, false},
				},
				"Press 1 or 2", true, sw, sh);
			break;
		}

		case S::CHECKIN_DIFFICULTY: {
			bool solved = (st.pending_checkin.outcome == "solved");
			DrawCard(-1, -1, 580, solved ? kTextGreen : kAccentAmber,
				solved ? "QUICK CHECK-IN (2/2)" : "QUICK CHECK-IN (2/3)",
				"How difficult did this chamber feel?",
				{
					{"[1]  1 — Very Easy", kTextMain, false},
					{"[2]  2 — Easy", kTextMain, false},
					{"[3]  3 — Medium", kTextMain, false},
					{"[4]  4 — Hard", kTextMain, false},
					{"[5]  5 — Very Hard", kTextMain, false},
				},
				"Press 1 - 5", true, sw, sh);
			break;
		}

		case S::CHECKIN_BLOCKER:
			DrawCard(-1, -1, 600, kAccentAmber,
				"QUICK CHECK-IN (3/3)",
				"What was the main blocker on this chamber?",
				{
					{"[1]  Couldn't figure out the core puzzle trick", kTextMain, false},
					{"[2]  Knew the idea, but execution / timing was tricky", kTextMain, false},
					{"[3]  Missed a portalable surface or mechanic", kTextMain, false},
					{"[4]  Too many steps / ran out of patience or time", kTextMain, false},
					{"[5]  Other / got stuck or hit a bug", kTextMain, false},
				},
				"Press 1 - 5", true, sw, sh);
			break;
	}
}

}  // namespace

ObservationRoomHud::ObservationRoomHud()
	: Hud(HudType_Menu | HudType_InGame | HudType_Paused, false) {
}

bool ObservationRoomHud::ShouldDraw() {
	if (!observationRoom || !observationRoom->hasLoaded) return false;
	return Hud::ShouldDraw();
}

bool ObservationRoomHud::GetCurrentSize(int &xSize, int &ySize) {
	return false;
}

void ObservationRoomHud::Paint(int slot) {
	if (slot != 0 || !observationRoom || !engine || !engine->hasLoaded) return;

	bool inGame = engine->hoststate && engine->hoststate->m_activeGame;
	bool gameUiOpen = vgui && vgui->hasLoaded && vgui->IsUIVisible();

	HandleInput(*observationRoom, inGame, gameUiOpen);

	if (inGame && gameUiOpen) return;

	int sw = 0, sh = 0;
	engine->GetScreenSize(nullptr, sw, sh);
	if (sw <= 0 || sh <= 0) return;

	DrawCurrentScreen(*observationRoom, sw, sh, inGame);
}

ObservationRoomHud observationRoomHud;
