#include "Overlay.hpp"

#include "Modules/Engine.hpp"
#include "Modules/InputSystem.hpp"
#include "Modules/Scheme.hpp"
#include "Modules/Surface.hpp"
#include "Modules/VGui.hpp"
#include "ObservationRoom.hpp"
#include "Utils.hpp"

#include <algorithm>
#include <array>
#include <cmath>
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
	K_S,
	K_MOUSE_LEFT,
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
	KEY_S,
	MOUSE_LEFT,
};

struct InputState {
	std::array<bool, K_COUNT> prev{};
	std::array<bool, K_COUNT> pressed{};
	int mx = -1;
	int my = -1;

	void Poll(bool allowInput) {
		pressed.fill(false);
		if (!inputSystem || !inputSystem->hasLoaded) return;
		inputSystem->GetCursorPos(mx, my);
		for (int i = 0; i < K_COUNT; ++i) {
			bool down = inputSystem->IsKeyDown(kPollCodes[i]);
			if (allowInput && down && !prev[i]) pressed[i] = true;
			prev[i] = down;
		}
	}

	bool Hit(KeySlot k) const { return pressed[k]; }
	bool Enter() const { return pressed[K_ENTER] || pressed[K_PAD_ENTER]; }
	bool Click() const { return pressed[K_MOUSE_LEFT]; }
};

InputState g_input;

// Resolution-proportional native Portal 2 BaseModUI fonts (re-queried if screen height changes).
struct Fonts {
	int cachedSh = 0;
	Surface::HFont title = 0;
	Surface::HFont button = 0;
	Surface::HFont body = 0;
	Surface::HFont caption = 0;

	void Ensure(int sh) {
		if (cachedSh == sh && title != 0) return;
		if (!scheme || !scheme->hasLoaded) return;
		float s = std::clamp(sh / 1080.0f, 0.65f, 2.0f);
		auto pick = [](const char *primary, const char *fallback, int sz) -> Surface::HFont {
			Surface::HFont def = scheme->GetDefaultFont();
			Surface::HFont f = scheme->FindFont(primary, sz);
			if (f == def && fallback) f = scheme->FindFont(fallback, sz);
			if (f == def) f = scheme->FindFont("Helvetica", sz);
			if (f == def) f = scheme->FindFont("Trebuchet MS", sz);
			if (f == def) f = scheme->FindFont("DejaVu Sans", sz);
			if (f == def) f = scheme->GetFontByID(6);
			return f;
		};
		title = pick("UniversLTStd-BoldCn", "UniversLTStd-Cn", std::max(18, static_cast<int>(std::lround(30 * s))));
		button = pick("UniversLTStd-BoldCn", "UniversLTStd-Cn", std::max(15, static_cast<int>(std::lround(22 * s))));
		body = pick("UniversLTStd-Cn", "Helvetica", std::max(14, static_cast<int>(std::lround(19 * s))));
		caption = pick("UniversLTStd-Cn", "Helvetica", std::max(12, static_cast<int>(std::lround(16 * s))));
		cachedSh = sh;
	}
};

Fonts g_fonts;

// Portal 2 BaseModUI color palette (sourced from resource/basemodui_scheme.res).
const Color kDimBg{0, 0, 0, 185};
const Color kPanelBg{18, 20, 22, 238};
const Color kPanelBorder{98, 104, 110, 180};
const Color kRuleColor{64, 68, 74, 190};
const Color kTitleText{242, 244, 246, 255};
const Color kBodyText{214, 218, 224, 255};
const Color kMutedText{152, 158, 166, 255};
const Color kApertureBlue{118, 186, 228, 255};
const Color kSoftGreen{132, 214, 156, 255};
const Color kSoftAmber{235, 188, 92, 255};

const Color kBtnIdleBg{255, 255, 255, 10};
const Color kBtnHoverBg{255, 255, 255, 42};
const Color kBtnHoverBar{255, 255, 255, 235};
const Color kBtnIdleText{196, 202, 208, 255};
const Color kBtnHoverText{255, 255, 255, 255};
const Color kNextRowBg{66, 142, 192, 46};

struct TextRow {
	std::string text;
	Color color;
	bool isSmall = false;
};

struct ActionButton {
	int id = 0;
	std::string label;
	KeySlot key = K_COUNT;
	bool alsoEnter = false;
	bool alsoF9 = false;
};

struct HoverTracker {
	ObsRoom::Screen lastScreen = ObsRoom::Screen::LOBBY;
	int lastHoverId = -1;

	void Update(ObsRoom::Screen scr, int hoverId) {
		if (scr != lastScreen) {
			lastScreen = scr;
			lastHoverId = hoverId;
			return;
		}
		if (hoverId != lastHoverId) {
			lastHoverId = hoverId;
			if (hoverId >= 0 && engine && engine->hasLoaded) {
				engine->ExecuteCommand("play ui/menu_focus.wav", true);
			}
		}
	}
};

