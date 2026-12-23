#!/usr/bin/env bash
#
# Bootstrap the 4-repo `testchambers/` workspace on any machine (idempotent).
#
# Layout created:
#   <target_dir>/
#     ├── SourceAutoRecord/         # personal dev fork (`yeeh` + upstream p2sr/SourceAutoRecord)
#     │                             # (or testchambers/SourceAutoRecord with --org-only)
#     ├── TestChamber/              # testchambers/TestChamber (pure Python AI toolkit)
#     ├── ObservationRoom/          # testchambers/ObservationRoom (Portal 2 human mod)
#     └── testchambers.github.io/   # testchambers/testchambers.github.io (unified site)
#
# Usage:
#   ./maintenance/setup_org.sh [target_dir] [--org-only]
#
# Examples:
#   ./maintenance/setup_org.sh                    # sets up ./testchambers
#   ./maintenance/setup_org.sh ~/dev/testchambers # sets up ~/dev/testchambers
#   ./maintenance/setup_org.sh ~/dev/tc --org-only
set -euo pipefail

TARGET_DIR="./testchambers"
ORG_ONLY=0
TARGET_SET=0

SAR_PERSONAL_URL="${SAR_PERSONAL_URL:-https://github.com/ashutoshbsathe/SourceAutoRecord}"
SAR_ORG_URL="${SAR_ORG_URL:-https://github.com/testchambers/SourceAutoRecord}"
SAR_UPSTREAM_URL="${SAR_UPSTREAM_URL:-https://github.com/p2sr/SourceAutoRecord.git}"
ORG_BASE="${ORG_BASE:-https://github.com/testchambers}"

usage() {
    cat <<'EOF'
Usage: ./maintenance/setup_org.sh [target_dir] [--org-only]

Options:
  target_dir   Directory to populate (default: ./testchambers)
  --org-only   Clone testchambers/SourceAutoRecord instead of personal dev fork (yeeh)
  -h, --help   Show this help
EOF
}

for arg in "$@"; do
    case "$arg" in
        --org-only) ORG_ONLY=1 ;;
        -h|--help) usage; exit 0 ;;
        -*)
            echo "error: unknown flag: $arg" >&2
            usage >&2
            exit 1
            ;;
        *)
            if [[ "$TARGET_SET" -eq 1 ]]; then
                echo "error: unexpected extra argument: $arg" >&2
                usage >&2
                exit 1
            fi
            TARGET_DIR="$arg"
            TARGET_SET=1
            ;;
    esac
done

command -v git >/dev/null 2>&1 || { echo "error: git not found in PATH" >&2; exit 1; }

mkdir -p "$TARGET_DIR"
TARGET_DIR="$(cd "$TARGET_DIR" && pwd)"
echo "==> Setting up testchambers workspace in: $TARGET_DIR"

clone_or_fetch() {
    local name="$1"
    local url="$2"
    local branch="${3:-}"
    local dest="$TARGET_DIR/$name"

    if [[ -d "$dest/.git" ]]; then
        echo "==> [$name] Already exists — fetching origin"
        git -C "$dest" fetch --prune origin || true
    else
        echo "==> [$name] Cloning $url"
        if [[ -n "$branch" ]]; then
            git clone --branch "$branch" "$url" "$dest"
        else
            git clone "$url" "$dest"
        fi
    fi
}

# 1. SourceAutoRecord (+ upstream p2sr/SourceAutoRecord remote)
if [[ "$ORG_ONLY" -eq 1 ]]; then
    clone_or_fetch "SourceAutoRecord" "$SAR_ORG_URL"
else
    clone_or_fetch "SourceAutoRecord" "$SAR_PERSONAL_URL" "yeeh"
fi

if ! git -C "$TARGET_DIR/SourceAutoRecord" remote get-url upstream >/dev/null 2>&1; then
    echo "    [SourceAutoRecord] Adding upstream -> $SAR_UPSTREAM_URL"
    git -C "$TARGET_DIR/SourceAutoRecord" remote add upstream "$SAR_UPSTREAM_URL"
fi

# 2. Peer org consumer repos + unified site
clone_or_fetch "TestChamber" "$ORG_BASE/TestChamber"
clone_or_fetch "ObservationRoom" "$ORG_BASE/ObservationRoom"
clone_or_fetch "testchambers.github.io" "$ORG_BASE/testchambers.github.io"

echo
echo "==> Workspace ready at $TARGET_DIR:"
for repo in SourceAutoRecord TestChamber ObservationRoom testchambers.github.io; do
    branch="$(git -C "$TARGET_DIR/$repo" rev-parse --abbrev-ref HEAD 2>/dev/null || echo 'empty')"
    origin="$(git -C "$TARGET_DIR/$repo" remote get-url origin 2>/dev/null || echo 'none')"
    printf "    %-24s (%s) -> %s\n" "$repo" "$branch" "$origin"
done

echo
echo "Next steps on a fresh machine:"
echo "  1. cd $TARGET_DIR/TestChamber && cp .env.example .env && uv sync"
echo "  2. Edit .env (STEAM_ROOT / STEAM_API_KEY / GEMINI_API_KEY)"
echo "  3. cd $TARGET_DIR/SourceAutoRecord && ./install.sh  (to build/install sar.so)"
