//! Icons that applications add to the top bar, by the StatusNotifierItem protocol.

mod item;
mod menu;

pub use item::{Item, Look, Picture, Pixels};
pub use menu::{Menu, Row, Toggle};

use crate::{Reading, State, bus};
use glib::variant::{ToVariant, Variant};
use std::{
    cell::{Cell, RefCell},
    rc::{Rc, Weak},
    time::{Duration, Instant},
};

const NAME: &str = "org.kde.StatusNotifierWatcher";
const PATH: &str = "/StatusNotifierWatcher";
const ITEM_PATH: &str = "/StatusNotifierItem";
const MOST_ITEMS: usize = 64;
/// How long an application may raise its window after a click on its icon.
const RAISE: Duration = Duration::from_secs(3);
const INTERFACE: &str = r#"
<node><interface name="org.kde.StatusNotifierWatcher">
  <method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method>
  <method name="RegisterStatusNotifierHost"><arg type="s" direction="in"/></method>
  <property name="RegisteredStatusNotifierItems" type="as" access="read"/>
  <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
  <property name="ProtocolVersion" type="i" access="read"/>
  <signal name="StatusNotifierItemRegistered"><arg type="s"/></signal>
  <signal name="StatusNotifierItemUnregistered"><arg type="s"/></signal>
  <signal name="StatusNotifierHostRegistered"/>
</interface></node>"#;

/// Something an application did not do.
pub struct Complaint {
    pub application: String,
    pub reason: String,
}

type Report = Rc<dyn Fn(Complaint)>;

#[derive(Default)]
struct Inner {
    all: RefCell<Vec<Rc<Item>>>,
    /// The process whose icon was clicked last, and when.
    used: Cell<Option<(u32, Instant)>>,
    report: RefCell<Option<Report>>,
}

/// The visible icons in the order of their registration. Unavailable while another tray runs.
#[derive(Clone, Default)]
pub struct Tray {
    pub items: State<Reading<Vec<Rc<Item>>>>,
    inner: Rc<Inner>,
}

/// KDE sends a bus name, Ayatana an object path and Electron both together.
fn address(service: &str, sender: &str) -> Option<(String, String)> {
    let at = service.find('/').unwrap_or(service.len());
    let (name, path) = service.split_at(at);
    let name = if name.is_empty() { sender } else { name };
    let path = if path.is_empty() { ITEM_PATH } else { path };
    (gio::dbus_is_name(name) && Variant::is_object_path(path)).then(|| (name.into(), path.into()))
}

impl Tray {
    /// Become the session's tray. It waits its turn if another one runs.
    pub fn serve(&self, report: impl Fn(Complaint) + 'static) {
        *self.inner.report.borrow_mut() = Some(Rc::new(report));
        let node = gio::DBusNodeInfo::for_xml(INTERFACE).expect("the interface is valid");
        let interface = node.lookup_interface(NAME).expect("the interface is declared");
        let (this, acquired, lost) = (self.clone(), self.clone(), self.clone());
        gio::bus_own_name(
            gio::BusType::Session,
            NAME,
            gio::BusNameOwnerFlags::NONE,
            move |connection, _| {
                let (server, reader) = (this.clone(), this.clone());
                let registration = connection
                    .register_object(PATH, &interface)
                    .method_call(move |bus, sender, _, _, method, arguments, invocation| {
                        let result = match method {
                            "RegisterStatusNotifierItem" => {
                                let (service,) = arguments.get::<(String,)>().unwrap_or_default();
                                server.register(&bus, &service, sender.unwrap_or_default())
                            }
                            _ => Ok(()),
                        };
                        invocation.return_result(result.map(|()| None));
                    })
                    .property(move |_, _, _, _, name| match name {
                        "RegisteredStatusNotifierItems" => reader.addresses().to_variant(),
                        "IsStatusNotifierHostRegistered" => true.to_variant(),
                        _ => 0i32.to_variant(),
                    })
                    .build();
                if let Err(error) = registration {
                    tracing::error!(%error, "cannot serve the tray");
                }
            },
            move |bus, _| {
                acquired.publish();
                emit(&bus, "StatusNotifierHostRegistered", None);
            },
            move |_, _| {
                tracing::info!("another tray is running");
                // Dropping an item can come back here, so the list is free by then.
                let left = lost.inner.all.take();
                lost.items.set(Reading::Unavailable);
                drop(left);
            },
        );
    }

    fn addresses(&self) -> Vec<String> {
        self.inner.all.borrow().iter().map(|item| item.address()).collect()
    }

