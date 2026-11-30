#!/usr/bin/env python3

import os
import select
import shlex
import socket
import subprocess
import tempfile
import time

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path


SSH_CONFIG = Path.home() / ".ssh" / "config"
NEXUS_SOCKET_DIR = Path.home() / ".ssh" / "nexus"

CONTROL_TIMEOUT = 2.0
CONNECT_CHECK_TIMEOUT = 3.0
CONNECT_CHECK_INTERVAL = 0.10

SERVER_ONLINE = "ONLINE"
SERVER_OFFLINE = "OFFLINE"
SERVER_UNKNOWN = "UNKNOWN"


# ==============================================================================
# Models
# ==============================================================================

@dataclass
class Forward:
    local: str
    remote: str
    label: str | None = None


@dataclass
class Tunnel:
    alias: str
    hostname: str
    user: str
    port: int
    forwards: list[Forward] = field(default_factory=list)
    control_path: Path | None = None
    proxyjump: str | None = None


@dataclass
class OperationResult:
    ok: bool
    message: str
    details: list[str] = field(default_factory=list)
    code: int = 0


# ==============================================================================
# Names
# ==============================================================================

def canonical_alias(
    name: str,
) -> str:

    if name.startswith("nexus-"):
        return name

    return f"nexus-{name}"


def short_name(
    alias: str,
) -> str:

    return alias.removeprefix(
        "nexus-"
    )


def display_name(
    alias: str,
) -> str:

    return (
        short_name(alias)
        .replace("-", " ")
        .title()
    )


# ==============================================================================
# Process helper
# ==============================================================================

def run(
    command: list[str],
    timeout: float | None = None,
    capture_output: bool = True,
) -> subprocess.CompletedProcess:

    return subprocess.run(
        command,
        text=True,
        stdout=(
            subprocess.PIPE
            if capture_output
            else None
        ),
        stderr=(
            subprocess.PIPE
            if capture_output
            else None
        ),
        timeout=timeout,
        check=False,
    )


# ==============================================================================
# SSH config discovery
# ==============================================================================

def get_nexus_aliases() -> list[str]:

    if not SSH_CONFIG.exists():
        return []

    aliases: list[str] = []
    seen: set[str] = set()

    glob_chars = set(
        "*?![]"
    )

    with SSH_CONFIG.open(
        "r",
        encoding="utf-8",
        errors="replace",
    ) as handle:

        for raw_line in handle:

            line = raw_line.strip()

            if not line:
                continue

            if line.startswith("#"):
                continue

            parts = line.split()

            if not parts:
                continue

            if parts[0].lower() != "host":
                continue

            for alias in parts[1:]:

                if not alias.startswith(
                    "nexus-"
                ):
                    continue

                if any(
                    char in alias
                    for char in glob_chars
                ):
                    continue

                if alias in seen:
                    continue

                seen.add(
                    alias
                )

                aliases.append(
                    alias
                )

    return aliases


def get_forward_labels(
    alias: str,
) -> list[str | None]:

    if not SSH_CONFIG.exists():
        return []

    labels: list[str | None] = []

    active = False

    with SSH_CONFIG.open(
        "r",
        encoding="utf-8",
        errors="replace",
    ) as handle:

        for raw_line in handle:

            stripped = (
                raw_line.strip()
            )

            if not stripped:
                continue

            if stripped.startswith("#"):
                continue

            lower = stripped.lower()

            if lower.startswith(
                "host "
            ):

                parts = (
                    stripped.split()
                )

                active = (
                    alias in parts[1:]
                )

                continue

            if not active:
                continue

            (
                content,
                separator,
                comment,
            ) = raw_line.partition("#")

            content = (
                content.strip()
            )

            if not content:
                continue

            parts = content.split(
                None,
                1,
            )

            if not parts:
                continue

            if (
                parts[0].lower()
                != "localforward"
            ):
                continue

            label = (
                comment.strip()
                if separator
                else ""
            )

            labels.append(
                label or None
            )

    return labels


# ==============================================================================
# ssh -G
# ==============================================================================