HoverTracker g_hover;

void PlayAcceptSound() {
	if (engine && engine->hasLoaded) {
		engine->ExecuteCommand("play ui/menu_accept.wav", true);
	}
}

void DrawFallbackCursor(int mx, int my, float s) {
	if (mx < 0 || my < 0) return;
	int sz = std::max(8, static_cast<int>(std::lround(11 * s)));
	surface->DrawRect(Color{0, 0, 0, 220}, mx - 1, my - 1, mx + sz + 1, my + 3);
	surface->DrawRect(Color{0, 0, 0, 220}, mx - 1, my - 1, mx + 3, my + sz + 1);
	surface->DrawRect(Color{255, 255, 255, 255}, mx, my, mx + sz, my + 2);
	surface->DrawRect(Color{255, 255, 255, 255}, mx, my, mx + 2, my + sz);
	for (int i = 2; i < sz - 1; ++i) {
		surface->DrawRect(Color{255, 255, 255, 230}, mx + i, my + i, mx + i + 2, my + i + 2);
	}
}

std::string FormatMmSs(double secs) {
	int s = static_cast<int>(secs);
	if (s < 0) s = 0;
	return Utils::ssprintf("%dm %02ds", s / 60, s % 60);
}

std::string PhaseLabel(const std::string &phase) {
	if (phase == "gate") return "Gate";
	if (phase == "part1") return "Part 1";
	if (phase == "part2") return "Part 2";
	if (phase == "bonus") return "Bonus";
	return phase;
}

std::string DescribeCurrentChamber(const ObsRoom::State &st) {
	const auto *cp = st.CurrentChamber();
	if (!cp) return "All chambers complete";
	if (cp->phase == "gate") return cp->code + "  (Warmup Gate)";
	if (cp->phase == "bonus") return cp->code + "  (Optional Bonus)";

	int posInPhase = 0;
	int totalInPhase = 0;
	for (size_t i = 0; i < st.schedule.size(); ++i) {
		if (st.schedule[i].phase == cp->phase) {
			totalInPhase += 1;
			if (static_cast<int>(i) <= st.current_index) posInPhase += 1;
		}
	}
	return Utils::ssprintf("%s  (%s · %d of %d)", cp->code.c_str(), PhaseLabel(cp->phase).c_str(), posInPhase, totalInPhase);
}

