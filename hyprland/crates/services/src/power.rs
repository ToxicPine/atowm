//! Power profiles, from power-profiles-daemon or a compatible service.

use crate::{Reading, State, bus};
use anyhow::{Context, Result};
use glib::variant::ToVariant;
use std::{cell::RefCell, collections::HashMap, rc::Rc};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Profile {
    PowerSaver,
    Balanced,
    Performance,
}

impl Profile {
    fn parse(name: &str) -> Option<Self> {
        Some(match name {
            "power-saver" => Self::PowerSaver,
            "balanced" => Self::Balanced,
            "performance" => Self::Performance,
            _ => return None,
        })
    }

    fn name(self) -> &'static str {
        match self {
            Self::PowerSaver => "power-saver",
            Self::Balanced => "balanced",
            Self::Performance => "performance",
        }
    }

    pub fn icon(self) -> &'static str {
        match self {
            Self::PowerSaver => "power-profile-power-saver-symbolic",
            Self::Balanced => "power-profile-balanced-symbolic",
            Self::Performance => "power-profile-performance-symbolic",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Profiles {
    pub active: Profile,
    pub available: Vec<Profile>,
    /// The hardware is limiting the performance profile.
    pub degraded: bool,
}

#[derive(Clone, Default)]
pub struct PowerProfiles {
    pub state: State<Reading<Profiles>>,
    proxy: Rc<RefCell<Option<gio::DBusProxy>>>,
}

impl PowerProfiles {
    pub fn follow() -> Self {
        let this = Self::default();
        bus::start(&this.state, "power-profiles-daemon", {
            let this = this.clone();
            async move {
                let mut proxy = bus::system(
                    "org.freedesktop.UPower.PowerProfiles",
                    "/org/freedesktop/UPower/PowerProfiles",
                    "org.freedesktop.UPower.PowerProfiles",
                )
                .await?;
                if !bus::online(&proxy) {
                    // The name before version 0.20.
                    proxy = bus::system(
                        "net.hadess.PowerProfiles",
                        "/net/hadess/PowerProfiles",
                        "net.hadess.PowerProfiles",
                    )
                    .await?;
                }
                bus::follow(&proxy, &this.state, read);
                *this.proxy.borrow_mut() = Some(proxy);
                Ok(())
            }
        });
        this
    }

    pub async fn select(&self, profile: Profile) -> Result<()> {
        let proxy = self.proxy.borrow().clone().context("Power profiles are not available")?;
        bus::set_property(&proxy, "ActiveProfile", &profile.name().to_variant()).await
    }
}

fn read(proxy: &gio::DBusProxy) -> Reading<Profiles> {
    if !bus::online(proxy) {
        return Reading::Unavailable;
    }
    let Some(active) = bus::property::<String>(proxy, "ActiveProfile").and_then(|name| Profile::parse(&name))
    else {
        return Reading::Unavailable;
    };
    let available = bus::property::<Vec<HashMap<String, glib::Variant>>>(proxy, "Profiles")
        .unwrap_or_default()
        .iter()
        .filter_map(|entry| Profile::parse(entry.get("Profile")?.str()?))
        .collect();
    Reading::Ready(Profiles {
        active,
        available,
        degraded: bus::property::<String>(proxy, "PerformanceDegraded")
            .is_some_and(|reason| !reason.is_empty()),
    })
}