    fn register(&self, bus: &gio::DBusConnection, service: &str, sender: &str) -> Result<(), glib::Error> {
        let Some((name, path)) = address(service, sender) else {
            return Err(glib::Error::new(gio::DBusError::InvalidArgs, "Invalid status item"));
        };
        let known = self.inner.all.borrow().iter().find(|item| item.is(&name, &path)).cloned();
        if let Some(item) = known {
            item.refresh();
            return Ok(());
        }
        if self.inner.all.borrow().len() >= MOST_ITEMS {
            return Err(glib::Error::new(gio::DBusError::LimitsExceeded, "Too many status items"));
        }
        let item = Item::new(bus, self.downgrade(), name, path);
        emit(bus, "StatusNotifierItemRegistered", Some(&item.address()));
        self.inner.all.borrow_mut().push(item);
        Ok(())
    }

    fn downgrade(&self) -> Link {
        Link { items: self.items.clone(), inner: Rc::downgrade(&self.inner) }
    }

    fn publish(&self) {
        let visible =
            |item: &&Rc<Item>| item.look.with(|look| look.as_ref().is_some_and(|look| look.visible));
        self.items.set(Reading::Ready(self.inner.all.borrow().iter().filter(visible).cloned().collect()));
    }

    /// Whether this process may take the focus because the user just used its icon.
    pub fn raises(&self, process: u32) -> bool {
        let Some((expected, since)) = self.inner.used.get() else { return false };
        // A Flatpak application reaches the bus through a separate proxy process.
        let same = process == expected || sandbox(process).is_some_and(|id| sandbox(expected) == Some(id));
        let raises = same && since.elapsed() < RAISE;
        if raises {
            self.inner.used.set(None);
        }
        raises
    }
}

/// The Flatpak instance of a process, or nothing for other applications.
fn sandbox(process: u32) -> Option<String> {
    let info = std::fs::read_to_string(format!("/proc/{process}/root/.flatpak-info")).ok()?;
    info.lines().find_map(|line| line.strip_prefix("instance-id=")).map(String::from)
}

fn emit(bus: &gio::DBusConnection, signal: &str, item: Option<&str>) {
    let arguments = item.map(|item| (item,).to_variant());
    let _ = bus.emit_signal(None, PATH, NAME, signal, arguments.as_ref());
}

/// How an item reaches its tray without keeping it alive.
struct Link {
    items: State<Reading<Vec<Rc<Item>>>>,
    inner: Weak<Inner>,
}

impl Link {
    fn tray(&self) -> Option<Tray> {
        Some(Tray { items: self.items.clone(), inner: self.inner.upgrade()? })
    }

    fn changed(&self) {
        if let Some(tray) = self.tray() {
            tray.publish();
        }
    }

    /// Nothing may raise its window while its process is unknown.
    fn used(&self, process: Option<u32>) {
        if let Some(inner) = self.inner.upgrade() {
            inner.used.set(process.map(|process| (process, Instant::now())));
        }
    }

    fn gone(&self, bus: &gio::DBusConnection, address: &str) {
        let Some(tray) = self.tray() else { return };
        // Dropping an item can end the code that asked for it, so do that last.
        let left: Vec<Rc<Item>> = {
            let mut all = tray.inner.all.borrow_mut();
            let (left, rest) = all.drain(..).partition(|item| item.address() == address);
            *all = rest;
            left
        };
        if !left.is_empty() {
            emit(bus, "StatusNotifierItemUnregistered", Some(address));
            tray.publish();
            glib::idle_add_local_once(move || drop(left));
        }
    }

    fn complain(&self, application: String, error: &glib::Error) {
        // Every action is optional in practice. An application that quits never replies.
        let ignored = [gio::DBusError::UnknownMethod, gio::DBusError::NoReply];
        if ignored.iter().any(|kind| error.matches(*kind)) {
            return;
        }
        let report = self.inner.upgrade().and_then(|inner| inner.report.borrow().clone());
        if let Some(report) = report {
            report(Complaint { application, reason: bus::explain(error) });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::address;

    #[test]
    fn applications_register_in_three_ways() {
        let is = |service: &str, name: &str, path: &str| {
            assert_eq!(address(service, ":1.7"), Some((name.into(), path.into())), "{service}");
        };
        is("org.kde.Item-4-1", "org.kde.Item-4-1", "/StatusNotifierItem");
        is("/org/ayatana/Item", ":1.7", "/org/ayatana/Item");
        is(":1.9/StatusNotifierItem", ":1.9", "/StatusNotifierItem");
        assert_eq!(address("not a name", ":1.7"), None);
    }
}
