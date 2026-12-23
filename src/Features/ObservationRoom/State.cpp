#include "State.hpp"

#include "Modules/Console.hpp"
#include "Modules/FileSystem.hpp"
#include "Modules/SteamAPI.hpp"
#include "Utils.hpp"
#include "Utils/json11.hpp"
#include "Version.hpp"

#include <algorithm>
#include <array>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <random>
#include <sstream>

#ifdef _WIN32
#	include <shellapi.h>
#	include <winreg.h>
#else
#	include <dlfcn.h>
#	include <fcntl.h>
#	include <sys/wait.h>
#	include <unistd.h>
#endif

namespace fs = std::filesystem;

namespace ObsRoom {

namespace {

// Minimal FIPS 180-4 SHA-256 (zero external deps, identical on Linux + Windows).
class Sha256 {
public:
	Sha256() { Reset(); }

	void Reset() {
		h_[0] = 0x6a09e667u;
		h_[1] = 0xbb67ae85u;
		h_[2] = 0x3c6ef372u;
		h_[3] = 0xa54ff53au;
		h_[4] = 0x510e527fu;
		h_[5] = 0x9b05688cu;
		h_[6] = 0x1f83d9abu;
		h_[7] = 0x5be0cd19u;
		total_ = 0;
		buf_len_ = 0;
	}

	void Update(const uint8_t *data, size_t len) {
		total_ += len;
		while (len > 0) {
			size_t take = std::min(len, size_t(64 - buf_len_));
			std::memcpy(buf_ + buf_len_, data, take);
			buf_len_ += take;
			data += take;
			len -= take;
			if (buf_len_ == 64) {
				Compress(buf_);
				buf_len_ = 0;
			}
		}
	}

	std::string FinalHex() {
		uint64_t bit_len = total_ * 8;
		uint8_t pad = 0x80;
		Update(&pad, 1);
		uint8_t zero = 0x00;
		while (buf_len_ != 56) Update(&zero, 1);
		uint8_t len_be[8];
		for (int i = 0; i < 8; ++i) len_be[i] = static_cast<uint8_t>((bit_len >> (56 - i * 8)) & 0xFFu);
		Update(len_be, 8);

		static const char *hex = "0123456789abcdef";
		std::string out(64, '0');
		for (int i = 0; i < 8; ++i) {
			for (int j = 0; j < 8; ++j) {
				out[i * 8 + j] = hex[(h_[i] >> (28 - j * 4)) & 0xFu];
			}
		}
		return out;
	}

private:
	static inline uint32_t RotR(uint32_t x, uint32_t n) { return (x >> n) | (x << (32 - n)); }

	void Compress(const uint8_t block[64]) {
		static const uint32_t K[64] = {
			0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
			0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u, 0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
			0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu, 0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
			0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u, 0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
			0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u, 0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
			0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u, 0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
			0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
			0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u, 0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u,
		};

		uint32_t w[64];
		for (int i = 0; i < 16; ++i) {
			w[i] = (uint32_t(block[i * 4]) << 24) | (uint32_t(block[i * 4 + 1]) << 16) |
			       (uint32_t(block[i * 4 + 2]) << 8) | uint32_t(block[i * 4 + 3]);
		}
		for (int i = 16; i < 64; ++i) {
			uint32_t s0 = RotR(w[i - 15], 7) ^ RotR(w[i - 15], 18) ^ (w[i - 15] >> 3);
			uint32_t s1 = RotR(w[i - 2], 17) ^ RotR(w[i - 2], 19) ^ (w[i - 2] >> 10);
			w[i] = w[i - 16] + s0 + w[i - 7] + s1;
		}

		uint32_t a = h_[0], b = h_[1], c = h_[2], d = h_[3];
		uint32_t e = h_[4], f = h_[5], g = h_[6], h = h_[7];
		for (int i = 0; i < 64; ++i) {
			uint32_t S1 = RotR(e, 6) ^ RotR(e, 11) ^ RotR(e, 25);
			uint32_t ch = (e & f) ^ ((~e) & g);
			uint32_t t1 = h + S1 + ch + K[i] + w[i];
			uint32_t S0 = RotR(a, 2) ^ RotR(a, 13) ^ RotR(a, 22);
			uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
			uint32_t t2 = S0 + maj;
			h = g; g = f; f = e; e = d + t1;
			d = c; c = b; b = a; a = t1 + t2;
		}
		h_[0] += a; h_[1] += b; h_[2] += c; h_[3] += d;
		h_[4] += e; h_[5] += f; h_[6] += g; h_[7] += h;
	}