def ssh_g(
    alias: str,
) -> dict[str, list[str]]:

    result = run(
        [
            "ssh",
            "-G",
            alias,
        ],
        timeout=CONTROL_TIMEOUT,
    )

    if result.returncode != 0:

        message = (
            result.stderr.strip()
            if result.stderr
            else "ssh -G failed"
        )

        raise RuntimeError(
            f"{alias}: {message}"
        )

    config: dict[
        str,
        list[str],
    ] = {}

    for line in result.stdout.splitlines():

        line = line.strip()

        if not line:
            continue

        parts = line.split(
            None,
            1,
        )

        if len(parts) != 2:
            continue

        key = (
            parts[0].lower()
        )

        value = (
            parts[1].strip()
        )

        config.setdefault(
            key,
            [],
        ).append(
            value
        )

    return config


# ==============================================================================
# ControlPath
# ==============================================================================

def expand_control_path(
    value: str,
    alias: str,
    hostname: str,
    user: str,
    port: int,
) -> Path | None:

    if not value:
        return None

    if value.lower() == "none":
        return None

    value = (
        value
        .replace("%n", alias)
        .replace("%h", hostname)
        .replace("%r", user)
        .replace("%p", str(port))
    )

    value = (
        os.path.expandvars(
            value
        )
    )

    value = (
        os.path.expanduser(
            value
        )
    )

    return Path(
        value
    )


# ==============================================================================
# Tunnel loading
# ==============================================================================

def load_tunnel(
    alias: str,
) -> Tunnel:

    alias = canonical_alias(
        alias
    )

    config = ssh_g(
        alias
    )

    hostname = config.get(
        "hostname",
        [alias],
    )[0]

    user = config.get(
        "user",
        [
            os.environ.get(
                "USER",
                "",
            )
        ],
    )[0]

    try:

        port = int(
            config.get(
                "port",
                ["22"],
            )[0]
        )

    except ValueError:

        port = 22

    control_value = config.get(
        "controlpath",
        [""],
    )[0]

    control_path = (
        expand_control_path(
            control_value,
            alias,
            hostname,
            user,
            port,
        )
    )

    proxyjump_value = config.get(
        "proxyjump",
        ["none"],
    )[0]

    proxyjump = (
        None
        if proxyjump_value.lower()
        == "none"
        else proxyjump_value
    )

    labels = get_forward_labels(
        alias
    )

    forwards: list[
        Forward
    ] = []

    for index, value in enumerate(
        config.get(
            "localforward",
            [],
        )
    ):

        try:

            parts = shlex.split(
                value
            )

        except ValueError:

            parts = (
                value.split()
            )

        if len(parts) < 2:
            continue

        local = parts[0]
        remote = parts[1]

        label = (
            labels[index]
            if index < len(labels)
            else None
        )

        forwards.append(
            Forward(
                local=local,
                remote=remote,
                label=label,
            )
        )

    return Tunnel(
        alias=alias,
        hostname=hostname,
        user=user,
        port=port,
        forwards=forwards,
        control_path=control_path,
        proxyjump=proxyjump,
    )


def load_all_tunnels() -> list[Tunnel]:

    return [
        load_tunnel(
            alias
        )
        for alias
        in get_nexus_aliases()
    ]


# ==============================================================================
# Endpoint formatting
# ==============================================================================

def clean_endpoint(
    endpoint: str,
) -> str:

    endpoint = (
        endpoint.strip()
    )

    if endpoint.startswith("["):

        closing = (
            endpoint.find(
                "]:"
            )
        )

        if closing != -1:

            host = (
                endpoint[1:closing]
            )

            port = (
                endpoint[
                    closing + 2:
                ]
            )

            return (
                f"{host}:{port}"
            )

    return endpoint


def format_forward(
    forward: Forward,
) -> str:

    text = (
        f"{clean_endpoint(forward.local)}"
        f" → "
        f"{clean_endpoint(forward.remote)}"
    )

    if forward.label:

        text += (
            f" ({forward.label})"
        )

    return text


