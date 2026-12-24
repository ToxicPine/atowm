//! Typed access to the services of the desktop, over D-Bus.
//!
//! [`interface!`] declares the properties that are used here, and [`Method`] and [`Setting`] the
//! calls. A test compares every declaration with the interface files that the services publish.
//! An answer that does not match is a failure. It never reads as "off".

mod follow;
mod interface;
#[cfg(test)]
mod tests;

pub(crate) use follow::{Reader, follow};
#[cfg(test)]
pub(crate) use interface::Use;
pub(crate) use interface::{Interface, Method, Setting, interface, property};

use futures_util::lock::Mutex;
use interface::Dict;
use std::{cell::RefCell, collections::HashMap, fmt, rc::Rc, time::Duration};
use zbus::{
    Connection, DynamicType, Proxy, Type, Variant, connection, fdo,
    proxy::{CacheProperties, MethodFlags},
    wire::DynamicDeserialize,
};

/// How long a service has to answer a question. What the user asks for can take longer, because
/// the system can ask for a password first.
const PATIENCE: Duration = Duration::from_secs(10);

#[derive(Debug)]
pub enum Error {
    /// This machine does not have it, or it is not running.
    Absent,
    Failed(String),
}

pub type Result<T> = std::result::Result<T, Error>;

impl Error {
    pub fn failed(reason: impl fmt::Display) -> Self {
        Self::Failed(reason.to_string())
    }
}

impl fmt::Display for Error {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        out.write_str(match self {
            Self::Absent => "The service is not running",
            Self::Failed(reason) => reason,
        })
    }
}

impl std::error::Error for Error {}

impl From<zbus::Error> for Error {
    fn from(error: zbus::Error) -> Self {
        let (name, text) = match &error {
            zbus::Error::MethodError(name, text, _) => (name.to_string(), text.clone()),
            zbus::Error::FDO(standard) => match &**standard {
                fdo::Error::ServiceUnknown(_)
                | fdo::Error::NameHasNoOwner(_)
                | fdo::Error::SpawnServiceNotFound(_) => return Self::Absent,
                other => (String::new(), zbus::DBusError::description(other).map(str::to_owned)),
            },
            _ => (String::new(), None),
        };
        // systemd starts most services, and answers for those that the user has turned off.
        if ["org.freedesktop.systemd1.NoSuchUnit", "org.freedesktop.systemd1.UnitMasked"].contains(&&*name) {
            return Self::Absent;
        }
        Self::Failed(text.filter(|text| !text.is_empty()).unwrap_or_else(|| error.to_string()))
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Bus {
    System,
    Session,
    #[cfg(test)]
    At(&'static str),
}

thread_local! {
    static OPEN: RefCell<HashMap<Bus, Rc<Mutex<Option<Connection>>>>> = RefCell::default();
}

impl Bus {
    /// The connection that everything here shares. A lost one is replaced.
    async fn connect(self) -> Result<Connection> {
        let slot = OPEN.with_borrow_mut(|open| Rc::clone(open.entry(self).or_default()));
        let mut slot = slot.lock().await;
        if let Some(connection) = slot.as_ref().filter(|connection| !connection.is_closed()) {
            return Ok(connection.clone());
        }
        let builder = match self {
            Self::System => connection::Builder::system(),
            Self::Session => connection::Builder::session(),
            #[cfg(test)]
            Self::At(address) => connection::Builder::address(address),
        };
        let connection = within(builder.build()).await?;
        *slot = Some(connection.clone());
        Ok(connection)
    }
}

/// A program on a bus.
#[derive(Clone, Copy, Debug)]
pub struct Service {
    pub bus: Bus,
    pub name: &'static str,
    /// Whether to start it. Something else decides about those that drive optional hardware.
    pub start: bool,
}

impl Service {
    /// Do what the user asked for. The system can ask for a password first, so this has no limit.
    pub async fn call<A, R>(self, path: &str, method: Method<A, R>, arguments: &A) -> Result<R>
    where
        A: serde::Serialize + DynamicType,
        R: for<'d> DynamicDeserialize<'d>,
    {
        let connection = self.bus.connect().await?;
        ask(&connection, self.name, path, method, arguments, MethodFlags::ALLOW_INTERACTIVE_AUTH).await
    }

    pub async fn set<T>(self, path: &str, setting: Setting<T>, value: T) -> Result<()>
    where
        T: Type + Into<Variant<'static>>,
    {
        const SET: Method<(&str, &str, Variant<'static>)> =
            Method::new("org.freedesktop.DBus.Properties", "Set");
        self.call(path, SET, &(setting.interface, setting.name, value.into())).await
    }
}

async fn ask<A, R>(
    connection: &Connection,
    service: &str,
    path: &str,
    method: Method<A, R>,
    arguments: &A,
    flags: MethodFlags,
) -> Result<R>
where
    A: serde::Serialize + DynamicType,
    R: for<'d> DynamicDeserialize<'d>,
{
    let proxy: Proxy<'_> = zbus::proxy::Builder::new(connection)
        .destination(service)
        .path(path)
        .interface(method.interface)
        .cache_properties(CacheProperties::No)
        .build()
        .await?;
    let reply = proxy.call_with_flags(method.name, flags, arguments).await?;
    reply.ok_or_else(|| Error::failed("The service did not answer"))
}

async fn within<T>(work: impl Future<Output = zbus::Result<T>>) -> Result<T> {
    match glib::future_with_timeout(PATIENCE, work).await {
        Ok(result) => Ok(result?),
        Err(_) => Err(Error::failed("The service did not answer in time")),
    }
}

/// The message of an error from GLib's own D-Bus calls, without its prefix.
pub fn explain(error: &glib::Error) -> String {
    let mut error = error.clone();
    gio::DBusError::strip_remote_error(&mut error);
    error.message().to_owned()
}
