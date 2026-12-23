//! The parts that every dialog shares, and the only way to put a button around one.
//!
//! Dialogs follow the GNOME guidelines, with one exception for the keyboard:
//!
//! - The title bar starts with Back, then what acts on the whole view, such as Browse or Clear All.
//! - It ends with Close and nothing else to press.
//! - The footer shows the keys that work. It ends with the main action, which the guidelines would
//!   put in the title bar, so that the button is beside its key. There is one at most. It never
//!   navigates, and it turns insensitive instead of changing its label.
//! - A list has no main action, because choosing a row is what it is for. Neither have settings
//!   that apply at once.

use super::monitor_width;
use crate::shell::Shell;
use adw::prelude::*;
use gtk::gdk;

/// The height of one line of key hints.
const HINTS: i32 = 24;

/// A dialog's natural width follows its monitor.
#[derive(Clone, Copy)]
pub enum Width {
    Regular,
    Compact,
}

impl Width {
    fn on(self, shell: &Shell) -> i32 {
        let name = shell.view.with(|view| view.focused_output().map(|output| output.name.clone()));
        let monitors = gdk::Display::default().expect("GTK has started").monitors();
        let monitor = monitors
            .iter::<gdk::Monitor>()
            .flatten()
            .find(|monitor| monitor.connector().map(String::from) == name);
        let width = monitor_width(monitor.as_ref());
        match self {
            Self::Regular => (width / 2).clamp(588, 828),
            Self::Compact => (width / 3).clamp(400, 480),
        }
    }
}

pub fn dialog(shell: &Shell, title: &str, width: Width, content: &impl IsA<gtk::Widget>) -> adw::Dialog {
    adw::Dialog::builder().title(title).content_width(width.on(shell)).child(content).build()
}

/// What a dialog is for, as the button at the end of its footer.
pub struct MainAction(gtk::Button);

impl MainAction {
    pub fn new(label: &str) -> Self {
        let classes = ["suggested-action"];
        Self(gtk::Button::builder().label(label).css_classes(classes).receives_default(true).build())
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
        if shell.theme.metrics.start_titles {
            header.set_title_widget(Some(&gtk::Box::new(gtk::Orientation::Horizontal, 0)));
            // Titles are short, and Pango would cut one with letter spacing.
            let title = super::label(title, &["dialog-title"]);
            title.set_ellipsize(gtk::pango::EllipsizeMode::None);
            header.pack_start(&title);
            if !detail.is_empty() {
                header.pack_start(&super::label(detail, &["dialog-path"]));
            }
        } else {
            header.set_title_widget(Some(&adw::WindowTitle::new(title, detail)));
        }
        let footer = gtk::Box::builder().css_classes(["toolbar", "dialog-footer"]).build();
        footer.append(&hints.clip);
        match main {
            Some(main) => footer.append(&main.0),
            None => footer.append(&hints.end),
        }
        let root = adw::ToolbarView::new();
        root.add_top_bar(&header);
        root.set_content(Some(content));
        root.add_bottom_bar(&footer);
        Self { root, header }
    }

    /// Add something that acts on the whole view.
    pub fn view_action(&self, button: &impl IsA<gtk::Button>) {
        self.header.pack_start(button.as_ref());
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
        Self { clip, keys, end: gtk::Box::builder().css_classes(["key-hints", "end"]).build() }
    }
}

impl Hints {
    /// Show these keys. A page has to have the hints already.
    pub fn set(&self, hints: &[(&str, String)]) {
        self.keys.remove_all();
        while let Some(hint) = self.end.first_child() {
            self.end.remove(&hint);
        }
        for (key, action) in hints {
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
    }
}
