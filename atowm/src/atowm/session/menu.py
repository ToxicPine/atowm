"""Power and session picker on the focused output."""

from __future__ import annotations

from typing import TYPE_CHECKING

from atowm.reading import Reading, Ready
from atowm.status.login import Action
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, Gtk
from atowm.ui.overlay import Overlay, Results
from atowm.ui.picker import PickerRows
from atowm.ui.widgets import (
    ALT,
    SHIFT,
    SHORTCUTS,
    KeyHints,
    TextLines,
    box,
    button,
    clipped_label,
    label,
    selection_index,
    watch_modifiers,
)

if TYPE_CHECKING:
    from atowm.session.shell import Shell

ICONS = {
    Action.SUSPEND: glyphs.MOON,
    Action.LOGOUT: glyphs.LOGOUT,
    Action.REBOOT: glyphs.RECOVER,
    Action.POWER_OFF: glyphs.POWER,
}


class SessionMenu(Overlay):
    compact = True

    def __init__(self, ui: Shell) -> None:
        super().__init__(ui, "Power & session", "atowm-session", ui.clear_prompt)
        self.session = ui.system.session
        self.pending: Action | None = None
        self.stack = Gtk.Stack(homogeneous=False)
        self.body.add(self.stack)
        self.menu = box(True)
        self.stack.add(self.menu)
        fields = box(True, style="fields")
        self.menu.add(fields)
        self.scroll = Results(ui.catalogue)
        fields.add(self.scroll)
        self.rows = PickerRows(self.scroll)
        self.rows.set_can_focus(True)
        self.rows.set_activate_on_single_click(True)
        self.actions: list[Action] = []
        self.numbers: dict[Action, Gtk.Label] = {}
        self.show_numbers = False
        watch_modifiers(self.menu, self.modifiers_changed)
        self.notes: dict[Action, Gtk.Label] = {}
        self.rows.connect("row-activated", lambda _, row: self.choose(self.actions[row.get_index()]))
        footer = box(spacing=12, style="actions")
        self.hints = KeyHints(clip=True)
        footer.pack_start(self.hints, True, True, 0)
        footer.add(KeyHints(("Esc", "Close")))
        self.menu.add(footer)

        self.review = box(True)
        self.stack.add(self.review)
        lines = TextLines("fields")
        self.question = label("", "taskTitle")
        lines.add(self.question)
        lines.add(label("Unsaved work may be lost.", "path"))
        self.review.add(lines)
        buttons = box(spacing=8, style="actions")
        buttons.pack_start(KeyHints(("Tab", "Move"), ("Esc", "Back"), clip=True), True, True, 0)
        self.cancel = button("Cancel", self.back, style="secondary")
        self.confirm = button("", self.accept, style="primary")
        buttons.add(self.cancel)
        buttons.add(self.confirm)
        self.review.add(buttons)
        self.confirmation_focus(self.cancel, self.confirm)
        self.window.connect("set-focus", lambda _, focus: self.update_hints(focus))
        self.rows.connect("row-selected", lambda *_: self.update_hints(self.window.get_focus()))

        for device in self.session.capabilities.values():
            unsubscribe = device.subscribe(self.display)
            self.window.connect("destroy", lambda _, stop=unsubscribe: stop())
        self.rows.select(0)
        self.show(self.rows)
        self.refit()

    def tab_order(self) -> tuple[Gtk.Widget, ...]:
        return (self.cancel, self.confirm) if self.pending else (self.rows,)

    def modifiers_changed(self, modifiers: int) -> None:
        self.show_numbers = modifiers == ALT
        for number in self.numbers.values():
            number.set_visible(self.show_numbers and len(self.actions) > 1)

    def update_hints(self, focus: Gtk.Widget | None) -> None:
        alt = ((f"Alt+1–{len(self.actions)}", "Select"),) if len(self.actions) > 1 else ()
        if focus is self.close:
            self.hints.set_hints(("Tab", "Actions"), ("Enter", "Close"), alt=alt)
        elif self.rows.get_selected_row() is None:
            self.hints.set_hints(("↑↓", "Select"), ("Tab", "Move"), alt=alt)
        elif len(self.actions) == 1:
            self.hints.set_hints(("Enter", "Choose"), ("Tab", "Move"))
        else:
            self.hints.set_hints(("↑↓", "Select"), ("Enter", "Choose"), ("Tab", "Move"), alt=alt)

    def content(self, action: Action) -> Gtk.Box:
        row = box(spacing=12)
        row.add(glyphs.Icon(ICONS[action], 20))
        row.add(label(action.value, "taskTitle"))
        note = self.notes[action] = clipped_label("", "appDetail", 1)
        note.set_xalign(1)
        row.pack_start(note, True, True, 0)
        self.numbers[action] = label("", "combo")
        self.numbers[action].set_no_show_all(True)
        row.add(self.numbers[action])
        return row

    def refit(self) -> None:
        super().refit()
        if not self.pending:
            self.page = self.rows.fit(self.scroll.height_limit(self.window, self.body))

    def display(self, _: Reading[str]) -> None:
        actions = [action for action in Action if self.session.available(action)]
        if actions != self.actions:
            row = self.rows.get_selected_row()
            selected = self.actions[row.get_index()] if row else None
            for removed in set(self.actions).difference(actions):
                del self.numbers[removed], self.notes[removed]
            self.actions = actions
            self.rows.replace(actions, self.content)
            for number, action in enumerate(actions, 1):
                self.numbers[action].set_text(str(number))
                self.numbers[action].set_visible(self.show_numbers and len(actions) > 1)
            if self.pending and self.pending not in actions:
                self.back()
            self.refit()
            # Only preselect on open. A disappearing confirmation must never
            # redirect the next Enter to another action such as Suspend.
            if selected in actions:
                self.rows.select(actions.index(selected))
            else:
                self.rows.unselect_all()
            self.update_hints(self.window.get_focus())
        for action, device in self.session.capabilities.items():
            if isinstance(device.current, Ready):
                note = "Authentication required" if device.current.value == "challenge" else ""
                self.notes[action].set_text(note)

    def choose(self, action: Action) -> None:
        if self.closing or self.pending or not self.session.available(action):
            return
        if action is Action.SUSPEND:
            self.dismiss(after=lambda: self.session.request(action))
            return
        self.pending = action
        self.question.set_text(f"{action.value} and close all apps?")
        self.confirm.set_label(action.value)
        self.stack.set_visible_child(self.review)
        self.cancel.grab_focus()
        self.close.set_tooltip_text("Close")

    def back(self, *_: object) -> None:
        self.pending = None
        self.stack.set_visible_child(self.menu)
        self.rows.grab_focus()
        self.close.set_tooltip_text("Close  ·  Esc")
        self.refit()

    def accept(self, *_: object) -> None:
        if action := self.pending:
            self.dismiss(after=lambda: self.session.request(action))

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = event.keyval
        digit = chr(Gdk.keyval_to_unicode(key))
        modifiers = event.state & (SHORTCUTS | SHIFT)
        if modifiers and not (modifiers == ALT and not self.pending and "0" <= digit <= "9"):
            return super().key(win, event)
        if self.pending:
            if key == Gdk.KEY_Escape:
                self.back()
                return True
            if key in (Gdk.KEY_Left, Gdk.KEY_Right):
                (self.cancel if key == Gdk.KEY_Left else self.confirm).grab_focus()
                return True
            return super().key(win, event)
        # Keep bare digits and the keypad working for practiced users.
        if "0" <= digit <= "9":
            index = int(digit) - 1
            self.rows.grab_focus()
            if len(self.actions) > 1 and 0 <= index < len(self.actions):
                self.rows.select(index)
            else:
                # Enter after a missing number must not run the previous selection.
                self.rows.unselect_all()
            return True
        row = self.rows.get_selected_row()
        if win.get_focus() != self.close and key in (
            Gdk.KEY_Return,
            Gdk.KEY_KP_Enter,
            Gdk.KEY_space,
            Gdk.KEY_KP_Space,
        ):
            if row:
                self.choose(self.actions[row.get_index()])
            return True
        current = row.get_index() if row else (0 if key == Gdk.KEY_Up else -1)
        index = selection_index(key, current, len(self.actions), self.page)
        if index is not None:
            self.rows.grab_focus()
            self.rows.select(index)
            return True
        return super().key(win, event)
