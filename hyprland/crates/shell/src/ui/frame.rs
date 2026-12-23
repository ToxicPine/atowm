//! The parts that every dialog shares.

use super::monitor_width;
use crate::shell::Shell;
use adw::prelude::*;
use gtk::gdk;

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

/// A title bar, some content and a footer with the keys that work here.
pub fn page(
    shell: &Shell,
    title: &str,
    detail: &str,
    content: &impl IsA<gtk::Widget>,
    footer: &gtk::Box,
) -> (adw::ToolbarView, adw::HeaderBar) {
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
    let view = adw::ToolbarView::new();
    view.add_top_bar(&header);
    view.set_content(Some(content));
    view.add_bottom_bar(footer);
    (view, header)
}

pub fn footer(hints: &[(&str, String)], buttons: &[&gtk::Button]) -> gtk::Box {
    let footer = gtk::Box::builder().css_classes(["toolbar", "dialog-footer"]).build();
    let keys = gtk::Box::builder().hexpand(true).css_classes(["key-hints"]).build();
    for (key, action) in hints {
        let hint = gtk::Box::builder().css_classes(["key-hint"]).build();
        hint.append(&super::label(key, &["key", "caption"]));
        hint.append(&super::label(action, &["caption", "dimmed"]));
        keys.append(&hint);
    }
    // Let long translations run out of room instead of widening the dialog.
    let clip = gtk::ScrolledWindow::builder()
        .hscrollbar_policy(gtk::PolicyType::External)
        .vscrollbar_policy(gtk::PolicyType::Never)
        .hexpand(true)
        .can_target(false)
        .focusable(false)
        .child(&keys)
        .build();
    footer.append(&clip);
    for button in buttons {
        footer.append(*button);
    }
    footer
}
