#!/usr/bin/env bash
#
# Export clean, filtered git histories from personal SourceAutoRecord (`yeeh`)
# to the `testchambers` GitHub organization (`main` branch).
#
# Never mutates the local repo or adds org remotes to `yeeh`. Every run clones
# `yeeh` into a fresh temp directory, filters via `uvx git-filter-repo`, runs
# fail-closed leak checks, and only pushes when `--push` is explicitly passed.
#
# Usage:
#   ./maintenance/export_to_org.sh [sar|testchamber|all] [--push]
#
# Examples:
#   ./maintenance/export_to_org.sh all            # dry-run both exports
#   ./maintenance/export_to_org.sh sar --push     # fast-forward testchambers/SourceAutoRecord main
#   ./maintenance/export_to_org.sh all --push     # export & push both to main
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

SOURCE_BRANCH="${SOURCE_BRANCH:-yeeh}"
TARGET_BRANCH="${TARGET_BRANCH:-main}"
SAR_REMOTE_URL="${SAR_REMOTE_URL:-https://github.com/testchambers/SourceAutoRecord}"
TC_REMOTE_URL="${TC_REMOTE_URL:-https://github.com/testchambers/TestChamber}"

TARGET="sar"
DO_PUSH=0

usage() {
    cat <<'EOF'
Usage: ./maintenance/export_to_org.sh [sar|testchamber|all] [--push]

Targets:
  sar           Export pure C++ producer -> testchambers/SourceAutoRecord (main) [default]
  testchamber   Export pure Python toolkit -> testchambers/TestChamber (main)
  all           Export both sar and testchamber

Flags:
  --push        Push exported branch to GitHub (default: dry-run only)
  -h, --help    Show this help
EOF
}

for arg in "$@"; do
    case "$arg" in
        sar|testchamber|all) TARGET="$arg" ;;
        --push) DO_PUSH=1 ;;
        -h|--help) usage; exit 0 ;;
        *)
            echo "error: unknown argument: $arg" >&2
            usage >&2
            exit 1
            ;;
    esac
done

command -v uvx >/dev/null 2>&1 || { echo "error: uvx not found in PATH" >&2; exit 1; }
command -v git >/dev/null 2>&1 || { echo "error: git not found in PATH" >&2; exit 1; }

if ! git -C "$REPO_ROOT" show-ref --verify --quiet "refs/heads/$SOURCE_BRANCH"; then
    echo "error: source branch '$SOURCE_BRANCH' not found in $REPO_ROOT" >&2
    exit 1
fi

TMP_ROOT="$(mktemp -d -t tc-org-export.XXXXXX)"
trap 'rm -rf "$TMP_ROOT"' EXIT

# Paths stripped from testchambers/SourceAutoRecord (preserves bit-identical
# upstream p2sr/SourceAutoRecord commit SHAs for clean upstream merges).
SAR_EXCLUDE_PATHS=(
    maintenance/
    brainstorm/
    py/
    benchmarks/
    noteworthy_trajectories/
    agentloop_smoke_out/
    .agents/
    .claude/
    pyproject.toml
    uv.lock
    .python-version
    .rayignore
    CLAUDE.md
    download_leaderboard_demos.sh
    first_frame.raw
    first_light
    first_light_transcript.txt
    harness_pb2.py
    harness_pb2_grpc.py
    launch_multiple.sh
    main.py
    map_candidates.txt
    poc_client.py
    rl_challenge_1.sh
    solved_chamber.txt
    success.txt
    test_harness.py
)

# Fail-closed HEAD top-level allowlist for testchambers/SourceAutoRecord.
# If any new untracked/scratch top-level path is ever added to `yeeh`, export
# aborts before push until explicitly classified here or in SAR_EXCLUDE_PATHS.
SAR_ALLOWED_HEAD_TOP=(
    .clang-format
    .env.example
    .gitattributes
    .github
    .gitignore
    .mailmap
    LICENSE
    Makefile
    README.md
    SourceAutoRecord.sln
    copy.bat
    docs
    format.sh
    genversion.bat
    harness.map
    install.sh
    lib
    livesplit
    src
)

# Strict allowlist for testchambers/TestChamber (pure Python AI toolkit).
# Excludes .claude/settings.local.json, noteworthy_trajectories/, brainstorm/,
# maintenance/, C++ source/libs, and SAR's upstream LICENSE.
TC_INCLUDE_PATHS=(
    py/
    benchmarks/
    pyproject.toml
    uv.lock
    .python-version
    .env.example
    .agents/
    .claude/skills/
)

is_in_list() {
    local needle="$1"
    shift
    local item
    for item in "$@"; do
        if [[ "$item" == "$needle" ]]; then
            return 0
        fi
    done
    return 1
}

clone_source() {
    local dest="$1"
    git clone --quiet --no-hardlinks --branch "$SOURCE_BRANCH" --single-branch "$REPO_ROOT" "$dest"
    git -C "$dest" remote remove origin
}

