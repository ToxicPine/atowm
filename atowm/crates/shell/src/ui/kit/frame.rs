//! The parts that every dialog shares, and the only way to put a button around one.
//!
//! Dialogs follow the GNOME guidelines, with one exception for the keyboard:
//!
//! - The title bar starts with Back or a button that leads somewhere else, such as Browse. If the
//!   dialog shows something that can be off, its switch is there instead.
//! - It ends with Close and nothing else to press. A spinner beside it stands for work that the
//!   dialog waits for.
//! - The footer shows the keys that work. It ends with the main action, which the guidelines would
//!   put in the title bar, so that the button is beside its key. There is one at most. It never
//!   navigates, and it turns insensitive instead of changing its label.
//! - The main action finishes the dialog. In a list, choosing a row does that, so the button is
//!   for the whole list, such as Clear All. One that removes things has the destructive style. Settings
//!   that apply at once have none.
//! - A dialog with several pages names them at the bottom, above the footer, as libadwaita's own
//!   preferences do in a narrow window. ← and → go from one to the next.
//! - Each row shows its own value. Nothing below a form repeats or explains it, and an error is a
//!   notification, which appears above the dialog.

use super::{monitor_of, monitor_width};
use crate::shell::Shell;
use adw::prelude::*;
use atowm_core::keys::tip;
use gtk::gdk;
use std::{cell::RefCell, rc::Rc};

/// The height of one line of key hints.
const HINTS: i32 = 24;

/// A dialog's natural width follows its monitor.
#[derive(Clone, Copy)]
pub enum Width {
    Regular,
    Compact,
}

impl Width {
    pub fn on(self, monitor: Option<&gdk::Monitor>) -> i32 {
        let width = monitor_width(monitor);
        match self {
            Self::Regular => (width / 2).clamp(588, 828),
            Self::Compact => (width / 3).clamp(400, 480),
        }
    }
}

pub fn dialog(shell: &Shell, title: &str, width: Width, content: &impl IsA<gtk::Widget>) -> adw::Dialog {
    let dialog = adw::Dialog::builder().title(title).child(content).build();
    dialog.set_content_width(width.on(shell.focused_monitor().as_ref()));
    // A button in the bar opens it on its own monitor.
    dialog.connect_root_notify(move |dialog| {
        if let Some(monitor) = monitor_of(dialog) {
            dialog.set_content_width(width.on(Some(&monitor)));
        }
    });
    dialog
}

/// What a dialog is for, as the button at the end of its footer.
pub struct MainAction(gtk::Button);

impl MainAction {
    pub fn new(label: &str) -> Self {
        let classes = ["suggested-action"];
        Self(gtk::Button::builder().label(label).css_classes(classes).receives_default(true).build())
    }

    /// Removes a whole list. Enter is for the selected row, so this is not the default.
    pub fn destructive(label: &str) -> Self {
        Self(gtk::Button::builder().label(label).css_classes(["destructive-action"]).build())
    }

    /// Clearing a list is one step up from Delete, which removes a row.
    pub fn on_delete(&self, page: &impl IsA<gtk::Widget>) {
        self.set_tooltip_text(Some("Ctrl+Shift+Delete"));
        for key in ["<Control><Shift>Delete", "<Control><Shift>KP_Delete"] {
            let button = self.downgrade();
            super::on_key(page, key, move || {
                if let Some(button) = button.upgrade().filter(|button| button.is_sensitive()) {
                    button.emit_clicked();
                }
            });
        }
    }
}

impl std::ops::Deref for MainAction {
    type Target = gtk::Button;

    fn deref(&self) -> &gtk::Button {
        &self.0
    }
}

/// A title bar, some content and a footer.
pub struct Page {
    pub root: adw::ToolbarView,
    header: adw::HeaderBar,
    lead: gtk::Box,
    spinner: adw::Spinner,
    bottom: gtk::Box,
}