	uint32_t h_[8]{};
	uint64_t total_ = 0;
	uint8_t buf_[64]{};
	size_t buf_len_ = 0;
};

uint32_t XorShift32(uint32_t &s) {
	if (s == 0) s = 0x9e3779b9u;
	s ^= s << 13;
	s ^= s >> 17;
	s ^= s << 5;
	return s;
}

void DeterministicShuffle(std::vector<std::string> &vec, uint32_t seed) {
	for (size_t i = vec.size(); i > 1; --i) {
		size_t j = XorShift32(seed) % i;
		std::swap(vec[i - 1], vec[j]);
	}
}

bool ReadWholeFile(const std::string &path, std::string &out) {
	std::ifstream in(path, std::ios::binary);
	if (!in.is_open()) return false;
	std::ostringstream ss;
	ss << in.rdbuf();
	out = ss.str();
	return true;
}

std::string GenerateParticipantId() {
	std::random_device rd;
	uint32_t val = rd();
	if (val == 0) val = static_cast<uint32_t>(std::time(nullptr)) ^ 0xA5A55A5Au;
	return Utils::ssprintf("OR-%08X", val);
}

bool IsValidParticipantDirName(const std::string &name) {
	if (name.size() != 11 || name.compare(0, 3, "OR-") != 0) return false;
	for (size_t i = 3; i < 11; ++i) {
		char c = name[i];
		if (!((c >= '0' && c <= '9') || (c >= 'A' && c <= 'F'))) return false;
	}
	return true;
}

// Parse quoted tokens in a VDF file line-by-line (ignoring comments).
bool ExtractVdfPair(const std::string &line, std::string &k, std::string &v) {
	size_t q[4];
	int n = 0;
	for (size_t i = 0; i < line.size() && n < 4; ++i) {
		if (line[i] == '/' && i + 1 < line.size() && line[i + 1] == '/' && (n % 2 == 0)) break;
		if (line[i] == '"' && (i == 0 || line[i - 1] != '\\')) q[n++] = i;
	}
	if (n == 2) {
		k = line.substr(q[0] + 1, q[1] - q[0] - 1);
		v.clear();
		return true;
	}
	if (n == 4) {
		k = line.substr(q[0] + 1, q[1] - q[0] - 1);
		v = line.substr(q[2] + 1, q[3] - q[2] - 1);
		return true;
	}
	return false;
}

bool ParseLocalConfigAppPlaytime(const std::string &vdfPath, const std::string &appId, int &outMinutes) {
	std::ifstream in(vdfPath);
	if (!in.is_open()) return false;

	std::vector<std::string> stack;
	std::string pendingKey;
	std::string line;
	while (std::getline(in, line)) {
		std::string trimmed = Utils::trim(line);
		if (trimmed.empty() || Utils::StartsWith(trimmed.c_str(), "//")) continue;

		if (trimmed == "{") {
			stack.push_back(pendingKey);
			pendingKey.clear();
			continue;
		}
		if (trimmed == "}") {
			if (!stack.empty()) stack.pop_back();
			pendingKey.clear();
			continue;
		}

		std::string k, v;
		if (!ExtractVdfPair(trimmed, k, v)) continue;
		if (v.empty() && trimmed.find("\"\"") == std::string::npos) {
			pendingKey = k;
			continue;
		}

		if (stack.size() >= 2 &&
		    Utils::ICompare(stack[stack.size() - 2], "apps") &&
		    stack.back() == appId &&
		    Utils::ICompare(k, "Playtime")) {
			outMinutes = std::atoi(v.c_str());
			return true;
		}
	}
	return false;
}

bool ParseVideoTxt(const std::string &path, VideoMode &out) {
	std::ifstream in(path);
	if (!in.is_open()) return false;
	std::string line;
	bool gotW = false, gotH = false;
	bool fullscreen = true;
	bool noBorder = false;
	while (std::getline(in, line)) {
		std::string k, v;
		if (!ExtractVdfPair(line, k, v) || v.empty()) continue;
		if (Utils::ICompare(k, "setting.defaultres")) {
			out.width = std::atoi(v.c_str());
			gotW = out.width >= 640;
		} else if (Utils::ICompare(k, "setting.defaultresheight")) {
			out.height = std::atoi(v.c_str());
			gotH = out.height >= 480;
		} else if (Utils::ICompare(k, "setting.fullscreen")) {
			fullscreen = std::atoi(v.c_str()) != 0;
		} else if (Utils::ICompare(k, "setting.nowindowborder")) {
			noBorder = std::atoi(v.c_str()) != 0;
		}
	}
	out.windowed = !fullscreen || noBorder;
	out.no_border = out.windowed && noBorder;
	return gotW && gotH;
}

std::string FindPortal2BaseFile(const char *rel) {
	if (!fileSystem || !fileSystem->hasLoaded) return "";
	std::error_code ec;
	for (const auto &raw : fileSystem->GetSearchPaths()) {
		fs::path dir(raw);
		while (!dir.empty() && dir.filename().empty()) {
			dir = dir.parent_path();
		}
		if (!Utils::ICompare(dir.filename().string(), "portal2")) continue;
		fs::path cand = dir / rel;
		if (fs::is_regular_file(cand, ec)) return cand.string();
	}
	return "";
}

bool QueryNativeDisplaySize(int &outW, int &outH) {
#ifdef _WIN32
	// Prefer ENUM_REGISTRY_SETTINGS (saved desktop mode) over ENUM_CURRENT_SETTINGS:
	// Portal 2 calls ChangeDisplaySettings(CDS_FULLSCREEN) to its 2011 moddefaults.txt
	// 4:3 mode before plugins load, so ENUM_CURRENT_SETTINGS returns that tiny mode!
	for (DWORD modeNum : {ENUM_REGISTRY_SETTINGS, ENUM_CURRENT_SETTINGS}) {
		DEVMODEA dm{};
		dm.dmSize = sizeof(dm);
		if (EnumDisplaySettingsA(nullptr, modeNum, &dm) &&
		    dm.dmPelsWidth >= 640 && dm.dmPelsHeight >= 480) {
			outW = static_cast<int>(dm.dmPelsWidth);
			outH = static_cast<int>(dm.dmPelsHeight);
			return true;
		}
	}
	return false;
#else
	struct SdlDisplayMode {
		uint32_t format;
		int w;
		int h;
		int refresh_rate;
		void *driverdata;
	};
	using SdlGetDesktopDisplayModeFn = int (*)(int, SdlDisplayMode *);
	if (void *sdl = dlopen("libSDL2-2.0.so.0", RTLD_LAZY | RTLD_NOLOAD)) {
		auto fn = reinterpret_cast<SdlGetDesktopDisplayModeFn>(dlsym(sdl, "SDL_GetDesktopDisplayMode"));
		SdlDisplayMode mode{};
		if (fn && fn(0, &mode) == 0 && mode.w >= 640 && mode.h >= 480) {
			outW = mode.w;
			outH = mode.h;
			dlclose(sdl);
			return true;
		}
		dlclose(sdl);
	}
	return false;
#endif
}

int AspectRatioModeForSize(int w, int h) {
	if (w <= 0 || h <= 0) return 1;
	double r = static_cast<double>(w) / static_cast<double>(h);
	if (r < 1.5) return 0;   // 4:3
	if (r < 1.68) return 2;  // 16:10
	return 1;                // 16:9 (and ultrawide)
}

std::string ToLowerAscii(std::string s) {
	std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
		return static_cast<char>(std::tolower(c));
	});
	return s;
}

