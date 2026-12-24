//! `org.freedesktop.Notifications`, the interface that every desktop has.

use super::{Body, Lifetime, Notice, Notifications, Origin, Picture, Pixels, Reason, Urgency, clip, picture};
use crate::{bus, sounds::Sound};
use anyhow::{Context, Result};
use glib::variant::{ToVariant, Variant};
use std::{collections::HashMap, path::PathBuf, rc::Rc};

pub(super) const NAME: &str = "org.freedesktop.Notifications";
pub(super) const PATH: &str = "/org/freedesktop/Notifications";
pub(super) const INTERFACE: &str = r#"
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
const CAPABILITIES: [&str; 6] = ["actions", "body", "body-markup", "icon-static", "persistence", "sound"];
/// The key of the action for the whole notification.
const DEFAULT: &str = "default";

type Notify = (String, u32, String, String, String, Vec<String>, HashMap<String, Variant>, i32);

impl Notifications {
    pub(super) fn freedesktop(
        &self,
        sender: &str,
        method: &str,
        arguments: &Variant,
    ) -> Result<Option<Variant>> {
        Ok(match method {
            "GetCapabilities" => Some((CAPABILITIES.as_slice(),).to_variant()),
            "GetServerInformation" => Some(("atowm", "atowm", env!("CARGO_PKG_VERSION"), "1.2").to_variant()),
            "Notify" => {
                let notice = parse(sender, arguments)?;
                if notice.default.is_some() || !notice.actions.is_empty() {
                    self.watch(sender);
                }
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

    /// Hear when a client leaves the bus. Nothing else can receive its answers.
    fn watch(&self, sender: &str) {
        let connection = self.inner.connection.borrow().clone();
        let Some(connection) = connection.filter(|_| !self.inner.senders.borrow().contains_key(sender))
        else {
            return;
        };
        let (this, name) = (self.clone(), sender.to_owned());
        let watcher = gio::bus_watch_name_on_connection(
            &connection,
            sender,
            gio::BusNameWatcherFlags::NONE,
            |_, _, _| {},
            move |_, _| {
                let watcher = this.inner.senders.borrow_mut().remove(&name);
                watcher.into_iter().for_each(gio::bus_unwatch_name);
                this.orphan(&name);
            },
        );
        self.inner.senders.borrow_mut().insert(sender.to_owned(), watcher);
    }

    pub(super) fn answer(&self, client: &str, id: u32, action: &str, token: Option<&str>) {
        if let Some(token) = token {
            self.signal(client, "ActivationToken", &(id, token).to_variant());
        }
        self.signal(client, "ActionInvoked", &(id, action).to_variant());
    }

    pub(super) fn say_closed(&self, client: &str, id: u32, reason: Reason) {
        self.signal(client, "NotificationClosed", &(id, reason as u32).to_variant());
    }

    fn signal(&self, client: &str, name: &str, arguments: &Variant) {
        if let Some(connection) = &*self.inner.connection.borrow()
            && let Err(error) = connection.emit_signal(Some(client), PATH, NAME, name, Some(arguments))
        {
            tracing::warn!(error = bus::explain(&error), "cannot answer a notification's sender");
        }
    }
}

/// The path in a hint, which can be an address.
fn path(text: &str) -> Option<PathBuf> {
    if text.starts_with("file://") {
        return glib::filename_from_uri(text).ok().map(|(path, _)| path);
    }
    text.starts_with('/').then(|| text.into())
}

fn parse(sender: &str, arguments: &Variant) -> Result<Notice> {
    let (app, replaces, icon, summary, body, actions, hints, timeout) =
        arguments.get::<Notify>().context("Invalid notification")?;
    let text = |name: &str| hints.get(name).and_then(|value| value.get::<String>());
    let flag = |name: &str| hints.get(name).and_then(|value| value.get::<bool>()).unwrap_or(false);
    let urgency = match hints.get("urgency").and_then(|value| value.get::<u8>()) {
        Some(0) => Urgency::Low,
        Some(2) => Urgency::Critical,
        _ => Urgency::Normal,
    };
    let desktop = text("desktop-entry").unwrap_or_default();
    let desktop = desktop.strip_suffix(".desktop").unwrap_or(&desktop).to_owned();

    // Older versions of the specification had other names.
    let image = text("image-path").or_else(|| text("image_path")).unwrap_or_default();
    let pixels = |name: &str| hints.get(name).and_then(Pixels::read);
    let source = pixels("image-data")
        .or_else(|| pixels("image_data"))
        .map(picture::Source::Pixels)
        .or_else(|| path(&image).map(picture::Source::File))
        .or_else(|| pixels("icon_data").map(picture::Source::Pixels))
        // The icon of the application, which its desktop entry also has.
        .or_else(|| path(&icon).filter(|_| desktop.is_empty()).map(picture::Source::File));
    let named = [icon, image].into_iter().find(|name| !name.is_empty() && path(name).is_none());

    let sound = || {
        let file = text("sound-file").and_then(|file| path(&file)).map(Sound::File);
        file.or_else(|| text("sound-name").filter(|name| !name.is_empty()).map(Sound::Named))
    };
    let (mut default, mut buttons) = (None, Vec::new());
    for pair in actions.chunks_exact(2) {
        if pair[0] == DEFAULT {
            default = Some(DEFAULT.to_owned());
        } else if buttons.len() < 8 {
            buttons.push((pair[0].clone(), clip(&pair[1], 80)));
        }
    }
    Ok(Notice {
        id: replaces,
        app: clip(&app, 80),
        desktop,
        icon: named.unwrap_or_default(),
        picture: source.map(|source| Rc::new(Picture::load(source))),
        sound: if flag("suppress-sound") { None } else { sound() },
        urgency,
        default,
        actions: buttons,
        lifetime: match timeout {
            1.. => Lifetime::Milliseconds(timeout.unsigned_abs()),
            // Senders often mark an ordinary message as permanent. Only trust urgent ones.
            _ if urgency == Urgency::Critical => Lifetime::UntilDismissed,
            _ => Lifetime::Default,
        },
        transient: flag("transient"),
        resident: flag("resident"),
        ..Notice::new(Origin::Client(sender.to_owned()), clip(&summary, 240), Body::marked_up(&body))
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_what_applications_send() {
        let hints = HashMap::from([
            ("urgency".to_owned(), 2u8.to_variant()),
            ("desktop-entry".to_owned(), "org.example.Mail.desktop".to_variant()),
            ("image-path".to_owned(), "mail-unread".to_variant()),
            ("sound-name".to_owned(), "message-new-email".to_variant()),
            ("resident".to_owned(), true.to_variant()),
        ]);
        let actions = vec!["default", "Open", "reply", "Reply", "odd"];
        let sent = ("Mail", 7u32, "", " One ", "<b>two</b>", actions, hints, -1i32).to_variant();
        let notice = parse(":1.1", &sent).unwrap();
        assert_eq!((notice.id, &*notice.desktop, &*notice.icon), (7, "org.example.Mail", "mail-unread"));
        assert_eq!((&*notice.summary, notice.body.text()), ("One", "two".to_owned()));
        assert_eq!(notice.default.as_deref(), Some("default"));
        assert_eq!(notice.actions, [("reply".to_owned(), "Reply".to_owned())]);
        assert_eq!(notice.sound, Some(Sound::Named("message-new-email".into())));
        // Nobody should miss it, unless its sender sets a limit.
        assert_eq!((notice.lifetime, notice.resident), (Lifetime::UntilDismissed, true));
    }
}
