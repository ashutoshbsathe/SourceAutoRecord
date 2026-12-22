#!/usr/bin/bash
#
# Build SAR (sar.so) and install it into the Portal 2 game folder.
#
# Reads STEAM_ROOT from .env (if present), else the environment, else falls
# back to ~/.steam/root. Installs:
#   $STEAM_ROOT/steamapps/common/Portal 2/portal2/sar.so
#   $STEAM_ROOT/steamapps/common/Portal 2/portal2/addons/sar.vdf
#
# Portal 2 build 10256+ removed `plugin_load` and auto-loads plugins via
# `portal2/addons/sar.vdf` (using SAR's DeferLoad()).
#
# Pass --with-autoexec (-a) to ALSO install the harness autoexec.cfg
# (src/Features/Harness/autoexec.cfg) into the game's portal2/cfg/ folder.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# --- args ---------------------------------------------------------------
WITH_AUTOEXEC=0
for arg in "$@"; do
    case "$arg" in
        -a|--with-autoexec) WITH_AUTOEXEC=1 ;;
        -h|--help)
            echo "Usage: $0 [--with-autoexec]"
            echo "  -a, --with-autoexec   also install src/Features/Harness/autoexec.cfg"
            echo "                        into <Portal 2>/portal2/cfg/ (NOT default)"
            exit 0
            ;;
        *)
            echo "error: unknown argument: $arg" >&2
            echo "Usage: $0 [--with-autoexec]" >&2
            exit 1
            ;;
    esac
done

# Source .env for STEAM_ROOT (and friends) if present.
if [ -f .env ]; then
    set -a
    . ./.env
    set +a
fi

STEAM_ROOT="${STEAM_ROOT:-$HOME/.steam/root}"
PORTAL2_DIR="$STEAM_ROOT/steamapps/common/Portal 2"
SAR_SO_LOCATION="$PORTAL2_DIR/portal2/"
ADDONS_LOCATION="$PORTAL2_DIR/portal2/addons/"
SAR_VDF_SRC="$SCRIPT_DIR/docs/web/sar.vdf"
AUTOEXEC_CFG_LOCATION="$PORTAL2_DIR/portal2/cfg/"
AUTOEXEC_SRC="$SCRIPT_DIR/src/Features/Harness/autoexec.cfg"

if [ ! -d "$PORTAL2_DIR" ]; then
    echo "error: Portal 2 directory not found:" >&2
    echo "  $PORTAL2_DIR" >&2
    echo "Set STEAM_ROOT in .env (see .env.example) to point at your Steam root." >&2
    exit 1
fi

echo "==> Building sar.so (RELEASE_BUILD=1)"
RELEASE_BUILD=1 make -j"$(nproc --all)"

echo "==> Installing sar.so -> $SAR_SO_LOCATION"
cp sar.so "$SAR_SO_LOCATION"

echo "==> Installing sar.vdf -> $ADDONS_LOCATION"
mkdir -p "$ADDONS_LOCATION"
cp "$SAR_VDF_SRC" "$ADDONS_LOCATION/sar.vdf"

if [ -f "$PORTAL2_DIR/sar.so" ]; then
    echo "warning: stale $PORTAL2_DIR/sar.so exists and may shadow portal2/sar.so; consider removing it." >&2
fi

if [ "$WITH_AUTOEXEC" -eq 1 ]; then
    if [ ! -f "$AUTOEXEC_SRC" ]; then
        echo "error: autoexec.cfg not found at $AUTOEXEC_SRC" >&2
        exit 1
    fi
    echo "==> Installing autoexec.cfg -> $AUTOEXEC_CFG_LOCATION"
    mkdir -p "$AUTOEXEC_CFG_LOCATION"
    cp "$AUTOEXEC_SRC" "$AUTOEXEC_CFG_LOCATION"
fi

echo
if [ "$WITH_AUTOEXEC" -eq 1 ]; then
    echo "Installed sar.so + addons/sar.vdf + autoexec.cfg. Portal 2 will auto-load SAR on launch."
else
    echo "Installed sar.so + addons/sar.vdf. Portal 2 will auto-load SAR on launch."
    echo "(Re-run with --with-autoexec to also install the harness autoexec.cfg.)"
fi
