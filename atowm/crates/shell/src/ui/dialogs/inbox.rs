//! Past notifications.

use crate::{
    app::Msg,
    shell::Shell,
    ui::kit::{
        frame::{MainAction, Width},
        picker::{self, Choice, Options, Picker, Shape},
        pictures,
        unfolding::{self, Entry},
    },
};
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::notifications::{Notice, Origin, Reason, Urgency};
use atowm_theme::Icon;
use gtk::{gdk, glib};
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
            entries: true,
            list: Box::new(move |query| {
                let history = source.notifications.history.get();
                let found = history.into_iter().filter(|notice| {
                    picker::matches(&format!("{} {} {}", notice.app, notice.summary, notice.body), query)
                });
                found.map(|notice| choice(&source, notice, &seen)).collect()
            }),
            ..Options::default()
        },
        Some(&clear),
    );
    let show = gtk::Switch::builder().active(!shell.notifications.quiet.get()).build();
    let state = shell.notifications.quiet.clone();
    show.connect_active_notify(move |switch| state.set(!switch.is_active()));
    picker.page.switch(&show, &tr!("Show new notifications"), "");
    let feed = shell.notifications.clone();
    clear.connect_clicked(move |_| feed.clear());
    clear.on_delete(&picker.page.root);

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

/// The icon of whoever sent it, if there is one and the theme shows them.
pub fn icon(shell: &Shell, notice: &Notice) -> Option<String> {
    if !shell.theme.layout.source_icons {
        return None;
    }
    let own = match &notice.origin {
        Origin::Shell => vec![shell.theme.icon(Icon::Display).to_owned()],
        Origin::Workspace(_) => vec![shell.theme.icon(Icon::Folder).to_owned()],
        Origin::Client(_) => {
            let app = shell.apps.sender(&notice.desktop, &notice.app);
            app.iter().flat_map(pictures::names).chain([notice.icon.clone()]).collect()
        }
    };
    let theme = gtk::IconTheme::for_display(&gdk::Display::default()?);
    own.iter().find_map(|name| pictures::small(&theme, name))
}

pub fn time(notice: &Notice) -> String {
    let time = glib::DateTime::from_unix_local(notice.time).and_then(|time| time.format("%H:%M"));
    time.unwrap_or_default().into()
}

fn choice(shell: &Shell, notice: Rc<Notice>, seen: &Rc<RefCell<HashSet<u32>>>) -> Choice {
    let (sender, feed, id) = (shell.clone(), shell.notifications.clone(), notice.id);
    let opens = notice.opens();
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
    let seen = Rc::clone(seen);
    Choice {
        key: id.to_string(),
        name: format!("{}, {}", source(&notice), notice.summary),
        section: String::new(),
        shape: Shape::Entry(Rc::new(Entry {
            data: Rc::<Notice>::clone(&notice),
            icon: icon(shell, &notice),
            source: source(&notice),
            time: time(&notice),
            title: notice.summary.clone(),
            heading: true,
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
