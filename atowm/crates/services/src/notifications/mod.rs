//! The desktop's notification servers and the session's notification history.
//!
//! Most applications use the [interface](freedesktop) that every desktop has. Those based on GIO
//! prefer [another one](gtk) if there is one, because it still reaches them after they quit.

mod body;
mod freedesktop;
mod gtk;
mod picture;

pub use self::{
    body::Body,
    picture::{Picture, Pixels, Thumbnail},
};

use crate::{State, sounds::Sound};
use anyhow::Result;
use glib::variant::Variant;
use std::{
    cell::{Cell, RefCell},
    collections::HashMap,
    rc::Rc,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Urgency {
    Low,
    Normal,
    Critical,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reason {
    Expired = 1,
    Dismissed = 2,
    Withdrawn = 3,
}

/// How long a preview stays on screen.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Lifetime {
    Default,
    Milliseconds(u32),
    UntilDismissed,
}

/// Who receives the outcome of a notification.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Origin {
    /// A D-Bus client, by its unique name.
    Client(String),
    /// An application by its ID, and what it calls the notification.
    App {
        id: String,
        key: String,
    },
    /// The shell's own message about a workspace.
    Workspace(String),
    Shell,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Notice {
    pub id: u32,
    pub origin: Origin,
    /// What the sender calls itself.
    pub app: String,
    /// The name of its desktop entry, if the sender gave one.
    pub desktop: String,
    /// The name of an icon.
    pub icon: String,
    pub picture: Option<Rc<Picture>>,
    pub sound: Option<Sound>,
    pub summary: String,
    pub body: Body,
    pub urgency: Urgency,
    /// What to tell the sender when the user chooses the notification itself.
    pub default: Option<String>,
    /// Pairs of a key and its label.
    pub actions: Vec<(String, String)>,
    pub lifetime: Lifetime,
    /// Show a preview, but keep it out of the history.
    pub transient: bool,
    /// Its sender updates it after an action, so an action does not close it.
    pub resident: bool,
    /// Seconds since the epoch.
    pub time: i64,
    pub unread: bool,
}

impl Notice {
    pub fn new(origin: Origin, summary: impl Into<String>, body: impl Into<Body>) -> Self {
        Self {
            id: 0,
            origin,
            app: String::new(),
            desktop: String::new(),
            icon: String::new(),
            picture: None,
            sound: None,
            summary: summary.into(),
            body: body.into(),
            urgency: Urgency::Normal,
            default: None,
            actions: Vec::new(),
            lifetime: Lifetime::Default,
            transient: false,
            resident: false,
            time: 0,
            unread: true,
        }
    }

    /// Whether the same application sent both.
    fn has_sender_of(&self, other: &Self) -> bool {
        let sent = |origin: &Origin| matches!(origin, Origin::Client(_) | Origin::App { .. });
        let name = |notice: &Self| {
            let name = if notice.desktop.is_empty() { &notice.app } else { &notice.desktop };
            Some(name.clone()).filter(|name| !name.is_empty() && sent(&notice.origin))
        };
        name(self).is_some_and(|own| name(other) == Some(own))
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Change {
    Posted(u32),
    /// The sender is gone, and with it what the user could do.
    Orphaned(u32),
    Removed(u32),
}

type Observer = Rc<dyn Fn(Change)>;

struct Inner {
    connection: RefCell<Option<gio::DBusConnection>>,
    /// The clients that wait for an answer.
    senders: RefCell<HashMap<String, gio::WatcherId>>,
    next: Cell<u32>,
    limit: usize,
    observers: RefCell<Vec<Observer>>,
}

#[derive(Clone)]
pub struct Notifications {
    /// Newest first.
    pub history: State<Vec<Rc<Notice>>>,
    pub quiet: State<bool>,
    inner: Rc<Inner>,
}

fn clip(text: &str, limit: usize) -> String {
    text.trim().chars().take(limit).collect()
}

impl Notifications {
    pub fn new(limit: usize) -> Self {
        Self {
            history: State::default(),
            quiet: State::default(),
            inner: Rc::new(Inner {
                connection: RefCell::default(),
                senders: RefCell::default(),
                next: Cell::new(1),
                limit,
                observers: RefCell::default(),
            }),
        }
    }

    /// Hear about each change in order, for as long as the shell runs.
    pub fn observe(&self, observer: impl Fn(Change) + 'static) {
        self.inner.observers.borrow_mut().push(Rc::new(observer));
    }

    /// Become the session's notification server. `failed` runs if another one owns the name.
    pub fn serve(&self, failed: impl Fn() + 'static) {
        self.own(freedesktop::NAME, freedesktop::PATH, freedesktop::INTERFACE, Self::freedesktop, failed);
        // Without this one, applications fall back to the other.
        self.own(gtk::NAME, gtk::PATH, gtk::INTERFACE, Self::gtk, || {
            tracing::warn!("another program owns {}", gtk::NAME);
        });
    }

    fn own(
        &self,
        name: &'static str,
        path: &'static str,
        interface: &str,
        call: fn(&Self, &str, &str, &Variant) -> Result<Option<Variant>>,
        failed: impl Fn() + 'static,
    ) {
        let node = gio::DBusNodeInfo::for_xml(interface).expect("the interface is valid");
        let interface = node.lookup_interface(name).expect("the interface is declared");
        let this = self.clone();
        gio::bus_own_name(
            gio::BusType::Session,
            name,
            gio::BusNameOwnerFlags::DO_NOT_QUEUE,
            move |connection, _| {
                let server = this.clone();
                let registration = connection
                    .register_object(path, &interface)
                    .method_call(move |_, sender, _, _, method, arguments, invocation| {
                        let reply = call(&server, sender.unwrap_or_default(), method, &arguments);
                        invocation.return_result(reply.map_err(|error| {
                            glib::Error::new(gio::DBusError::InvalidArgs, &error.to_string())
                        }));
                    })
                    .build();
                match registration {
                    Ok(_) => *this.inner.connection.borrow_mut() = Some(connection),
                    Err(error) => tracing::error!(%error, "cannot serve {name}"),
                }
            },
            |_, _| {},
            move |_, _| failed(),
        );
    }

    /// Add a notification, or replace the one with the same ID and origin.
    pub fn post(&self, mut notice: Notice) -> u32 {
        let old = self.history.with(|history| {
            let named = matches!(notice.origin, Origin::App { .. });
            let mut same = history.iter().filter(|old| old.origin == notice.origin);
            same.find(|old| named || old.id == notice.id).map(|old| old.id)
        });
        notice.id = old.unwrap_or_else(|| {
            let id = self.inner.next.get();
            self.inner.next.set(id.checked_add(1).unwrap_or(1));
            id
        });
        notice.time = glib::DateTime::now_utc().map_or(0, |now| now.to_unix());
        let id = notice.id;
        let mut dropped = Vec::new();
        self.history.update(|history| {
            history.retain(|old| old.id != id);
            history.insert(0, Rc::new(notice));
            if history.len() > self.inner.limit {
                dropped = history.split_off(self.inner.limit);
            }
        });
        for old in dropped {
            self.closed(&old, Reason::Expired);
        }
        self.tell(Change::Posted(id));
        id
    }

    pub fn find(&self, id: u32) -> Option<Rc<Notice>> {
        self.history.with(|history| history.iter().find(|notice| notice.id == id).cloned())
    }

    pub fn remove(&self, id: u32, reason: Reason) {
        let Some(notice) = self.find(id) else {
            return;
        };
        self.history.update(|history| history.retain(|other| other.id != id));
        self.closed(&notice, reason);
    }

    pub fn clear(&self) {
        let all = self.history.get();
        self.history.set(Vec::new());
        for notice in all {
            self.closed(&notice, Reason::Dismissed);
        }
    }

    /// A preview timed out. Only transient notifications leave the history.
    pub fn expire(&self, id: u32) {
        if self.find(id).is_some_and(|notice| notice.transient) {
            self.remove(id, Reason::Expired);
        }
    }

    /// Remove messages that no longer apply to a workspace.
    pub fn withdraw(&self, workspace: &str) {
        let origin = Origin::Workspace(workspace.to_owned());
        self.remove_all(Reason::Withdrawn, |notice| notice.origin == origin);
    }

    /// The user went to the application that sent this, where they see what it had to say.
    pub fn visited(&self, sent: &Notice) {
        self.remove_all(Reason::Dismissed, |notice| !notice.resident && notice.has_sender_of(sent));
    }

    fn remove_all(&self, reason: Reason, which: impl Fn(&Notice) -> bool) {
        let ids: Vec<u32> = self
            .history
            .with(|history| history.iter().filter(|notice| which(notice)).map(|notice| notice.id).collect());
        for id in ids {
            self.remove(id, reason);
        }
    }

    /// Nobody waits for an answer to these any more, but they still have something to say.
    fn orphan(&self, client: &str) {
        let mut orphans = Vec::new();
        self.history.update(|history| {
            for notice in history.iter_mut() {
                let waits = notice.default.is_some() || !notice.actions.is_empty();
                if waits && matches!(&notice.origin, Origin::Client(name) if name == client) {
                    let notice = Rc::make_mut(notice);
                    notice.default = None;
                    notice.actions.clear();
                    notice.resident = false;
                    orphans.push(notice.id);
                }
            }
        });
        for id in orphans {
            self.tell(Change::Orphaned(id));
        }
    }

    pub fn read_all(&self) {
        self.history.update(|history| {
            for notice in history.iter_mut().filter(|notice| notice.unread) {
                Rc::make_mut(notice).unread = false;
            }
        });
    }

    pub fn unread(&self) -> usize {
        self.history.with(|history| history.iter().filter(|notice| notice.unread).count())
    }

    /// Send the chosen action to the application, and close the notification unless it is resident.
    /// `unreachable` runs if the application quit and cannot start for this.
    pub fn activate(
        &self,
        id: u32,
        action: Option<&str>,
        token: Option<&str>,
        unreachable: impl FnOnce() + 'static,
    ) {
        let Some(notice) = self.find(id) else { return };
        if let Some(action) = action {
            match &notice.origin {
                Origin::Client(client) => self.answer(client, id, action, token),
                Origin::App { id, key } => self.run(id, key, action, token, unreachable),
                Origin::Workspace(_) | Origin::Shell => {}
            }
        }
        if !notice.resident {
            self.remove(id, Reason::Dismissed);
        }
    }

    fn closed(&self, notice: &Notice, reason: Reason) {
        if let Origin::Client(client) = &notice.origin {
            self.say_closed(client, notice.id, reason);
        }
        self.tell(Change::Removed(notice.id));
    }

    fn tell(&self, change: Change) {
        // An observer can add another one.
        let observers = self.inner.observers.borrow().clone();
        for observer in observers {
            observer(change.clone());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn from(client: &str) -> Notice {
        Notice::new(Origin::Client(client.into()), "", "")
    }

    #[test]
    fn only_the_sender_can_replace_its_notification() {
        let feed = Notifications::new(9);
        let first = feed.post(from(":1.1"));
        assert_eq!(feed.post(Notice { id: first, ..from(":1.1") }), first);
        assert_ne!(feed.post(Notice { id: first, ..from(":1.2") }), first);
        // These have names instead of numbers.
        let named = |key: &str| {
            let origin = Origin::App { id: "org.example.App".into(), key: key.into() };
            feed.post(Notice::new(origin, "", ""))
        };
        assert_eq!(named("sync"), named("sync"));
        assert_ne!(named("sync"), named("mail"));
        assert_eq!(feed.history.with(Vec::len), 4);
    }

    #[test]
    fn an_action_closes_all_but_resident_notifications() {
        let feed = Notifications::new(3);
        let usual = feed.post(from(":1.1"));
        let resident = feed.post(Notice { resident: true, ..from(":1.1") });
        for id in [usual, resident] {
            feed.activate(id, Some("next"), None, || {});
        }
        assert!(feed.find(usual).is_none() && feed.find(resident).is_some());
    }

    #[test]
    fn a_message_outlives_its_sender_without_its_actions() {
        let feed = Notifications::new(3);
        let actions = vec![("reply".to_owned(), "Reply".to_owned())];
        let gone = feed.post(Notice { actions: actions.clone(), resident: true, ..from(":1.1") });
        let other = feed.post(Notice { actions, ..from(":1.2") });
        feed.orphan(":1.1");
        let [gone, other] = [gone, other].map(|id| feed.find(id).unwrap());
        assert_eq!((gone.actions.len(), gone.resident, other.actions.len()), (0, false, 1));
    }

    #[test]
    fn a_visit_clears_what_the_same_application_sent() {
        let feed = Notifications::new(9);
        let sent = |app: &str, desktop: &str, resident| {
            let notice = Notice { app: app.into(), desktop: desktop.into(), resident, ..from(":1.1") };
            feed.post(notice)
        };
        let mail = sent("Mail", "org.example.Mail", false);
        sent("Post", "org.example.Mail", false);
        let kept = [sent("Mail", "org.example.Mail", true), sent("Mail", "", false), sent("", "", false)];
        feed.visited(&feed.find(mail).unwrap());
        let left: Vec<_> = feed.history.with(|history| history.iter().rev().map(|n| n.id).collect());
        assert_eq!(left, kept);
    }

    #[test]
    fn history_is_bounded_and_reports_every_removal() {
        let feed = Notifications::new(2);
        let changes = Rc::new(RefCell::new(Vec::new()));
        let log = Rc::clone(&changes);
        feed.observe(move |change| log.borrow_mut().push(change));
        for title in ["one", "two", "three"] {
            feed.post(Notice::new(Origin::Shell, title, ""));
        }
        assert_eq!(feed.unread(), 2);
        feed.read_all();
        assert_eq!(feed.unread(), 0);
        feed.clear();
        use Change::{Posted, Removed};
        assert_eq!(*changes.borrow(), [Posted(1), Posted(2), Removed(1), Posted(3), Removed(3), Removed(2)]);
    }
}
