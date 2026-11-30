#!/usr/bin/env python3

from datetime import datetime

from rich.text import Text

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.widgets import Static

from nexus_core import (
    OperationResult,
    SERVER_UNKNOWN,
    clean_endpoint,
    connect_tunnel,
    disconnect_all,
    disconnect_tunnel,
    display_name,
    format_forward_ports,
    load_all_tunnels,
    load_tunnel,
    probe_server_states,
    runtime_state,
)


ACTION_DISCONNECT_ALL = "__disconnect_all__"
ACTION_QUIT = "__quit__"

SERVER_CHECKING = "CHECKING"


class NexusApp(App[None]):

    TITLE = "Nexus"

    BINDINGS = [
        Binding("up", "move_up", show=False),
        Binding("down", "move_down", show=False),
        Binding("enter", "activate", show=False),
        Binding("i", "info", show=False),
        Binding("r", "refresh_snapshot", show=False),
        Binding("q", "quit", show=False),
    ]

    CSS = """
    Screen {
        padding: 1 2;
        overflow: hidden;
    }

    #main {
        width: 100%;
        height: 1fr;
        overflow: hidden;
    }

    #message {
        width: 100%;
        height: 1;
    }

    #help {
        width: 100%;
        height: 1;
        text-style: dim;
    }
    """

    def __init__(self) -> None:
        super().__init__()

        self.tunnels = load_all_tunnels()

        self.entries = [
            tunnel.alias
            for tunnel in self.tunnels
        ] + [
            ACTION_DISCONNECT_ALL,
            ACTION_QUIT,
        ]

        self.selected = 0

        self.states = {
            tunnel.alias: runtime_state(
                tunnel
            )
            for tunnel in self.tunnels
        }

        self.server_states = {
            tunnel.alias: SERVER_CHECKING
            for tunnel in self.tunnels
        }

        self.server_checked_at: str | None = None

        self.busy = False
        self.refreshing = False
        self.info_mode = False

    # ==========================================================================
    # UI
    # ==========================================================================

    def compose(self) -> ComposeResult:

        yield Static(id="main")
        yield Static(id="message")
        yield Static(id="help")

    def on_mount(self) -> None:

        self.render_screen()

        # Tunnel state is cheap/local and may continue to update.
        # This does NOT run a new server reachability probe.
        self.set_interval(
            2.0,
            self.refresh_tunnel_states,
        )

        # Exactly one server snapshot at startup.
        self.start_snapshot_refresh()

    # ==========================================================================
    # Navigation
    # ==========================================================================

    def action_move_up(self) -> None:

        if self.busy or self.info_mode:
            return

        self.selected = max(
            0,
            self.selected - 1,
        )

        self.render_screen()

    def action_move_down(self) -> None:

        if self.busy or self.info_mode:
            return

        self.selected = min(
            len(self.entries) - 1,
            self.selected + 1,
        )

        self.render_screen()

    # ==========================================================================
    # Activation
    # ==========================================================================

    def action_activate(self) -> None:

        if self.busy or self.info_mode:
            return

        entry = self.entries[
            self.selected
        ]

        if entry == ACTION_QUIT:

            self.exit()
            return

        if entry == ACTION_DISCONNECT_ALL:

            self.start_disconnect_all()
            return

        self.start_toggle(
            entry
        )

    # ==========================================================================
    # Info
    # ==========================================================================

    def action_info(self) -> None:

        if self.busy:
            return

        if self.info_mode:

            self.info_mode = False
            self.render_screen()
            return

        entry = self.entries[
            self.selected
        ]

        if entry in {
            ACTION_DISCONNECT_ALL,
            ACTION_QUIT,
        }:
            return

        self.info_mode = True
        self.render_screen()

    # ==========================================================================
    # Explicit Refresh
    # ==========================================================================

    def action_refresh_snapshot(self) -> None:

        if self.busy or self.info_mode:
            return

        self.start_snapshot_refresh()

    # ==========================================================================
    # Rendering
    # ==========================================================================

    def render_screen(self) -> None:

        if self.info_mode:
            self.render_info()
        else:
            self.render_main()

    def render_main(self) -> None:

        main = self.query_one(
            "#main",
            Static,
        )

        text = Text()

        text.append(
            "NEXUS\n\n",
            style="bold",
        )

        text.append(
            "CONNECTIONS\n",
            style="bold",
        )

        if self.server_checked_at:

            text.append(
                f"Server snapshot: {self.server_checked_at}  "
                "(r = refresh)\n\n",
                style="dim",
            )

        else:

            text.append(
                "Server snapshot: checking...\n\n",
                style="dim",
            )

        for tunnel in self.tunnels:

            state = self.states.get(
                tunnel.alias,
                "DOWN",
            )

            server = self.server_states.get(
                tunnel.alias,
                SERVER_UNKNOWN,
            )

            selected = (
                self.entries[
                    self.selected
                ] == tunnel.alias
            )

            symbol = {
                "UP": "●",
                "DOWN": "○",
                "STALE": "!",
            }.get(
                state,
                "?",
            )

            state_style = {
                "UP": "bold green",
                "DOWN": "dim",
                "STALE": "bold yellow",
            }.get(
                state,
                "",
            )

            server_style = {
                "ONLINE": "bold green",
                "OFFLINE": "bold red",
                "UNKNOWN": "dim",
                "CHECKING": "dim",
            }.get(
                server,
                "",
            )

            forwards = " | ".join(
                format_forward_ports(
                    forward
                )
                for forward in tunnel.forwards
            )

            name = display_name(
                tunnel.alias
            )

            marker = (
                ">"
                if selected
                else " "
            )

            row = Text(style="reverse" if selected else "")
            row.append(f"{marker} ")
            row.append(f"{symbol} ", style=state_style)
            row.append(f"{name:<28} ", style="bold")
            row.append(f"{state:<5} ", style=state_style)
            row.append(f"{server:<8} ", style=server_style)
            row.append(forwards, style="dim")

            text.append_text(
                row
            )

            text.append("\n")

        text.append("\n")

        selected_disconnect_all = (
            self.entries[
                self.selected
            ] == ACTION_DISCONNECT_ALL
        )

        if selected_disconnect_all:

            text.append(
                "> Disconnect All\n",
                style="reverse bold",
            )

        else:

            text.append(
                "  Disconnect All\n"
            )

        selected_quit = (
            self.entries[
                self.selected
            ] == ACTION_QUIT
        )

        if selected_quit:

            text.append(
                "> Quit\n",
                style="reverse bold",
            )

        else:

            text.append(
                "  Quit\n"
            )

        main.update(
            text
        )

        self.update_help()

    # ==========================================================================
    # Info
    # ==========================================================================

    def render_info(self) -> None:

        main = self.query_one(
            "#main",
            Static,
        )

        alias = self.entries[
            self.selected
        ]

        tunnel = load_tunnel(
            alias
        )

        state = self.states.get(
            alias,
            "DOWN",
        )

        server = self.server_states.get(
            alias,
            SERVER_UNKNOWN,
        )

        text = Text()

        text.append(
            "NEXUS\n\n",
            style="bold",
        )

        text.append(
            f"{display_name(alias)}\n\n",
            style="bold",
        )

        text.append(
            f"Tunnel:   {state}\n"
        )

        text.append(
            f"Server:   {server}\n"
        )

        text.append(
            "Checked:  "
            f"{self.server_checked_at or 'not yet'}\n"
        )

        text.append(
            "SSH:      "
            f"{tunnel.user}@"
            f"{tunnel.hostname}:"
            f"{tunnel.port}\n"
        )

        if tunnel.proxyjump:

            text.append(
                f"Via:      {tunnel.proxyjump}\n"
            )

        text.append(
            f"Alias:    {tunnel.alias}\n"
        )

        if tunnel.control_path:

            text.append(
                f"Control:  {tunnel.control_path}\n"
            )

        text.append(
            "\nFORWARDS\n\n",
            style="bold",
        )

        if not tunnel.forwards:

            text.append(
                "None\n"
            )

        else:

            for forward in tunnel.forwards:

                text.append(
                    f"{clean_endpoint(forward.local)}"
                    f" → "
                    f"{clean_endpoint(forward.remote)}\n"
                )

                if forward.label:

                    text.append(
                        f"{forward.label}\n",
                        style="dim",
                    )

                text.append("\n")

        main.update(
            text
        )

        self.query_one(
            "#help",
            Static,
        ).update(
            "i Back    q Quit"
        )

    # ==========================================================================
    # Help
    # ==========================================================================

    def update_help(self) -> None:

        help_widget = self.query_one(
            "#help",
            Static,
        )

        if self.info_mode:

            help_widget.update(
                "i Back    q Quit"
            )
            return

        if self.busy:

            help_widget.update(
                "Working..."
            )
            return

        entry = self.entries[
            self.selected
        ]

        if entry == ACTION_DISCONNECT_ALL:

            action = "Disconnect All"

        elif entry == ACTION_QUIT:

            action = "Quit"

        else:

            state = self.states.get(
                entry,
                "DOWN",
            )

            action = {
                "UP": "Disconnect",
                "DOWN": "Connect",
                "STALE": "Reconnect",
            }.get(
                state,
                "Toggle",
            )

        help_widget.update(
            f"↑ ↓ Navigate    "
            f"Enter {action}    "
            f"i Info    "
            f"r Refresh    "
            f"q Quit"
        )

    # ==========================================================================
    # Message
    # ==========================================================================

    def set_message(
        self,
        message: str,
    ) -> None:

        self.query_one(
            "#message",
            Static,
        ).update(
            message
        )

    # ==========================================================================
    # Cheap tunnel-state refresh
    # ==========================================================================

    def refresh_tunnel_states(self) -> None:

        if self.busy or self.refreshing:
            return

        self.refreshing = True

        def worker() -> None:

            try:

                tunnels = load_all_tunnels()

                states = {
                    tunnel.alias: runtime_state(
                        tunnel
                    )
                    for tunnel in tunnels
                }

                self.call_from_thread(
                    self.apply_tunnel_states,
                    tunnels,
                    states,
                )

            except Exception as exc:

                self.call_from_thread(
                    self.tunnel_refresh_failed,
                    str(exc),
                )

        self.run_worker(
            worker,
            name="runtime-refresh",
            thread=True,
            exit_on_error=False,
        )

    def apply_tunnel_states(
        self,
        tunnels,
        states: dict[str, str],
    ) -> None:

        self.refreshing = False

        old_entry = (
            self.entries[
                self.selected
            ]
            if self.entries
            else None
        )

        self.tunnels = tunnels
        self.states = states

        self.entries = [
            tunnel.alias
            for tunnel in tunnels
        ] + [
            ACTION_DISCONNECT_ALL,
            ACTION_QUIT,
        ]

        aliases = {
            tunnel.alias
            for tunnel in tunnels
        }

        # Preserve server snapshot exactly.
        self.server_states = {
            alias: self.server_states.get(
                alias,
                SERVER_UNKNOWN,
            )
            for alias in aliases
        }

        if old_entry in self.entries:

            self.selected = (
                self.entries.index(
                    old_entry
                )
            )

        else:

            self.selected = min(
                self.selected,
                len(self.entries) - 1,
            )

            self.info_mode = False

        self.render_screen()

    def tunnel_refresh_failed(
        self,
        message: str,
    ) -> None:

        self.refreshing = False

        self.set_message(
            f"ERROR: {message}"
        )

    # ==========================================================================
    # Server snapshot
    # ==========================================================================

    def start_snapshot_refresh(self) -> None:

        if self.busy:
            return

        self.busy = True

        for tunnel in self.tunnels:

            self.server_states[
                tunnel.alias
            ] = SERVER_CHECKING

        self.set_message(
            "Checking SSH server reachability..."
        )

        self.render_screen()

        def worker() -> None:

            try:

                tunnels = load_all_tunnels()

                states = {
                    tunnel.alias: runtime_state(
                        tunnel
                    )
                    for tunnel in tunnels
                }

                servers = probe_server_states(
                    tunnels,
                    tunnel_states=states,
                    timeout=3.0,
                    max_workers=3,
                )

                checked_at = (
                    datetime.now()
                    .strftime("%H:%M:%S")
                )

                self.call_from_thread(
                    self.snapshot_finished,
                    tunnels,
                    states,
                    servers,
                    checked_at,
                )

            except Exception as exc:

                self.call_from_thread(
                    self.snapshot_failed,
                    str(exc),
                )

        self.run_worker(
            worker,
            name="server-snapshot",
            thread=True,
            exit_on_error=False,
        )

    def snapshot_finished(
        self,
        tunnels,
        states,
        servers,
        checked_at,
    ) -> None:

        old_entry = (
            self.entries[
                self.selected
            ]
            if self.entries
            else None
        )

        self.tunnels = tunnels
        self.states = states
        self.server_states = servers
        self.server_checked_at = checked_at

        self.entries = [
            tunnel.alias
            for tunnel in tunnels
        ] + [
            ACTION_DISCONNECT_ALL,
            ACTION_QUIT,
        ]

        if old_entry in self.entries:

            self.selected = (
                self.entries.index(
                    old_entry
                )
            )

        else:

            self.selected = min(
                self.selected,
                len(self.entries) - 1,
            )

        self.busy = False

        self.set_message(
            f"Server snapshot updated at {checked_at}"
        )

        self.render_screen()

    def snapshot_failed(
        self,
        message: str,
    ) -> None:

        self.busy = False

        self.set_message(
            f"Server snapshot failed: {message}"
        )

        self.render_screen()

    # ==========================================================================
    # Toggle
    # ==========================================================================

    def start_toggle(
        self,
        alias: str,
    ) -> None:

        state = self.states.get(
            alias,
            "DOWN",
        )

        verb = {
            "UP": "Disconnecting",
            "DOWN": "Connecting",
            "STALE": "Reconnecting",
        }.get(
            state,
            "Working",
        )

        self.busy = True

        self.set_message(
            f"{verb} "
            f"{display_name(alias)}..."
        )

        self.update_help()

        def worker() -> None:

            try:

                tunnel = load_tunnel(
                    alias
                )

                actual_state = runtime_state(
                    tunnel
                )

                if actual_state == "UP":

                    result = disconnect_tunnel(
                        tunnel
                    )

                else:

                    result = connect_tunnel(
                        tunnel,
                        interactive=False,
                    )

            except Exception as exc:

                result = OperationResult(
                    False,
                    str(exc),
                    code=1,
                )

            self.call_from_thread(
                self.operation_finished,
                alias,
                result,
            )

        self.run_worker(
            worker,
            name=f"toggle-{alias}",
            thread=True,
            exit_on_error=False,
        )

    # ==========================================================================
    # Disconnect All
    # ==========================================================================

    def start_disconnect_all(self) -> None:

        self.busy = True

        self.set_message(
            "Disconnecting all tunnels..."
        )

        self.update_help()

        def worker() -> None:

            try:

                result = disconnect_all()

            except Exception as exc:

                result = OperationResult(
                    False,
                    str(exc),
                    code=1,
                )

            self.call_from_thread(
                self.operation_finished,
                None,
                result,
            )

        self.run_worker(
            worker,
            name="disconnect-all",
            thread=True,
            exit_on_error=False,
        )

    # ==========================================================================
    # Operation result
    # ==========================================================================

    def operation_finished(
        self,
        alias: str | None,
        result: OperationResult,
    ) -> None:

        self.busy = False

        prefix = (
            f"{display_name(alias)}: "
            if alias
            else ""
        )

        message = (
            prefix
            + result.message
        )

        if result.details:

            message += (
                " — "
                + "; ".join(
                    result.details
                )
            )

        if not result.ok:

            message = (
                "ERROR: "
                + message
            )

        self.set_message(
            message
        )

        # Only tunnel state changes.
        # Server snapshot remains untouched until r / Refresh.
        self.refresh_tunnel_states()


if __name__ == "__main__":

    NexusApp().run()
