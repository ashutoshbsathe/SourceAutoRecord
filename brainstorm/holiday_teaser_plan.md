# TestChamber — Holiday Multi-Lab Teaser Eval Plan (`2026-12-24`)

> **Goal:** Produce a clean, bulletproof **4-system `egocentric` holiday teaser (`Gemini 4 Neon` + `Gemini 4 Carbon` + `Claude Opus 5.6` + `GPT-6.3 Astra`, all at `medium` thinking/effort, `k=1` × 13 maps = 52 episodes, `~$80–$135` out of pocket)** while teams are on holiday, with compelling solves, failure traces, and HTML trajectories strong enough to motivate internal GDM benchmark sponsorship and subsidize full `k=4` (`30 min`) runs afterward.

---

## 1. Eval Framing & Benchmark Protocol

- **Framing:** **`System (Model + Harness)`** — evaluate each lab's native coding-agent harness out-of-the-box with default prompting/tool-loop/compaction, varying only `model` and `thinking`/`effort` level.
  - Label every table/chart row honestly as `System (Model + Harness)` (e.g., `Antigravity + Gemini 4 Neon`, `Antigravity + Gemini 4 Carbon`, `Claude Agent SDK + Claude Opus 5.6`, `Codex + GPT-6.3 Astra`) rather than claiming isolated model-only parity.
  - Makes the benchmark cleanly extensible to future **realtime vision-action harnesses** evaluated on the exact same `suite_v1.json` chambers without `bendycode`-specific turn assumptions.
