#!/usr/bin/env bash
set -euo pipefail


# ==============================================================================
# Paths
# ==============================================================================

APP_DIR="$(
    cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
    pwd
)"

VENV_DIR="$APP_DIR/.venv"

NEXUS_TARGET="$APP_DIR/nexus"

BIN_DIR="$HOME/.local/bin"
NEXUS_LINK="$BIN_DIR/nexus"

SSH_RUNTIME_DIR="$HOME/.ssh/nexus"

APPLICATIONS_DIR="$HOME/.local/share/applications"
DESKTOP_FILE="$APPLICATIONS_DIR/nexus.desktop"


# ==============================================================================
# Header
# ==============================================================================

echo "=== Nexus install ==="
echo
echo "App:  $APP_DIR"
echo "Venv: $VENV_DIR"
echo


# ==============================================================================
# Validate source tree
# ==============================================================================

if [[ ! -f "$NEXUS_TARGET" ]]; then

    echo "ERROR: Nexus launcher not found:"
    echo "  $NEXUS_TARGET"

    exit 1
fi


if [[ ! -f "$APP_DIR/nexus_core.py" ]]; then

    echo "ERROR: nexus_core.py not found:"
    echo "  $APP_DIR/nexus_core.py"

    exit 1
fi


if [[ ! -f "$APP_DIR/nexus_tui.py" ]]; then

    echo "ERROR: nexus_tui.py not found:"
    echo "  $APP_DIR/nexus_tui.py"

    exit 1
fi


if [[ ! -f "$APP_DIR/nexus_gui.py" ]]; then

    echo "ERROR: nexus_gui.py not found:"
    echo "  $APP_DIR/nexus_gui.py"

    exit 1
fi


# ==============================================================================
# System dependencies
# ==============================================================================

if ! command -v python3 >/dev/null 2>&1; then

    echo "ERROR: python3 not found."

    exit 1
fi


if ! command -v yad >/dev/null 2>&1; then

    echo "ERROR: yad not found."
    echo
    echo "Install it with:"
    echo
    echo "  sudo apt install yad"
    echo

    exit 1
fi


# ==============================================================================
# Executable flags
# ==============================================================================

chmod +x \
    "$APP_DIR/nexus" \
    "$APP_DIR/nexus_tui.py" \
    "$APP_DIR/nexus_gui.py"


# ==============================================================================
# Decide whether the venv needs rebuilding
# ==============================================================================

REBUILD_VENV=0


if [[ -d "$VENV_DIR" ]]; then

    if [[ ! -x "$VENV_DIR/bin/python" ]]; then

        echo "Broken Python venv detected."
        REBUILD_VENV=1

    elif "$VENV_DIR/bin/python" \
        -c 'import PySide6' \
        >/dev/null 2>&1
    then

        echo "Old PySide6 Nexus venv detected."
        echo "Rebuilding lightweight Textual-only venv."

        REBUILD_VENV=1
    fi
fi


if [[ "$REBUILD_VENV" -eq 1 ]]; then

    echo
    echo "Removing old venv:"
    echo "  $VENV_DIR"

    rm -rf -- "$VENV_DIR"
fi


# ==============================================================================
# Create lightweight TUI venv
# ==============================================================================

if [[ ! -d "$VENV_DIR" ]]; then

    echo
    echo "Creating Python venv..."

    if ! python3 -m venv "$VENV_DIR"; then

        echo
        echo "ERROR: Unable to create Python venv."
        echo
        echo "On Debian/LMDE you may need:"
        echo
        echo "  sudo apt install python3-venv"
        echo

        exit 1
    fi
fi


# ==============================================================================
# Textual dependency
# ==============================================================================

if "$VENV_DIR/bin/python" \
    -c 'import textual' \
    >/dev/null 2>&1
then

    echo "Textual already installed."

else

    echo
    echo "Installing Textual..."

    "$VENV_DIR/bin/python" \
        -m pip \
        install \
        --disable-pip-version-check \
        textual
fi


# ==============================================================================
# SSH control socket runtime directory
# ==============================================================================

mkdir -p "$SSH_RUNTIME_DIR"

chmod 700 "$SSH_RUNTIME_DIR"


# ==============================================================================
# ~/.local/bin/nexus
# ==============================================================================

mkdir -p "$BIN_DIR"


EXPECTED_REAL="$(
    readlink -f "$NEXUS_TARGET"
)"


if [[ -L "$NEXUS_LINK" ]]; then

    CURRENT_TARGET="$(
        readlink -f "$NEXUS_LINK" || true
    )"

    if [[ "$CURRENT_TARGET" == "$EXPECTED_REAL" ]]; then

        echo "Nexus command link already correct."

    else

        echo "Replacing Nexus symlink:"
        echo "  $NEXUS_LINK"
        echo "  old -> $CURRENT_TARGET"
        echo "  new -> $EXPECTED_REAL"

        unlink "$NEXUS_LINK"

        ln -s \
            "$NEXUS_TARGET" \
            "$NEXUS_LINK"
    fi


elif [[ -e "$NEXUS_LINK" ]]; then

    echo
    echo "ERROR: Path exists and is not a symlink:"
    echo "  $NEXUS_LINK"
    echo
    echo "Refusing to overwrite it."

    exit 1


else

    echo "Creating Nexus command link:"
    echo "  $NEXUS_LINK -> $NEXUS_TARGET"

    ln -s \
        "$NEXUS_TARGET" \
        "$NEXUS_LINK"
fi


# ==============================================================================
# Cinnamon / desktop application
# ==============================================================================

mkdir -p "$APPLICATIONS_DIR"


# Do not overwrite an unrelated nexus.desktop.
if [[ -f "$DESKTOP_FILE" ]]; then

    if ! grep -qx \
        'X-Nexus-Managed=true' \
        "$DESKTOP_FILE"
    then

        echo
        echo "ERROR: Existing desktop file is not Nexus-managed:"
        echo "  $DESKTOP_FILE"
        echo
        echo "Refusing to overwrite it."

        exit 1
    fi
fi


echo "Creating Cinnamon application:"
echo "  $DESKTOP_FILE"


cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=Nexus
GenericName=SSH Tunnel Manager
Comment=Manage Nexus SSH tunnels
Exec=$NEXUS_TARGET gui
TryExec=$NEXUS_TARGET
Icon=network-vpn
Terminal=false
Categories=Network;Utility;
Keywords=SSH;Tunnel;Forward;VPN;
StartupNotify=true
X-Nexus-Managed=true
EOF


chmod 644 "$DESKTOP_FILE"


# Refresh Freedesktop application cache when available.
if command -v update-desktop-database >/dev/null 2>&1; then

    update-desktop-database \
        "$APPLICATIONS_DIR" \
        >/dev/null 2>&1 \
        || true
fi


# ==============================================================================
# Verify
# ==============================================================================

echo
echo "=== Verify ==="
echo


"$NEXUS_TARGET" --help >/dev/null


echo "Launcher:"
echo "  $NEXUS_LINK"
echo

echo "Desktop application:"
echo "  $DESKTOP_FILE"
echo

echo "YAD:"
echo "  $(command -v yad)"
echo

echo "TUI venv size:"
du -sh "$VENV_DIR" | sed 's/^/  /'

echo
echo "Available commands:"
echo
echo "  nexus list"
echo "  nexus show <name>"
echo "  nexus status <name>"
echo "  nexus connect <name>"
echo "  nexus disconnect <name>"
echo "  nexus disconnect-all"
echo "  nexus tui"
echo "  nexus gui"

echo
echo "=== Nexus installed ==="
