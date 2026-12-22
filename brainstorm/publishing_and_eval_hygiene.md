# TestChamber — Publishing, Evaluation Hygiene & Licensing Checklist

> **Scope:** Pre-publication statistical hygiene (`py/testchamber/scorecard.py`), dataset licensing, and PII scrubbing required before paper submission or public artifact release. Separated from [`human_study_and_paper_framing.md`](human_study_and_paper_framing.md) so human testing stays lean and unblocked.

---

## 1. Statistical Fixes in `py/testchamber/scorecard.py`

Before generating final paper tables from `batch.py` sweeps, patch these three statistical issues in [`py/testchamber/scorecard.py`](../py/testchamber/scorecard.py):

1. **Map-level cluster bootstrap 95% CIs + separate Competence Gate (`c00`) reporting:**
   - Currently `scorecard.py` reports point estimates only with zero uncertainty quantification.
   - Add **map-level cluster bootstrap 95% CIs** on `pass@k` (resampling maps, *not* episodes, since `k` trials on the same chamber are correlated).
   - Report `Gate Pass (c00)` (*Dual-Role Laser*, `3750451721`) in its own dedicated column/row and **exclude `c00` from headline scored `pass@k` and Spearman `ρ` / Kendall `τ_b`** so a ~100%-ceiling competence gate does not inflate scores (~+8 pp) or anchor-inflate rank correlation.
2. **Fix censored efficiency bias (`summarize_group`, lines 153–164):**
   - Currently `med_turns`, `med_ticks`, and `med_tokens` pool `SOLVED` and `BUDGET_EXHAUSTED` episodes together, which conflates solve efficiency with the hard budget ceiling.
   - Split into **solved-only medians** alongside **survival / budget curves** (or RMST-equivalent over turns/tokens).
3. **Fix silent denominator dropping (`load_sweep`, lines 79–81) & `pass@4` variance:**
   - Currently episodes with `status != 'done'` (`infra_errors`, including SIGSEGV) are silently excluded from `n`, biasing `pass@k` upward when hard/long maps crash more often.
   - Retry transient infra crashes during sweeps, and for any residual `infra_errors`, report **worst-case sensitivity bounds** (treating `infra_errors` as failures) alongside `infra_errors` count.
   - Avoid relying on `pass@4` with `n = 4` (high-variance binary `any-of-4`); prioritize `pass@1` and `pass@2`, or run `n ≥ 8` if reporting `pass@4`.
4. **Failure-mode decomposition:**
   - Separate `ActionError` / harness / API-timeout stops from reasoning/budget-exhausted failures so Reviewer 2 can verify negative results are not harness bugs.

---

## 2. NeurIPS / ICLR D&B Licensing & Privacy Guardrails

1. **Third-party Steam Workshop `.bsp` copyright (desk-reject trap):**
   - Bundling verified `.bsp` files inside a private `p2_study_kit.zip` for volunteer human testing is fine.
   - **Never** commit or redistribute third-party Steam Workshop `.bsp` binaries to public GitHub, HuggingFace, or a public Steam Store mod without explicit author permission.
   - Public release ships:
     - `benchmarks/suite_v1.json` (and Track B suite manifests) with Workshop IDs + expected BSP SHA-256 checksums,
     - `py/bsp_recon/workshop.py download-suite` for reproducible local installation,
     - Our own author-original `.bsp` files (e.g., `3750451721` *Dual-Role Laser* and any additional original canary chambers).
2. **PII inside raw human `.dem` files (privacy trap):**
   - Verified in stock SAR C++: Portal 2 `.dem` `header.clientName` embeds the participant's **Steam display name**, and SAR custom packet `0x0C` (`src/Features/Checksum.cpp:275,308`) embeds **full local Windows file paths** (e.g., `C:/Users/<RealName>/...`).
   - **Never** publish unscrubbed raw human `.dem` files.
   - Keep raw human `.dem` files private in researcher storage; public paper artifacts release only **anonymized parsed trajectory JSONL + summary metrics** (or binary-scrubbed `.dem`s verified with a string scan to contain zero usernames/local paths).
3. **Repo curation consistency:**
   - Reconcile stale entries in [`benchmarks/playtest_reviews.json`](../benchmarks/playtest_reviews.json) before public release (`3750451721` flipped from stale `reject: trivial` → `include` / `Gate`; `1349853768` *Azorae's Stride* flipped from `verdict: ""` → `include` / `Hard-Tricky`).