def format_forward_ports(forward: Forward) -> str:
    def port_or_socket(endpoint: str) -> str:
        if "/" not in endpoint:
            tcp_endpoint = parse_tcp_endpoint(endpoint)
            if tcp_endpoint is not None:
                return str(tcp_endpoint[1])
            if endpoint.isascii() and endpoint.isdecimal():
                return endpoint
        return "socket"

    return f"{port_or_socket(forward.local)} → {port_or_socket(forward.remote)}"


# ==============================================================================
# Control socket safety
# ==============================================================================

def control_path_is_safe(
    path: Path | None,
) -> bool:

    if path is None:
        return False

    try:

        base = (
            NEXUS_SOCKET_DIR.resolve(
                strict=False
            )
        )

        target = (
            path.resolve(
                strict=False
            )
        )

        return (
            os.path.commonpath(
                [
                    str(base),
                    str(target),
                ]
            )
            == str(base)
        )

    except (
        ValueError,
        OSError,
    ):

        return False


def control_socket_exists(
    tunnel: Tunnel,
) -> bool:

    path = (
        tunnel.control_path
    )

    if path is None:
        return False

    if not control_path_is_safe(
        path
    ):
        return False

    return path.exists()


# ==============================================================================
# OpenSSH control commands
# ==============================================================================

def control_command(
    tunnel: Tunnel,
    operation: str,
) -> subprocess.CompletedProcess | None:

    path = (
        tunnel.control_path
    )

    if path is None:
        return None

    if not control_path_is_safe(
        path
    ):
        return None

    # Read-only / control operations must NEVER
    # create a new SSH connection.
    if not path.exists():
        return None

    try:

        return run(
            [
                "ssh",

                "-S",
                str(path),

                "-o",
                "ControlMaster=no",

                "-o",
                "ClearAllForwardings=yes",

                "-o",
                "BatchMode=yes",

                "-O",
                operation,

                tunnel.alias,
            ],
            timeout=CONTROL_TIMEOUT,
        )

    except subprocess.TimeoutExpired:

        return None


def master_is_alive(
    tunnel: Tunnel,
) -> bool:

    result = control_command(
        tunnel,
        "check",
    )

    return (
        result is not None
        and result.returncode == 0
    )


# ==============================================================================
# Runtime state
# ==============================================================================

def runtime_state(
    tunnel: Tunnel,
) -> str:

    if not control_socket_exists(
        tunnel
    ):

        return "DOWN"

    if master_is_alive(
        tunnel
    ):

        return "UP"

    return "STALE"


def remove_stale_control_socket(
    tunnel: Tunnel,
) -> bool:

    path = (
        tunnel.control_path
    )

    if path is None:
        return False

    if not control_path_is_safe(
        path
    ):
        return False

    if not path.exists():
        return False

    if master_is_alive(
        tunnel
    ):
        return False

    try:

        path.unlink()
        return True

    except OSError:

        return False


# ==============================================================================
# Local forwarding preflight
# ==============================================================================

def parse_tcp_endpoint(
    endpoint: str,
) -> tuple[str, int] | None:

    endpoint = clean_endpoint(
        endpoint
    )

    if ":" not in endpoint:
        return None

    (
        host,
        port_text,
    ) = endpoint.rsplit(
        ":",
        1,
    )

    try:

        port = int(
            port_text
        )

    except ValueError:

        return None

    return (
        host,
        port,
    )


def local_endpoint_available(
    endpoint: str,
) -> tuple[bool, str | None]:

    parsed = parse_tcp_endpoint(
        endpoint
    )

    if parsed is None:

        return (
            False,
            "unsupported local endpoint",
        )

    host, port = parsed

    bind_host = (
        None
        if host in {
            "",
            "*",
        }
        else host
    )

    try:

        addresses = socket.getaddrinfo(
            bind_host,
            port,
            family=socket.AF_UNSPEC,
            type=socket.SOCK_STREAM,
            proto=0,
            flags=socket.AI_PASSIVE,
        )

    except OSError as exc:

        return (
            False,
            str(exc),
        )

    last_error: OSError | None = None

    for (
        family,
        socktype,
        proto,
        _canonname,
        sockaddr,
    ) in addresses:

        sock = socket.socket(
            family,
            socktype,
            proto,
        )

        try:

            # Makes immediate Disconnect -> Connect reliable
            # when old TCP state is still being cleaned up.
            #
            # This does not let Nexus steal a port that
            # already has an active listener.
            sock.setsockopt(
                socket.SOL_SOCKET,
                socket.SO_REUSEADDR,
                1,
            )

            sock.bind(
                sockaddr
            )

            return (
                True,
                None,
            )

        except OSError as exc:

            last_error = exc

        finally:

            sock.close()

    return (
        False,
        (
            str(last_error)
            if last_error
            else "address unavailable"
        ),
    )