// Render a Portal 2 BaseModUI-styled interactive dialog and return clicked/triggered button id (or -1).
int RenderDialog(
	ObsRoom::Screen scr,
	int sw,
	int sh,
	const std::string &title,
	const std::string &subtitle,
	const std::vector<TextRow> &notes,
	const std::vector<ActionButton> &buttons,
	const std::string &footer,
	bool allowInput,
	bool drawCursorFallback,
	bool clearLeftMenu = false) {
	g_fonts.Ensure(sh);
	const float s = std::clamp(sh / 1080.0f, 0.65f, 2.0f);
	const int padX = std::max(18, static_cast<int>(std::lround(28 * s)));
	const int padY = std::max(16, static_cast<int>(std::lround(24 * s)));
	const int rowGap = std::max(5, static_cast<int>(std::lround(8 * s)));
	const int btnPadX = std::max(12, static_cast<int>(std::lround(16 * s)));
	const int btnPadY = std::max(7, static_cast<int>(std::lround(10 * s)));

	const int titleH = surface->GetFontHeight(g_fonts.title);
	const int btnH = surface->GetFontHeight(g_fonts.button);
	const int bodyH = surface->GetFontHeight(g_fonts.body);
	const int smallH = surface->GetFontHeight(g_fonts.caption);
	const int btnBoxH = btnH + btnPadY * 2;

	int maxContentW = surface->GetFontLength(g_fonts.title, "%s", title.c_str());
	if (!subtitle.empty()) {
		maxContentW = std::max(maxContentW, surface->GetFontLength(g_fonts.caption, "%s", subtitle.c_str()));
	}
	for (const auto &n : notes) {
		if (n.text.empty()) continue;
		Surface::HFont f = n.isSmall ? g_fonts.caption : g_fonts.body;
		maxContentW = std::max(maxContentW, surface->GetFontLength(f, "%s", n.text.c_str()));
	}
	for (const auto &b : buttons) {
		int bw = surface->GetFontLength(g_fonts.button, "%s", b.label.c_str()) + btnPadX * 2 + static_cast<int>(16 * s);
		maxContentW = std::max(maxContentW, bw);
	}
	if (!footer.empty()) {
		maxContentW = std::max(maxContentW, surface->GetFontLength(g_fonts.caption, "%s", footer.c_str()));
	}

	int minW = static_cast<int>(std::lround(520 * s));
	int maxW = std::max(minW, static_cast<int>(std::lround(sw * 0.78f)));
	int w = std::clamp(maxContentW + padX * 2, minW, std::min(sw - 32, maxW));

	int h = padY * 2 + titleH + rowGap;
	if (!subtitle.empty()) h += smallH + rowGap;
	h += rowGap;  // rule under header
	for (const auto &n : notes) {
		h += n.text.empty() ? rowGap : ((n.isSmall ? smallH : bodyH) + rowGap);
	}
	if (!notes.empty() && !buttons.empty()) h += rowGap;
	for (size_t i = 0; i < buttons.size(); ++i) {
		h += btnBoxH + (i + 1 < buttons.size() ? rowGap : 0);
	}
	if (!footer.empty()) h += rowGap * 2 + smallH;

	int x = (sw - w) / 2;
	if (clearLeftMenu) {
		int leftMenuRight = static_cast<int>(std::lround((88.0 + 250.0) * (sh / 480.0)));
		int gap = std::max(24, static_cast<int>(std::lround(32 * s)));
		int availRightW = sw - leftMenuRight - gap * 2;
		if (availRightW >= minW) {
			w = std::clamp(maxContentW + padX * 2, minW, availRightW);
			x = leftMenuRight + gap + (availRightW - w) / 2;
		}
	}
	int y = (sh - h) / 2;

	if (!clearLeftMenu) {
		surface->DrawRect(kDimBg, 0, 0, sw, sh);
	}
	surface->DrawRect(kPanelBorder, x - 1, y - 1, x + w + 1, y + h + 1);
	surface->DrawRect(kPanelBg, x, y, x + w, y + h);

	int curY = y + padY;
	surface->DrawTxt(g_fonts.title, x + padX, curY, kTitleText, "%s", title.c_str());
	curY += titleH + rowGap;

	if (!subtitle.empty()) {
		surface->DrawTxt(g_fonts.caption, x + padX, curY, kApertureBlue, "%s", subtitle.c_str());
		curY += smallH + rowGap;
	}

	surface->DrawRect(kRuleColor, x + padX, curY, x + w - padX, curY + 1);
	curY += rowGap;

	for (const auto &n : notes) {
		if (n.text.empty()) {
			curY += rowGap;
			continue;
		}
		Surface::HFont f = n.isSmall ? g_fonts.caption : g_fonts.body;
		surface->DrawTxt(f, x + padX, curY, n.color, "%s", n.text.c_str());
		curY += (n.isSmall ? smallH : bodyH) + rowGap;
	}

	if (!notes.empty() && !buttons.empty()) curY += rowGap;

	int hoveredId = -1;
	int triggeredId = -1;
	const int bx0 = x + padX;
	const int bx1 = x + w - padX;
	const int barW = std::max(3, static_cast<int>(std::lround(4 * s)));

	for (size_t i = 0; i < buttons.size(); ++i) {
		const auto &b = buttons[i];
		int by0 = curY;
		int by1 = curY + btnBoxH;
		bool hovered = allowInput && g_input.mx >= bx0 && g_input.mx <= bx1 && g_input.my >= by0 && g_input.my <= by1;
		if (hovered) hoveredId = b.id;

		surface->DrawRect(hovered ? kBtnHoverBg : kBtnIdleBg, bx0, by0, bx1, by1);
		if (hovered) {
			surface->DrawRect(kBtnHoverBar, bx0, by0, bx0 + barW, by1);
		}
		surface->DrawTxt(g_fonts.button, bx0 + btnPadX, by0 + btnPadY, hovered ? kBtnHoverText : kBtnIdleText, "%s", b.label.c_str());

		if (allowInput && triggeredId < 0) {
			if (hovered && g_input.Click()) {
				triggeredId = b.id;
			} else if (b.key != K_COUNT && g_input.Hit(b.key)) {
				triggeredId = b.id;
			} else if (b.alsoEnter && g_input.Enter()) {
				triggeredId = b.id;
			} else if (b.alsoF9 && g_input.Hit(K_F9)) {
				triggeredId = b.id;
			}
		}

		curY = by1 + (i + 1 < buttons.size() ? rowGap : 0);
	}

	if (!footer.empty()) {
		curY += rowGap * 2;
		surface->DrawRect(kRuleColor, x + padX, curY - rowGap, x + w - padX, curY - rowGap + 1);
		surface->DrawTxt(g_fonts.caption, x + padX, curY, kMutedText, "%s", footer.c_str());
	}

	g_hover.Update(scr, hoveredId);
	if (drawCursorFallback) DrawFallbackCursor(g_input.mx, g_input.my, s);
	if (triggeredId >= 0) PlayAcceptSound();
	return triggeredId;
}

