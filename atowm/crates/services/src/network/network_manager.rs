//! NetworkManager.

use super::{Block, Link, Manager, Mobile, Radio, Status, modems};
use crate::{
    Reading,
    bus::{self, Bus, Reader, Service, Setting, interface},
};
use futures_util::future::LocalBoxFuture;
use std::{cell::RefCell, rc::Rc};
use zbus::OwnedObjectPath;

const SERVICE: Service = Service { bus: Bus::System, name: "org.freedesktop.NetworkManager", start: false };
const PATH: &str = "/org/freedesktop/NetworkManager";
const WIFI: Setting<bool> = Setting::new("org.freedesktop.NetworkManager", "WirelessEnabled");
const MOBILE: Setting<bool> = Setting::new("org.freedesktop.NetworkManager", "WwanEnabled");
/// `NM_DEVICE_TYPE_WIFI` and `NM_DEVICE_TYPE_MODEM`
const ADAPTER: u32 = 2;
const MODEM: u32 = 8;

interface! {
    Root: "org.freedesktop.NetworkManager" {
        primary: OwnedObjectPath = "PrimaryConnection",
        activating: OwnedObjectPath = "ActivatingConnection",
        devices: Vec<OwnedObjectPath> = "Devices",
        networking: bool = "NetworkingEnabled",
        wifi: bool = "WirelessEnabled",
        mobile: bool = "WwanEnabled",
        mobile_hardware: bool = "WwanHardwareEnabled",
    }
}

interface! {
    Connection: "org.freedesktop.NetworkManager.Connection.Active" {
        name: String = "Id",
        kind: String = "Type",
        access: OwnedObjectPath = "SpecificObject",
    }
}

interface! {
    AccessPoint: "org.freedesktop.NetworkManager.AccessPoint" {
        ssid: Vec<u8> = "Ssid",
        strength: u8 = "Strength",
    }
}

interface! {
    Device: "org.freedesktop.NetworkManager.Device" { kind: u32 = "DeviceType" }
}

pub struct NetworkManager;

impl Manager for NetworkManager {
    fn follow(&self, publish: Box<dyn Fn(Reading<Status>)>) {
        let latest = Rc::new(RefCell::new((Reading::Unknown, Vec::new())));
        let publish = Rc::new(move |latest: &RefCell<(Reading<Status>, Vec<String>)>| {
            let (status, carrier) = latest.borrow().clone();
            publish(status.map(|mut status| {
                if let Some(mobile) = &mut status.mobile {
                    mobile.connection = carrier;
                }
                status
            }));
        });
        let (status, tell) = (Rc::clone(&latest), Rc::clone(&publish));
        bus::follow(SERVICE, read, move |reading| {
            status.borrow_mut().0 = reading;
            tell(&status);
        });
        // Only ModemManager knows the carrier. The switch works without it.
        modems::follow(move |carrier| {
            latest.borrow_mut().1 = carrier;
            publish(&latest);
        });
    }

    fn switch(&self, radio: Radio, on: bool) -> LocalBoxFuture<'static, bus::Result<()>> {
        let setting = match radio {
            Radio::Wifi => WIFI,
            Radio::Mobile => MOBILE,
        };
        Box::pin(SERVICE.set(PATH, setting, on))
    }
}

async fn read(manager: &Reader) -> bus::Result<Status> {
    let root: Root = manager.get(PATH).await?;
    let link = if root.primary.as_str() != "/" {
        Some(connection(manager, root.primary.as_str()).await?)
    } else if root.activating.as_str() != "/" {
        Some(Link::Connecting)
    } else {
        None
    };
    let mut kinds = Vec::new();
    for device in &root.devices {
        kinds.push(manager.get::<Device>(device.as_str()).await?.kind);
    }
    Ok(Status {
        link,
        wifi: kinds.contains(&ADAPTER).then_some(root.wifi),
        mobile: kinds.contains(&MODEM).then(|| Mobile {
            on: root.mobile,
            blocked: match (root.mobile_hardware, root.networking) {
                (false, _) => Some(Block::Hardware),
                (_, false) => Some(Block::Networking),
                _ => None,
            },
            connection: Vec::new(),
        }),
    })
}

async fn connection(manager: &Reader, path: &str) -> bus::Result<Link> {
    let Connection { name, kind, access } = manager.get(path).await?;
    Ok(match kind.as_str() {
        "802-3-ethernet" => Link::Wired { name },
        // It has no access point while something else runs the adapter.
        "802-11-wireless" if access.as_str() == "/" => Link::Wireless { ssid: name, strength: None },
        "802-11-wireless" => {
            let point: AccessPoint = manager.get(access.as_str()).await?;
            let ssid = String::from_utf8_lossy(&point.ssid).into_owned();
            Link::Wireless { ssid, strength: Some(point.strength) }
        }
        _ => Link::Other { name },
    })
}

#[cfg(test)]
pub(crate) const USES: &[&[bus::Use]] = &[
    <Root as bus::Interface>::USES,
    <Connection as bus::Interface>::USES,
    <AccessPoint as bus::Interface>::USES,
    <Device as bus::Interface>::USES,
    &[WIFI.uses(), MOBILE.uses()],
];