def local_forwards_available(
    tunnel: Tunnel,
) -> bool:

    for forward in tunnel.forwards:

        (
            available,
            _error,
        ) = local_endpoint_available(
            forward.local
        )

        if not available:
            return False

    return True


def preflight_local_forwards(
    tunnel: Tunnel,
) -> OperationResult:

    problems: list[str] = []

    for forward in tunnel.forwards:

        (
            available,
            error,
        ) = local_endpoint_available(
            forward.local
        )

        if available:
            continue

        problems.append(
            f"{clean_endpoint(forward.local)}: "
            f"{error or 'unavailable'}"
        )

    if problems:

        return OperationResult(
            ok=False,
            message="Local port unavailable",
            details=problems,
            code=1,
        )

    return OperationResult(
        ok=True,
        message="Local ports available",
        code=0,
    )


# ==============================================================================
# Connect
# ==============================================================================

def connect_tunnel(
    tunnel: Tunnel,
    interactive: bool = True,
) -> OperationResult:

    state = runtime_state(
        tunnel
    )

    if state == "UP":

        return OperationResult(
            ok=True,
            message="ALREADY CONNECTED",
            details=[
                format_forward(
                    forward
                )
                for forward
                in tunnel.forwards
            ],
            code=0,
        )

    if state == "STALE":

        if not remove_stale_control_socket(
            tunnel
        ):

            return OperationResult(
                ok=False,
                message=(
                    "Could not remove stale "
                    "control socket"
                ),
                code=1,
            )

    preflight = (
        preflight_local_forwards(
            tunnel
        )
    )

    if not preflight.ok:
        return preflight

    NEXUS_SOCKET_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    try:

        NEXUS_SOCKET_DIR.chmod(
            0o700
        )

    except OSError:
        pass

    command = [
        "ssh",
    ]

    if not interactive:

        command.extend(
            [
                "-o",
                "BatchMode=yes",
            ]
        )

    command.extend(
        [
            "-fN",
            tunnel.alias,
        ]
    )

    stderr_text = ""

    try:

        if interactive:

            # CLI mode.
            #
            # Leave stdin/stdout/stderr attached so OpenSSH
            # may ask for a passphrase / confirmation.
            result = run(
                command,
                capture_output=False,
            )

        else:

            # ----------------------------------------------------------
            # IMPORTANT:
            #
            # ssh -f backgrounds the persistent SSH process.
            #
            # Never use PIPE/capture_output=True here.
            #
            # The background SSH child may inherit the write side
            # of stdout/stderr pipes. subprocess.run().communicate()
            # then waits for EOF which never arrives while the
            # tunnel is alive.
            #
            # Result:
            #   tunnel = UP
            #   local port = LISTEN
            #   Python waits until timeout
            #   GUI falsely reports "SSH connection timed out"
            #
            # A real temporary file has no pipe EOF problem while
            # still preserving stderr diagnostics on failure.
            # ----------------------------------------------------------

            with tempfile.TemporaryFile(
                mode="w+",
                encoding="utf-8",
            ) as stderr_file:

                result = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=stderr_file,
                    text=True,
                    timeout=20,
                    check=False,
                )

                stderr_file.flush()
                stderr_file.seek(0)

                stderr_text = (
                    stderr_file.read()
                )

    except subprocess.TimeoutExpired:

        # Reality beats the launcher timeout.
        #
        # If ssh -f actually managed to create a valid
        # ControlMaster, the connection succeeded.
        if runtime_state(
            tunnel
        ) == "UP":

            return OperationResult(
                ok=True,
                message="CONNECTED",
                details=[
                    format_forward(
                        forward
                    )
                    for forward
                    in tunnel.forwards
                ],
                code=0,
            )

        return OperationResult(
            ok=False,
            message="SSH connection timed out",
            code=1,
        )

    if result.returncode != 0:

        details: list[str] = []

        if not interactive:

            if stderr_text:

                details = [
                    line
                    for line
                    in stderr_text.splitlines()
                    if line.strip()
                ]

        return OperationResult(
            ok=False,
            message="SSH connection failed",
            details=details,
            code=(
                result.returncode
                or 1
            ),
        )

    # Foreground ssh -f launcher returned successfully.
    #
    # Give the master a short moment to create its
    # ControlPath and become queryable.
    deadline = (
        time.monotonic()
        + CONNECT_CHECK_TIMEOUT
    )

    while (
        time.monotonic()
        < deadline
    ):

        if runtime_state(
            tunnel
        ) == "UP":

            return OperationResult(
                ok=True,
                message="CONNECTED",
                details=[
                    format_forward(
                        forward
                    )
                    for forward
                    in tunnel.forwards
                ],
                code=0,
            )

        time.sleep(
            CONNECT_CHECK_INTERVAL
        )

    final_state = (
        runtime_state(
            tunnel
        )
    )

    return OperationResult(
        ok=False,
        message=(
            "SSH started but Nexus control master "
            f"is {final_state}"
        ),
        code=1,
    )