// Render the symmetrical right-side Lobby status & anonymized chamber schedule panel.
void RenderLobbyPanel(ObservationRoom &obs, int sw, int sh, bool allowInput) {
	const auto &st = obs.state;
	g_fonts.Ensure(sh);
	const float s = std::clamp(sh / 1080.0f, 0.65f, 2.0f);
	const int padX = std::max(16, static_cast<int>(std::lround(24 * s)));
	const int padY = std::max(14, static_cast<int>(std::lround(20 * s)));
	const int rowGap = std::max(4, static_cast<int>(std::lround(6 * s)));
	const int titleH = surface->GetFontHeight(g_fonts.title);
	const int bodyH = surface->GetFontHeight(g_fonts.body);
	const int smallH = surface->GetFontHeight(g_fonts.caption);
	const int btnH = surface->GetFontHeight(g_fonts.button);
	const int schedRowH = smallH + std::max(4, static_cast<int>(std::lround(6 * s)));

	int doneCount = 0;
	for (const auto &cp : st.schedule) {
		if (!cp.outcome.empty()) doneCount += 1;
	}

	std::string title = "OBSERVATION ROOM";
	std::string subtitle = Utils::ssprintf("Participant %s  |  %d / %zu completed",
		st.participant_id.c_str(), doneCount, st.schedule.size());
	std::string nextLine = st.IsAllComplete()
		? "All scheduled chambers complete — thank you!"
		: ("Next: " + DescribeCurrentChamber(st));
	std::string listHint = "CHAMBERS  —  CLICK ANY TO PLAY OR RETRY";
	auto sync = obs.uploader.GetSyncStatus();
	std::string footer;
	Color footerColor = kMutedText;
	switch (sync.state) {
		case ObsRoom::SyncState::ALL_SYNCED:
			footer = "All synced";
			footerColor = kSoftGreen;
			break;
		case ObsRoom::SyncState::UPLOADING:
			footer = Utils::ssprintf("Uploading... (%zu left)", sync.pending_count);
			footerColor = kApertureBlue;
			break;
		case ObsRoom::SyncState::OFFLINE:
			footer = Utils::ssprintf("Offline (%zu pending) — open Submissions Folder to submit manually", sync.pending_count);
			footerColor = kSoftAmber;
			break;
		case ObsRoom::SyncState::LOCAL_ONLY:
		default:
			footer = Utils::ssprintf("Local only — %zu file(s) in submissions/%s/",
				st.pending_uploads.size(), st.participant_id.c_str());
			footerColor = kMutedText;
			break;
	}

	// Precompute anonymized schedule rows (c00..c12 in participant's counterbalanced order).
	struct SchedRow {
		std::string code;
		std::string phase;
		std::string status;
		Color statusColor;
		bool isCurrent = false;
	};
	std::vector<SchedRow> rows;
	rows.reserve(st.schedule.size());
	for (size_t i = 0; i < st.schedule.size(); ++i) {
		const auto &cp = st.schedule[i];
		SchedRow r;
		r.code = cp.code;
		r.phase = PhaseLabel(cp.phase);
		r.isCurrent = (!st.IsAllComplete() && static_cast<int>(i) == st.current_index);

		if (cp.outcome == "solved") {
			r.status = "Solved · " + FormatMmSs(cp.cum_active_s);
			r.statusColor = kSoftGreen;
		} else if (cp.outcome == "gave_up") {
			r.status = "Gave up · " + FormatMmSs(cp.cum_active_s);
			r.statusColor = kSoftAmber;
		} else if (cp.outcome == "time_cap") {
			r.status = "Time cap · " + FormatMmSs(cp.cum_active_s);
			r.statusColor = kSoftAmber;
		} else if (cp.outcome == "skipped") {
			r.status = "Skipped";
			r.statusColor = kMutedText;
		} else if (r.isCurrent) {
			r.status = (cp.cum_active_s > 1.0)
				? ("Paused · " + FormatMmSs(cp.cum_active_s))
				: "Next";
			r.statusColor = (cp.cum_active_s > 1.0) ? kSoftAmber : kApertureBlue;
		} else {
			r.status = (cp.phase == "bonus") ? "Optional" : "Pending";
			r.statusColor = kMutedText;
		}
		rows.push_back(std::move(r));
	}

	const int colCodeW = surface->GetFontLength(g_fonts.caption, "c99") + static_cast<int>(std::lround(18 * s));
	const int colPhaseW = surface->GetFontLength(g_fonts.caption, "Part 1") + static_cast<int>(std::lround(24 * s));
	int colStatusW = 0;
	for (const auto &r : rows) {
		colStatusW = std::max(colStatusW, surface->GetFontLength(g_fonts.caption, "%s", r.status.c_str()));
	}
	int schedW = colCodeW + colPhaseW + colStatusW + static_cast<int>(std::lround(24 * s));

	int maxContentW = std::max({
		surface->GetFontLength(g_fonts.title, "%s", title.c_str()),
		surface->GetFontLength(g_fonts.caption, "%s", subtitle.c_str()),
		surface->GetFontLength(g_fonts.body, "%s", nextLine.c_str()),
		surface->GetFontLength(g_fonts.caption, "%s", listHint.c_str()),
		surface->GetFontLength(g_fonts.caption, "%s", footer.c_str()),
		schedW,
	});
	if (!obs.status_banner.empty()) {
		maxContentW = std::max(maxContentW, surface->GetFontLength(g_fonts.caption, "%s", obs.status_banner.c_str()));
	}

	int minW = static_cast<int>(std::lround(400 * s));
	// Mirror Portal 2's left-menu proportional inset (~88/480 of screen height, ~18% of height)
	// so left menu and right Lobby panel sit symmetrically across 16:9, 16:10, and 21:9 monitors.
	int leftMenuRight = static_cast<int>(std::lround((88.0 + 250.0) * (sh / 480.0)));
	int symMargin = std::max(32, static_cast<int>(std::lround(sh * 0.14f)));
	int availRightW = sw - leftMenuRight - symMargin - static_cast<int>(std::lround(36 * s));
	int w = std::max(minW, maxContentW + padX * 2);
	if (availRightW >= minW) {
		w = std::min(w, availRightW);
	} else {
		w = std::min(w, sw - 40);
	}

	bool showBreak = st.IsAtPart1Break();
	bool showSkipBonus = st.IsOnBonus();
	const int skipBtnH = btnH + static_cast<int>(std::lround(14 * s));

	int h = padY * 2 + titleH + rowGap + smallH + rowGap + rowGap;
	h += bodyH + rowGap;
	if (showBreak) h += smallH + rowGap;
	h += rowGap + smallH + rowGap + static_cast<int>(rows.size()) * schedRowH + rowGap;
	if (showSkipBonus) h += skipBtnH + rowGap;
	if (!obs.status_banner.empty()) h += smallH + rowGap;
	h += rowGap + smallH;

	int x = (sw - w - symMargin >= leftMenuRight + 20)
		? (sw - w - symMargin)
		: std::max(20, sw - w - 24);
	int y = std::max(20, (sh - h) / 2);

	surface->DrawRect(kPanelBorder, x - 1, y - 1, x + w + 1, y + h + 1);
	surface->DrawRect(kPanelBg, x, y, x + w, y + h);

	int curY = y + padY;
	surface->DrawTxt(g_fonts.title, x + padX, curY, kTitleText, "%s", title.c_str());
	curY += titleH + rowGap;
	surface->DrawTxt(g_fonts.caption, x + padX, curY, kApertureBlue, "%s", subtitle.c_str());
	curY += smallH + rowGap;
	surface->DrawRect(kRuleColor, x + padX, curY, x + w - padX, curY + 1);
	curY += rowGap;

	surface->DrawTxt(g_fonts.body, x + padX, curY, st.IsAllComplete() ? kSoftGreen : kTitleText, "%s", nextLine.c_str());
	curY += bodyH + rowGap;

	if (showBreak) {
		surface->DrawTxt(g_fonts.caption, x + padX, curY, kSoftGreen, "Part 1 complete — safe to take a break or continue.");
		curY += smallH + rowGap;
	}

	// Clickable anonymized chamber schedule (c00..c12): click any row to launch or retry.
	curY += rowGap;
	surface->DrawTxt(g_fonts.caption, x + padX, curY, kMutedText, "%s", listHint.c_str());
	curY += smallH + rowGap;

	const int rx0 = x + padX;
	const int rx1 = x + w - padX;
	const int textInset = static_cast<int>(std::lround(8 * s));
	const int barW = std::max(2, static_cast<int>(std::lround(3 * s)));

	int hoveredId = -1;
	int clickedChamber = -1;

	for (size_t i = 0; i < rows.size(); ++i) {
		const auto &r = rows[i];
		int ry0 = curY;
		int ry1 = curY + schedRowH - 1;
		bool hovered = allowInput && g_input.mx >= rx0 && g_input.mx <= rx1 && g_input.my >= ry0 && g_input.my <= ry1;
		if (hovered) hoveredId = static_cast<int>(i);

		if (hovered) {
			surface->DrawRect(kBtnHoverBg, rx0, ry0, rx1, ry1);
			surface->DrawRect(kBtnHoverBar, rx0, ry0, rx0 + barW, ry1);
		} else if (r.isCurrent) {
			surface->DrawRect(kNextRowBg, rx0, ry0, rx1, ry1);
			surface->DrawRect(kApertureBlue, rx0, ry0, rx0 + barW, ry1);
		}
		int ty = ry0 + (schedRowH - smallH) / 2;
		surface->DrawTxt(g_fonts.caption, rx0 + textInset, ty, (hovered || r.isCurrent) ? kBtnHoverText : kBodyText, "%s", r.code.c_str());
		surface->DrawTxt(g_fonts.caption, rx0 + textInset + colCodeW, ty, (hovered || r.isCurrent) ? kBodyText : kMutedText, "%s", r.phase.c_str());
		int stW = surface->GetFontLength(g_fonts.caption, "%s", r.status.c_str());
		surface->DrawTxt(g_fonts.caption, rx1 - textInset - stW, ty, hovered ? kBtnHoverText : r.statusColor, "%s", r.status.c_str());

		if (hovered && g_input.Click()) {
			clickedChamber = static_cast<int>(i);
		}
		curY += schedRowH;
	}
	curY += rowGap;

	if (showSkipBonus) {
		int by0 = curY;
		int by1 = curY + skipBtnH;
		bool hovered = allowInput && g_input.mx >= rx0 && g_input.mx <= rx1 && g_input.my >= by0 && g_input.my <= by1;
		if (hovered) hoveredId = 100;
		surface->DrawRect(hovered ? kBtnHoverBg : kBtnIdleBg, rx0, by0, rx1, by1);
		if (hovered) surface->DrawRect(kBtnHoverBar, rx0, by0, rx0 + barW, by1);
		surface->DrawTxt(g_fonts.button, rx0 + static_cast<int>(12 * s), by0 + (skipBtnH - btnH) / 2,
			hovered ? kBtnHoverText : kBtnIdleText, "SKIP OPTIONAL BONUS & FINISH");
		if (allowInput && ((hovered && g_input.Click()) || g_input.Hit(K_S))) {
			PlayAcceptSound();
			obs.SkipBonus();
		}
		curY = by1 + rowGap;
	}
	g_hover.Update(ObsRoom::Screen::LOBBY, hoveredId);

	if (clickedChamber >= 0) {
		PlayAcceptSound();
		obs.LaunchChamberAt(clickedChamber);
	}

	if (!obs.status_banner.empty()) {
		surface->DrawTxt(g_fonts.caption, x + padX, curY, kSoftAmber, "%s", obs.status_banner.c_str());
		curY += smallH + rowGap;
	}

	surface->DrawRect(kRuleColor, x + padX, curY, x + w - padX, curY + 1);
	curY += rowGap;
	surface->DrawTxt(g_fonts.caption, x + padX, curY, footerColor, "%s", footer.c_str());
}

