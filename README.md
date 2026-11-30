# Nexus

Lightweight SSH tunnel manager for OpenSSH.

Nexus manages explicitly defined `nexus-*` hosts from `~/.ssh/config` and provides three interfaces over the same core:

- CLI
- terminal UI
- GTK3 GUI

The SSH configuration remains the single source of truth. Nexus does not maintain a separate tunnel database, daemon, service, or background connection manager.

---

## Design

Each managed tunnel is a dedicated OpenSSH host entry:

```sshconfig
Host nexus-example
    HostName 192.0.2.10
    User user
    IdentityFile ~/.ssh/example-key
    IdentitiesOnly yes
    LocalForward 127.0.0.1:8080 127.0.0.1:8080   # Example service
```

Shared Nexus defaults can be defined with:

```sshconfig
Host nexus-*
    SessionType none
    ExitOnForwardFailure yes
    ControlMaster yes
    ControlPath ~/.ssh/nexus/%n.sock
    ControlPersist no
```

Nexus uses the OpenSSH control socket as runtime truth:

```text
control socket absent            -> DOWN
control socket + live master     -> UP
control socket + dead master     -> STALE
```

Each `nexus-*` entry represents one independent SSH transport and lifecycle.

Multiple `LocalForward` entries under one tunnel are carried as separate SSH channels over that single transport.

---

## Features

* Reads tunnel definitions directly from `~/.ssh/config`
* Supports multiple `LocalForward` entries per tunnel
* Uses inline comments as human-readable forward labels
* Detects `UP`, `DOWN`, and `STALE` tunnel states
* Safe stale control socket cleanup
* Local port preflight before connecting
* Safe immediate `Disconnect -> Connect`
* `Disconnect All`
* ProxyJump support
* SSH server reachability snapshot
* CLI, TUI and native GTK3 GUI
* No daemon
* No systemd service
* No automatic reconnect
* Closing the GUI/TUI does not disconnect tunnels

---

## Server reachability

Nexus distinguishes two independent states:

```text
Tunnel   Server
DOWN     ONLINE
UP       ONLINE
DOWN     OFFLINE
STALE    ONLINE
```

`Tunnel` describes the Nexus SSH forwarding session.

`Server` describes whether an SSH service was reachable during the last reachability snapshot.

A snapshot is performed:

* once when the TUI or GUI starts
* again only when the user explicitly requests `Refresh`

Nexus does not continuously poll servers in the background.

### Direct hosts

For directly reachable hosts Nexus performs a TCP connection to the configured SSH port and reads the SSH protocol banner:

```text
TCP connect
    ->
SSH-2.0-OpenSSH...
    ->
ONLINE
```

No SSH authentication is attempted.

### ProxyJump hosts

For targets behind a jump host, Nexus connects to the configured jump host and uses OpenSSH `-W` forwarding to reach the target SSH port.

The target itself is only checked for an SSH banner.

This keeps reachability checks lightweight and avoids unnecessary authentication attempts against target servers.

A tunnel that is already `UP` is automatically considered `ONLINE`.

---

## Interfaces

### CLI

List tunnels:

```bash
nexus list
```

Show details:

```bash
nexus show <name>
```

Check runtime state:

```bash
nexus status <name>
```

Connect:

```bash
nexus connect <name>
```

Disconnect:

```bash
nexus disconnect <name>
```

Disconnect all Nexus tunnels:

```bash
nexus disconnect-all
```

The `nexus-` prefix is optional:

```bash
nexus connect dev-web
```

and:

```bash
nexus connect nexus-dev-web
```

are equivalent.

---

## TUI

Start:

```bash
nexus tui
```

Controls:

```text
Up / Down    Navigate
Enter        Connect / Disconnect / Reconnect
i            Connection info / Back
r            Refresh server reachability snapshot
q            Quit
```

The TUI periodically refreshes only the cheap local tunnel state.

It does not periodically probe remote servers.

Quitting the TUI leaves active tunnels running.

---

## GUI

Start:

```bash
nexus gui
```

The GUI uses GTK3 through PyGObject and runs as a persistent native application.

The main layout consists of:

```text
Connections                  Connection details
-------------------------    -------------------------
Tunnel state                 SSH target
Server snapshot              ProxyJump
Forward summary              Control socket
                             Full forwards
```

SSH operations run outside the GTK main thread, so Connect, Disconnect and Refresh do not freeze the interface.

