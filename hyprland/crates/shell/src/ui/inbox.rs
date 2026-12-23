//! Past notifications.

use super::{
    frame::Width,
    label,
    picker::{self, Choice, Options, Picker},
};
use crate::{app::Msg, shell::Shell};
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::notifications::{Notice, Origin, Reason, Urgency};
use atowm_theme::Icon;
use gtk::glib;
use std::rc::Rc;

pub fn dialog(shell: &Shell) -> adw::Dialog {
    let source = shell.clone();
    let picker = Picker::new(
        shell,
        Options {
            title: tr!("Notifications"),
            placeholder: Some(tr!("Search notifications")),
            empty: tr!("No notifications"),
            hints: vec![
                ("↑↓", tr!("Select")),
                ("Enter", tr!("Open")),
                ("Delete", tr!("Remove")),
                ("Esc", tr!("Close")),
            ],
            sections: false,
            list: Box::new(move |query| {
                let history = source.notifications.history.get();
                let found = history.into_iter().filter(|notice| {
                    picker::matches(&format!("{} {} {}", notice.app, notice.summary, notice.body), query)
                });
                found.map(|notice| choice(&source, notice)).collect()
            }),
        },
    );
    // A list measures its rows before they wrap, so leave room for a few messages.
    picker.scroll.set_min_content_height(260);
    let quiet = gtk::ToggleButton::builder()
        .icon_name(shell.theme.icon(Icon::NotificationsQuiet))
        .tooltip_text(tr!("Do Not Disturb"))
        .active(shell.notifications.quiet.get())
        .build();
    let state = shell.notifications.quiet.clone();
    quiet.connect_toggled(move |button| state.set(button.is_active()));
    picker.view_action(&quiet);
    let clear = gtk::Button::builder().label(tr!("Clear All")).build();
    let feed = shell.notifications.clone();
    clear.connect_clicked(move |_| feed.clear());
    picker.view_action(&clear);

    let refresh = picker.refresher();
    let watch = shell.notifications.history.subscribe(move |history: &Vec<Rc<Notice>>| {
        clear.set_sensitive(!history.is_empty());
        refresh(history);
    });
    let dialog = picker.dialog(shell, Width::Regular, vec![watch]);
    // They stay marked as new while the dialog is open.
    let feed = shell.notifications.clone();
    dialog.connect_closed(move |_| feed.read_all());
    dialog
}

pub fn source(notice: &Notice) -> String {
    match &notice.origin {
        Origin::Shell => tr!("Desktop"),
        _ if notice.app.is_empty() => tr!("Application"),
        _ => notice.app.clone(),
    }
}

fn choice(shell: &Shell, notice: Rc<Notice>) -> Choice {
    let (sender, feed, id) = (shell.clone(), shell.notifications.clone(), notice.id);
    let opens = notice.default_action().is_some() || matches!(notice.origin, Origin::Workspace(_));
    let drawn = shell.clone();
    Choice {
        name: format!("{}, {}", source(&notice), notice.summary),
        section: String::new(),
        draw: Rc::new(move || draw(&drawn, &notice)),
        choose: Rc::new(move |_| {
            if opens {
                sender.send(Msg::Notice(id, "default".into()));
            }
        }),
        remove: Some(Rc::new(move || feed.remove(id, Reason::Dismissed))),
    }
}

fn draw(shell: &Shell, notice: &Notice) -> gtk::Widget {
    let lines = gtk::Box::builder()
        .orientation(gtk::Orientation::Vertical)
        .css_classes(["notice-row"])
        .hexpand(true)
        .build();
    if notice.unread {
        lines.add_css_class("unread");
    }
    if notice.urgency == Urgency::Critical {
        lines.add_css_class("urgent");
    }
    let first = gtk::Box::builder().css_classes(["metadata"]).build();
    let from = label(&source(notice), &["source", "caption-heading"]);
    from.set_hexpand(true);
    first.append(&from);
    let time = glib::DateTime::from_unix_local(notice.time).and_then(|time| time.format("%H:%M"));
    first.append(&label(&time.unwrap_or_default(), &["time", "caption", "dimmed", "numeric"]));
    lines.append(&first);
    lines.append(&label(&notice.summary, &["subject", "heading"]));
    if !notice.body.is_empty() {
        let body = label(&notice.body, &["message"]);
        body.set_wrap(true);
        body.set_wrap_mode(gtk::pango::WrapMode::WordChar);
        body.set_lines(3);
        lines.append(&body);
    }
    let actions = gtk::Box::builder().css_classes(["notice-actions"]).build();
    for (key, title) in notice.actions.iter().filter(|(key, _)| key != "default") {
        let button = gtk::Button::builder().label(title).focusable(false).build();
        let (shell, id, key) = (shell.clone(), notice.id, key.clone());
        button.connect_clicked(move |_| shell.send(Msg::Notice(id, key.clone())));
        actions.append(&button);
    }
    if actions.first_child().is_some() {
        lines.append(&actions);
    }
    lines.upcast()
}
