//! Past notifications.

use crate::{
    app::Msg,
    apps::App,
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

const PICTURE: i32 = 48;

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
                    let text = [&self::source(&source, notice), &notice.summary, &notice.body.text()];
                    picker::matches(&text.map(String::as_str).join(" "), query)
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

/// The installed application that sent it.
pub fn sender(shell: &Shell, notice: &Notice) -> Option<Rc<App>> {
    match &notice.origin {
        Origin::Client(_) | Origin::App { .. } => shell.apps.sender(&notice.desktop, &notice.app),
        Origin::Workspace(_) | Origin::Shell => None,
    }
}

/// Whether choosing it leads somewhere: where its sender says, or else to the sender.
pub fn opens(shell: &Shell, notice: &Notice) -> bool {
    notice.default.is_some()
        || matches!(notice.origin, Origin::Workspace(_))
        || sender(shell, notice).is_some()
}

pub fn source(shell: &Shell, notice: &Notice) -> String {
    if notice.origin == Origin::Shell {
        tr!("Desktop")
    } else if let Some(app) = sender(shell, notice) {
        app.name.clone()
    } else if !notice.app.is_empty() {
        notice.app.clone()
    } else {
        tr!("Application")
    }
}

/// Its picture, if there is one and the theme shows them.
pub fn picture(shell: &Shell, notice: &Notice) -> Option<gtk::Image> {
    let picture = notice.picture.as_ref().filter(|_| shell.theme.layout.source_icons)?;
    Some(pictures::thumbnail(picture, PICTURE))
}

/// The icon of whoever sent it, if there is one and the theme shows them.
pub fn icon(shell: &Shell, notice: &Notice) -> Option<String> {
    if !shell.theme.layout.source_icons {
        return None;
    }
    let own = match &notice.origin {
        Origin::Shell => vec![shell.theme.icon(Icon::Display).to_owned()],
        Origin::Workspace(_) => vec![shell.theme.icon(Icon::Folder).to_owned()],
        Origin::Client(_) | Origin::App { .. } => {
            let app = sender(shell, notice).and_then(|app| app.icon());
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

/// The buttons that its sender asks for.
pub fn actions(shell: &Shell, notice: &Notice) -> Vec<(String, Rc<dyn Fn()>)> {
    let id = notice.id;
    let buttons = notice.actions.iter().map(|(key, title)| {
        let (shell, key) = (shell.clone(), key.clone());
        let run: Rc<dyn Fn()> = Rc::new(move || shell.send(Msg::Notice(id, Some(key.clone()))));
        (title.clone(), run)
    });
    buttons.collect()
}

fn choice(shell: &Shell, notice: Rc<Notice>, seen: &Rc<RefCell<HashSet<u32>>>) -> Choice {
    let (chosen, feed, id) = (shell.clone(), shell.notifications.clone(), notice.id);
    let opens = opens(shell, &notice);
    let actions = actions(shell, &notice);
    let mut classes = Vec::new();
    if notice.unread && !seen.borrow().contains(&id) {
        classes.push("unread");
    }
    if notice.urgency == Urgency::Critical {
        classes.push("urgent");
    }
    let (seen, shell) = (Rc::clone(seen), shell.clone());
    Choice {
        key: id.to_string(),
        name: format!("{}, {}", source(&shell, &notice), notice.summary),
        section: String::new(),
        shape: Shape::Entry(Rc::new(Entry {
            data: Rc::<Notice>::clone(&notice),
            icon: icon(&shell, &notice),
            source: source(&shell, &notice),
            time: time(&notice),
            title: notice.summary.clone(),
            heading: true,
            more: false,
            classes,
            content: Box::new(move |clipped| {
                let title = clipped.then(|| glib::markup_escape_text(&notice.summary).to_string());
                let body = (!notice.body.is_empty()).then(|| notice.body.markup());
                let text: Vec<String> = title.into_iter().chain(body).collect();
                let text = (!text.is_empty()).then(|| unfolding::marked_up(&shell, &text.join("\n")));
                match picture(&shell, &notice) {
                    Some(picture) => Some(unfolding::illustrated(&picture, text)),
                    None => text,
                }
            }),
            main: opens.then(|| tr!("Open")),
            actions,
            opened: Some(Rc::new(move || {
                seen.borrow_mut().insert(id);
            })),
        })),
        choose: Rc::new(move |_| {
            if opens {
                chosen.send(Msg::Notice(id, None));
            }
        }),
        remove: Some(Rc::new(move || feed.remove(id, Reason::Dismissed))),
    }
}