# ==============================================================================
# Disconnect
# ==============================================================================

def disconnect_tunnel(
    tunnel: Tunnel,
) -> OperationResult:

    state = runtime_state(
        tunnel
    )

    if state == "DOWN":

        if local_forwards_available(
            tunnel
        ):

            return OperationResult(
                ok=True,
                message="ALREADY DISCONNECTED",
                code=0,
            )

        return OperationResult(
            ok=False,
            message=(
                "Tunnel is DOWN but local forward "
                "ports are still in use"
            ),
            code=1,
        )

    if state == "STALE":

        if not remove_stale_control_socket(
            tunnel
        ):

            return OperationResult(
                ok=False,
                message=(
                    "Could not remove stale "
                    "control socket"
                ),
                code=1,
            )

        deadline = (
            time.monotonic()
            + CONTROL_TIMEOUT
        )

        while (
            time.monotonic()
            < deadline
        ):

            if local_forwards_available(
                tunnel
            ):

                return OperationResult(
                    ok=True,
                    message=(
                        "STALE SOCKET REMOVED"
                    ),
                    code=0,
                )

            time.sleep(
                0.05
            )

        return OperationResult(
            ok=False,
            message=(
                "Stale socket removed, but local "
                "forward ports are still in use"
            ),
            code=1,
        )

    result = control_command(
        tunnel,
        "exit",
    )

    if result is None:

        return OperationResult(
            ok=False,
            message="Control master unavailable",
            code=1,
        )

    if result.returncode != 0:

        details: list[str] = []

        if result.stderr:

            details = [
                line
                for line
                in result.stderr.splitlines()
                if line.strip()
            ]

        return OperationResult(
            ok=False,
            message="Disconnect failed",
            details=details,
            code=(
                result.returncode
                or 1
            ),
        )

    # Do not return DISCONNECTED until:
    #
    #   1. ControlMaster is actually DOWN
    #   2. all LocalForward ports are bindable again
    #
    # This makes an immediate subsequent Connect safe.
    deadline = (
        time.monotonic()
        + CONTROL_TIMEOUT
    )

    while (
        time.monotonic()
        < deadline
    ):

        current_state = (
            runtime_state(
                tunnel
            )
        )

        ports_free = (
            local_forwards_available(
                tunnel
            )
        )

        if (
            current_state == "DOWN"
            and ports_free
        ):

            return OperationResult(
                ok=True,
                message="DISCONNECTED",
                code=0,
            )

        time.sleep(
            0.05
        )

    remove_stale_control_socket(
        tunnel
    )

    # Final check after cleanup.
    if (
        runtime_state(
            tunnel
        ) == "DOWN"
        and local_forwards_available(
            tunnel
        )
    ):

        return OperationResult(
            ok=True,
            message="DISCONNECTED",
            code=0,
        )

    return OperationResult(
        ok=False,
        message=(
            "Disconnected, but local forward "
            "ports are not released yet"
        ),
        code=1,
    )


