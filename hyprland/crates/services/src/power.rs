//! Power profiles, from power-profiles-daemon or a compatible service.

use crate::{
    Reading, State,
    bus::{self, Bus, Error, Reader, Service, Setting, interface},
};
use std::collections::HashMap;
use zbus::OwnedVariant;

const DAEMON: Service =
    Service { bus: Bus::System, name: "org.freedesktop.UPower.PowerProfiles", start: true };
const PATH: &str = "/org/freedesktop/UPower/PowerProfiles";
const ACTIVE: Setting<String> = Setting::new("org.freedesktop.UPower.PowerProfiles", "ActiveProfile");

interface! {
    Daemon: "org.freedesktop.UPower.PowerProfiles" {
        active: String = "ActiveProfile",
        profiles: Vec<HashMap<String, OwnedVariant>> = "Profiles",
    }
}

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
}

#[derive(Clone, Default)]
pub struct PowerProfiles {
    pub state: State<Reading<Profiles>>,
}

impl PowerProfiles {
    pub fn follow() -> Self {
        let this = Self::default();
        let state = this.state.clone();
        bus::follow(DAEMON, read, move |reading| state.set(reading));
        this
    }

    pub async fn select(&self, profile: Profile) -> anyhow::Result<()> {
        Ok(DAEMON.set(PATH, ACTIVE, profile.name().to_owned()).await?)
    }
}

async fn read(daemon: &Reader) -> bus::Result<Profiles> {
    let daemon: Daemon = daemon.get(PATH).await?;
    let mut available = Vec::new();
    for entry in &daemon.profiles {
        let name: String = bus::property(entry, "Profiles", "Profile")?;
        // A profile that this program cannot name is left out. It can still be the active one.
        available.extend(Profile::parse(&name));
    }
    let active = Profile::parse(&daemon.active)
        .ok_or_else(|| Error::failed(format!("The power profile {} is unknown", daemon.active)))?;
    Ok(Profiles { active, available })
}

#[cfg(test)]
pub(crate) const USES: &[&[bus::Use]] = &[<Daemon as bus::Interface>::USES, &[ACTIVE.uses()]];
