"""The rail's four common shortcuts and the complete keyboard reference."""

from __future__ import annotations

from typing import TYPE_CHECKING

from atowm.session import outputs
from atowm.status.capture import Source
from atowm.ui.bindings import Gdk, Gtk, Pango
from atowm.ui.overlay import Overlay
from atowm.ui.widgets import box, clipped_label, label

if TYPE_CHECKING:
    from atowm.session.shell import Shell
    from atowm.status.item import Shortcuts

LAUNCH = (
    ("Super+N", "Workspace"),
    ("Super+Enter", "Terminal"),
    ("Super+D", "Apps"),
)
HELP = ("Super+/", "Help")
LEGEND = (*LAUNCH, HELP)
DEVICES = {
    Source.MIC: ("Super+M", "Mute / unmute default microphone"),
    Source.CAMERA: ("Super+V", "Enable / disable cameras"),
}

LEFT = (
    (
        "Workspaces",
        (
            ("Super+↑ / ↓", "Browse workspaces"),
            ("Super+Space", "Search workspaces"),
            ("Super+1–9", "Jump by number"),
            ("Super+Tab", "Previous workspace"),
            ("Super+Shift+Q", "Close workspace…"),
        ),
    ),
    (
        "Numbered guides",
        (
            ("Hold Super", "Show workspace numbers"),
            ("Super+G", "Workspace guide"),
            ("Super+P", "Pane guide"),
            ("Super+Backtick", "Tab guide"),
        ),
    ),
    (
        "Guide controls",
        (
            ("Arrows", "Browse with guide keys held"),
            ("Enter", "Select with guide keys held"),
            ("1–9", "Select by number"),
            ("0", "Next page"),
            ("Release Super", "Switch after browsing"),
            ("Esc", "Cancel selection"),
        ),
    ),
    (
        "Terminals",
        (
            ("Super+\\", "Open beside"),
            ("Super+−", "Open below"),
            ("Super+T", "Open in a tab"),
        ),
    ),
    (
        "Launch",
        (
            *LAUNCH,
            ("Super+Shift+N", "Home workspace"),
            ("Super+R", "Workspace history"),
        ),
    ),
    ("Devices", tuple(DEVICES.values())),
)

RIGHT = (
    (
        "Focus and tabs",
        (
            ("Super+← or Super+[", "Previous tab"),
            ("Super+→ or Super+]", "Next tab"),
            ("Super+H J K L", "Focus left, down, up, right"),
            ("Super+A", "Focus parent container"),
            ("Super+Z", "Focus child container"),
        ),
    ),
    (
        "Layouts",
        (
            ("Super+W", "Tabbed layout"),
            ("Super+S", "Stacked layout"),
            ("Super+E", "Toggle split direction"),
        ),
    ),
    (
        "Windows",
        (
            ("Super+Shift+Arrows", "Move window"),
            ("Super+Ctrl+Arrows", "Resize window"),
            ("Super+Shift+Space", "Toggle floating"),
            ("Super+F", "Toggle fullscreen"),
            ("Super+Q", "Close window"),
        ),
    ),
    (
        "Session",
        (
            HELP,
            ("Super+C", "System controls"),
            ("Super+Shift+B", "Power mode"),
            ("Super+I", "Notifications"),
            ("Super+Esc", "Hide previews"),
            ("Super+B", "Toggle sidebar"),
            ("Super+Shift+E", "End session…"),
        ),
    ),
)

LEGACY_DISPLAY = (
    (
        "Independent display",
        (
            ("Ctrl+Alt+H / V", "Split beside / below"),
            ("Ctrl+Alt+T", "Terminal in a tab"),
            ("Ctrl+Alt+[ / ]", "Previous / next tab"),
            ("Ctrl+Alt+F", "Expand pane"),
            ("Ctrl+Alt+Esc", "Restore parent"),
            ("Ctrl+Alt+Q", "Close tab…"),
        ),
    ),
)


def section(shortcuts: Shortcuts) -> Gtk.Box:
    name, bindings = shortcuts
    group = box(True)
    heading = box(spacing=10, style="shortcutHeading")
    heading.add(clipped_label(name.upper(), "field", 30))
    rule = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
    rule.set_valign(Gtk.Align.CENTER)
    heading.pack_start(rule, True, True, 0)
    group.add(heading)
    for keys, description in bindings:
        row = box(spacing=8, style="binding")
        action = clipped_label(" ".join(description.splitlines()), "description", 1)
        action.set_single_line_mode(False)
        action.set_line_wrap(True)
        action.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        action.set_lines(2)
        row.pack_start(action, True, True, 0)
        combo = clipped_label(keys, "combo", 22)
        combo.set_valign(Gtk.Align.CENTER)
        row.add(combo)
        group.add(row)
    return group


class Help(Overlay):
    def __init__(self, ui: Shell) -> None:
        monitor = outputs.focused(ui.window.get_display())
        geometry = monitor.get_geometry() if monitor else None
        width = 828
        narrow = geometry is not None and geometry.width < width + 32
        if geometry and narrow:
            width = min(480, geometry.width - 32)
        super().__init__(ui, "Keyboard shortcuts", "atowm-help", width, ui.clear_help, monitor)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_overlay_scrolling(False)
        self.scroll.set_propagate_natural_height(True)
        self.scroll.set_max_content_height(max(140, (geometry.height if geometry else 720) - 140))

        left = LEFT + LEGACY_DISPLAY if ui.current and ui.current.agent else LEFT
        right = RIGHT + tuple(item.shortcuts for item in ui.bars.items.values() if item.shortcuts)
        columns = box(spacing=32, style="fields")
        columns.set_homogeneous(True)
        sections = (left + right,) if narrow else (left, right)
        for groups in sections:
            column = box(True, spacing=10)
            for group in groups:
                column.add(section(group))
            columns.pack_start(column, True, True, 0)
        self.scroll.add(columns)
        self.body.add(self.scroll)
        footer = box(spacing=8, style="actions")
        hint = clipped_label("", "keys", 1)

        def update_hint(scroll: Gtk.Adjustment) -> None:
            if scroll.get_upper() > scroll.get_page_size():
                hint.set_text("↑ ↓ Scroll   PgUp/Dn Page   Home/End Jump")
            else:
                hint.set_text("Super is the Windows or Command key.")

        self.scroll.get_vadjustment().connect("changed", update_hint)
        footer.pack_start(hint, True, True, 0)
        footer.add(label("Esc   Close", "combo"))
        self.body.add(footer)
        self.show(self.close)

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        adjustment = self.scroll.get_vadjustment()
        page = adjustment.get_page_size()
        if event.keyval in (Gdk.KEY_Home, Gdk.KEY_End):
            adjustment.set_value(0 if event.keyval == Gdk.KEY_Home else adjustment.get_upper() - page)
            return True
        delta = {Gdk.KEY_Up: -36, Gdk.KEY_Down: 36, Gdk.KEY_Page_Up: -page, Gdk.KEY_Page_Down: page}.get(
            event.keyval
        )
        if delta:
            adjustment.set_value(adjustment.get_value() + delta)
            return True
        return super().key(win, event)