bool ShouldStripConfigLine(const std::string &line) {
	std::string t = Utils::trim(line);
	if (t.empty()) return false;
	std::string low = t;
	std::transform(low.begin(), low.end(), low.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
	if (low.rfind("sar_", 0) == 0 || low.rfind("plugin_load", 0) == 0) return true;
	if (low.rfind("exec ", 0) == 0 || low.rfind("exec\t", 0) == 0) {
		if (low.find("autoexec") != std::string::npos) return true;
	}
	return false;
}

#ifndef _WIN32
std::string MakeFileUri(const std::string &path) {
	std::string uri = "file://";
	for (unsigned char c : path) {
		if (c == ' ' || c == '%' || c == '#' || c == '?') {
			char buf[4];
			std::snprintf(buf, sizeof(buf), "%%%02X", c);
			uri += buf;
		} else {
			uri.push_back(static_cast<char>(c));
		}
	}
	return uri;
}

bool RunDetachedExec(const char *const argv[]) {
	pid_t p = fork();
	if (p == 0) {
		execvp(argv[0], const_cast<char *const *>(argv));
		_exit(127);
	}
	if (p < 0) return false;
	int status = 0;
	if (waitpid(p, &status, 0) < 0) return false;
	return WIFEXITED(status) && WEXITSTATUS(status) == 0;
}
#endif

void OpenTargetOs(const std::string &target) {
	if (target.empty()) return;
#ifdef _WIN32
	ShellExecuteA(nullptr, "open", target.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
#else
	// Double-fork + strip Steam Runtime env vars so host desktop handlers work even
	// when Steam runs Portal 2 inside Pressure Vessel (srt-bwrap).
	pid_t pid = fork();
	if (pid == 0) {
		setsid();
		pid_t pid2 = fork();
		if (pid2 == 0) {
			if (const char *sysLd = std::getenv("SYSTEM_LD_LIBRARY_PATH")) {
				setenv("LD_LIBRARY_PATH", sysLd, 1);
			} else {
				unsetenv("LD_LIBRARY_PATH");
			}
			unsetenv("LD_PRELOAD");
			unsetenv("QT_PLUGIN_PATH");
			unsetenv("QML2_IMPORT_PATH");
			unsetenv("GTK_PATH");

			int devnull = open("/dev/null", O_RDWR);
			if (devnull >= 0) {
				dup2(devnull, STDIN_FILENO);
				dup2(devnull, STDOUT_FILENO);
				dup2(devnull, STDERR_FILENO);
				if (devnull > 2) close(devnull);
			}

			// 1. For local folders, talk directly to host file manager over session D-Bus
			//    (works across KDE Dolphin, GNOME Files, Thunar, Pressure Vessel, and Flatpak).
			if (!target.empty() && target[0] == '/') {
				std::string uriArg = "array:string:" + MakeFileUri(target);
				const char *dbusArgs[] = {
					"dbus-send", "--session", "--print-reply",
					"--dest=org.freedesktop.FileManager1",
					"/org/freedesktop/FileManager1",
					"org.freedesktop.FileManager1.ShowFolders",
					uriArg.c_str(), "string:", nullptr
				};
				if (RunDetachedExec(dbusArgs)) _exit(0);
			}

			// 2. Steam Pressure Vessel host-escape helper (if running inside srt-bwrap).
			const char *pvArgs[] = {"steam-runtime-launch-client", "--host", "--", "xdg-open", target.c_str(), nullptr};
			if (RunDetachedExec(pvArgs)) _exit(0);

			// 3. Bare-metal Linux fallback.
			execlp("xdg-open", "xdg-open", target.c_str(), (char *)nullptr);
			_exit(127);
		}
		_exit(0);
	} else if (pid > 0) {
		int status = 0;
		waitpid(pid, &status, 0);
	}
#endif
}

}  // namespace

std::string State::Sha256Bytes(const uint8_t *data, size_t len) {
	Sha256 h;
	h.Update(data, len);
	return h.FinalHex();
}

std::string State::Sha256String(const std::string &s) {
	return Sha256Bytes(reinterpret_cast<const uint8_t *>(s.data()), s.size());
}

std::string State::Sha256File(const std::string &path, uint64_t *outBytes) {
	std::ifstream in(path, std::ios::binary);
	if (!in.is_open()) return "";
	Sha256 h;
	uint8_t buf[65536];
	uint64_t total = 0;
	while (in) {
		in.read(reinterpret_cast<char *>(buf), sizeof(buf));
		std::streamsize n = in.gcount();
		if (n > 0) {
			h.Update(buf, static_cast<size_t>(n));
			total += static_cast<uint64_t>(n);
		}
	}
	if (outBytes) *outBytes = total;
	return h.FinalHex();
}

std::string State::UtcNowIso() {
	std::time_t t = std::time(nullptr);
	std::tm tm_utc{};
#ifdef _WIN32
	gmtime_s(&tm_utc, &t);
#else
	gmtime_r(&t, &tm_utc);
#endif
	char buf[32];
	std::strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &tm_utc);
	return std::string(buf);
}

bool State::WriteFileAtomic(const std::string &path, const std::string &content) {
	try {
		fs::path dst(path);
		if (dst.has_parent_path()) fs::create_directories(dst.parent_path());
		fs::path tmp = dst;
		tmp += ".tmp";
		{
			std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
			if (!out.is_open()) return false;
			out.write(content.data(), static_cast<std::streamsize>(content.size()));
			out.flush();
			if (!out.good()) return false;
		}
		std::error_code ec;
		fs::rename(tmp, dst, ec);
		if (ec) {
			fs::remove(dst, ec);
			ec.clear();
			fs::rename(tmp, dst, ec);
		}
		return !ec;
	} catch (...) {
		return false;
	}
}

bool State::Load(const std::string &modDir) {
	this->mod_dir = modDir;
	this->manifest_loaded = LoadManifest();
	RefreshSteamIdHash();
	bool ok = LoadOrCreateState();
	if (ok) {
		RecoverCrashIfNeeded();
		SaveAtomic();
	}
	return ok;
}

bool State::LoadManifest() {
	manifest = Manifest{};
	manifest_error.clear();

	std::string raw;
	std::string mpath = (fs::path(mod_dir) / "manifest.json").string();
	if (!ReadWholeFile(mpath, raw)) {
		manifest_error = "manifest.json not found (using built-in suite_v1 defaults)";
		if (console) console->Warning("ObservationRoom: %s\n", manifest_error.c_str());
		return false;
	}

	std::string err;
	auto j = json11::Json::parse(raw, err);
	if (!err.empty() || !j.is_object()) {
		manifest_error = "manifest.json parse error: " + err;
		if (console) console->Warning("ObservationRoom: %s\n", manifest_error.c_str());
		return false;
	}

	if (j["suite_id"].is_string()) manifest.suite_id = j["suite_id"].string_value();
	if (j["version"].is_string()) manifest.version = j["version"].string_value();
	if (j["time_cap_s"].is_number()) manifest.time_cap_s = j["time_cap_s"].int_value();
	if (j["warn_before_cap_s"].is_number()) manifest.warn_before_cap_s = j["warn_before_cap_s"].int_value();
	if (j["early_giveup_confirm_s"].is_number()) manifest.early_giveup_confirm_s = j["early_giveup_confirm_s"].int_value();
	if (j["upload_url"].is_string()) manifest.upload_url = j["upload_url"].string_value();
	if (j["cohort_token"].is_string()) manifest.cohort_token = j["cohort_token"].string_value();
	if (j["fallback_drop_url"].is_string()) manifest.fallback_drop_url = j["fallback_drop_url"].string_value();
	if (j["gate"].is_string()) manifest.gate = j["gate"].string_value();
	if (j["bonus"].is_string()) manifest.bonus = j["bonus"].string_value();

	if (j["block_a"].is_array()) {
		manifest.block_a.clear();
		for (const auto &it : j["block_a"].array_items()) {
			if (it.is_string()) manifest.block_a.push_back(it.string_value());
		}
	}
	if (j["block_b"].is_array()) {
		manifest.block_b.clear();
		for (const auto &it : j["block_b"].array_items()) {
			if (it.is_string()) manifest.block_b.push_back(it.string_value());
		}
	}
	if (j["map_overrides"].is_object()) {
		for (const auto &kv : j["map_overrides"].object_items()) {
			if (kv.second.is_string()) manifest.map_overrides[kv.first] = kv.second.string_value();
		}
	}
	return true;
}

