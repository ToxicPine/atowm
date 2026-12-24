//! The combined battery that UPower reports for the desktop.

use crate::{
    Reading, State,
    bus::{self, Bus, Error, Reader, Service, interface},
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Charge {
    Charging,
    Discharging,
    Full,
    /// Plugged in, but not charging.
    Idle,
    /// The battery does not say.
    Unknown,
}

const UPOWER: Service = Service { bus: Bus::System, name: "org.freedesktop.UPower", start: true };

interface! {
    Device: "org.freedesktop.UPower.Device" {
        present: bool = "IsPresent",
        percentage: f64 = "Percentage",
        state: u32 = "State",
        to_empty: i64 = "TimeToEmpty",
        to_full: i64 = "TimeToFull",
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Battery {
    pub percent: u8,
    pub charge: Charge,
    /// Seconds until empty or full.
    pub remaining: Option<u64>,
}

impl Battery {
    pub fn low(&self) -> bool {
        self.percent <= 15 && self.charge == Charge::Discharging
    }

    /// The matching Adwaita symbolic icon.
    pub fn icon(&self) -> String {
        let level = (u32::from(self.percent) + 5) / 10 * 10;
        match self.charge {
            Charge::Charging => format!("battery-level-{level}-charging-symbolic"),
            Charge::Full | Charge::Idle if level == 100 => "battery-level-100-charged-symbolic".into(),
            Charge::Idle => format!("battery-level-{level}-plugged-in-symbolic"),
            _ => format!("battery-level-{level}-symbolic"),
        }
    }
}

pub fn follow() -> State<Reading<Battery>> {
    let state = State::default();
    let shown = state.clone();
    bus::follow(UPOWER, read, move |reading| shown.set(reading));
    state
}

async fn read(upower: &Reader) -> bus::Result<Battery> {
    let device: Device = upower.get("/org/freedesktop/UPower/devices/DisplayDevice").await?;
    if !device.present {
        return Err(Error::Absent);
    }
    let charge = match device.state {
        0 => Charge::Unknown,
        1 => Charge::Charging,
        // The third is empty. The last waits to discharge.
        2 | 3 | 6 => Charge::Discharging,
        4 => Charge::Full,
        5 => Charge::Idle,
        other => return Err(Error::failed(format!("UPower reports the unknown battery state {other}"))),
    };
    let time = match charge {
        Charge::Charging => device.to_full,
        Charge::Discharging => device.to_empty,
        _ => 0,
    };
    Ok(Battery {
        percent: device.percentage.round().clamp(0.0, 100.0) as u8,
        charge,
        remaining: u64::try_from(time).ok().filter(|seconds| *seconds > 0),
    })
}

#[cfg(test)]
pub(crate) const USES: &[&[bus::Use]] = &[<Device as bus::Interface>::USES];
