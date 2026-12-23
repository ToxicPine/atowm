//! Property access for D-Bus services.

use crate::{Reading, State};
use anyhow::{Context, Result};
use gio::prelude::*;
use glib::variant::{FromVariant, ToVariant, Variant};

pub const TIMEOUT: i32 = 10_000;

/// A proxy with cached properties. Creating one starts an activatable service.
pub async fn system(name: &str, path: &str, interface: &str) -> Result<gio::DBusProxy> {
    let bus = gio::bus_get_future(gio::BusType::System).await?;
    // Losing the system bus must not end the desktop session.
    bus.set_exit_on_close(false);
    proxy(&bus, name, path, interface).await
}

/// The same for a service of the user's own session.
pub async fn session(name: &str, path: &str, interface: &str) -> Result<gio::DBusProxy> {
    proxy(&gio::bus_get_future(gio::BusType::Session).await?, name, path, interface).await
}

async fn proxy(bus: &gio::DBusConnection, name: &str, path: &str, interface: &str) -> Result<gio::DBusProxy> {
    Ok(gio::DBusProxy::new_future(
        bus,
        gio::DBusProxyFlags::GET_INVALIDATED_PROPERTIES,
        None,
        Some(name),
        path,
        interface,
    )
    .await?)
}

pub fn property<T: FromVariant>(proxy: &gio::DBusProxy, name: &str) -> Option<T> {
    proxy.cached_property(name)?.get()
}

pub fn online(proxy: &gio::DBusProxy) -> bool {
    proxy.name_owner().is_some()
}

pub async fn set_property(proxy: &gio::DBusProxy, name: &str, value: &Variant) -> Result<()> {
    let arguments = (proxy.interface_name().as_str(), name, value).to_variant();
    proxy
        .call_future(
            "org.freedesktop.DBus.Properties.Set",
            Some(&arguments),
            gio::DBusCallFlags::NONE,
            TIMEOUT,
        )
        .await
        .map_err(|error| anyhow::anyhow!(explain(&error)))?;
    Ok(())
}

pub async fn call(proxy: &gio::DBusProxy, method: &str, arguments: Option<&Variant>) -> Result<Variant> {
    proxy
        .call_future(method, arguments, gio::DBusCallFlags::ALLOW_INTERACTIVE_AUTHORIZATION, TIMEOUT)
        .await
        .map_err(|error| anyhow::anyhow!(explain(&error)))
}

/// The service's own message, without GLib's error name prefix.
pub fn explain(error: &glib::Error) -> String {
    let mut error = error.clone();
    gio::DBusError::strip_remote_error(&mut error);
    error.message().to_owned()
}

/// Run `changed` after every property or owner change.
pub fn watch(proxy: &gio::DBusProxy, changed: impl Fn(&gio::DBusProxy) + 'static) {
    let changed = std::rc::Rc::new(changed);
    for signal in ["g-properties-changed", "notify::g-name-owner"] {
        let changed = std::rc::Rc::clone(&changed);
        proxy.connect_local(signal, false, move |values| {
            changed(&values[0].get().expect("the signal's proxy"));
            None
        });
    }
}

/// Publish a reading now and after every change.
pub fn follow<T: Clone + PartialEq + 'static>(
    proxy: &gio::DBusProxy,
    state: &State<Reading<T>>,
    read: impl Fn(&gio::DBusProxy) -> Reading<T> + 'static,
) {
    let state = state.clone();
    state.set(read(proxy));
    watch(proxy, move |proxy| state.set(read(proxy)));
}

/// Start a service in the background and record a failure in its state.
pub fn start<T: Clone + PartialEq + 'static>(
    state: &State<Reading<T>>,
    name: &'static str,
    run: impl Future<Output = Result<()>> + 'static,
) {
    let state = state.clone();
    glib::spawn_future_local(async move {
        if let Err(error) = run.await.with_context(|| format!("cannot reach {name}")) {
            tracing::warn!(error = %format!("{error:#}"));
            state.set(Reading::Unavailable);
        }
    });
}
