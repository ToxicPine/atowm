"""The rail's four common shortcuts and the complete keyboard reference."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from atowm_common.gtk import wrap_body

from atowm.keybindings import HELP, LAUNCH, Keybindings, Rows
from atowm.ui.bindings import Gdk, Gtk
from atowm.ui.overlay import Overlay, VerticalScroll
from atowm.ui.widgets import KeyHints, box, clipped_label

if TYPE_CHECKING:
    from atowm.session.shell import Shell
    from atowm.status.item import Shortcuts


def reference(keys: Keybindings) -> tuple[tuple[Shortcuts, ...], tuple[Shortcuts, ...]]:
    rows = keys.rows
    numbers = rows(*((f"workspace{i}", f"Select number {i}") for i in range(1, 10)))
    # Collapse a complete consecutive run only when every digit still agrees.
    if len(numbers) == 9 and all(
        keys.labels[f"workspace{i}"] == [numbers[0][0][:-1] + str(i)] for i in range(1, 10)
    ):
        numbers = ((numbers[0][0] + "–9", "Select by number"),)
    hold = keys.first("guideHold")
    guides = rows(("workspaces", "Workspace guide"), ("panes", "Pane guide"), ("tabs", "Tab guide"))
    steps = rows(
        ("previousWorkspace", "Browse previous workspace"), ("nextWorkspace", "Browse next workspace")
    )
    navigation: Rows = ()
    if guides:
        navigation = (
            ("Arrows", "Browse with guide keys held"),
            ("Enter", "Select with guide keys held"),
        )
    if hold or guides or steps:
        navigation += (
            *rows(("nextPage", "Next page")),
            ("Release Super", "Switch after browsing"),
            ("Esc", "Cancel selection"),
        )
    left = (
        (
            "Workspaces",
            (
                *steps,
                *rows(
                    ("switch", "Search workspaces"),
                    ("back", "Previous workspace"),
                    ("closeWorkspace", "Close workspace…"),
                ),
                *numbers,
            ),
        ),
        ("Numbered guides", (((f"Hold {hold}", "Show workspace numbers"),) if hold else ()) + guides),
        ("Guide controls", navigation),
        (
            "Terminals",
            rows(("horizontal", "Open beside"), ("vertical", "Open below"), ("tab", "Open in a tab")),
        ),
        (
            "Launch",
            rows(
                *LAUNCH,
                ("takeAction", "Take Action"),
                ("home", "Home workspace"),
                ("history", "Workspace history"),
                ("recover", "Recover remote windows"),
            ),
        ),
        (
            "Devices",
            rows(
                ("keyboard", "Keyboard input"),
                ("microphone", "Mute / unmute default microphone"),
                ("camera", "Enable / disable cameras"),
            ),
        ),
    )

    def directions(action: str, title: str) -> Rows:
        names = ("Left", "Down", "Up", "Right")
        group = rows(*((action + d, f"{title} {d.lower()}") for d in names))
        if len(group) == 4 and all(len(keys.labels[action + d]) == 1 for d in names):
            prefix = group[0][0].removesuffix("Left")
            if all(key == prefix + d for (key, _), d in zip(group, names, strict=True)):
                return ((prefix + "Arrows", title),)
        return group

    right = (
        (
            "Focus and tabs",
            (
                *rows(("previousTab", "Previous tab"), ("nextTab", "Next tab")),
                *directions("focus", "Focus"),
                *rows(
                    ("focusParent", "Focus parent container"), ("focusChild", "Focus child container")
                ),
            ),
        ),
        (
            "Layouts",
            rows(
                ("tabbed", "Tabbed layout"),
                ("stacking", "Stacked layout"),
                ("split", "Toggle split direction"),
            ),
        ),
        (
            "Windows",
            (
                *directions("move", "Move window"),
                *directions("resize", "Resize window"),
                *rows(
                    ("floating", "Toggle floating"),
                    ("fullscreen", "Toggle fullscreen"),
                    ("closeWindow", "Close window"),
                ),
            ),
        ),
        (
            "Session",
            rows(
                HELP,
                ("controls", "System controls"),
                ("power", "Power mode"),
                ("inbox", "Notifications"),
                ("hideNotifications", "Hide previews"),
                ("sidebar", "Toggle sidebar"),
            )
            + (() if keys.nested else rows(("session", "Power & session"))),
        ),
    )
    if keys.nested:
        right += (
            (
                "Nested window",
                rows(
                    ("nestedFullscreen", "Toggle desktop fullscreen"), ("session", "Exit nested desktop")
                ),
            ),
        )
    return left, right


CLIPBOARD = (
    ("Ctrl+↑ ↓", "Scroll clip preview"),
    ("Ctrl+P", "Pin or unpin selection"),
    ("Ctrl+Shift+P", "Pause or resume history"),
    ("Ctrl+Shift+Delete", "Clear history…"),
)


def section(shortcuts: Shortcuts) -> Gtk.Box:
    name, bindings = shortcuts
    group = box(True, 2)
    heading = box(spacing=10, style="shortcutHeading")
    heading.add(clipped_label(name.upper(), "field", 30))
    rule = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
    rule.set_valign(Gtk.Align.CENTER)
    heading.pack_start(rule, True, True, 0)
    group.add(heading)
    for keys, description in bindings:
        row = box(spacing=8, style="binding")
        action = clipped_label(" ".join(description.splitlines()), "description", 1)
        wrap_body(action)
        action.set_lines(2)
        row.pack_start(action, True, True, 0)
        combo = box(True, 2)
        for shortcut in keys.splitlines():
            item = clipped_label(shortcut, "combo", 22)
            item.set_xalign(1)
            combo.add(item)
        combo.set_valign(Gtk.Align.CENTER)
        row.add(combo)
        group.add(row)
    return group


TWO_COLUMNS = 720


class Help(Overlay):
    def __init__(self, ui: Shell) -> None:
        super().__init__(ui, "Keyboard shortcuts", "atowm-help", ui.clear_help)
        self.scroll = VerticalScroll()
        self.scroll.get_style_context().add_class("helpScroll")
        self.scroll.set_propagate_natural_height(True)

        left, right = reference(ui.keys)
        right += tuple(item.shortcuts for item in ui.items.values() if item.shortcuts)
        if ui.clipboard:
            right += (
                ("Clipboard", (*ui.keys.rows(("clipboard", "Search clipboard history")), *CLIPBOARD)),
            )
        columns = box(spacing=32, style="fields")
        self.columns = columns
        self.refit()
        for groups in (left, right):
            column = box(True, spacing=16)
            for group in groups:
                if group[1]:
                    column.add(section(group))
            columns.pack_start(column, True, True, 0)
        self.scroll.add(columns)
        self.body.add(self.scroll)
        footer = box(spacing=12, style="actions")
        hint = KeyHints(clip=True)

        def update_hint(scroll: Gtk.Adjustment) -> None:
            if scroll.get_upper() > scroll.get_page_size():
                hint.set_hints(("↑↓", "Scroll"), ("PgUp/Dn", "Page"), ("Home/End", "Jump"))
            else:
                hint.set_note(
                    "Super is the Option key. Command belongs to applications."
                    if sys.platform == "darwin"
                    else "Super is the Windows or Command key."
                )

        self.scroll.get_vadjustment().connect("changed", update_hint)
        footer.pack_start(hint, True, True, 0)
        footer.add(KeyHints(("Esc", "Close")))
        self.body.add(footer)
        self.show(self.close)

    def refit(self) -> None:
        output = self.output
        super().refit()
        narrow = self.body.width < TWO_COLUMNS
        self.columns.set_orientation(Gtk.Orientation.VERTICAL if narrow else Gtk.Orientation.HORIZONTAL)
        self.columns.set_homogeneous(not narrow)
        self.columns.set_spacing(16 if narrow else 32)
        self.scroll.set_max_content_height(max(140, (output.height if output else 720) - 180))

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        if self.scroll.scroll_key(event.keyval, 36):
            return True
        return super().key(win, event)