void State::RefreshSteamIdHash() {
	if (!steam || !steam->SteamUser || !steam->SteamUser_GetSteamID) return;
	ISteamUser *u = steam->SteamUser();
	if (!u) return;
	uint64_t sid = steam->SteamUser_GetSteamID(u);
	if (sid == 0) return;
	steam_id_hash = Sha256String("or-v0:" + std::to_string(sid));
}

bool State::LoadOrCreateState() {
	fs::path subRoot = fs::path(mod_dir) / "submissions";
	std::error_code ec;
	fs::create_directories(subRoot, ec);

	// Resume existing participant state if present in submissions/OR-*/or_state.json.
	std::string existingPath;
	if (fs::exists(subRoot, ec)) {
		for (const auto &entry : fs::directory_iterator(subRoot, ec)) {
			if (!entry.is_directory()) continue;
			std::string name = entry.path().filename().string();
			if (!IsValidParticipantDirName(name)) continue;
			fs::path cand = entry.path() / "or_state.json";
			if (fs::exists(cand, ec)) {
				existingPath = cand.string();
				participant_id = name;
				break;
			}
		}
	}

	if (!existingPath.empty()) {
		std::string raw;
		std::string err;
		if (ReadWholeFile(existingPath, raw)) {
			auto j = json11::Json::parse(raw, err);
			if (err.empty() && j.is_object()) {
				submissions_dir = (subRoot / participant_id).string();
				state_path = existingPath;

				if (j["steam_id_hash"].is_string() && steam_id_hash.empty()) {
					steam_id_hash = j["steam_id_hash"].string_value();
				}
				if (j["block_order"].is_string()) block_order = j["block_order"].string_value();
				if (j["part1_len"].is_number()) part1_len = j["part1_len"].int_value();
				if (j["current_index"].is_number()) current_index = j["current_index"].int_value();
				onboarding_done = j["onboarding_done"].bool_value();
				config_inherited = j["config_inherited"].bool_value();
				video_inherited = j["video_inherited"].bool_value();
				part1_break_shown = j["part1_break_shown"].bool_value();

				const auto &p = j["profile"];
				if (p.is_object()) {
					profile.consent_given = p["consent_given"].bool_value();
					profile.consent_playtime_vdf = p["consent_playtime_vdf"].bool_value();
					profile.has_steam_p2_hours = p["steam_p2_hours"].is_number();
					profile.steam_p2_hours = p["steam_p2_hours"].number_value();
					profile.p2_experience = p["p2_experience"].string_value();
					profile.fps_familiarity = p["fps_familiarity"].string_value();
					profile.input_device = p["input_device"].string_value();
					profile.created_utc = p["created_utc"].string_value();
				}

				schedule.clear();
				for (const auto &it : j["schedule"].array_items()) {
					ChamberProgress cp;
					cp.code = it["code"].string_value();
					cp.phase = it["phase"].string_value();
					cp.cum_active_ticks = static_cast<int64_t>(it["cum_active_ticks"].number_value());
					cp.cum_active_s = it["cum_active_s"].number_value();
					cp.cum_wall_s = it["cum_wall_s"].number_value();
					cp.attempts = it["attempts"].int_value();
					cp.outcome = it["outcome"].string_value();
					if (!cp.code.empty()) schedule.push_back(std::move(cp));
				}

				const auto &a = j["active_attempt"];
				if (a.is_object() && a["active"].bool_value()) {
					active.active = true;
					active.order_index = a["order_index"].int_value();
					active.chamber = a["chamber"].string_value();
					active.phase = a["phase"].string_value();
					active.attempt = a["attempt"].int_value();
					active.demo_stem = a["demo_stem"].string_value();
					active.started_utc = a["started_utc"].string_value();
					active.attempt_active_ticks = static_cast<int64_t>(a["attempt_active_ticks"].number_value());
					active.attempt_active_s = a["attempt_active_s"].number_value();
					active.attempt_wall_s = a["attempt_wall_s"].number_value();
				}

				const auto &pc = j["pending_checkin"];
				if (pc.is_object() && pc["active"].bool_value()) {
					pending_checkin.active = true;
					pending_checkin.order_index = pc["order_index"].int_value();
					pending_checkin.chamber = pc["chamber"].string_value();
					pending_checkin.phase = pc["phase"].string_value();
					pending_checkin.attempt = pc["attempt"].int_value();
					pending_checkin.outcome = pc["outcome"].string_value();
					pending_checkin.early_give_up = pc["early_give_up"].bool_value();
					pending_checkin.solve_trigger = pc["solve_trigger"].string_value();
					pending_checkin.attempt_active_ticks = static_cast<int64_t>(pc["attempt_active_ticks"].number_value());
					pending_checkin.attempt_active_s = pc["attempt_active_s"].number_value();
					pending_checkin.attempt_wall_s = pc["attempt_wall_s"].number_value();
					pending_checkin.cum_active_ticks = static_cast<int64_t>(pc["cum_active_ticks"].number_value());
					pending_checkin.cum_active_s = pc["cum_active_s"].number_value();
					pending_checkin.cum_wall_s = pc["cum_wall_s"].number_value();
					pending_checkin.tickrate = pc["tickrate"].is_number() ? pc["tickrate"].number_value() : 60.0;
					pending_checkin.started_utc = pc["started_utc"].string_value();
					pending_checkin.ended_utc = pc["ended_utc"].string_value();
					pending_checkin.segments.clear();
					for (const auto &s : pc["segments"].array_items()) {
						if (s.is_string()) pending_checkin.segments.push_back(s.string_value());
					}
				}

				pending_uploads.clear();
				for (const auto &u : j["pending_uploads"].array_items()) {
					PendingUpload pu;
					pu.kind = u["kind"].string_value();
					pu.path = u["path"].string_value();
					pu.chamber = u["chamber"].string_value();
					pu.attempt = u["attempt"].int_value();
					pu.segment = u["segment"].int_value();
					pu.sha256 = u["sha256"].string_value();
					pu.bytes = static_cast<uint64_t>(u["bytes"].number_value());
					pu.retries = u["retries"].int_value();
					if (!pu.kind.empty() && !pu.path.empty()) pending_uploads.push_back(std::move(pu));
				}

				if (schedule.empty()) BuildSchedule();
				return true;
			}
		}
	}

	// Fresh participant initialization.
	participant_id = GenerateParticipantId();
	submissions_dir = (subRoot / participant_id).string();
	state_path = (fs::path(submissions_dir) / "or_state.json").string();
	fs::create_directories(submissions_dir, ec);
	BuildSchedule();
	return SaveAtomic();
}

