"""The rail's four common shortcuts and the complete keyboard reference."""

from __future__ import annotations

from typing import TYPE_CHECKING

from atowm.session import outputs
from atowm.ui.bindings import Gdk, Gtk
from atowm.ui.overlay import Overlay
from atowm.ui.widgets import box, label

if TYPE_CHECKING:
    from atowm.session.shell import Shell

LEGEND = (
    ("Super+N", "Workspace"),
    ("Super+Enter", "Terminal"),
    ("Super+D", "Apps"),
    ("Super+/", "Help"),
)

LEFT = (
    (
        "Navigate",
        (
            ("Super+J", "Switch workspace"),
            ("Hold Super+G", "Show workspace numbers"),
            ("Hold Super+P", "Show pane numbers"),
            ("Hold Super+Backtick", "Show tab numbers"),
            ("1–9  /  0", "Focus target  /  next page"),
            ("Arrows  /  Enter", "Browse numbers  /  confirm"),
            ("Super+1–9", "Jump to a workspace"),
            ("Super+Tab", "Previous workspace"),
            ("Super+Arrows", "Focus a window"),
            ("Super+[  /  ]", "Previous  /  next tab"),
            ("Super+A  /  Z", "Parent  /  child container"),
        ),
    ),
    (
        "Session",
        LEGEND
        + (
            ("Super+Shift+N", "Home workspace"),
            ("Super+R", "Workspace history"),
            ("Super+I", "Notifications"),
            ("Super+Esc", "Hide previews"),
            ("Super+B", "Collapse / expand sidebar"),
            ("Super+Shift+E", "End session…"),
        ),
    ),
)

RIGHT = (
    (
        "Arrange windows",
        (
            ("Super+H", "Terminal beside"),
            ("Super+V", "Terminal below"),
            ("Super+T", "Terminal in a tab"),
            ("Super+Shift+Arrows", "Move window"),
            ("Super+Ctrl+Arrows", "Resize window"),
            ("Super+W / S / E", "Tabs  /  stack  /  split"),
            ("Super+Space", "Toggle floating"),
            ("Super+F", "Toggle fullscreen"),
            ("Super+Q", "Close window"),
            ("Super+Shift+Q", "Close workspace…"),
        ),
    ),
)

LEGACY_DISPLAY = (
    (
        "Independent display",
        (
            ("Ctrl+Alt+H / V", "Split beside  /  below"),
            ("Ctrl+Alt+T", "Terminal in a tab"),
            ("Ctrl+Alt+[ / ]", "Previous  /  next tab"),
            ("Ctrl+Alt+F", "Expand pane"),
            ("Ctrl+Alt+Esc", "Restore parent"),
            ("Ctrl+Alt+Q", "Close tab…"),
        ),
    ),
)


class Help(Overlay):
    def __init__(self, ui: Shell) -> None:
        monitor = outputs.focused(ui.window.get_display())
        narrow = monitor is not None and monitor.get_geometry().width < 850
        super().__init__(ui, "Keyboard shortcuts", "atowm-help", 480 if narrow else 820, ui.clear_help)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_propagate_natural_height(True)
        self.scroll.set_max_content_height(
            max(220, (monitor.get_geometry().height if monitor else 720) - 160)
        )
        grid = Gtk.Grid(column_spacing=28, row_spacing=3, column_homogeneous=True)
        grid.get_style_context().add_class("fields")
        y = 0
        right = RIGHT
        if ui.current and ui.current.agent:
            right += LEGACY_DISPLAY
        right += tuple(item.shortcuts for item in ui.bars.items.values() if item.shortcuts)
        for col, groups in enumerate((LEFT, right)):
            if not narrow:
                y = 0
            x = 0 if narrow else col
            for name, shortcuts in groups:
                title = label(name.upper(), "field")
                title.set_margin_top(11 if y else 0)
                grid.attach(title, x, y, 1, 1)
                y += 1
                for keys, description in shortcuts:
                    row = box(spacing=8, style="binding")
                    row.set_hexpand(True)
                    row.pack_start(label(description), True, True, 0)
                    row.add(label(keys, "combo"))
                    grid.attach(row, x, y, 1, 1)
                    y += 1
        self.scroll.add(grid)
        self.body.add(self.scroll)
        footer = box(style="actions")
        footer.pack_start(
            label(
                "Hold to reveal numbers. Use a digit or arrows and Enter. Release Super to cancel.",
                "keys",
            ),
            True,
            True,
            0,
        )
        footer.add(label("Esc   Close", "combo"))
        self.body.add(footer)
        self.show(self.close)

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        adjustment = self.scroll.get_vadjustment()
        page = adjustment.get_page_size()
        delta = {Gdk.KEY_Up: -36, Gdk.KEY_Down: 36, Gdk.KEY_Page_Up: -page, Gdk.KEY_Page_Down: page}.get(
            event.keyval
        )
        if delta:
            adjustment.set_value(adjustment.get_value() + delta)
            return True
        return super().key(win, event)