void HandleAndDraw(ObservationRoom &obs, int sw, int sh, bool inGame, bool gameUiOpen) {
	using S = ObsRoom::Screen;
	bool allow = engine->IsGameFocused() && !engine->ConsoleVisible();

	// Never hijack Portal 2's native ESC pause menu while in-game.
	if (inGame && gameUiOpen) {
		if (obs.screen == S::PAUSE_MODAL || obs.screen == S::GIVEUP_CONFIRM) {
			obs.screen = S::PLAYING;
		}
		g_input.Poll(false);
		return;
	}

	// Wait until Portal 2's main menu UI is actually live before drawing
	// onboarding/lobby/check-in dialogs (avoids dead boxes over startup loading).
	if (!inGame && vgui && vgui->hasLoaded && !gameUiOpen) {
		g_input.Poll(false);
		return;
	}

	g_input.Poll(allow);
	const auto &st = obs.state;

	switch (obs.screen) {
		case S::ONBOARD_CONSENT: {
			int pick = RenderDialog(obs.screen, sw, sh,
				"OBSERVATION ROOM — WELCOME (1/4)",
				"Test Chambers Human Benchmark  |  Participant " + st.participant_id,
				{
					{"Gameplay is recorded locally as pseudonymous .dem replays.", kBodyText, false},
					{"No raw SteamID or personal info is saved. 30-min cap per chamber.", kMutedText, true},
					{"Press ESC anytime to adjust Options, Pause for Later, or Give Up.", kMutedText, true},
				},
				{
					{1, "I CONSENT + AUTO-READ MY PORTAL 2 HOURS FROM STEAM", K_1},
					{2, "I CONSENT (SKIP READING STEAM PLAYTIME)", K_2},
					{3, "DECLINE AND QUIT", K_3},
				},
				"Click an option (or press 1 - 3)", allow, false, true);
			if (pick == 1) {
				obs.state.profile.consent_given = true;
				obs.state.profile.consent_playtime_vdf = true;
				obs.screen = S::ONBOARD_P2_EXP;
			} else if (pick == 2) {
				obs.state.profile.consent_given = true;
				obs.state.profile.consent_playtime_vdf = false;
				obs.screen = S::ONBOARD_P2_EXP;
			} else if (pick == 3) {
				engine->ExecuteCommand("quit");
			}
			break;
		}

		case S::ONBOARD_P2_EXP: {
			int pick = RenderDialog(obs.screen, sw, sh,
				"PORTAL 2 EXPERIENCE (2/4)",
				"Used only for anonymous cohort grouping",
				{{"Roughly how much Portal 2 have you played?", kBodyText, false}},
				{
					{1, "NOVICE  —  UNDER 2 HOURS / NEW TO PORTAL 2", K_1},
					{2, "CASUAL  —  2 TO 50 HOURS / FINISHED CAMPAIGN", K_2},
					{3, "VETERAN  —  50+ HOURS / WORKSHOP PUZZLES OR MODS", K_3},
				},
				"Click an option (or press 1 - 3)", allow, false, true);
			if (pick == 1) { obs.state.profile.p2_experience = "novice"; obs.screen = S::ONBOARD_FPS; }
			else if (pick == 2) { obs.state.profile.p2_experience = "casual"; obs.screen = S::ONBOARD_FPS; }
			else if (pick == 3) { obs.state.profile.p2_experience = "veteran"; obs.screen = S::ONBOARD_FPS; }
			break;
		}

		case S::ONBOARD_FPS: {
			int pick = RenderDialog(obs.screen, sw, sh,
				"3D / FPS FAMILIARITY (3/4)",
				"Helps separate puzzle reasoning from camera controls",
				{{"How comfortable are you with first-person 3D controls?", kBodyText, false}},
				{
					{1, "LOW  —  RARELY PLAY FIRST-PERSON GAMES", K_1},
					{2, "MEDIUM  —  COMFORTABLE WITH WASD + CAMERA", K_2},
					{3, "HIGH  —  PLAY FPS / 3D ACTION GAMES REGULARLY", K_3},
				},
				"Click an option (or press 1 - 3)", allow, false, true);
			if (pick == 1) { obs.state.profile.fps_familiarity = "low"; obs.screen = S::ONBOARD_INPUT; }
			else if (pick == 2) { obs.state.profile.fps_familiarity = "medium"; obs.screen = S::ONBOARD_INPUT; }
			else if (pick == 3) { obs.state.profile.fps_familiarity = "high"; obs.screen = S::ONBOARD_INPUT; }
			break;
		}

		case S::ONBOARD_INPUT: {
			int pick = RenderDialog(obs.screen, sw, sh,
				"INPUT DEVICE (3B/4)",
				"Select what you are playing with right now",
				{},
				{
					{1, "MOUSE + KEYBOARD", K_1},
					{2, "LAPTOP TRACKPAD + KEYBOARD", K_2},
					{3, "CONTROLLER / GAMEPAD", K_3},
				},
				"Click an option (or press 1 - 3)", allow, false, true);
			if (pick == 1) { obs.state.profile.input_device = "mouse_kb"; obs.screen = S::ONBOARD_REFRESHER; }
			else if (pick == 2) { obs.state.profile.input_device = "trackpad"; obs.screen = S::ONBOARD_REFRESHER; }
			else if (pick == 3) { obs.state.profile.input_device = "controller"; obs.screen = S::ONBOARD_REFRESHER; }
			break;
		}

		case S::ONBOARD_REFRESHER: {
			int pick = RenderDialog(obs.screen, sw, sh,
				"PORTAL 2 MECHANICS QUICK REFRESHER (4/4)",
				"Everything you might encounter in the chambers",
				{
					{"* Fizzlers: lasers pass through; portals blocked; clears carried cubes.", kBodyText, true},
					{"* Reflector cubes: redirect lasers horizontally (use portals to change height).", kBodyText, true},
					{"* Gels: Blue = bounce (hold crouch to stop); Orange = speed; White = portalable.", kBodyText, true},
					{"* Funnels & Bridges: funnels carry player/cubes; bridges pass lasers & portals.", kBodyText, true},
					{"* Faith plates: preserve momentum; steer mid-air with WASD.", kBodyText, true},
					{"* Turrets: held cubes shield fire; tip over to disable.", kBodyText, true},
					{"* Controls: press ESC anytime for Options, Pause for Later, or Give Up.", kSoftAmber, true},
				},
				{
					{1, "READY — CONTINUE TO LOBBY", K_1, false, false},
				},
				"Your Portal 2 sensitivity & keybinds were inherited automatically", allow, false, true);
			if (pick == 1) obs.CompleteOnboardingFlow();
			break;
		}

		case S::LOBBY:
			if (!inGame) RenderLobbyPanel(obs, sw, sh, allow);
			break;

		case S::PLAYING:
			if (allow && inGame && g_input.Hit(K_F9)) {
				obs.OpenPauseModal();
			}
			break;

		case S::PAUSE_MODAL: {
			double activeS = obs.CurrentChamberActiveSeconds();
			int pick = RenderDialog(obs.screen, sw, sh,
				"CHAMBER PAUSED",
				DescribeCurrentChamber(st) + "  |  Active: " + FormatMmSs(activeS) + " / 30m 00s",
				{},
				{
					{1, "RESUME CHAMBER", K_1, false, true},
					{2, "PAUSE FOR LATER (SAVE & RETURN TO LOBBY)", K_2},
					{3, "GIVE UP ON THIS CHAMBER", K_3},
				},
				"Need Audio / Mouse / Video settings? Press ESC for native Options.", allow, true);
			if (pick == 1) obs.ResumeFromPauseModal();
			else if (pick == 2) obs.PauseForLater();
			else if (pick == 3) obs.RequestGiveUp();
			break;
		}

		case S::GIVEUP_CONFIRM: {
			double activeS = obs.CurrentChamberActiveSeconds();
			int pick = RenderDialog(obs.screen, sw, sh,
				"CONFIRM GIVE UP?",
				"Active time so far: " + FormatMmSs(activeS) + " (under 5 minutes)",
				{{"You can also choose Pause for Later if you just want a break.", kMutedText, true}},
				{
					{1, "YES — GIVE UP AND MOVE ON", K_1},
					{2, "CANCEL — RESUME CHAMBER", K_2, false, true},
				},
				"Click an option (or press 1 - 2)", allow, true);
			if (pick == 1) obs.ConfirmGiveUp();
			else if (pick == 2) obs.ResumeFromPauseModal();
			break;
		}

		case S::CHECKIN_SEEN: {
			std::string outcomeTitle = (st.pending_checkin.outcome == "solved")
				? "CHAMBER SOLVED — CHECK-IN (1/2)"
				: (st.pending_checkin.outcome == "time_cap" ? "TIME CAP REACHED — CHECK-IN (1/3)" : "CHAMBER ENDED — CHECK-IN (1/3)");
			int pick = RenderDialog(obs.screen, sw, sh,
				outcomeTitle,
				st.pending_checkin.chamber + "  |  Active time: " + FormatMmSs(st.pending_checkin.cum_active_s),
				{{"Have you played or seen this puzzle before today?", kBodyText, false}},
				{
					{1, "NO — FIRST TIME SEEING IT", K_1},
					{2, "YES — I RECOGNIZED / PLAYED IT BEFORE", K_2},
				},
				"Click an option (or press 1 - 2)", allow, false, true);
			if (pick == 1) { obs.draft_checkin.seen_before = false; obs.screen = S::CHECKIN_DIFFICULTY; }
			else if (pick == 2) { obs.draft_checkin.seen_before = true; obs.screen = S::CHECKIN_DIFFICULTY; }
			break;
		}

		case S::CHECKIN_DIFFICULTY: {
			bool solved = (st.pending_checkin.outcome == "solved");
			int pick = RenderDialog(obs.screen, sw, sh,
				solved ? "QUICK CHECK-IN (2/2)" : "QUICK CHECK-IN (2/3)",
				"How difficult did this chamber feel?",
				{},
				{
					{1, "1  —  VERY EASY", K_1},
					{2, "2  —  EASY", K_2},
					{3, "3  —  MEDIUM", K_3},
					{4, "4  —  HARD", K_4},
					{5, "5  —  VERY HARD", K_5},
				},
				"Click an option (or press 1 - 5)", allow, false, true);
			if (pick >= 1 && pick <= 5) {
				obs.draft_checkin.difficulty = pick;
				if (solved) {
					obs.draft_checkin.primary_blocker.clear();
					obs.SubmitCheckin();
				} else {
					obs.screen = S::CHECKIN_BLOCKER;
				}
			}
			break;
		}

		case S::CHECKIN_BLOCKER: {
			int pick = RenderDialog(obs.screen, sw, sh,
				"QUICK CHECK-IN (3/3)",
				"What was the main blocker on this chamber?",
				{},
				{
					{1, "COULDN'T FIGURE OUT THE CORE PUZZLE TRICK", K_1},
					{2, "KNEW THE IDEA, BUT EXECUTION / TIMING WAS TRICKY", K_2},
					{3, "MISSED A PORTALABLE SURFACE OR MECHANIC", K_3},
					{4, "TOO MANY STEPS / RAN OUT OF PATIENCE OR TIME", K_4},
					{5, "OTHER / GOT STUCK OR HIT A BUG", K_5},
				},
				"Click an option (or press 1 - 5)", allow, false, true);
			static const char *kBlockers[5] = {"core_trick", "execution", "missed_element", "too_many_steps", "other"};
			if (pick >= 1 && pick <= 5) {
				obs.draft_checkin.primary_blocker = kBlockers[pick - 1];
				obs.SubmitCheckin();
			}
			break;
		}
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

	int sw = 0, sh = 0;
	engine->GetScreenSize(nullptr, sw, sh);
	if (sw <= 0 || sh <= 0) return;

	HandleAndDraw(*observationRoom, sw, sh, inGame, gameUiOpen);
}

ObservationRoomHud observationRoomHud;