void State::BuildSchedule() {
	schedule.clear();
	uint32_t seed = static_cast<uint32_t>(std::strtoul(participant_id.c_str() + 3, nullptr, 16));
	bool ab = (seed & 1u) == 0;
	block_order = ab ? "AB" : "BA";

	std::vector<std::string> bA = manifest.block_a;
	std::vector<std::string> bB = manifest.block_b;
	DeterministicShuffle(bA, seed ^ 0xA11CE5u);
	DeterministicShuffle(bB, seed ^ 0xB0B51Eu);

	if (!manifest.gate.empty()) {
		schedule.push_back(ChamberProgress{manifest.gate, "gate"});
	}
	const auto &first = ab ? bA : bB;
	const auto &second = ab ? bB : bA;
	part1_len = static_cast<int>(first.size());
	for (const auto &c : first) schedule.push_back(ChamberProgress{c, "part1"});
	for (const auto &c : second) schedule.push_back(ChamberProgress{c, "part2"});
	if (!manifest.bonus.empty()) {
		schedule.push_back(ChamberProgress{manifest.bonus, "bonus"});
	}
	current_index = 0;
}

bool State::SaveAtomic() const {
	if (state_path.empty()) return false;

	json11::Json::array schedArr;
	for (const auto &cp : schedule) {
		schedArr.push_back(json11::Json::object{
			{"code", cp.code},
			{"phase", cp.phase},
			{"cum_active_ticks", static_cast<double>(cp.cum_active_ticks)},
			{"cum_active_s", cp.cum_active_s},
			{"cum_wall_s", cp.cum_wall_s},
			{"attempts", cp.attempts},
			{"outcome", cp.outcome},
		});
	}

	json11::Json activeJson = nullptr;
	if (active.active) {
		activeJson = json11::Json::object{
			{"active", true},
			{"order_index", active.order_index},
			{"chamber", active.chamber},
			{"phase", active.phase},
			{"attempt", active.attempt},
			{"demo_stem", active.demo_stem},
			{"started_utc", active.started_utc},
			{"attempt_active_ticks", static_cast<double>(active.attempt_active_ticks)},
			{"attempt_active_s", active.attempt_active_s},
			{"attempt_wall_s", active.attempt_wall_s},
		};
	}

	json11::Json checkinJson = nullptr;
	if (pending_checkin.active) {
		json11::Json::array segs;
		for (const auto &s : pending_checkin.segments) segs.push_back(s);
		checkinJson = json11::Json::object{
			{"active", true},
			{"order_index", pending_checkin.order_index},
			{"chamber", pending_checkin.chamber},
			{"phase", pending_checkin.phase},
			{"attempt", pending_checkin.attempt},
			{"outcome", pending_checkin.outcome},
			{"early_give_up", pending_checkin.early_give_up},
			{"solve_trigger", pending_checkin.solve_trigger},
			{"attempt_active_ticks", static_cast<double>(pending_checkin.attempt_active_ticks)},
			{"attempt_active_s", pending_checkin.attempt_active_s},
			{"attempt_wall_s", pending_checkin.attempt_wall_s},
			{"cum_active_ticks", static_cast<double>(pending_checkin.cum_active_ticks)},
			{"cum_active_s", pending_checkin.cum_active_s},
			{"cum_wall_s", pending_checkin.cum_wall_s},
			{"tickrate", pending_checkin.tickrate},
			{"started_utc", pending_checkin.started_utc},
			{"ended_utc", pending_checkin.ended_utc},
			{"segments", segs},
		};
	}

	json11::Json::array uploadsArr;
	for (const auto &u : pending_uploads) {
		uploadsArr.push_back(json11::Json::object{
			{"kind", u.kind},
			{"path", u.path},
			{"chamber", u.chamber},
			{"attempt", u.attempt},
			{"segment", u.segment},
			{"sha256", u.sha256},
			{"bytes", static_cast<double>(u.bytes)},
			{"retries", u.retries},
		});
	}

	json11::Json hoursVal = profile.has_steam_p2_hours ? json11::Json(profile.steam_p2_hours) : json11::Json(nullptr);
	json11::Json root = json11::Json::object{
		{"schema_version", 1},
		{"suite_id", manifest.suite_id},
		{"participant_id", participant_id},
		{"steam_id_hash", steam_id_hash},
		{"block_order", block_order},
		{"part1_len", part1_len},
		{"current_index", current_index},
		{"onboarding_done", onboarding_done},
		{"config_inherited", config_inherited},
		{"video_inherited", video_inherited},
		{"part1_break_shown", part1_break_shown},
		{"profile", json11::Json::object{
			{"consent_given", profile.consent_given},
			{"consent_playtime_vdf", profile.consent_playtime_vdf},
			{"steam_p2_hours", hoursVal},
			{"p2_experience", profile.p2_experience},
			{"fps_familiarity", profile.fps_familiarity},
			{"input_device", profile.input_device},
			{"created_utc", profile.created_utc},
		}},
		{"schedule", schedArr},
		{"active_attempt", activeJson},
		{"pending_checkin", checkinJson},
		{"pending_uploads", uploadsArr},
	};
	return WriteFileAtomic(state_path, root.dump() + "\n");
}

