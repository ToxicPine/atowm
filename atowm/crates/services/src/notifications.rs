//! The desktop's notification server and the session's notification history.

use crate::{State, bus};
use anyhow::Result;
use glib::variant::{ToVariant, Variant};
use std::{
    cell::{Cell, RefCell},
    collections::HashMap,
    rc::Rc,
};

const NAME: &str = "org.freedesktop.Notifications";
const PATH: &str = "/org/freedesktop/Notifications";
const INTERFACE: &str = r#"
<node><interface name="org.freedesktop.Notifications">
  <method name="GetCapabilities"><arg type="as" direction="out"/></method>
  <method name="GetServerInformation">
    <arg type="s" direction="out"/><arg type="s" direction="out"/>
    <arg type="s" direction="out"/><arg type="s" direction="out"/>
  </method>
  <method name="Notify">
    <arg type="s" name="app_name" direction="in"/><arg type="u" name="replaces_id" direction="in"/>
    <arg type="s" name="app_icon" direction="in"/><arg type="s" name="summary" direction="in"/>
    <arg type="s" name="body" direction="in"/><arg type="as" name="actions" direction="in"/>
    <arg type="a{sv}" name="hints" direction="in"/><arg type="i" name="expire_timeout" direction="in"/>
    <arg type="u" direction="out"/>
  </method>
  <method name="CloseNotification"><arg type="u" direction="in"/></method>
  <signal name="NotificationClosed"><arg type="u"/><arg type="u"/></signal>
  <signal name="ActionInvoked"><arg type="u"/><arg type="s"/></signal>
  <signal name="ActivationToken"><arg type="u"/><arg type="s"/></signal>
