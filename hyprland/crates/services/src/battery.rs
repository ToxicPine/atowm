//! The combined battery that UPower reports for the desktop.

use crate::{Reading, State, bus};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Charge {
    Charging,
    Discharging,
    Full,
    /// Plugged in, but not charging.
    Idle,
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
    bus::start(&state, "UPower", {
        let state = state.clone();
        async move {
            let device = bus::system(
                "org.freedesktop.UPower",
                "/org/freedesktop/UPower/devices/DisplayDevice",
                "org.freedesktop.UPower.Device",
            )
            .await?;
            bus::follow(&device, &state, read);
            Ok(())
        }
    });
    state
}

fn read(device: &gio::DBusProxy) -> Reading<Battery> {
    if !bus::online(device) || bus::property::<bool>(device, "IsPresent") != Some(true) {
        return Reading::Unavailable;
    }
    let Some(percent) = bus::property::<f64>(device, "Percentage") else {
        return Reading::Unknown;
    };
    let charge = match bus::property::<u32>(device, "State") {
        Some(1) => Charge::Charging,
        Some(2 | 3 | 6) => Charge::Discharging,
        Some(4) => Charge::Full,
        _ => Charge::Idle,
    };
    let time = match charge {
        Charge::Charging => bus::property::<i64>(device, "TimeToFull"),
        Charge::Discharging => bus::property::<i64>(device, "TimeToEmpty"),
        _ => None,
    };
    Reading::Ready(Battery {
        percent: percent.round().clamp(0.0, 100.0) as u8,
        charge,
        remaining: time.filter(|seconds| *seconds > 0).map(i64::unsigned_abs),
    })
}