- **Suite:** `TestChamber/benchmarks/suite_v1.json` (13 maps: `c00` Gate + 11 scored `c01`–`c11` + `c12` Bonus).
- **Observation mode:** **`--obs-mode egocentric`** (first-person partial observability — forces active visual exploration & 3D spatial working memory, aligns with human vision in `ObservationRoom`, and avoids omniscient global-entity shortcuts).
- **Trials (`k=1` personal-budget scope):** `k=1` per map per system (52 episodes total; ~25–35 min wall-clock per model at `--workers 4`, ~2–2.5 hr total). Explicitly frame internal teaser results as **exploratory `k=1` pilot data** (qualitative differentiation + per-chamber traces, no formal statistical significance claims) to motivate sponsored `k ≥ 4` runs.
- **Time & budget caps:**
  - **Active inference cap:** **`600s` (10 min) active model time** per episode, measured as cumulative **`active_llm_s`** (elapsed time from first streamed thought/text/tool chunk to end of response) so pre-stream 429 rate-limit retries and queue waits do **not** burn the model's clock, and Portal 2 simulation time is separated.
  - **High turn ceiling:** `max_turns=50` (enough that solving systems aren't artificially clipped inside 10 min).
  - **Safety backstops:** hard wall-clock ceiling (`max_wall_s=1200`) + optional per-episode token/USD circuit breaker so a wedged endpoint or fast stuck loop cannot run away.
  - **Long-context cost guard (personal pilot only):** keep prompts under the ~200k 2× long-context pricing cliff where configurable (e.g., `compaction_threshold=160_000` on Antigravity for the out-of-pocket teaser; revert to harness defaults for sponsored formal sweeps).
  - **Human parity note:** humans in `ObservationRoom` are capped at `1800s` (30 min). The holiday teaser uses `10 min` active time purely to keep personal cost low; sponsored formal sweeps will move to `30 min` (`1800s`, with optional `60 min` extended-budget curve sliced at `@20m` / `@30m` for exact human parity).

---

## 2. Locked 4-System Lineup (`k=1`, 13 maps, 10m active cap)

Estimates are grounded in empirical `TestChamber` token usage ([`testchamber_dual_role_20261130_deepdive.md`](../noteworthy_trajectories/testchamber_dual_role_20261130_deepdive.md): 4 turns, `114k` total, `61.5%` cached; [`testchamber_azorae_ego_20261214_deepdive.md`](../noteworthy_trajectories/testchamber_azorae_ego_20261214_deepdive.md): 25 turns, `2.69M` total, **`91.7%` prompt cache hit**, `109k` output+thinking). Because Portal 2 turns run in seconds, 5-min prompt caches stay hot throughout episodes.

| Run Order | System (`Harness + Model`) | Thinking / Effort | Role in Pitch | Est. 13-Map `k=1` Cost |
|---:|---|---|---|---:|
| **1 *(pilot)*** | `Antigravity SDK` + **`gemini-4-neon`** | `medium` | Pilot run first to shake out `SKILL.md`/map issues; tests fast frontier exploration inside 10m | **~$10 – $18** |
| **2** | `Antigravity SDK` + **`gemini-4-carbon`** | `medium` | Heavy-frontier Gemini comparison vs. Neon (`speed+turns` vs. `heavier reasoning`) | **~$18 – $28** |
| **3** | `Claude Agent SDK` + **`claude-opus-5-6`** | `medium` | Anthropic flagship (highlighted for vision & spatial awareness) | **~$18 – $30** |
| **4** | `Codex CLI/SDK` + **`gpt-6.3-astra`** | `medium` | OpenAI top flagship (bulletproof apples-to-apples flagship comparison) | **~$35 – $60** |
| **Total** | **4 systems (52 episodes, all `medium`)** | | | **~$80 – $135** |

*(Optional Gemini cost saver while self-funded: check `ServiceTier.FLEX` in `google.antigravity.models` for 50% off token rates if latency jitter is excluded by `active_llm_s`.)*

---

## 3. Minimal Engineering Changes Required in `TestChamber`

Keep changes surgical and reviewable (all inside `TestChamber/testchamber/`):

1. **Per-turn timing & active-time cap (`driver.py`, `eval.py`, `batch.py`, `agy_backend.py`):**
   - Extend `ModelReply` with optional `active_llm_s: float` and `llm_wall_s: float` (default `0.0` for backward compat).
   - In `agy_backend.py`, time streaming chunks (first chunk timestamp → final chunk timestamp) so `active_llm_s` excludes hidden SDK 429 retry sleeps.
   - Log `active_llm_s`, `llm_wall_s`, `exec_time_s`, and cumulative `elapsed_wall_s` on every `turn` record in `episode.trajectory` (and totals in `summary` + `result.json`).
   - Add `--max-active-llm-time` (e.g., `600`) and `--max-wall-time` (e.g., `1200`) to `EvalConfig` / `run_episode()`, terminating cleanly with `TIME_LIMIT` after the turn that crosses the cap.
2. **`.dem` stop-flush fix (`session.py`):**
   - Port the 2-line raw `WaitCmd(4)` flush after `stop` inside `demo_recording()` so optional `--record-demo` captures valid non-zero `.dem` files for highlight reels.
3. **Two native `ChatBackend` adapters + CLI `--backend` selector (`eval.py`, `batch.py`):**
   - **`claude_backend.py`** (Claude Agent SDK — `claude-agent-sdk` + `ANTHROPIC_API_KEY`):
     - Persistent multi-turn session implementing `ChatBackend.send(text, images, system=...) -> ModelReply`.
     - **Sandbox parity (mandatory anti-cheat):** restrict workspace to an isolated empty `<ep_dir>/agent/scratch/` dir, deny shell/bash/web/subagent tools (matching `agy_backend.py`'s `policy.deny('run_command')` + `enable_subagents=False`).
     - Verify native multimodal PNG delivery (`obs_ckpt` + auto final frame; Anthropic recommends image-then-text blocks) and capture `usage` (input, cache read/write, output, thinking) + `thinking`/tool `sdk_events`.
   - **`codex_backend.py`** (OpenAI Codex CLI/SDK + `OPENAI_API_KEY`):
     - Persistent multi-turn session implementing `ChatBackend.send(...) -> ModelReply`.
     - **Sandbox parity (mandatory anti-cheat):** isolated empty `scratch/` workspace, disable shell/network execution outside scratchpad file ops.
     - Verify clean per-turn multi-PNG ingestion, `reasoningEffort` plumbing, and usage/event logging.
   - Add `--backend {antigravity,claude,codex}` to `add_eval_args()` (default `antigravity`).

---

## 4. Execution Order & Pre-Flight Checks

1. **Pre-flight smoke (1 map, `c00` *Dual-Role Laser*, `k=1`):**
   - Verify each backend (`antigravity`, `claude`, `codex`) passes auth, receives PNGs cleanly, respects the `scratch/`-only sandbox (cannot read `.bsp` or `p2harness`), logs `active_llm_s` + cache hits accurately, and renders cleanly in `testchamber/vis.py`.
2. **Multimodal compaction sanity check (1 hard map, e.g. `c08` *Azorae's Stride*):**
   - Confirm none of the 3 harnesses throws a `400` image-count / payload-size error across 15–30 turns of accumulated `obs_ckpt` PNGs before native auto-compaction fires.
3. **Run the 4-system teaser sweeps (`--obs-mode egocentric --k 1 --workers 4 --max-turns 50 --max-active-llm-time 600`):**
   - Run **`gemini-4-neon` (`medium`)** first as the pilot (already have `GEMINI_API_KEY`, fast & cheap at ~$10–$18) to verify end-to-end sweep stability and calibrate any glaring `SKILL.md` issues *before* spending on heavier flagships.
   - Freeze `SKILL.md` + `git_sha` (re-run `neon` only if `SKILL.md` changes materially), then run **`gemini-4-carbon` (`medium`)**, **`claude-opus-5-6` (`medium`)**, and **`gpt-6.3-astra` (`medium`)**.
4. **Package pitch artifacts (defer full `scorecard.py` bootstrap stats until publication):**
   - Quick side-by-side summary table (`c00` gate + `c01`–`c11` solved count, turns, active time, tokens/USD, cache hit %) + 2–3 standout HTML trajectories (`vis.py`) + optional `.dem` video clips of failure/breakthrough moments for the internal GDM deck.