std::string State::ResolveSteamAccountDir() const {
	// Primary: SteamAPI_ISteamUser_GetUserDataFolder() -> .../userdata/<account>/<appid>/local
	if (steam && steam->SteamUser && steam->SteamUser_GetUserDataFolder) {
		ISteamUser *u = steam->SteamUser();
		if (u) {
			char buf[1024]{};
			if (steam->SteamUser_GetUserDataFolder(u, buf, sizeof(buf)) && buf[0] != '\0') {
				fs::path p(buf);
				if (p.has_parent_path() && p.parent_path().has_parent_path()) {
					fs::path accDir = p.parent_path().parent_path();
					std::error_code ec;
					if (fs::is_directory(accDir, ec)) return accDir.string();
				}
			}
		}
	}

	// Fallback: Steam root + userdata/<account32> (or sole numeric account dir).
	uint32_t account32 = 0;
	if (steam && steam->SteamUser && steam->SteamUser_GetSteamID) {
		if (ISteamUser *u = steam->SteamUser()) {
			account32 = static_cast<uint32_t>(steam->SteamUser_GetSteamID(u) & 0xFFFFFFFFULL);
		}
	}

	std::vector<fs::path> steamRoots;
#ifdef _WIN32
	char regBuf[512]{};
	DWORD regSize = sizeof(regBuf);
	if (RegGetValueA(HKEY_CURRENT_USER, "Software\\Valve\\Steam", "SteamPath", RRF_RT_REG_SZ, nullptr, regBuf, &regSize) == ERROR_SUCCESS && regBuf[0]) {
		steamRoots.emplace_back(regBuf);
	}
	steamRoots.emplace_back("C:\\Program Files (x86)\\Steam");
#else
	if (const char *home = std::getenv("HOME")) {
		steamRoots.emplace_back(fs::path(home) / ".local/share/Steam");
		steamRoots.emplace_back(fs::path(home) / ".steam/root");
	}
#endif

	std::error_code ec;
	for (const auto &root : steamRoots) {
		fs::path ud = root / "userdata";
		if (!fs::is_directory(ud, ec)) continue;
		if (account32 != 0) {
			fs::path cand = ud / std::to_string(account32);
			if (fs::is_directory(cand, ec)) return cand.string();
		}
		std::vector<fs::path> dirs;
		for (const auto &entry : fs::directory_iterator(ud, ec)) {
			if (!entry.is_directory()) continue;
			std::string n = entry.path().filename().string();
			if (!n.empty() && n != "0" && std::all_of(n.begin(), n.end(), [](unsigned char c) { return std::isdigit(c) != 0; })) {
				dirs.push_back(entry.path());
			}
		}
		if (dirs.size() == 1) return dirs[0].string();
	}
	return "";
}

bool State::TryReadSteamPlaytimeHours(double &outHours) const {
	std::string accDir = ResolveSteamAccountDir();
	if (accDir.empty()) return false;
	fs::path vdf = fs::path(accDir) / "config" / "localconfig.vdf";
	int mins = 0;
	if (!ParseLocalConfigAppPlaytime(vdf.string(), "620", mins)) return false;
	outHours = std::round((mins / 60.0) * 10.0) / 10.0;
	return true;
}

bool State::InheritConfigIfNeeded() {
	if (config_inherited) return false;
	fs::path dst = fs::path(mod_dir) / "cfg" / "config.cfg";

	std::vector<std::string> candidates;
	std::string accDir = ResolveSteamAccountDir();
	if (!accDir.empty()) {
		candidates.push_back((fs::path(accDir) / "620" / "remote" / "cfg" / "config.cfg").string());
	}
	if (std::string p2cfg = FindPortal2BaseFile("cfg/config.cfg"); !p2cfg.empty()) {
		candidates.push_back(std::move(p2cfg));
	}

	for (const auto &src : candidates) {
		std::ifstream in(src);
		if (!in.is_open()) continue;
		std::ostringstream filtered;
		std::string line;
		while (std::getline(in, line)) {
			if (ShouldStripConfigLine(line)) continue;
			filtered << line << "\n";
		}
		if (WriteFileAtomic(dst.string(), filtered.str())) {
			config_inherited = true;
			SaveAtomic();
			if (console) console->Print("ObservationRoom: Inherited keybinds/sensitivity from %s\n", src.c_str());
			return true;
		}
	}
	config_inherited = true;
	SaveAtomic();
	return false;
}

std::optional<VideoMode> State::InheritVideoIfNeeded() {
	if (video_inherited) return std::nullopt;
	fs::path dst = fs::path(mod_dir) / "cfg" / "video.txt";

	std::vector<std::string> candidates;
	std::string accDir = ResolveSteamAccountDir();
	if (!accDir.empty()) {
		candidates.push_back((fs::path(accDir) / "620" / "local" / "cfg" / "video.txt").string());
	}
	if (std::string p2vid = FindPortal2BaseFile("cfg/video.txt"); !p2vid.empty()) {
		candidates.push_back(std::move(p2vid));
	}

	for (const auto &src : candidates) {
		std::string raw;
		if (!ReadWholeFile(src, raw)) continue;
		VideoMode vm;
		bool parsed = ParseVideoTxt(src, vm);
		if (WriteFileAtomic(dst.string(), raw)) {
			video_inherited = true;
			SaveAtomic();
			if (console) console->Print("ObservationRoom: Inherited video settings from %s\n", src.c_str());
			if (parsed) return vm;
			return std::nullopt;
		}
	}

	// Fallback when vanilla Portal 2 has no video.txt: default to the monitor's
	// native resolution instead of Portal 2's 2011 moddefaults.txt 4:3 fallback.
	int natW = 0, natH = 0;
	if (QueryNativeDisplaySize(natW, natH)) {
		int aspect = AspectRatioModeForSize(natW, natH);
		std::string nativeCfg = Utils::ssprintf(
			"\"VideoConfig\"\n"
			"{\n"
			"\t\"setting.defaultres\"\t\t\"%d\"\n"
			"\t\"setting.defaultresheight\"\t\t\"%d\"\n"
			"\t\"setting.aspectratiomode\"\t\t\"%d\"\n"
			"\t\"setting.fullscreen\"\t\t\"1\"\n"
			"\t\"setting.nowindowborder\"\t\t\"0\"\n"
			"}\n",
			natW, natH, aspect);
		WriteFileAtomic(dst.string(), nativeCfg);
		video_inherited = true;
		SaveAtomic();
		if (console) console->Print("ObservationRoom: Defaulted video settings to native %dx%d\n", natW, natH);
		return VideoMode{natW, natH, false, false, true};
	}

	video_inherited = true;
	SaveAtomic();
	return std::nullopt;
}

