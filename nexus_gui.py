#!/usr/bin/env python3

import sys
import threading
from datetime import datetime

import gi

gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "3.0")

from gi.repository import GdkPixbuf, GLib, Gtk  # noqa: E402

from nexus_core import (
    SERVER_UNKNOWN,
    connect_tunnel,
    disconnect_all,
    disconnect_tunnel,
    display_name,
    format_forward,
    format_forward_ports,
    load_all_tunnels,
    load_tunnel,
    probe_server_states,
    runtime_state,
)


# ==============================================================================
# Model columns
# ==============================================================================

COL_INDICATOR = 0
COL_NAME = 1
COL_TUNNEL = 2
COL_SERVER = 3
COL_FORWARDS = 4
COL_ALIAS = 5


# ==============================================================================
# Formatting
# ==============================================================================

STATUS_COLORS = {
    "UP": "#2c8a46",
    "ONLINE": "#2c8a46",
    "STALE": "#a96500",
    "OFFLINE": "#cb4040",
}


def make_tunnel_indicator(fill: str) -> GdkPixbuf.Pixbuf:
    # GTK can replace selected text colors. A pixbuf keeps its own colors.
    return GdkPixbuf.Pixbuf.new_from_xpm_data([
        "13 13 4 1",
        "  c None",
        ". c #24313d",
        "+ c #f0f3f5",
        f"x c {fill}",
        "    .....    ",
        "   .+++++.   ",
        "  .+xxxxx+.  ",
        " .+xxxxxxx+. ",
        ".+xxxxxxxxx+.",
        ".+xxxxxxxxx+.",
        ".+xxxxxxxxx+.",
        ".+xxxxxxxxx+.",
        ".+xxxxxxxxx+.",
        " .+xxxxxxx+. ",
        "  .+xxxxx+.  ",
        "   .+++++.   ",
        "    .....    ",
    ])


def render_status_color(_column, renderer, model, tree_iter, status_column):
    state = model.get_value(tree_iter, status_column)
    color = STATUS_COLORS.get(state)
    renderer.set_property("weight", 700 if state == "UP" else 400)
    if color is not None:
        renderer.set_property("foreground", color)
    renderer.set_property("foreground-set", color is not None)


# ==============================================================================
# Main window
# ==============================================================================

