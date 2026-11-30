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

NEXUS_LINK="$HOME/.local/bin/nexus"

SSH_RUNTIME_DIR="$HOME/.ssh/nexus"

APPLICATIONS_DIR="$HOME/.local/share/applications"
DESKTOP_FILE="$APPLICATIONS_DIR/nexus.desktop"


# ==============================================================================
# Header
# ==============================================================================

echo "=== Nexus uninstall ==="
echo


# ==============================================================================
# Disconnect Nexus tunnels
# ==============================================================================

if [[ -x "$NEXUS_TARGET" ]]; then

    echo "Disconnecting Nexus-managed tunnels..."

    "$NEXUS_TARGET" \
        disconnect-all \
        || true

    echo
fi


# ==============================================================================
# Remove Cinnamon / desktop application
# ==============================================================================

if [[ -f "$DESKTOP_FILE" ]]; then

    if grep -qx \
        'X-Nexus-Managed=true' \
        "$DESKTOP_FILE"
    then

        echo "Removing Cinnamon application:"
        echo "  $DESKTOP_FILE"

        rm -- "$DESKTOP_FILE"

    else

        echo "WARNING: Not removing unrelated desktop file:"
        echo "  $DESKTOP_FILE"
    fi

else

    echo "Cinnamon application already absent."
fi


if command -v update-desktop-database >/dev/null 2>&1; then

    update-desktop-database \
        "$APPLICATIONS_DIR" \
        >/dev/null 2>&1 \
        || true
fi


echo


# ==============================================================================
# Remove ~/.local/bin/nexus
# ==============================================================================

if [[ -L "$NEXUS_LINK" ]]; then

    CURRENT_TARGET="$(
        readlink -f "$NEXUS_LINK" || true
    )"

    EXPECTED_TARGET="$(
        readlink -f "$NEXUS_TARGET" || true
    )"

    if [[ "$CURRENT_TARGET" == "$EXPECTED_TARGET" ]]; then

        echo "Removing Nexus command link:"
        echo "  $NEXUS_LINK"

        unlink "$NEXUS_LINK"

    else

        echo "WARNING: Not removing unrelated symlink:"
        echo "  $NEXUS_LINK -> $CURRENT_TARGET"
    fi


elif [[ -e "$NEXUS_LINK" ]]; then

    echo "WARNING: Not removing:"
    echo "  $NEXUS_LINK"
    echo
    echo "It exists but is not a symlink."


else

    echo "Nexus command link already absent."
fi


echo


# ==============================================================================
# Remove Python venv
# ==============================================================================

if [[ -d "$VENV_DIR" ]]; then

    echo "Removing Nexus TUI venv:"
    echo "  $VENV_DIR"

    rm -rf -- "$VENV_DIR"

else

    echo "Nexus venv already absent."
fi


echo


# ==============================================================================
# Remove empty SSH runtime directory
# ==============================================================================

if [[ -d "$SSH_RUNTIME_DIR" ]]; then

    if rmdir "$SSH_RUNTIME_DIR" 2>/dev/null; then

        echo "Removed empty SSH runtime directory:"
        echo "  $SSH_RUNTIME_DIR"

    else

        echo "SSH runtime directory not empty; leaving it untouched:"
        echo "  $SSH_RUNTIME_DIR"
    fi
fi


# ==============================================================================
# Done
# ==============================================================================

echo
echo "=== Nexus uninstalled ==="
echo

echo "Source tree left untouched:"
echo "  $APP_DIR"
echo

echo "Git repository left untouched."
