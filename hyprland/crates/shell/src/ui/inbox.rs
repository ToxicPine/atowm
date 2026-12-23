//! Past notifications.

use super::{
    frame::{MainAction, Width},
    picker::{self, Choice, Options, Picker, Shape},
    unfolding::{self, Entry},
};
use crate::{app::Msg, shell::Shell};
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::notifications::{Notice, Origin, Reason, Urgency};
use gtk::glib;
use std::{cell::RefCell, collections::HashSet, rc::Rc};

pub fn dialog(shell: &Shell) -> adw::Dialog {
    // They stay marked as new until they open, or the dialog closes.
    let (source, seen) = (shell.clone(), Rc::new(RefCell::new(HashSet::new())));
    let clear = MainAction::destructive(&tr!("Clear All"));
    let picker = Picker::with_action(
        shell,
        Options {
            title: tr!("Notifications"),
            placeholder: Some(tr!("Search notifications")),
            empty: tr!("No notifications"),
            hints: vec![
                ("↑↓", tr!("Select")),
                ("Enter", tr!("Open")),
                ("Tab", tr!("Actions")),
                ("Delete", tr!("Remove")),
                ("Esc", tr!("Close")),
            ],
            sections: false,
            entries: true,
            list: Box::new(move |query| {
                let history = source.notifications.history.get();
                let found = history.into_iter().filter(|notice| {
                    picker::matches(&format!("{} {} {}", notice.app, notice.summary, notice.body), query)
                });
                found.map(|notice| choice(&source, notice, &seen)).collect()
            }),
        },
        Some(&clear),
    );
    let show = gtk::Switch::builder().active(!shell.notifications.quiet.get()).build();
    let state = shell.notifications.quiet.clone();
    show.connect_active_notify(move |switch| state.set(!switch.is_active()));
    picker.page.switch(&show, &tr!("Show new notifications"), "");
    let feed = shell.notifications.clone();
    clear.connect_clicked(move |_| feed.clear());

    let refresh = picker.refresher();
    let watch = shell.notifications.history.subscribe(move |history: &Vec<Rc<Notice>>| {
        clear.set_sensitive(!history.is_empty());
        refresh(history);
    });
    let dialog = picker.dialog(shell, Width::Regular, vec![watch]);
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

fn choice(shell: &Shell, notice: Rc<Notice>, seen: &Rc<RefCell<HashSet<u32>>>) -> Choice {
    let (sender, feed, id) = (shell.clone(), shell.notifications.clone(), notice.id);
    let opens = notice.default_action().is_some() || matches!(notice.origin, Origin::Workspace(_));
    let actions = notice.actions.iter().filter(|(key, _)| key != "default").map(|(key, title)| {
        let (shell, key) = (shell.clone(), key.clone());
        let run: Rc<dyn Fn()> = Rc::new(move || shell.send(Msg::Notice(id, key.clone())));
        (title.clone(), run)
    });
    let actions = actions.collect();
    let mut classes = Vec::new();
    if notice.unread && !seen.borrow().contains(&id) {
        classes.push("unread");
    }
    if notice.urgency == Urgency::Critical {
        classes.push("urgent");
    }
    let time = glib::DateTime::from_unix_local(notice.time).and_then(|time| time.format("%H:%M"));
    let seen = Rc::clone(seen);
    Choice {
        name: format!("{}, {}", source(&notice), notice.summary),
        section: String::new(),
        shape: Shape::Entry(Rc::new(Entry {
            key: id.into(),
            data: Rc::<Notice>::clone(&notice),
            source: source(&notice),
            time: time.unwrap_or_default().into(),
            title: notice.summary.clone(),
            more: false,
            classes,
            content: Box::new(move |clipped| {
                let text = if clipped && !notice.body.is_empty() {
                    format!("{}\n{}", notice.summary, notice.body)
                } else if clipped {
                    notice.summary.clone()
                } else {
                    notice.body.clone()
                };
                (!text.is_empty()).then(|| unfolding::text(&text))
            }),
            main: opens.then(|| tr!("Open")),
            actions,
            opened: Some(Rc::new(move || {
                seen.borrow_mut().insert(id);
            })),
        })),
        choose: Rc::new(move |_| {
            if opens {
                sender.send(Msg::Notice(id, "default".into()));
            }
        }),
        remove: Some(Rc::new(move || feed.remove(id, Reason::Dismissed))),
    }
}
