//! `org.gtk.Notifications`, which GIO's `GApplication` prefers.
//!
//! A notification belongs to an application instead of a connection, so the bus can start the
//! application again when the user answers.

use super::{Lifetime, Notice, Notifications, Origin, Picture, Reason, Urgency, clip, picture};
use crate::bus;
use anyhow::{Context, Result, ensure};
use gio::prelude::*;
use glib::variant::{ToVariant, Variant};
use std::{collections::HashMap, rc::Rc};

pub(super) const NAME: &str = "org.gtk.Notifications";
pub(super) const PATH: &str = "/org/gtk/Notifications";
pub(super) const INTERFACE: &str = r#"
<node><interface name="org.gtk.Notifications">
  <method name="AddNotification">
    <arg type="s" name="app_id" direction="in"/><arg type="s" name="id" direction="in"/>
    <arg type="a{sv}" name="notification" direction="in"/>
  </method>
  <method name="RemoveNotification">
    <arg type="s" name="app_id" direction="in"/><arg type="s" name="id" direction="in"/>
  </method>
  <signal name="ActionInvoked">
    <arg type="s" name="app_id"/><arg type="s" name="id"/><arg type="s" name="action"/>
    <arg type="av" name="parameter"/><arg type="a{sv}" name="platform_data"/>
  </signal>
</interface></node>"#;
const APPLICATION: &str = "org.freedesktop.Application";
/// Actions of the application itself start with this.
const OWN: &str = "app.";

type Hints = HashMap<String, Variant>;

impl Notifications {
    pub(super) fn gtk(&self, _: &str, method: &str, arguments: &Variant) -> Result<Option<Variant>> {
        match method {
            "AddNotification" => {
                let (app, key, hints) =
                    arguments.get::<(String, String, Hints)>().context("Invalid notification")?;
                self.post(parse(app, key, &hints)?);
            }
            "RemoveNotification" => {
                let (id, key) = arguments.get::<(String, String)>().context("Invalid notification")?;
                let origin = Origin::App { id, key };
                self.remove_all(Reason::Withdrawn, |notice| notice.origin == origin);
            }
            _ => anyhow::bail!("Unknown method {method}"),
        }
        Ok(None)
    }

    /// Run an action of an application, which starts if it has quit.
    pub(super) fn run(
        &self,
        app: &str,
        key: &str,
        action: &str,
        token: Option<&str>,
        unreachable: impl FnOnce() + 'static,
    ) {
        let connection = self.inner.connection.borrow().clone();
        let Some(connection) = connection else { return };
        let Ok((action, target)) = gio::Action::parse_detailed_name(action) else { return };
        let target: Vec<Variant> = target.into_iter().collect();
        // The first is the current name.
        let platform: Hints = ["activation-token", "desktop-startup-id"]
            .into_iter()
            .zip(token.into_iter().cycle())
            .map(|(name, token)| (name.to_owned(), token.to_variant()))
            .collect();
        let Some(action) = action.strip_prefix(OWN) else {
            let arguments = (app, key, &*action, target, platform).to_variant();
            if let Err(error) = connection.emit_signal(None, PATH, NAME, "ActionInvoked", Some(&arguments)) {
                tracing::warn!(error = bus::explain(&error), "cannot answer a notification's sender");
            }
            return;
        };
        let path = format!("/{}", app.replace('.', "/").replace('-', "_"));
        connection.call(
            Some(app),
            &path,
            APPLICATION,
            "ActivateAction",
            Some(&(action, target, platform).to_variant()),
            None,
            gio::DBusCallFlags::NONE,
            -1,
            gio::Cancellable::NONE,
            move |reply| {
                let Err(error) = reply else { return };
                tracing::warn!(error = bus::explain(&error), "an application did not run its action");
                if error.matches(gio::DBusError::ServiceUnknown) {
                    unreachable();
                }
            },
        );
    }
}

