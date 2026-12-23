//! The primary connection and the radio switches, from NetworkManager and ModemManager.

use crate::{Reading, State, bus};
use anyhow::{Context, Result};
use gio::prelude::*;
use glib::variant::{ObjectPath, ToVariant};
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
};

const SERVICE: &str = "org.freedesktop.NetworkManager";
const MODEMS: &str = "org.freedesktop.ModemManager1";
const WIFI: u32 = 2;
const MODEM: u32 = 8;
/// `MM_MODEM_STATE_CONNECTED`
const CONNECTED: i32 = 11;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Link {
    Offline,
    Connecting,
    Wired {
        name: String,
    },
    /// The strength in percent, if it is known.
    Wireless {
        ssid: String,
        strength: Option<u8>,
    },
    Other {
        name: String,
    },
}

/// The mobile data switch.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Mobile {
    pub on: bool,
    /// Something else keeps it off.
    pub blocked: Option<Block>,
    /// The carrier and the technology. Empty while disconnected.
    pub connection: Vec<String>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Block {
    /// A switch on the machine.
    Hardware,
    /// All networking is off.
    Networking,
}

#[derive(Clone, Default)]
pub struct Network {
    pub link: State<Reading<Link>>,
    /// Unavailable without a Wi-Fi adapter.
    pub wifi: State<Reading<bool>>,
    /// Unavailable without a modem.
    pub mobile: State<Reading<Mobile>>,
    modems: Rc<RefCell<Option<gio::DBusObjectManagerClient>>>,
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
        // The kernel reports changes even where something else manages the network.
        let changed = this.clone();
        gio::NetworkMonitor::default().connect_network_changed(move |_, _| {
            if changed.manager.borrow().as_ref().is_none_or(|manager| !bus::online(manager)) {
                changed.link.set(Reading::Ready(interface()));
            }
        });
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
        // Only this service knows the carrier. Without it the switch still works.
        let modems = this.clone();
        glib::spawn_future_local(async move {
            if let Err(error) = modems.follow_modems().await {
                tracing::debug!(%error, "cannot follow ModemManager");
            }
        });
        this
    }

    async fn follow_modems(&self) -> Result<()> {
        let bus = gio::bus_get_future(gio::BusType::System).await?;
        let modems = gio::DBusObjectManagerClient::new_future(
            &bus,
            gio::DBusObjectManagerClientFlags::DO_NOT_AUTO_START,
            MODEMS,
            "/org/freedesktop/ModemManager1",
        )
        .await?;
        for signal in ["interface-proxy-properties-changed", "object-added", "object-removed"] {
            let this = self.clone();
            modems.connect_local(signal, false, move |_| {
                this.mobile.update(|mobile| {
                    if let Reading::Ready(mobile) = mobile {
                        mobile.connection = this.carrier();
                    }
                });
                None
            });
        }
        *self.modems.borrow_mut() = Some(modems);
        self.refresh();
        Ok(())
    }

    fn carrier(&self) -> Vec<String> {
        let modems = self.modems.borrow();
        let objects = modems.as_ref().map(|modems| modems.objects()).unwrap_or_default();
        let found = objects.iter().find_map(|object| {
            let proxy = |interface: &str| {
                DBusObjectExt::interface(object, &format!("{MODEMS}.{interface}"))?.downcast().ok()
            };
            let modem: gio::DBusProxy = proxy("Modem")?;
            if bus::property::<i32>(&modem, "State") != Some(CONNECTED) {
                return None;
            }
            let name: Option<gio::DBusProxy> = proxy("Modem.Modem3gpp");
            let name: Option<String> = name.and_then(|proxy| bus::property(&proxy, "OperatorName"));
            let technology = generation(bus::property(&modem, "AccessTechnologies").unwrap_or(0));
            let parts = [name.map(|name| name.trim().to_owned()), technology.map(String::from)];
            Some(parts.into_iter().flatten().filter(|part| !part.is_empty()).collect())
        });
        found.unwrap_or_default()
    }

    fn refresh(&self) {
        let this = self.clone();
        let generation = self.generation.get() + 1;
        self.generation.set(generation);
        glib::spawn_future_local(async move {
            // The kernel can report a change before NetworkManager has answered.
            let Some(manager) = this.manager.borrow().clone() else { return };
            if !bus::online(&manager) {
                this.link.set(Reading::Ready(interface()));
                this.wifi.set(Reading::Unavailable);
                this.mobile.set(Reading::Unavailable);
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
            let devices = device_types(&manager).await;
            if this.generation.get() != generation {
                return;
            }
            let on = |name| bus::property(&manager, name).unwrap_or(false);
            let present = |kind| devices.contains(&kind);
            this.wifi.set(match present(WIFI) {
                true => Reading::Ready(on("WirelessEnabled")),
                false => Reading::Unavailable,
            });
            this.mobile.set(match present(MODEM) {
                true => Reading::Ready(Mobile {
                    on: on("WwanEnabled"),
                    blocked: match (on("WwanHardwareEnabled"), on("NetworkingEnabled")) {
                        (false, _) => Some(Block::Hardware),
                        (_, false) => Some(Block::Networking),
                        _ => None,
                    },
                    connection: this.carrier(),
                }),
                false => Reading::Unavailable,
            });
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
        self.enable("WirelessEnabled", on).await
    }

    pub async fn enable_mobile(&self, on: bool) -> Result<()> {
        self.enable("WwanEnabled", on).await
    }

    async fn enable(&self, radio: &str, on: bool) -> Result<()> {
        let manager = self.manager.borrow().clone().context("NetworkManager is not running")?;
        bus::set_property(&manager, radio, &on.to_variant()).await
    }
}

/// The interface with the default route, for networks that NetworkManager does not manage.
fn interface() -> Link {
    let routes = std::fs::read_to_string("/proc/net/route").unwrap_or_default();
    let default = routes.lines().skip(1).find_map(|line| {
        let mut fields = line.split_whitespace();
        let (name, destination) = (fields.next()?, fields.next()?);
        (destination == "00000000").then(|| name.to_owned())
    });
    let Some(name) = default else { return Link::Offline };
    let has = |part: &str| std::path::Path::new("/sys/class/net").join(&name).join(part).exists();
    if has("wireless") || has("phy80211") {
        Link::Wireless { ssid: name, strength: None }
    } else if has("device") {
        Link::Wired { name }
    } else {
        Link::Other { name }
    }
}

fn wireless(access: &gio::DBusProxy) -> Link {
    let ssid: Vec<u8> = bus::property(access, "Ssid").unwrap_or_default();
    Link::Wireless {
        ssid: String::from_utf8_lossy(&ssid).into_owned(),
        strength: bus::property(access, "Strength"),
    }
}

async fn device_types(manager: &gio::DBusProxy) -> Vec<u32> {
    let paths: Vec<ObjectPath> = bus::property(manager, "Devices").unwrap_or_default();
    let mut types = Vec::new();
    for path in paths {
        if let Ok(device) = proxy(path.as_str(), ".Device").await {
            types.extend(bus::property::<u32>(&device, "DeviceType"));
        }
    }
    types
}

/// ModemManager's flags for access technologies. A phone on 5G often reports 4G beside it.
fn generation(flags: u32) -> Option<&'static str> {
    [(1 << 15, "5G"), (1 << 14 | 1 << 16 | 1 << 17, "4G"), (0x3FE0, "3G"), (0x1E, "2G")]
        .into_iter()
        .find_map(|(mask, name)| (flags & mask != 0).then_some(name))
}