class NexusWindow(Gtk.Window):

    def __init__(self) -> None:

        super().__init__(
            title="Nexus"
        )

        self.set_default_size(
            1200,
            560,
        )

        self.set_border_width(
            12
        )

        self.connect(
            "destroy",
            Gtk.main_quit,
        )

        # ----------------------------------------------------------------------
        # State
        # ----------------------------------------------------------------------

        self.busy = False
        self.local_refresh_running = False

        self.tunnels = load_all_tunnels()

        self.tunnel_states = {
            tunnel.alias: runtime_state(
                tunnel
            )
            for tunnel in self.tunnels
        }

        self.server_states: dict[str, str] = {}

        self.server_checked_at: str | None = None

        # ----------------------------------------------------------------------
        # UI
        # ----------------------------------------------------------------------

        self.build_ui()

        # Cheap tunnel state refresh only.
        #
        # No server reachability probing happens here.
        GLib.timeout_add_seconds(
            2,
            self.local_tunnel_refresh,
        )

        # Exactly one server snapshot at startup.
        GLib.idle_add(
            self.refresh_snapshot,
        )

    # ==========================================================================
    # UI
    # ==========================================================================

    def build_ui(self) -> None:

        root = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
        )

        self.add(
            root
        )

        # ======================================================================
        # Header
        # ======================================================================

        title = Gtk.Label()

        title.set_markup(
            "<span size='x-large'><b>NEXUS</b></span>"
        )

        title.set_xalign(
            0.0
        )

        root.pack_start(
            title,
            False,
            False,
            0,
        )

        self.snapshot_label = Gtk.Label(
            label="Server snapshot: not yet checked"
        )

        self.snapshot_label.set_xalign(
            0.0
        )

        root.pack_start(
            self.snapshot_label,
            False,
            False,
            0,
        )

        # ======================================================================
        # Main area
        #
        # Connections LEFT
        # Details     RIGHT
        # ======================================================================

        paned = Gtk.Paned.new(
            Gtk.Orientation.HORIZONTAL
        )

        paned.set_position(
            720
        )

        root.pack_start(
            paned,
            True,
            True,
            0,
        )

        # ======================================================================
        # LEFT — Connections
        # ======================================================================

        connections_frame = Gtk.Frame(
            label="Connections"
        )

        self.tunnel_indicators = {
            "UP": make_tunnel_indicator("#38d55c"),
            "DOWN": make_tunnel_indicator("None"),
            "STALE": make_tunnel_indicator("#ffbf42"),
        }

        self.store = Gtk.ListStore(
            GdkPixbuf.Pixbuf,  # tunnel indicator
            str,  # connection
            str,  # tunnel
            str,  # server
            str,  # forwards
            str,  # alias
        )

        self.tree = Gtk.TreeView(
            model=self.store
        )

        self.tree.set_headers_visible(
            True
        )

        self.tree.set_grid_lines(
            Gtk.TreeViewGridLines.HORIZONTAL
        )

        self.tree.set_enable_search(
            True
        )

        self.tree.set_search_column(
            COL_NAME
        )

        self.tree.connect(
            "row-activated",
            self.on_row_activated,
        )

        selection = (
            self.tree.get_selection()
        )

        selection.set_mode(
            Gtk.SelectionMode.SINGLE
        )

        selection.connect(
            "changed",
            self.on_selection_changed,
        )

        # ----------------------------------------------------------------------
        # Tunnel indicator
        # ----------------------------------------------------------------------

        renderer = Gtk.CellRendererPixbuf()

        renderer.set_property(
            "xalign",
            0.5,
        )

        column = Gtk.TreeViewColumn(
            "",
            renderer,
            pixbuf=COL_INDICATOR,
        )

        column.set_sizing(
            Gtk.TreeViewColumnSizing.FIXED
        )

        column.set_fixed_width(
            34
        )

        self.tree.append_column(
            column
        )

        # ----------------------------------------------------------------------
        # Connection
        # ----------------------------------------------------------------------

        renderer = Gtk.CellRendererText()

        column = Gtk.TreeViewColumn(
            "Connection",
            renderer,
            text=COL_NAME,
        )

        column.set_resizable(
            True
        )

        column.set_min_width(
            190
        )

        self.tree.append_column(
            column
        )

        # ----------------------------------------------------------------------
        # Tunnel
        # ----------------------------------------------------------------------

        renderer = Gtk.CellRendererText()

        column = Gtk.TreeViewColumn(
            "Tunnel",
            renderer,
            text=COL_TUNNEL,
        )
        column.set_cell_data_func(renderer, render_status_color, COL_TUNNEL)

        column.set_resizable(
            True
        )

        column.set_min_width(
            75
        )

        self.tree.append_column(
            column
        )

        # ----------------------------------------------------------------------
        # Server
        # ----------------------------------------------------------------------

        renderer = Gtk.CellRendererText()

        column = Gtk.TreeViewColumn(
            "Server",
            renderer,
            text=COL_SERVER,
        )
        column.set_cell_data_func(renderer, render_status_color, COL_SERVER)

        column.set_resizable(
            True
        )

        column.set_min_width(
            85
        )

        self.tree.append_column(
            column
        )

        # ----------------------------------------------------------------------
        # Forwards
        # ----------------------------------------------------------------------

        renderer = Gtk.CellRendererText()

        renderer.set_property(
            "ellipsize",
            3,
        )

        column = Gtk.TreeViewColumn(
            "Forwards",
            renderer,
            text=COL_FORWARDS,
        )

        column.set_expand(
            True
        )

        column.set_resizable(
            True
        )

        self.tree.append_column(
            column
        )

        # ----------------------------------------------------------------------
        # Scroll
        # ----------------------------------------------------------------------

        connections_scroll = Gtk.ScrolledWindow()

        connections_scroll.set_policy(
            Gtk.PolicyType.AUTOMATIC,
            Gtk.PolicyType.AUTOMATIC,
        )

        connections_scroll.add(
            self.tree
        )

        connections_frame.add(
            connections_scroll
        )

        paned.pack1(
            connections_frame,
            resize=True,
            shrink=False,
        )

        # ======================================================================
        # RIGHT — Connection details
        # ======================================================================

        details_frame = Gtk.Frame(
            label="Connection details"
        )

        details_frame.set_size_request(
            400,
            -1,
        )

        details_scroll = Gtk.ScrolledWindow()

        details_scroll.set_policy(
            Gtk.PolicyType.AUTOMATIC,
            Gtk.PolicyType.AUTOMATIC,
        )

        details_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
        )

        details_box.set_margin_start(
            12
        )

        details_box.set_margin_end(
            12
        )

        details_box.set_margin_top(
            10
        )

        details_box.set_margin_bottom(
            10
        )

        self.details_label = Gtk.Label(
            label="Select a connection."
        )

        self.details_label.set_xalign(
            0.0
        )

        self.details_label.set_yalign(
            0.0
        )

        self.details_label.set_selectable(
            True
        )

        self.details_label.set_line_wrap(
            True
        )

        details_box.pack_start(
            self.details_label,
            False,
            False,
            0,
        )

        details_scroll.add(
            details_box
        )

        details_frame.add(
            details_scroll
        )

        paned.pack2(
            details_frame,
            resize=False,
            shrink=False,
        )

        # ======================================================================
        # Status
        # ======================================================================

        status_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
        )

        self.spinner = Gtk.Spinner()

        status_box.pack_start(
            self.spinner,
            False,
            False,
            0,
        )

        self.status_label = Gtk.Label(
            label="Ready"
        )

        self.status_label.set_xalign(
            0.0
        )

        status_box.pack_start(
            self.status_label,
            True,
            True,
            0,
        )

        root.pack_start(
            status_box,
            False,
            False,
            0,
        )

        # ======================================================================
        # Buttons
        # ======================================================================

        buttons = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
        )

        self.toggle_button = Gtk.Button(
            label="Connect"
        )

        self.toggle_button.set_sensitive(
            False
        )

        self.toggle_button.connect(
            "clicked",
            self.on_toggle_clicked,
        )

        buttons.pack_start(
            self.toggle_button,
            False,
            False,
            0,
        )

        self.info_button = Gtk.Button(
            label="Info"
        )

        self.info_button.set_sensitive(
            False
        )

        self.info_button.connect(
            "clicked",
            self.on_info_clicked,
        )

        buttons.pack_start(
            self.info_button,
            False,
            False,
            0,
        )

        spacer = Gtk.Box()

        buttons.pack_start(
            spacer,
            True,
            True,
            0,
        )

        self.disconnect_all_button = Gtk.Button(
            label="Disconnect All"
        )

        self.disconnect_all_button.connect(
            "clicked",
            self.on_disconnect_all_clicked,
        )

        buttons.pack_start(
            self.disconnect_all_button,
            False,
            False,
            0,
        )

        self.refresh_button = Gtk.Button(
            label="Refresh"
        )

        self.refresh_button.connect(
            "clicked",
            self.on_refresh_clicked,
        )

        buttons.pack_start(
            self.refresh_button,
            False,
            False,
            0,
        )

        close_button = Gtk.Button(
            label="Close"
        )

        close_button.connect(
            "clicked",
            lambda _button: self.destroy(),
        )

        buttons.pack_start(
            close_button,
            False,
            False,
            0,
        )

        root.pack_start(
            buttons,
            False,
            False,
            0,
        )

        # ======================================================================
        # Initial rows
        # ======================================================================

        self.reload_rows()

    # ==========================================================================
    # Data helpers
    # ==========================================================================

    def tunnel_by_alias(
        self,
        alias: str,
    ):

        for tunnel in self.tunnels:

            if tunnel.alias == alias:
                return tunnel

        return None

    def effective_server_state(
        self,
        alias: str,
    ) -> str:

        # A live Nexus SSH master is stronger evidence than an older snapshot.
        if self.tunnel_states.get(
            alias
        ) == "UP":

            return "ONLINE"

        return self.server_states.get(
            alias,
            SERVER_UNKNOWN,
        )

    # ==========================================================================
    # Selection
    # ==========================================================================

    def selected_alias(
        self,
    ) -> str | None:

        selection = (
            self.tree.get_selection()
        )

        model, tree_iter = (
            selection.get_selected()
        )

        if tree_iter is None:
            return None

        return model.get_value(
            tree_iter,
            COL_ALIAS,
        )

    # ==========================================================================
    # Rows
    # ==========================================================================

    def reload_rows(
        self,
        preserve_alias: str | None = None,
    ) -> None:

        if preserve_alias is None:

            preserve_alias = (
                self.selected_alias()
            )

        self.store.clear()

        selected_path = None

        for index, tunnel in enumerate(
            self.tunnels
        ):

            tunnel_state = (
                self.tunnel_states.get(
                    tunnel.alias,
                    "DOWN",
                )
            )

            server_state = (
                self.effective_server_state(
                    tunnel.alias
                )
            )

            forwards = " | ".join(
                format_forward_ports(
                    forward
                )
                for forward in tunnel.forwards
            )

            self.store.append(
                [
                    self.tunnel_indicators.get(tunnel_state),
                    display_name(
                        tunnel.alias
                    ),
                    tunnel_state,
                    server_state,
                    forwards,
                    tunnel.alias,
                ]
            )

            if (
                preserve_alias
                and tunnel.alias == preserve_alias
            ):

                selected_path = (
                    Gtk.TreePath.new_from_indices(
                        [index]
                    )
                )

        if selected_path is not None:

            self.tree.get_selection().select_path(
                selected_path
            )

        elif len(self.store) > 0:

            first_path = (
                Gtk.TreePath.new_from_indices(
                    [0]
                )
            )

            self.tree.get_selection().select_path(
                first_path
            )

    # ==========================================================================
    # Details
    # ==========================================================================

    def on_selection_changed(
        self,
        _selection,
    ) -> None:

        self.update_details()

    def update_details(
        self,
    ) -> None:

        alias = self.selected_alias()

        if alias is None:

            self.details_label.set_text(
                "Select a connection."
            )

            self.toggle_button.set_sensitive(
                False
            )

            self.info_button.set_sensitive(
                False
            )

            return

        tunnel = self.tunnel_by_alias(
            alias
        )

        if tunnel is None:
            return

        tunnel_state = self.tunnel_states.get(
            alias,
            "DOWN",
        )

        server_state = self.effective_server_state(
            alias
        )

        self.toggle_button.set_label(
            {
                "UP": "Disconnect",
                "DOWN": "Connect",
                "STALE": "Reconnect",
            }.get(
                tunnel_state,
                "Connect",
            )
        )

        self.toggle_button.set_sensitive(
            not self.busy
        )

        self.info_button.set_sensitive(
            not self.busy
        )

        lines = [
            f"Tunnel:   {tunnel_state}",
            f"Server:   {server_state}",
            (
                "Checked:  "
                f"{self.server_checked_at or 'not yet'}"
            ),
            (
                "SSH:      "
                f"{tunnel.user}@"
                f"{tunnel.hostname}:"
                f"{tunnel.port}"
            ),
        ]

        if tunnel.proxyjump:

            lines.append(
                f"Via:      {tunnel.proxyjump}"
            )

        lines.append(
            f"Alias:    {tunnel.alias}"
        )

        if tunnel.control_path:

            lines.append(
                f"Control:  {tunnel.control_path}"
            )

        lines.extend(
            [
                "",
                "Forwards:",
            ]
        )

        if tunnel.forwards:

            for forward in tunnel.forwards:

                lines.append(
                    "  "
                    + format_forward(
                        forward
                    )
                )

        else:

            lines.append(
                "  none"
            )

        self.details_label.set_text(
            "\n".join(
                lines
            )
        )

    # ==========================================================================
    # Busy
    # ==========================================================================

    def set_busy(
        self,
        busy: bool,
        message: str | None = None,
    ) -> None:

        self.busy = busy

        if busy:
            self.spinner.start()
        else:
            self.spinner.stop()

        self.tree.set_sensitive(
            not busy
        )

        has_selection = (
            self.selected_alias()
            is not None
        )

        self.toggle_button.set_sensitive(
            not busy
            and has_selection
        )

        self.info_button.set_sensitive(
            not busy
            and has_selection
        )

        self.disconnect_all_button.set_sensitive(
            not busy
        )

        self.refresh_button.set_sensitive(
            not busy
        )

        if message is not None:

            self.status_label.set_text(
                message
            )

    # ==========================================================================
    # Background worker
    # ==========================================================================

    def run_background(
        self,
        function,
        finished,
        failed=None,
    ) -> None:

        def worker() -> None:

            try:

                result = function()

            except Exception as exc:

                # Capture as string here.
                # Python clears the exception variable after except.
                message = (
                    f"{type(exc).__name__}: {exc}"
                )

                GLib.idle_add(
                    self.deliver_error,
                    failed,
                    message,
                )

                return

            GLib.idle_add(
                self.deliver_result,
                finished,
                result,
            )

        thread = threading.Thread(
            target=worker,
            daemon=True,
        )

        thread.start()

    def deliver_result(
        self,
        callback,
        result,
    ) -> bool:

        callback(
            result
        )

        return False

    def deliver_error(
        self,
        callback,
        message: str,
    ) -> bool:

        if callback is not None:

            callback(
                message
            )

        else:

            self.background_failed(
                message
            )

        return False

    def background_failed(
        self,
        message: str,
    ) -> None:

        self.set_busy(
            False,
            f"ERROR: {message}",
        )

        self.show_error(
            message
        )

    # ==========================================================================
    # Server snapshot
    # ==========================================================================

    def refresh_snapshot(
        self,
        *_args,
    ) -> bool:

        if self.busy:
            return False

        self.set_busy(
            True,
            "Checking SSH server reachability...",
        )

        self.snapshot_label.set_text(
            "Server snapshot: checking..."
        )

        def job():

            tunnels = load_all_tunnels()

            tunnel_states = {
                tunnel.alias: runtime_state(
                    tunnel
                )
                for tunnel in tunnels
            }

            server_states = probe_server_states(
                tunnels,
                tunnel_states=tunnel_states,
                timeout=3.0,
                max_workers=3,
            )

            checked_at = (
                datetime.now()
                .strftime("%H:%M:%S")
            )

            return (
                tunnels,
                tunnel_states,
                server_states,
                checked_at,
            )

        self.run_background(
            job,
            self.snapshot_finished,
        )

        return False

    def snapshot_finished(
        self,
        result,
    ) -> None:

        (
            tunnels,
            tunnel_states,
            server_states,
            checked_at,
        ) = result

        preserve_alias = (
            self.selected_alias()
        )

        self.tunnels = tunnels
        self.tunnel_states = tunnel_states
        self.server_states = server_states
        self.server_checked_at = checked_at

        self.snapshot_label.set_text(
            f"Server snapshot: {checked_at}"
        )

        self.set_busy(
            False,
            (
                "Server reachability updated "
                f"at {checked_at}"
            ),
        )

        self.reload_rows(
            preserve_alias=preserve_alias
        )

        self.update_details()

    def on_refresh_clicked(
        self,
        _button,
    ) -> None:

        self.refresh_snapshot()

    # ==========================================================================
    # Cheap tunnel refresh
    # ==========================================================================

    def local_tunnel_refresh(
        self,
    ) -> bool:

        if (
            self.busy
            or self.local_refresh_running
        ):
            return True

        self.local_refresh_running = True

        tunnels = list(
            self.tunnels
        )

        def job():

            return {
                tunnel.alias: runtime_state(
                    tunnel
                )
                for tunnel in tunnels
            }

        self.run_background(
            job,
            self.local_tunnel_refresh_finished,
            self.local_tunnel_refresh_failed,
        )

        return True

    def local_tunnel_refresh_finished(
        self,
        states,
    ) -> None:

        self.local_refresh_running = False

        alias = self.selected_alias()

        self.tunnel_states.update(
            states
        )

        self.reload_rows(
            preserve_alias=alias
        )

        self.update_details()

    def local_tunnel_refresh_failed(
        self,
        message: str,
    ) -> None:

        self.local_refresh_running = False

        self.status_label.set_text(
            f"Tunnel status refresh failed: {message}"
        )

    # ==========================================================================
    # Connect / Disconnect
    # ==========================================================================

    def on_row_activated(
        self,
        _tree,
        _path,
        _column,
    ) -> None:

        self.toggle_selected()

    def on_toggle_clicked(
        self,
        _button,
    ) -> None:

        self.toggle_selected()

    def toggle_selected(
        self,
    ) -> None:

        if self.busy:
            return

        alias = self.selected_alias()

        if alias is None:
            return

        state = self.tunnel_states.get(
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

        self.set_busy(
            True,
            f"{verb} {display_name(alias)}...",
        )

        def job():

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

            new_state = runtime_state(
                tunnel
            )

            return (
                alias,
                result,
                new_state,
            )

        self.run_background(
            job,
            self.toggle_finished,
        )

    def toggle_finished(
        self,
        payload,
    ) -> None:

        (
            alias,
            result,
            new_state,
        ) = payload

        self.tunnel_states[
            alias
        ] = new_state

        if result.ok:

            self.set_busy(
                False,
                (
                    f"{display_name(alias)}: "
                    f"{result.message}"
                ),
            )

        else:

            text = result.message

            if result.details:

                text += (
                    "\n\n"
                    + "\n".join(
                        result.details
                    )
                )

            self.set_busy(
                False,
                (
                    f"ERROR: "
                    f"{display_name(alias)}: "
                    f"{result.message}"
                ),
            )

            self.show_error(
                text
            )

        # Server snapshot is NOT re-probed.
        # UP itself is displayed as ONLINE.
        self.reload_rows(
            preserve_alias=alias
        )

        self.update_details()

    # ==========================================================================
    # Disconnect All
    # ==========================================================================

    def on_disconnect_all_clicked(
        self,
        _button,
    ) -> None:

        if self.busy:
            return

        self.set_busy(
            True,
            "Disconnecting all Nexus tunnels...",
        )

        def job():

            result = disconnect_all()

            tunnels = load_all_tunnels()

            states = {
                tunnel.alias: runtime_state(
                    tunnel
                )
                for tunnel in tunnels
            }

            return (
                result,
                tunnels,
                states,
            )

        self.run_background(
            job,
            self.disconnect_all_finished,
        )

    def disconnect_all_finished(
        self,
        payload,
    ) -> None:

        (
            result,
            tunnels,
            states,
        ) = payload

        preserve_alias = (
            self.selected_alias()
        )

        self.tunnels = tunnels
        self.tunnel_states = states

        if result.ok:

            self.set_busy(
                False,
                result.message,
            )

        else:

            text = result.message

            if result.details:

                text += (
                    "\n\n"
                    + "\n".join(
                        result.details
                    )
                )

            self.set_busy(
                False,
                f"ERROR: {result.message}",
            )

            self.show_error(
                text
            )

        self.reload_rows(
            preserve_alias=preserve_alias
        )

        self.update_details()

    # ==========================================================================
    # Info
    # ==========================================================================

    def on_info_clicked(
        self,
        _button,
    ) -> None:

        alias = self.selected_alias()

        if alias is None:
            return

        tunnel = self.tunnel_by_alias(
            alias
        )

        if tunnel is None:
            return

        tunnel_state = self.tunnel_states.get(
            alias,
            "DOWN",
        )

        server_state = self.effective_server_state(
            alias
        )

        lines = [
            f"Tunnel:   {tunnel_state}",
            f"Server:   {server_state}",
            (
                "Checked:  "
                f"{self.server_checked_at or 'not yet'}"
            ),
            (
                "SSH:      "
                f"{tunnel.user}@"
                f"{tunnel.hostname}:"
                f"{tunnel.port}"
            ),
        ]

        if tunnel.proxyjump:

            lines.append(
                f"Via:      {tunnel.proxyjump}"
            )

        lines.append(
            f"Alias:    {tunnel.alias}"
        )

        if tunnel.control_path:

            lines.append(
                f"Control:  {tunnel.control_path}"
            )

        lines.extend(
            [
                "",
                "FORWARDS",
                "",
            ]
        )

        if tunnel.forwards:

            for forward in tunnel.forwards:

                lines.append(
                    format_forward(
                        forward
                    )
                )

        else:

            lines.append(
                "None"
            )

        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
            message_type=Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.CLOSE,
            text=display_name(alias),
        )

        dialog.format_secondary_text(
            "\n".join(
                lines
            )
        )

        dialog.run()
        dialog.destroy()

    # ==========================================================================
    # Error
    # ==========================================================================

    def show_error(
        self,
        text: str,
    ) -> None:

        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text="Nexus",
        )

        dialog.format_secondary_text(
            text
        )

        dialog.run()
        dialog.destroy()


# ==============================================================================
# Main
# ==============================================================================

def main() -> int:

    window = NexusWindow()

    window.show_all()

    Gtk.main()

    return 0


if __name__ == "__main__":

    sys.exit(
        main()
    )