/// An action and its target in one text. GIO can read it again.
fn action(hints: &Hints, name: &str, target: &str) -> Option<String> {
    let name = hints.get(name)?.get::<String>().filter(|name| gio::Action::name_is_valid(name))?;
    Some(gio::Action::print_detailed_name(&name, hints.get(target)).into())
}

/// The name of an icon, or a picture.
fn icon(hint: &Variant) -> (Option<String>, Option<picture::Source>) {
    let Some(icon) = gio::Icon::deserialize(hint) else { return (None, None) };
    if let Some(icon) = icon.downcast_ref::<gio::ThemedIcon>() {
        (icon.names().first().map(ToString::to_string), None)
    } else if let Some(icon) = icon.downcast_ref::<gio::BytesIcon>() {
        (None, Some(picture::Source::Encoded(icon.bytes())))
    } else {
        let file = icon.downcast_ref::<gio::FileIcon>().and_then(|icon| icon.file().path());
        (None, file.map(picture::Source::File))
    }
}

fn parse(app: String, key: String, hints: &Hints) -> Result<Notice> {
    ensure!(gio::Application::id_is_valid(&app), "“{app}” is no application ID");
    let text = |name: &str| hints.get(name).and_then(|value| value.get::<String>());
    let urgent = hints.get("urgent").and_then(|value| value.get::<bool>()).unwrap_or(false);
    let urgency = match text("priority").as_deref() {
        Some("low") => Urgency::Low,
        Some("urgent") => Urgency::Critical,
        // Before there were priorities.
        None if urgent => Urgency::Critical,
        _ => Urgency::Normal,
    };
    let (icon, source) = hints.get("icon").map(icon).unwrap_or_default();
    let buttons = hints.get("buttons").and_then(|value| value.get::<Vec<Hints>>()).unwrap_or_default();
    let button = |button: &Hints| {
        let label = button.get("label")?.get::<String>()?;
        Some((action(button, "action", "target")?, clip(&label, 80)))
    };
    Ok(Notice {
        desktop: app.clone(),
        icon: icon.unwrap_or_default(),
        picture: source.map(|source| Rc::new(Picture::load(source))),
        urgency,
        default: action(hints, "default-action", "default-action-target"),
        actions: buttons.iter().filter_map(button).take(8).collect(),
        lifetime: if urgency == Urgency::Critical { Lifetime::UntilDismissed } else { Lifetime::Default },
        ..Notice::new(
            Origin::App { id: app, key },
            clip(&text("title").unwrap_or_default(), 240),
            text("body").unwrap_or_default(),
        )
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keeps_the_targets_of_actions() {
        let app = "org.example.App";
        let reply: Hints = [("label", "Reply"), ("action", "app.reply"), ("target", "it's")]
            .map(|(name, value)| (name.to_owned(), value.to_variant()))
            .into();
        let hints: Hints = [
            ("title", "Mira".to_variant()),
            ("body", "<b>not bold</b>".to_variant()),
            ("priority", "low".to_variant()),
            ("icon", gio::ThemedIcon::new("mail-unread").serialize().unwrap()),
            ("buttons", vec![reply].to_variant()),
            ("default-action", "app.show".to_variant()),
            ("default-action-target", 7u32.to_variant()),
        ]
        .map(|(name, value)| (name.to_owned(), value))
        .into();
        let notice = parse(app.into(), "1".into(), &hints).unwrap();
        assert_eq!((&*notice.icon, notice.urgency), ("mail-unread", Urgency::Low));
        assert_eq!(notice.body.text(), "<b>not bold</b>");
        let read = |text: &str| gio::Action::parse_detailed_name(text).unwrap();
        let (name, target) = read(&notice.actions[0].0);
        assert_eq!((&*name, target), ("app.reply", Some("it's".to_variant())));
        let (name, target) = read(notice.default.as_deref().unwrap());
        assert_eq!((&*name, target), ("app.show", Some(7u32.to_variant())));
        assert!(parse("no app".into(), String::new(), &hints).is_err());
    }
}