# ==============================================================================
# Toggle
# ==============================================================================

def toggle_tunnel(
    tunnel: Tunnel,
    interactive: bool = True,
) -> OperationResult:

    state = runtime_state(
        tunnel
    )

    if state == "UP":

        return disconnect_tunnel(
            tunnel
        )

    return connect_tunnel(
        tunnel,
        interactive=interactive,
    )


# ==============================================================================
# Disconnect all
# ==============================================================================

def disconnect_all() -> OperationResult:

    details: list[str] = []

    success = True

    for tunnel in load_all_tunnels():

        state = runtime_state(
            tunnel
        )

        if (
            state == "DOWN"
            and local_forwards_available(
                tunnel
            )
        ):
            continue

        result = disconnect_tunnel(
            tunnel
        )

        details.append(
            f"{short_name(tunnel.alias)}: "
            f"{result.message}"
        )

        if not result.ok:
            success = False

    if success:

        return OperationResult(
            ok=True,
            message=(
                "All Nexus tunnels disconnected."
            ),
            details=details,
            code=0,
        )

    return OperationResult(
        ok=False,
        message=(
            "Some Nexus tunnels could not "
            "be disconnected."
        ),
        details=details,
        code=1,
    )


# ==============================================================================
# SSH server banner probe
# ==============================================================================

def _read_ssh_banner_socket(
    sock: socket.socket,
    timeout: float,
) -> bool:

    deadline = (
        time.monotonic()
        + timeout
    )

    buffer = b""

    while (
        time.monotonic()
        < deadline
    ):

        remaining = (
            deadline
            - time.monotonic()
        )

        sock.settimeout(
            max(
                0.05,
                remaining,
            )
        )

        try:

            chunk = sock.recv(
                512
            )

        except socket.timeout:

            return False

        except OSError:

            return False

        if not chunk:
            return False

        buffer += chunk

        while b"\n" in buffer:

            (
                line,
                buffer,
            ) = buffer.split(
                b"\n",
                1,
            )

            line = (
                line.strip()
            )

            if line.startswith(
                b"SSH-"
            ):

                return True

        if len(buffer) > 8192:

            return False

    return False


def _probe_direct_server(
    tunnel: Tunnel,
    timeout: float,
) -> str:

    hostname = (
        tunnel.hostname.strip(
            "[]"
        )
    )

    try:

        sock = socket.create_connection(
            (
                hostname,
                tunnel.port,
            ),
            timeout=timeout,
        )

    except OSError:

        return SERVER_OFFLINE

    try:

        if _read_ssh_banner_socket(
            sock,
            timeout,
        ):

            return SERVER_ONLINE

    finally:

        try:

            sock.close()

        except OSError:
            pass

    return SERVER_OFFLINE


def _proxy_target_spec(
    hostname: str,
    port: int,
) -> str:

    hostname = (
        hostname.strip(
            "[]"
        )
    )

    if ":" in hostname:

        return (
            f"[{hostname}]:{port}"
        )

    return (
        f"{hostname}:{port}"
    )