Closing the GUI does not disconnect active tunnels.

---

## Installation

Clone or copy Nexus to the desired directory and run:

```bash
./install.sh
```

The installer:

* validates the source tree
* checks system Python
* checks for `yad`
* creates a Python virtual environment for the TUI
* installs Textual into the TUI venv
* creates `~/.ssh/nexus`
* creates `~/.local/bin/nexus`
* creates a desktop application entry for Cinnamon / other Freedesktop environments

### System dependencies

Nexus requires Python 3 and the OpenSSH client. The TUI uses a Python virtual environment, the GUI uses GTK3 and PyGObject, and the installer requires `yad`.

On Debian / LMDE:

```bash
sudo apt install openssh-client python3-gi gir1.2-gtk-3.0 python3-venv yad
```

The TUI dependency `textual` is installed automatically into:

```text
.venv/
```

No PySide6 or Qt runtime is required.

---

## Uninstall

```bash
./uninstall.sh
```

The uninstaller:

* disconnects Nexus-managed tunnels
* removes the desktop launcher
* removes `~/.local/bin/nexus`
* removes the project `.venv`
* removes the Nexus SSH runtime directory if empty

The source tree and Git repository are left untouched.

---

## SSH configuration example

Add the Nexus host blocks to `~/.ssh/config`. Replace the example addresses, users, and key paths with your own settings.

```sshconfig
Host jump-host
    HostName 192.0.2.30
    User user
    IdentityFile ~/.ssh/example-key
    IdentitiesOnly yes


Host nexus-admin
    HostName 192.0.2.11
    User user
    IdentityFile ~/.ssh/example-key
    IdentitiesOnly yes
    Port 22

    LocalForward 127.0.0.1:8080 127.0.0.1:80       # Admin dashboard
    LocalForward 127.0.0.1:9090 127.0.0.1:9090     # Metrics dashboard


Host nexus-internal-web
    HostName 192.0.2.12
    ProxyJump jump-host
    User user
    IdentityFile ~/.ssh/example-key
    IdentitiesOnly yes

    LocalForward 127.0.0.1:3000 127.0.0.1:3000


Host nexus-dev-web
    HostName 192.0.2.20
    User user
    IdentityFile ~/.ssh/example-key
    IdentitiesOnly yes

    LocalForward 127.0.0.1:55000 127.0.0.1:4096   # Development web app


Host nexus-*
    SessionType none
    ExitOnForwardFailure yes

    ControlMaster yes
    ControlPath ~/.ssh/nexus/%n.sock
    ControlPersist no
```

---

## Forward labels

Nexus reads comments following `LocalForward` directives:

```sshconfig
LocalForward 127.0.0.1:55000 127.0.0.1:4096   # Development web app
```

The forward appears as `55000 → 4096` in the overview. Open the tunnel details or run `nexus show dev-web` to see the endpoint addresses and the label.

The technical forwarding configuration always comes from OpenSSH configuration resolution.

---

## Runtime safety

Read-only operations must never create a connection.

Commands such as:

```bash
nexus list
nexus status <name>
nexus show <name>
```

do not start SSH tunnels.

Control operations are performed only when the configured Nexus control socket already exists.

Before connecting, Nexus checks whether all local forwarding ports are available.

After disconnecting, Nexus waits until:

1. the OpenSSH control master is gone
2. all local forwarding ports are bindable again

before reporting the tunnel as fully disconnected.

This allows a reliable immediate:

```text
Disconnect
Connect
```

cycle.

---

## Project structure

```text
nexus/
├── nexus
├── nexus_core.py
├── nexus_tui.py
├── nexus_gui.py
├── install.sh
├── uninstall.sh
├── README.md
└── .gitignore
```

### `nexus_core.py`

Shared implementation for:

* SSH config discovery
* tunnel state
* control socket handling
* connect / disconnect
* forwarding preflight
* server reachability

### `nexus`

CLI and frontend launcher.

### `nexus_tui.py`

Textual terminal interface.

### `nexus_gui.py`

GTK3 / PyGObject desktop interface.

---

## Philosophy

Nexus deliberately stays small.

It is not:

* an SSH daemon
* a VPN manager
* a monitoring system
* an automatic reconnect service
* a replacement for `~/.ssh/config`

OpenSSH remains responsible for SSH.

Nexus provides a thin management layer around explicitly configured forwarding connections.