impl Page {
    pub fn new(
        shell: &Shell,
        title: &str,
        detail: &str,
        content: &impl IsA<gtk::Widget>,
        hints: &Hints,
        main: Option<&MainAction>,
    ) -> Self {
        let header = adw::HeaderBar::new();
        // Before a title that also stands at the start.
        let lead = gtk::Box::builder().css_classes(["header-lead"]).visible(false).build();
        header.pack_start(&lead);
        if shell.theme.layout.start_titles {
            header.set_title_widget(Some(&gtk::Box::new(gtk::Orientation::Horizontal, 0)));
            // Titles are short, and Pango would cut one with letter spacing.
            let title = super::label(title, &["dialog-title"]);
            title.set_ellipsize(gtk::pango::EllipsizeMode::None);
            header.pack_start(&title);
            if !detail.is_empty() {
                header.pack_start(&super::label(detail, &["dialog-path", "caption"]));
            }
        } else {
            header.set_title_widget(Some(&adw::WindowTitle::new(title, detail)));
        }
        let spinner = adw::Spinner::builder().css_classes(["header-spinner"]).visible(false).build();
        header.pack_end(&spinner);
        let footer = gtk::Box::builder().css_classes(["toolbar", "dialog-footer"]).build();
        footer.append(&hints.clip);
        match main {
            Some(main) => footer.append(&main.0),
            None => footer.append(&hints.end),
        }
        let root = adw::ToolbarView::new();
        root.add_top_bar(&header);
        root.set_content(Some(content));
        let bottom = gtk::Box::builder().orientation(gtk::Orientation::Vertical).build();
        bottom.append(&footer);
        root.add_bottom_bar(&bottom);
        Self { root, header, lead, spinner, bottom }
    }

    /// Add a button that leads somewhere else.
    pub fn navigation(&self, button: &impl IsA<gtk::Button>) {
        let button = button.as_ref();
        button.set_valign(gtk::Align::Center);
        self.lead(button.upcast_ref());
    }

    /// Name the pages of the content above the footer.
    pub fn pages(&self, stack: &adw::ViewStack) -> adw::ViewSwitcherBar {
        let pages = adw::ViewSwitcherBar::builder().stack(stack).reveal(true).build();
        self.bottom.prepend(&pages);
        pages
    }

    /// Add the switch for what the dialog shows. `text` is what it does while it is on.
    pub fn switch(&self, switch: &gtk::Switch, text: &str, key: &str) {
        switch.set_valign(gtk::Align::Center);
        switch.set_tooltip_text(Some(&if key.is_empty() { text.into() } else { tip(text, key) }));
        switch.update_property(&[gtk::accessible::Property::Label(text)]);
        self.lead(switch.upcast_ref());
    }

    fn lead(&self, widget: &gtk::Widget) {
        self.lead.append(widget);
        self.lead.set_visible(true);
    }

    /// Show that the dialog waits for something. An empty text ends that.
    pub fn working(&self, text: &str) {
        self.spinner.set_visible(!text.is_empty());
        self.spinner.set_tooltip_text(Some(text).filter(|text| !text.is_empty()));
    }

    /// Show a few words beside Close.
    pub fn note(&self, label: &gtk::Label) {
        self.header.pack_end(label);
    }
}

/// The keys that work now.
#[derive(Clone)]
pub struct Hints {
    clip: gtk::ScrolledWindow,
    keys: adw::WrapBox,
    /// Where Escape stands: at the far end, unless the main action is there.
    end: gtk::Box,
    shown: Rc<RefCell<Vec<(&'static str, String)>>>,
}

impl Default for Hints {
    fn default() -> Self {
        // Hints that do not fit wrap to a second line, which stays out of sight.
        let keys = adw::WrapBox::builder().css_classes(["key-hints"]).line_spacing(HINTS).build();
        let clip = gtk::ScrolledWindow::builder()
            .hscrollbar_policy(gtk::PolicyType::Never)
            .vscrollbar_policy(gtk::PolicyType::External)
            .min_content_height(HINTS)
            .max_content_height(HINTS)
            .valign(gtk::Align::Center)
            .hexpand(true)
            .can_target(false)
            .focusable(false)
            .child(&keys)
            .build();
        let end = gtk::Box::builder().css_classes(["key-hints", "end"]).build();
        Self { clip, keys, end, shown: Rc::default() }
    }
}

impl Hints {
    /// Show these keys. A page has to have the hints already.
    pub fn set(&self, hints: Vec<(&'static str, String)>) {
        if *self.shown.borrow() == hints {
            return;
        }
        self.keys.remove_all();
        while let Some(hint) = self.end.first_child() {
            self.end.remove(&hint);
        }
        for (key, action) in &hints {
            let hint = gtk::Box::builder().css_classes(["key-hint"]).build();
            for (text, classes) in [(*key, ["key", "caption"]), (action.as_str(), ["caption", "dimmed"])] {
                let label = super::label(text, &classes);
                label.set_ellipsize(gtk::pango::EllipsizeMode::None);
                hint.append(&label);
            }
            if *key == "Esc" && self.end.parent().is_some() {
                self.end.append(&hint);
            } else {
                self.keys.append(&hint);
            }
        }
        self.shown.replace(hints);
    }
}
