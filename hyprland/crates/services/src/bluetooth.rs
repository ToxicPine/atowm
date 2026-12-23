//! The default Bluetooth adapter and its connected devices, from BlueZ.

use crate::{Reading, State, bus};
use anyhow::{Context, Result};
use gio::prelude::*;
use glib::variant::ToVariant;
use std::{cell::RefCell, rc::Rc};

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Adapter {
    pub powered: bool,
    pub connected: Vec<String>,
}

#[derive(Clone, Default)]
pub struct Bluetooth {
    pub state: State<Reading<Adapter>>,
    objects: Rc<RefCell<Option<gio::DBusObjectManagerClient>>>,
}

fn interface(object: &gio::DBusObject, name: &str) -> Option<gio::DBusProxy> {
    DBusObjectExt::interface(object, name)?.downcast().ok()
}

impl Bluetooth {
    pub fn follow() -> Self {
        let this = Self::default();
        bus::start(&this.state, "BlueZ", {
            let this = this.clone();
            async move {
                let objects = gio::AsyncInitable::builder::<gio::DBusObjectManagerClient>()
                    .property("bus-type", gio::BusType::System)
                    .property("flags", gio::DBusObjectManagerClientFlags::DO_NOT_AUTO_START)
                    .property("name", "org.bluez")
                    .property("object-path", "/")
                    .build_future(glib::Priority::DEFAULT)
                    .await?;
                *this.objects.borrow_mut() = Some(objects.clone());
                let refresh = this.clone();
                objects.connect_local("interface-proxy-properties-changed", false, move |_| {
                    refresh.refresh();
                    None
                });
                for signal in ["object-added", "object-removed", "notify::name-owner"] {
                    let refresh = this.clone();
                    objects.connect_local(signal, false, move |_| {
                        refresh.refresh();
                        None
                    });
                }
                this.refresh();
                Ok(())
            }
        });
        this
    }

    fn adapter(&self) -> Option<gio::DBusProxy> {
        let objects = self.objects.borrow().clone()?;
        let mut adapters: Vec<_> =
            objects.objects().iter().filter_map(|object| interface(object, "org.bluez.Adapter1")).collect();
        adapters.sort_by_key(|adapter| adapter.object_path());
        adapters.into_iter().next()
    }

    fn refresh(&self) {
        let Some(adapter) = self.adapter() else {
            return self.state.set(Reading::Unavailable);
        };
        let objects = self.objects.borrow().clone().expect("an adapter came from it");
        let mut connected: Vec<String> = objects
            .objects()
            .iter()
            .filter_map(|object| interface(object, "org.bluez.Device1"))
            .filter(|device| bus::property(device, "Connected") == Some(true))
            .filter_map(|device| bus::property(&device, "Alias"))
            .collect();
        connected.sort();
        self.state.set(Reading::Ready(Adapter {
            powered: bus::property(&adapter, "Powered").unwrap_or(false),
            connected,
        }));
    }

    pub async fn power(&self, on: bool) -> Result<()> {
        let adapter = self.adapter().context("There is no Bluetooth adapter")?;
        bus::set_property(&adapter, "Powered", &on.to_variant()).await
    }
}