void State::CompleteOnboarding() {
	profile.created_utc = UtcNowIso();
	profile.has_steam_p2_hours = false;
	profile.steam_p2_hours = 0.0;
	if (profile.consent_playtime_vdf) {
		double hrs = 0.0;
		if (TryReadSteamPlaytimeHours(hrs)) {
			profile.has_steam_p2_hours = true;
			profile.steam_p2_hours = hrs;
		}
	}
	onboarding_done = true;

	json11::Json::array schedCodes;
	for (const auto &cp : schedule) schedCodes.push_back(cp.code);

	json11::Json hoursVal = profile.has_steam_p2_hours ? json11::Json(profile.steam_p2_hours) : json11::Json(nullptr);
	json11::Json doc = json11::Json::object{
		{"schema_version", 1},
		{"participant_id", participant_id},
		{"steam_id_hash", steam_id_hash},
		{"suite_id", manifest.suite_id},
		{"plugin_version", SAR_VERSION},
#ifdef _WIN32
		{"os", "windows"},
#else
		{"os", "linux"},
#endif
		{"block_order", block_order},
		{"schedule", schedCodes},
		{"consent_given", profile.consent_given},
		{"consent_playtime_vdf", profile.consent_playtime_vdf},
		{"steam_p2_hours", hoursVal},
		{"p2_experience", profile.p2_experience},
		{"fps_familiarity", profile.fps_familiarity},
		{"input_device", profile.input_device},
		{"created_utc", profile.created_utc},
	};

	std::string outPath = (fs::path(submissions_dir) / "participant.json").string();
	if (WriteFileAtomic(outPath, doc.dump() + "\n")) {
		uint64_t bytes = 0;
		std::string sha = Sha256File(outPath, &bytes);
		EnqueueUpload(PendingUpload{"participant", "participant.json", "", 0, 0, sha, bytes, 0});
	}
	SaveAtomic();
}

void State::BeginAttempt(int index) {
	if (index < 0 || index >= static_cast<int>(schedule.size())) return;
	auto &cp = schedule[index];
	cp.attempts += 1;

	active = ActiveAttempt{};
	active.active = true;
	active.order_index = index;
	active.chamber = cp.code;
	active.phase = cp.phase;
	active.attempt = cp.attempts;
	active.demo_stem = Utils::ssprintf("%s_%02d_%s_a%d", participant_id.c_str(), index, cp.code.c_str(), cp.attempts);
	active.started_utc = UtcNowIso();
	SaveAtomic();
}

std::vector<std::string> State::StageDemoSegments(const ActiveAttempt &att) {
	std::vector<std::pair<int, fs::path>> found;
	fs::path demosDir = fs::path(mod_dir) / "demos";
	std::error_code ec;
	if (fs::is_directory(demosDir, ec)) {
		const std::string exactLow = ToLowerAscii(att.demo_stem + ".dem");
		const std::string prefixLow = ToLowerAscii(att.demo_stem + "_");
		for (const auto &entry : fs::directory_iterator(demosDir, ec)) {
			if (!entry.is_regular_file()) continue;
			std::string fnLow = ToLowerAscii(entry.path().filename().string());
			if (!Utils::EndsWith(fnLow, ".dem")) continue;
			if (fnLow == exactLow) {
				found.emplace_back(1, entry.path());
			} else if (fnLow.rfind(prefixLow, 0) == 0) {
				std::string mid = fnLow.substr(prefixLow.size(), fnLow.size() - prefixLow.size() - 4);
				int seg = 900;
				if (!mid.empty() && std::all_of(mid.begin(), mid.end(), [](unsigned char c) { return std::isdigit(c) != 0; })) {
					seg = std::atoi(mid.c_str());
				}
				found.emplace_back(seg, entry.path());
			}
		}
	}
	std::sort(found.begin(), found.end(), [](const auto &a, const auto &b) {
		return a.first != b.first ? a.first < b.first : a.second.filename() < b.second.filename();
	});

	std::vector<std::string> stagedNames;
	int segIdx = 0;
	for (const auto &item : found) {
		segIdx += 1;
		std::string dstName = Utils::ssprintf("%s_a%d_s%d.dem", att.chamber.c_str(), att.attempt, segIdx);
		fs::path dstPath = fs::path(submissions_dir) / dstName;
		std::error_code linkEc;
		fs::remove(dstPath, linkEc);
		linkEc.clear();
		fs::create_hard_link(item.second, dstPath, linkEc);
		if (linkEc) {
			linkEc.clear();
			fs::copy_file(item.second, dstPath, fs::copy_options::overwrite_existing, linkEc);
		}
		if (!linkEc) {
			uint64_t bytes = 0;
			std::string sha = Sha256File(dstPath.string(), &bytes);
			EnqueueUpload(PendingUpload{"dem", dstName, att.chamber, att.attempt, segIdx, sha, bytes, 0});
			stagedNames.push_back(dstName);
		}
	}
	return stagedNames;
}

void State::WriteAttemptRecord(const PendingCheckin &rec, const CheckinAnswers *answers) {
	json11::Json::array segs;
	for (const auto &s : rec.segments) segs.push_back(s);

	json11::Json checkinObj = nullptr;
	if (answers) {
		json11::Json blockerVal = answers->primary_blocker.empty()
			? json11::Json(nullptr)
			: json11::Json(answers->primary_blocker);
		checkinObj = json11::Json::object{
			{"seen_before", answers->seen_before},
			{"difficulty", answers->difficulty},
			{"primary_blocker", blockerVal},
		};
	}

	json11::Json doc = json11::Json::object{
		{"schema_version", 1},
		{"participant_id", participant_id},
		{"suite_id", manifest.suite_id},
		{"chamber", rec.chamber},
		{"order_index", rec.order_index},
		{"phase", rec.phase},
		{"attempt", rec.attempt},
		{"outcome", rec.outcome},
		{"early_give_up", rec.early_give_up},
		{"solve_trigger", rec.solve_trigger},
		{"attempt_active_ticks", static_cast<double>(rec.attempt_active_ticks)},
		{"attempt_active_s", rec.attempt_active_s},
		{"attempt_wall_s", rec.attempt_wall_s},
		{"cum_active_ticks", static_cast<double>(rec.cum_active_ticks)},
		{"cum_active_s", rec.cum_active_s},
		{"cum_wall_s", rec.cum_wall_s},
		{"tickrate", rec.tickrate},
		{"started_utc", rec.started_utc},
		{"ended_utc", rec.ended_utc},
		{"segments", segs},
		{"checkin", checkinObj},
	};

	std::string dumped = doc.dump();
	std::string fileName = Utils::ssprintf("%s_a%d.json", rec.chamber.c_str(), rec.attempt);
	std::string fullPath = (fs::path(submissions_dir) / fileName).string();
	if (WriteFileAtomic(fullPath, dumped + "\n")) {
		uint64_t bytes = 0;
		std::string sha = Sha256File(fullPath, &bytes);
		EnqueueUpload(PendingUpload{"attempt", fileName, rec.chamber, rec.attempt, 0, sha, bytes, 0});
	}

	// Append single-line summary to attempts.jsonl for convenient local offline inspection.
	std::ofstream jl((fs::path(submissions_dir) / "attempts.jsonl").string(), std::ios::binary | std::ios::app);
	if (jl.is_open()) {
		jl << dumped << "\n";
	}
}

