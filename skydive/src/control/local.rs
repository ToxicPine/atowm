//! Local commands need an answer from the session owner. Activating a GAction
//! only confirms delivery, and a separate state read can race another caller.
use anyhow::{Context, Result, ensure};
use gtk::{gio, glib, prelude::*};
use tokio::sync::oneshot;

const PATH: &str = "/io/github/ToxicPine/Waterfall";
const IFACE: &str = "io.github.ToxicPine.Waterfall.Local1";
const XML: &str = r#"<node><interface name="io.github.ToxicPine.Waterfall.Local1">
<method name="Session"><arg type="s" direction="in"/><arg type="b" direction="out"/><arg type="s" direction="out"/></method>
<method name="Mic"><arg type="s" direction="in"/><arg type="b" direction="out"/><arg type="s" direction="out"/></method>
</interface></node>"#;
pub(super) const OFFLINE: &str = "Waterfall provider is not running";

#[derive(Clone, Copy, clap::Subcommand, glib::Variant)]
pub enum Session {
    /// Print the current session state.
    Status,
    /// Start sharing the screen with control, or retry blocked access.
    Start,
    /// Cancel a connection or end sharing.
    Stop,
    /// Start or stop sharing.
    Toggle,
    /// Immediately cancel and revoke RPC control.
    ForceStop,
    /// Open the prompt while sharing.
    Command,
    /// Check local sign-in credentials without refreshing tokens or starting a session.
    RecheckAuth,
    /// Show Waterfall preferences.
    Preferences,
}

#[derive(Clone, Copy, clap::Subcommand, glib::Variant)]
pub enum Mic {
    /// Mute the Skydive microphone.
    Mute,
    /// Unmute the Skydive microphone.
    Unmute,
    /// Invert the Skydive microphone state.
    Toggle,
    /// Print the current Skydive microphone state.
    Status,
}

#[derive(Clone, Copy, clap::Subcommand)]
pub enum Request {
    #[command(flatten)]
    Session(Session),
    /// Control microphone audio for the live Skydive session only.
    #[command(subcommand)]
    Mic(Mic),
}

pub(super) fn connection() -> Result<gio::DBusConnection> {
    gio::bus_get_sync(gio::BusType::Session, gio::Cancellable::NONE)
        .map_err(|_| anyhow::anyhow!(OFFLINE))
}

impl Request {
    pub fn call(self) -> Result<String> {
        let (method, args) = match self {
            Self::Session(action) => ("Session", (action,).to_variant()),
            Self::Mic(action) => ("Mic", (action,).to_variant()),
        };
        let reply = connection()?
            .call_sync(
                Some(crate::APP_ID),
                PATH,
                IFACE,
                method,
                Some(&args),
                None,
                gio::DBusCallFlags::NO_AUTO_START,
                3000,
                gio::Cancellable::NONE,
            )
            .map_err(|error| {
                if error.matches(gio::DBusError::ServiceUnknown)
                    || error.matches(gio::DBusError::NameHasNoOwner)
                {
                    anyhow::anyhow!(OFFLINE)
                } else if error.matches(gio::IOErrorEnum::TimedOut)
                    || error.matches(gio::DBusError::NoReply)
                {
                    anyhow::anyhow!("Waterfall timed out. Check the current state before retrying.")
                } else if error.matches(gio::DBusError::UnknownMethod)
                    || error.matches(gio::DBusError::UnknownObject)
                {
                    anyhow::anyhow!("Waterfall provider is not ready for local commands")
                } else {
                    anyhow::Error::new(error).context("Calling the Waterfall provider")
                }
            })?;
        let (ok, text) = reply
            .get::<(bool, String)>()
            .context("Invalid Waterfall reply")?;
        ensure!(ok, "{text}");
        Ok(text)
    }
}

pub(crate) type Answer = oneshot::Sender<Result<&'static str>>;

pub(crate) fn register(
    conn: &gio::DBusConnection,
    send: impl Fn(Request, Answer) + 'static,
) -> Result<gio::RegistrationId> {
    let iface = gio::DBusNodeInfo::for_xml(XML)?
        .lookup_interface(IFACE)
        .context("Missing local interface")?;
    let registration = conn
        .register_object(PATH, &iface)
        .method_call(move |_, _, _, _, method, params, inv| {
            let request = match method {
                "Session" => params
                    .get::<(Session,)>()
                    .map(|(action,)| Request::Session(action)),
                "Mic" => params.get::<(Mic,)>().map(|(action,)| Request::Mic(action)),
                _ => None,
            };
            let Some(request) = request else {
                return inv.return_dbus_error(
                    "org.freedesktop.DBus.Error.InvalidArgs",
                    "Unknown command",
                );
            };
            let (answer, rx) = oneshot::channel();
            send(request, answer);
            glib::spawn_future_local(async move {
                let reply = match rx.await {
                    Ok(Ok(text)) => (true, text).to_variant(),
                    Ok(Err(error)) => (false, error.to_string()).to_variant(),
                    Err(_) => (false, OFFLINE).to_variant(),
                };
                inv.return_value(Some(&reply));
            });
        })
        .build()?;
    Ok(registration)
}