</interface></node>"#;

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
    /// The shell's own message about a workspace.
    Workspace(String),
    Shell,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Notice {
    pub id: u32,
    pub origin: Origin,
    pub app: String,
    /// The name of its desktop entry, if the sender gave one.
    pub desktop: String,
    /// The name of an icon, or the path of a picture.
    pub icon: String,
    pub summary: String,
    pub body: String,
    pub urgency: Urgency,
    /// Pairs of a key and its label. The key `default` activates the whole notification.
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
    pub fn new(origin: Origin, summary: impl Into<String>, body: impl Into<String>) -> Self {
        Self {
            id: 0,
            origin,
            app: String::new(),
            desktop: String::new(),
            icon: String::new(),
            summary: summary.into(),
            body: body.into(),
            urgency: Urgency::Normal,
            actions: Vec::new(),
            lifetime: Lifetime::Default,
            transient: false,
            resident: false,
            time: 0,
            unread: true,
        }
    }

    /// Whether choosing it leads somewhere.
    pub fn opens(&self) -> bool {
        self.default_action().is_some() || matches!(self.origin, Origin::Workspace(_))
    }

    pub fn default_action(&self) -> Option<&str> {
        self.actions.iter().map(|(key, _)| key.as_str()).find(|key| *key == "default")
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Change {
    Posted(u32),
    Removed(u32),
}

type Observer = Rc<dyn Fn(Change)>;

struct Inner {
    connection: RefCell<Option<gio::DBusConnection>>,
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
        let node = gio::DBusNodeInfo::for_xml(INTERFACE).expect("the interface is valid");
        let interface = node.lookup_interface(NAME).expect("the interface is declared");
        let this = self.clone();
        gio::bus_own_name(
            gio::BusType::Session,
            NAME,
            gio::BusNameOwnerFlags::DO_NOT_QUEUE,
            move |connection, _| {
                let server = this.clone();
                let registration = connection
                    .register_object(PATH, &interface)
                    .method_call(move |_, sender, _, _, method, arguments, invocation| {
                        let sender = sender.unwrap_or_default();
                        let reply = server.call(sender, method, &arguments);
                        invocation.return_result(reply.map_err(|error| {
                            glib::Error::new(gio::DBusError::InvalidArgs, &error.to_string())
                        }));
                    })
                    .build();
                match registration {
                    Ok(_) => *this.inner.connection.borrow_mut() = Some(connection),
                    Err(error) => tracing::error!(%error, "cannot serve notifications"),
                }
            },
            |_, _| {},
            move |_, _| failed(),
        );
    }

    fn call(&self, sender: &str, method: &str, arguments: &Variant) -> Result<Option<Variant>> {
        Ok(match method {
            "GetCapabilities" => Some((vec!["actions", "body", "persistence"],).to_variant()),
            "GetServerInformation" => Some(("atowm", "atowm", env!("CARGO_PKG_VERSION"), "1.2").to_variant()),
            "Notify" => {
                let notice = parse(sender, arguments)?;
                Some((self.post(notice),).to_variant())
            }
            "CloseNotification" => {
                let (id,) = arguments.get::<(u32,)>().unwrap_or_default();
                self.remove(id, Reason::Withdrawn);
                None
            }
            _ => anyhow::bail!("Unknown method {method}"),
        })
    }

    /// Add a notification, or replace the one with the same ID and origin.
    pub fn post(&self, mut notice: Notice) -> u32 {
        let replaced = self.find(notice.id).is_some_and(|old| old.origin == notice.origin);
        if !replaced {
            let id = self.inner.next.get();
            self.inner.next.set(id.checked_add(1).unwrap_or(1));
            notice.id = id;
        }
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
        let ids: Vec<u32> = self.history.with(|history| {
            history.iter().filter(|notice| notice.origin == origin).map(|notice| notice.id).collect()
        });
        for id in ids {
            self.remove(id, Reason::Withdrawn);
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
    pub fn activate(&self, id: u32, action: &str, token: Option<&str>) {
        let Some(notice) = self.find(id) else { return };
        if let Origin::Client(client) = &notice.origin {
            if let Some(token) = token {
                self.signal(client, "ActivationToken", &(id, token).to_variant());
            }
            self.signal(client, "ActionInvoked", &(id, action).to_variant());
        }
        if !notice.resident {
            self.remove(id, Reason::Dismissed);
        }
    }

    fn closed(&self, notice: &Notice, reason: Reason) {
        if let Origin::Client(client) = &notice.origin {
            self.signal(client, "NotificationClosed", &(notice.id, reason as u32).to_variant());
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

    fn signal(&self, client: &str, name: &str, arguments: &Variant) {
        if let Some(connection) = &*self.inner.connection.borrow()
            && let Err(error) = connection.emit_signal(Some(client), PATH, NAME, name, Some(arguments))
        {
            tracing::warn!(error = bus::explain(&error), "cannot answer a notification's sender");
        }
    }
}

type Notify = (String, u32, String, String, String, Vec<String>, HashMap<String, Variant>, i32);

fn parse(sender: &str, arguments: &Variant) -> Result<Notice> {
    let (app, replaces, icon, summary, body, actions, hints, timeout) =
        arguments.get::<Notify>().ok_or_else(|| anyhow::anyhow!("Invalid notification"))?;
    let text = |name: &str| hints.get(name).and_then(|value| value.get::<String>());
    let flag = |name: &str| hints.get(name).and_then(|value| value.get::<bool>()).unwrap_or(false);
    let urgency = match hints.get("urgency").and_then(|value| value.get::<u8>()) {
        Some(0) => Urgency::Low,
        Some(2) => Urgency::Critical,
        _ => Urgency::Normal,
    };
    Ok(Notice {
        id: replaces,
        app: clip(&app, 80),
        desktop: text("desktop-entry").unwrap_or_default(),
        icon,
        urgency,
        actions: actions.chunks_exact(2).take(8).map(|pair| (pair[0].clone(), clip(&pair[1], 80))).collect(),
        lifetime: match timeout {
            // Senders often mark an ordinary message as permanent. Only trust urgent ones.
            0 if urgency == Urgency::Critical => Lifetime::UntilDismissed,
            1.. => Lifetime::Milliseconds(timeout.unsigned_abs()),
            _ => Lifetime::Default,
        },
        transient: flag("transient"),
        resident: flag("resident"),
        ..Notice::new(Origin::Client(sender.to_owned()), clip(&summary, 240), clip(&body, 4000))
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn message(replaces: u32, summary: &str) -> Variant {
        let hints = HashMap::from([("urgency".to_owned(), 2u8.to_variant())]);
        ("app", replaces, "", summary, "body", vec!["default", "Open", "odd"], hints, 0i32).to_variant()
    }

    #[test]
    fn only_the_sender_can_replace_its_notification() {
        let feed = Notifications::new(3);
        let first = feed.post(parse(":1.1", &message(0, "one")).unwrap());
        assert_eq!(feed.post(parse(":1.1", &message(first, "two")).unwrap()), first);
        let other = feed.post(parse(":1.2", &message(first, "three")).unwrap());
        assert_ne!(other, first);
        let titles: Vec<_> = feed.history.get().iter().map(|n| n.summary.clone()).collect();
        assert_eq!(titles, ["three", "two"]);
        let notice = feed.find(first).unwrap();
        assert_eq!((notice.actions.len(), notice.lifetime), (1, Lifetime::UntilDismissed));
    }

    #[test]
    fn an_action_closes_all_but_resident_notifications() {
        let feed = Notifications::new(3);
        let client = || Notice::new(Origin::Client(":1.1".into()), "", "");
        let usual = feed.post(client());
        let resident = feed.post(Notice { resident: true, ..client() });
        for id in [usual, resident] {
            feed.activate(id, "next", None);
        }
        assert!(feed.find(usual).is_none() && feed.find(resident).is_some());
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