void State::EnqueueUpload(const PendingUpload &item) {
	for (auto &existing : pending_uploads) {
		if (existing.kind == item.kind && existing.path == item.path) {
			existing = item;
			return;
		}
	}
	pending_uploads.push_back(item);
}

void State::FinishAttemptForCheckin(
	const std::string &outcome,
	const std::string &solveTrigger,
	bool earlyGiveUp,
	double tickrate) {
	if (!active.active) return;

	int idx = active.order_index;
	bool alreadySolved = (idx >= 0 && idx < static_cast<int>(schedule.size()) && schedule[idx].outcome == "solved");
	if (idx >= 0 && idx < static_cast<int>(schedule.size()) && !alreadySolved) {
		schedule[idx].cum_active_ticks += active.attempt_active_ticks;
		schedule[idx].cum_active_s += active.attempt_active_s;
		schedule[idx].cum_wall_s += active.attempt_wall_s;
	}

	PendingCheckin rec;
	rec.active = true;
	rec.order_index = idx;
	rec.chamber = active.chamber;
	rec.phase = active.phase;
	rec.attempt = active.attempt;
	rec.outcome = outcome;
	rec.early_give_up = earlyGiveUp;
	rec.solve_trigger = solveTrigger;
	rec.attempt_active_ticks = active.attempt_active_ticks;
	rec.attempt_active_s = active.attempt_active_s;
	rec.attempt_wall_s = active.attempt_wall_s;
	if (idx >= 0 && idx < static_cast<int>(schedule.size())) {
		rec.cum_active_ticks = alreadySolved ? active.attempt_active_ticks : schedule[idx].cum_active_ticks;
		rec.cum_active_s = alreadySolved ? active.attempt_active_s : schedule[idx].cum_active_s;
		rec.cum_wall_s = alreadySolved ? active.attempt_wall_s : schedule[idx].cum_wall_s;
	}
	rec.tickrate = tickrate;
	rec.started_utc = active.started_utc;
	rec.ended_utc = UtcNowIso();
	rec.segments = StageDemoSegments(active);

	active = ActiveAttempt{};
	pending_checkin = std::move(rec);
	SaveAtomic();
}

void State::CommitCheckin(const CheckinAnswers &answers) {
	if (!pending_checkin.active) return;
	WriteAttemptRecord(pending_checkin, &answers);
	int idx = pending_checkin.order_index;
	if (idx >= 0 && idx < static_cast<int>(schedule.size())) {
		if (schedule[idx].outcome != "solved") {
			schedule[idx].outcome = pending_checkin.outcome;
		}
	}
	// Advance current_index to the first unfinished chamber in counterbalanced order.
	current_index = static_cast<int>(schedule.size());
	for (size_t i = 0; i < schedule.size(); ++i) {
		if (schedule[i].outcome.empty()) {
			current_index = static_cast<int>(i);
			break;
		}
	}
	pending_checkin = PendingCheckin{};
	SaveAtomic();
}

void State::FinalizePausedOrCrashed(const std::string &outcome, double tickrate) {
	if (!active.active) return;
	int idx = active.order_index;
	bool alreadySolved = (idx >= 0 && idx < static_cast<int>(schedule.size()) && schedule[idx].outcome == "solved");
	if (idx >= 0 && idx < static_cast<int>(schedule.size()) && !alreadySolved) {
		schedule[idx].cum_active_ticks += active.attempt_active_ticks;
		schedule[idx].cum_active_s += active.attempt_active_s;
		schedule[idx].cum_wall_s += active.attempt_wall_s;
	}

	PendingCheckin rec;
	rec.active = false;
	rec.order_index = idx;
	rec.chamber = active.chamber;
	rec.phase = active.phase;
	rec.attempt = active.attempt;
	rec.outcome = outcome;
	rec.attempt_active_ticks = active.attempt_active_ticks;
	rec.attempt_active_s = active.attempt_active_s;
	rec.attempt_wall_s = active.attempt_wall_s;
	if (idx >= 0 && idx < static_cast<int>(schedule.size())) {
		rec.cum_active_ticks = schedule[idx].cum_active_ticks;
		rec.cum_active_s = schedule[idx].cum_active_s;
		rec.cum_wall_s = schedule[idx].cum_wall_s;
	}
	rec.tickrate = tickrate;
	rec.started_utc = active.started_utc;
	rec.ended_utc = UtcNowIso();
	rec.segments = StageDemoSegments(active);

	WriteAttemptRecord(rec, nullptr);
	active = ActiveAttempt{};
	SaveAtomic();
}

void State::RecoverCrashIfNeeded() {
	if (!active.active) return;
	if (console) {
		console->Warning("ObservationRoom: Recovering unfinished attempt (%s a%d) as crashed.\n",
			active.chamber.c_str(), active.attempt);
	}
	FinalizePausedOrCrashed("crashed", 60.0);
}

void State::SkipBonus() {
	if (!IsOnBonus()) return;
	schedule[current_index].outcome = "skipped";
	current_index += 1;
	SaveAtomic();
}

bool State::IsAtPart1Break() const {
	int gateOffset = manifest.gate.empty() ? 0 : 1;
	return !part1_break_shown && current_index == gateOffset + part1_len && current_index < static_cast<int>(schedule.size());
}

bool State::IsOnBonus() const {
	return current_index >= 0 && current_index < static_cast<int>(schedule.size()) &&
	       schedule[current_index].phase == "bonus";
}

bool State::IsAllComplete() const {
	return current_index >= static_cast<int>(schedule.size());
}

const ChamberProgress *State::CurrentChamber() const {
	if (current_index < 0 || current_index >= static_cast<int>(schedule.size())) return nullptr;
	return &schedule[current_index];
}

bool State::OpenSubmissionsAndDropUrl() const {
	if (submissions_dir.empty()) return false;
	OpenTargetOs(submissions_dir);
	if (!manifest.fallback_drop_url.empty()) {
		OpenTargetOs(manifest.fallback_drop_url);
	}
	return true;
}

}  // namespace ObsRoom
