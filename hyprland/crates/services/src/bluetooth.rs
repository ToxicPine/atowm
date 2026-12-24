//! The default Bluetooth adapter and its connected devices, from BlueZ.

use crate::{
    Reading, State,
    bus::{self, Bus, Error, Reader, Service, Setting, interface},
};
use anyhow::{Context, Result};

/// The system starts it with the first adapter.
const BLUEZ: Service = Service { bus: Bus::System, name: "org.bluez", start: false };
const POWERED: Setting<bool> = Setting::new("org.bluez.Adapter1", "Powered");

interface! {
    Radio: "org.bluez.Adapter1" { powered: bool = "Powered" }
}

interface! {
    Device: "org.bluez.Device1" { connected: bool = "Connected", name: String = "Alias" }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Adapter {
    path: String,
    pub powered: bool,
    pub connected: Vec<String>,
}

#[derive(Clone, Default)]
pub struct Bluetooth {
    pub state: State<Reading<Adapter>>,
}

impl Bluetooth {
    pub fn follow() -> Self {
        let this = Self::default();
        let state = this.state.clone();
        bus::follow(BLUEZ, read, move |reading| state.set(reading));
        this
    }

    pub async fn power(&self, on: bool) -> Result<()> {
        let path = self.state.with(|state| state.ready().map(|adapter| adapter.path.clone()));
        Ok(BLUEZ.set(&path.context("There is no Bluetooth adapter")?, POWERED, on).await?)
    }
}

async fn read(bluez: &Reader) -> bus::Result<Adapter> {
    let (path, radio) = bluez.all::<Radio>("/").await?.pop_first().ok_or(Error::Absent)?;
    let devices = bluez.all::<Device>("/").await?.into_values();
    let mut connected: Vec<String> =
        devices.filter(|device| device.connected).map(|device| device.name).collect();
    connected.sort();
    Ok(Adapter { path, powered: radio.powered, connected })
}