export_sar() {
    local stage="$TMP_ROOT/sar"
    echo "==> [sar] Cloning '$SOURCE_BRANCH' into $stage"
    clone_source "$stage"

    local filter_args=(--force --invert-paths)
    local p
    for p in "${SAR_EXCLUDE_PATHS[@]}"; do
        filter_args+=(--path "$p")
    done

    echo "==> [sar] Filtering C++-only history via git-filter-repo"
    (cd "$stage" && uvx git-filter-repo "${filter_args[@]}" >/dev/null)

    # Fail-closed check 1: every top-level entry in HEAD must be allowlisted.
    local entry
    while IFS= read -r entry; do
        if ! is_in_list "$entry" "${SAR_ALLOWED_HEAD_TOP[@]}"; then
            echo "ERROR [sar]: unexpected top-level entry in exported HEAD: '$entry'" >&2
            echo "Add it to SAR_EXCLUDE_PATHS or SAR_ALLOWED_HEAD_TOP in maintenance/export_to_org.sh." >&2
            exit 1
        fi
    done < <(git -C "$stage" ls-tree --name-only HEAD)

    # Fail-closed check 2: forbidden directories must not exist anywhere in history.
    local leaked
    leaked="$(git -C "$stage" log --all --name-only --pretty=format: \
        | grep -E '^(brainstorm|maintenance|noteworthy_trajectories|py|benchmarks|\.agents|\.claude)/' \
        | head -n 5 || true)"
    if [[ -n "$leaked" ]]; then
        echo "ERROR [sar]: forbidden paths still present in filtered history:" >&2
        echo "$leaked" >&2
        exit 1
    fi

    local commit_count git_size
    commit_count="$(git -C "$stage" rev-list --count HEAD)"
    git_size="$(du -sh "$stage/.git" | cut -f1)"
    echo "    [sar] Verified clean: $commit_count commits, .git=$git_size"
    echo "    [sar] HEAD: $(git -C "$stage" log -1 --oneline)"
    echo "    [sar] Top-level HEAD entries: $(git -C "$stage" ls-tree --name-only HEAD | tr '\n' ' ')"

    if [[ "$DO_PUSH" -eq 1 ]]; then
        echo "==> [sar] Pushing to $SAR_REMOTE_URL ($TARGET_BRANCH)"
        git -C "$stage" push "$SAR_REMOTE_URL" "HEAD:refs/heads/$TARGET_BRANCH"
    else
        echo "    [sar] Dry-run complete (pass --push to push to $SAR_REMOTE_URL $TARGET_BRANCH)"
    fi
}

export_testchamber() {
    local stage="$TMP_ROOT/testchamber"
    echo "==> [testchamber] Cloning '$SOURCE_BRANCH' into $stage"
    clone_source "$stage"

    local filter_args=(--force)
    local p
    for p in "${TC_INCLUDE_PATHS[@]}"; do
        filter_args+=(--path "$p")
    done

    echo "==> [testchamber] Filtering pure-Python history via git-filter-repo"
    (cd "$stage" && uvx git-filter-repo "${filter_args[@]}" >/dev/null)

    # Fail-closed check: no leaked private or C++ paths anywhere in history.
    local leaked
    leaked="$(git -C "$stage" log --all --name-only --pretty=format: \
        | grep -E '^(brainstorm|maintenance|noteworthy_trajectories|src|lib|docs)/|^\.claude/settings\.local\.json$' \
        | head -n 5 || true)"
    if [[ -n "$leaked" ]]; then
        echo "ERROR [testchamber]: forbidden paths found in filtered history:" >&2
        echo "$leaked" >&2
        exit 1
    fi

    local commit_count git_size
    commit_count="$(git -C "$stage" rev-list --count HEAD)"
    git_size="$(du -sh "$stage/.git" | cut -f1)"
    echo "    [testchamber] Verified clean: $commit_count commits, .git=$git_size"
    echo "    [testchamber] HEAD: $(git -C "$stage" log -1 --oneline)"
    echo "    [testchamber] Top-level HEAD entries: $(git -C "$stage" ls-tree --name-only HEAD | tr '\n' ' ')"

    if [[ "$DO_PUSH" -eq 1 ]]; then
        echo "==> [testchamber] Pushing to $TC_REMOTE_URL ($TARGET_BRANCH)"
        git -C "$stage" push "$TC_REMOTE_URL" "HEAD:refs/heads/$TARGET_BRANCH"
    else
        echo "    [testchamber] Dry-run complete (pass --push to push to $TC_REMOTE_URL $TARGET_BRANCH)"
    fi
}

case "$TARGET" in
    sar)
        export_sar
        ;;
    testchamber)
        export_testchamber
        ;;
    all)
        export_sar
        echo
        export_testchamber
        ;;
esac