def _probe_proxyjump_server(
    tunnel: Tunnel,
    timeout: float,
) -> str:

    if not tunnel.proxyjump:
        return SERVER_OFFLINE

    jumps = [
        item.strip()
        for item
        in tunnel.proxyjump.split(",")
        if item.strip()
    ]

    if not jumps:
        return SERVER_OFFLINE

    final_jump = (
        jumps[-1]
    )

    command = [
        "ssh",

        "-q",
        "-T",

        "-o",
        "BatchMode=yes",

        "-o",
        (
            "ConnectTimeout="
            f"{max(1, int(timeout))}"
        ),

        "-o",
        "ConnectionAttempts=1",

        # Snapshot probing must not create
        # a persistent SSH master.
        "-o",
        "ControlMaster=no",

        "-o",
        "ControlPath=none",
    ]

    if len(jumps) > 1:

        command.extend(
            [
                "-J",
                ",".join(
                    jumps[:-1]
                ),
            ]
        )

    command.extend(
        [
            "-W",
            _proxy_target_spec(
                tunnel.hostname,
                tunnel.port,
            ),

            final_jump,
        ]
    )

    process = None

    try:

        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

        if process.stdout is None:

            return SERVER_OFFLINE

        fd = (
            process.stdout.fileno()
        )

        deadline = (
            time.monotonic()
            + timeout
            + 2.0
        )

        buffer = b""

        while (
            time.monotonic()
            < deadline
        ):

            remaining = (
                deadline
                - time.monotonic()
            )

            (
                ready,
                _,
                _,
            ) = select.select(
                [fd],
                [],
                [],
                max(
                    0.05,
                    remaining,
                ),
            )

            if not ready:

                return SERVER_OFFLINE

            try:

                chunk = os.read(
                    fd,
                    512,
                )

            except OSError:

                return SERVER_OFFLINE

            if not chunk:

                return SERVER_OFFLINE

            buffer += chunk

            while b"\n" in buffer:

                (
                    line,
                    buffer,
                ) = buffer.split(
                    b"\n",
                    1,
                )

                line = (
                    line.strip()
                )

                if line.startswith(
                    b"SSH-"
                ):

                    return SERVER_ONLINE

            if len(buffer) > 8192:

                return SERVER_OFFLINE

        return SERVER_OFFLINE

    except (
        OSError,
        subprocess.SubprocessError,
    ):

        return SERVER_OFFLINE

    finally:

        if process is not None:

            try:

                if process.stdin:

                    process.stdin.close()

            except OSError:
                pass

            if process.poll() is None:

                process.terminate()

                try:

                    process.wait(
                        timeout=1.0
                    )

                except subprocess.TimeoutExpired:

                    process.kill()

                    try:

                        process.wait(
                            timeout=1.0
                        )

                    except subprocess.TimeoutExpired:
                        pass


def probe_server(
    tunnel: Tunnel,
    tunnel_state: str | None = None,
    timeout: float = 3.0,
) -> str:
    """
    Lightweight reachability probe.

    Direct server:
        TCP connect -> SSH banner.

    ProxyJump server:
        authenticate only to jump host
        -> ssh -W target:port
        -> read target SSH banner.

    No authentication is attempted against the final target.

    If Nexus already has a live tunnel, that itself proves ONLINE.
    """

    if tunnel_state is None:

        tunnel_state = runtime_state(
            tunnel
        )

    if tunnel_state == "UP":

        return SERVER_ONLINE

    if tunnel.proxyjump:

        return _probe_proxyjump_server(
            tunnel,
            timeout,
        )

    return _probe_direct_server(
        tunnel,
        timeout,
    )


def probe_server_states(
    tunnels,
    tunnel_states: dict[str, str] | None = None,
    timeout: float = 3.0,
    max_workers: int = 3,
) -> dict[str, str]:
    """
    Build one reachability snapshot.

    One probe per target.
    No retries.
    No persistent Nexus ControlMaster.
    """

    tunnels = list(
        tunnels
    )

    if tunnel_states is None:

        tunnel_states = {}

    results: dict[
        str,
        str,
    ] = {}

    pending: list[
        tuple[Tunnel, str]
    ] = []

    for tunnel in tunnels:

        state = tunnel_states.get(
            tunnel.alias
        )

        if state is None:

            state = runtime_state(
                tunnel
            )

        if state == "UP":

            results[
                tunnel.alias
            ] = SERVER_ONLINE

        else:

            pending.append(
                (
                    tunnel,
                    state,
                )
            )

    if not pending:

        return results

    worker_count = max(
        1,
        min(
            max_workers,
            len(pending),
        ),
    )

    with ThreadPoolExecutor(
        max_workers=worker_count
    ) as executor:

        futures = {
            executor.submit(
                probe_server,
                tunnel,
                state,
                timeout,
            ): tunnel.alias
            for tunnel, state
            in pending
        }

        for future in as_completed(
            futures
        ):

            alias = (
                futures[future]
            )

            try:

                results[
                    alias
                ] = future.result()

            except Exception:

                results[
                    alias
                ] = SERVER_OFFLINE

    return results
