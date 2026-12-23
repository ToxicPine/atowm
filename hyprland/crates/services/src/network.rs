//! The primary connection and the Wi-Fi switch, from NetworkManager.

use crate::{Reading, State, bus};
use anyhow::{Context, Result};
use glib::variant::{ObjectPath, ToVariant};
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
};

const SERVICE: &str = "org.freedesktop.NetworkManager";

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Link {
    Offline,
    Connecting,
    Wired { name: String },
    Wireless { ssid: String, strength: u8 },
    Other { name: String },
}

#[derive(Clone, Default)]
pub struct Network {
    pub link: State<Reading<Link>>,
    /// Unavailable without a Wi-Fi adapter.
    pub wifi: State<Reading<bool>>,
    manager: Rc<RefCell<Option<gio::DBusProxy>>>,
    /// Keeps the active connection's proxies, and their signals, alive.
    active: Rc<RefCell<Vec<gio::DBusProxy>>>,
    generation: Rc<Cell<u64>>,
}

async fn proxy(path: &str, interface: &str) -> Result<gio::DBusProxy> {
    bus::system(SERVICE, path, &format!("{SERVICE}{interface}")).await
}

impl Network {
    pub fn follow() -> Self {
        let this = Self::default();
        bus::start(&this.link, "NetworkManager", {
            let this = this.clone();
            async move {
                let manager = proxy("/org/freedesktop/NetworkManager", "").await?;
                *this.manager.borrow_mut() = Some(manager.clone());
                let changed = this.clone();
                bus::watch(&manager, move |_| changed.refresh());
                this.refresh();
                Ok(())
            }
        });
        this
    }

    fn refresh(&self) {
        let this = self.clone();
        let generation = self.generation.get() + 1;
        self.generation.set(generation);
        glib::spawn_future_local(async move {
            let manager = this.manager.borrow().clone().expect("set before the first refresh");
            if !bus::online(&manager) {
                this.link.set(Reading::Unavailable);
                this.wifi.set(Reading::Unavailable);
                return;
            }
            let result = this.read(&manager).await;
            // A newer change has started its own read.
            if this.generation.get() != generation {
                return;
            }
            match result {
                Ok((link, proxies)) => {
                    *this.active.borrow_mut() = proxies;
                    this.link.set(Reading::Ready(link));
                }
                // The connection can disappear between the signal and the read.
                Err(error) => tracing::debug!(%error, "cannot read the network connection"),
            }
            let wifi = match has_wifi(&manager).await {
                true => Reading::Ready(bus::property(&manager, "WirelessEnabled").unwrap_or(false)),
                false => Reading::Unavailable,
            };
            if this.generation.get() == generation {
                this.wifi.set(wifi);
            }
        });
    }

    async fn read(&self, manager: &gio::DBusProxy) -> Result<(Link, Vec<gio::DBusProxy>)> {
        let path = |name: &str| {
            bus::property::<ObjectPath>(manager, name)
                .map(|path| path.as_str().to_owned())
                .filter(|path| path != "/")
        };
        let Some(primary) = path("PrimaryConnection") else {
            let link = match path("ActivatingConnection") {
                Some(_) => Link::Connecting,
                None => Link::Offline,
            };
            return Ok((link, Vec::new()));
        };
        let connection = proxy(&primary, ".Connection.Active").await?;
        let name: String = bus::property(&connection, "Id").context("no connection name")?;
        let kind: String = bus::property(&connection, "Type").unwrap_or_default();
        let link = match kind.as_str() {
            "802-3-ethernet" => Link::Wired { name },
            "802-11-wireless" => {
                let access: Option<ObjectPath> = bus::property(&connection, "SpecificObject");
                let access = access.context("no access point")?;
                let access = proxy(access.as_str(), ".AccessPoint").await?;
                let state = self.link.clone();
                bus::watch(&access, move |access| {
                    // The access point can go away before the connection does.
                    if bus::property::<u8>(access, "Strength").is_some() {
                        state.set(Reading::Ready(wireless(access)));
                    }
                });
                let link = wireless(&access);
                return Ok((link, vec![connection, access]));
            }
            _ => Link::Other { name },
        };
        Ok((link, vec![connection]))
    }

    pub async fn enable_wifi(&self, on: bool) -> Result<()> {
        let manager = self.manager.borrow().clone().context("NetworkManager is not running")?;
        bus::set_property(&manager, "WirelessEnabled", &on.to_variant()).await
    }
}

fn wireless(access: &gio::DBusProxy) -> Link {
    let ssid: Vec<u8> = bus::property(access, "Ssid").unwrap_or_default();
    Link::Wireless {
        ssid: String::from_utf8_lossy(&ssid).into_owned(),
        strength: bus::property(access, "Strength").unwrap_or(0),
    }
}

async fn has_wifi(manager: &gio::DBusProxy) -> bool {
    let paths: Vec<ObjectPath> = bus::property(manager, "Devices").unwrap_or_default();
    for path in paths {
        if let Ok(device) = proxy(path.as_str(), ".Device").await
            && bus::property::<u32>(&device, "DeviceType") == Some(2)
        {
            return true;
        }
    }
    false
}
