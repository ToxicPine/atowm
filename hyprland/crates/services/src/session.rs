//! Suspend, restart and power off, and the backlight, from logind.

use crate::{
    Reading, State,
    bus::{self, Bus, Error, Method, Reader, Service},
};
use anyhow::Result;

const LOGIND: Service = Service { bus: Bus::System, name: "org.freedesktop.login1", start: true };
const MANAGER: &str = "/org/freedesktop/login1";
/// The session that asks.
const SESSION: &str = "/org/freedesktop/login1/session/auto";

const fn manager<A, R>(name: &'static str) -> Method<A, R> {
    Method::new("org.freedesktop.login1.Manager", name)
}

const CAN_SUSPEND: Method<(), String> = manager("CanSuspend");
const CAN_REBOOT: Method<(), String> = manager("CanReboot");
const CAN_POWER_OFF: Method<(), String> = manager("CanPowerOff");
// The argument allows the user to approve through the authentication agent if policy asks for it.
const SUSPEND: Method<(bool,)> = manager("Suspend");
const REBOOT: Method<(bool,)> = manager("Reboot");
const POWER_OFF: Method<(bool,)> = manager("PowerOff");
const SET_BRIGHTNESS: Method<(&str, &str, u32)> =
    Method::new("org.freedesktop.login1.Session", "SetBrightness");

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PowerAction {
    Suspend,
    Restart,
    PowerOff,
}

#[derive(Clone, Default)]
pub struct Login {
    /// The actions this machine and user can take.
    pub available: State<Reading<Vec<PowerAction>>>,
}

impl Login {
    pub fn follow() -> Self {
        let this = Self::default();
        let available = this.available.clone();
        bus::follow(LOGIND, read, move |reading| available.set(reading));
        this
    }

    /// Whether to offer an action. If logind did not say, trying it brings up the reason.
    pub fn offers(&self, action: PowerAction) -> bool {
        self.available.with(|available| match available {
            Reading::Ready(actions) => actions.contains(&action),
            Reading::Failed(_) => true,
            Reading::Unknown | Reading::Unavailable => false,
        })
    }

    pub async fn run(&self, action: PowerAction) -> Result<()> {
        let method = match action {
            PowerAction::Suspend => SUSPEND,
            PowerAction::Restart => REBOOT,
            PowerAction::PowerOff => POWER_OFF,
        };
        Ok(LOGIND.call(MANAGER, method, &(true,)).await?)
    }
}

async fn read(logind: &Reader) -> bus::Result<Vec<PowerAction>> {
    let questions = [
        (PowerAction::Suspend, CAN_SUSPEND),
        (PowerAction::Restart, CAN_REBOOT),
        (PowerAction::PowerOff, CAN_POWER_OFF),
    ];
    let mut actions = Vec::new();
    for (action, question) in questions {
        match logind.call(MANAGER, question, &()).await?.as_str() {
            "yes" | "challenge" => actions.push(action),
            // Something holds it back for now. logind says what if the user tries.
            "inhibitor-blocked" | "challenge-inhibitor-blocked" => actions.push(action),
            "no" | "na" => {}
            other => return Err(Error::failed(format!("logind answered {other} to {}", question.name))),
        }
    }
    Ok(actions)
}

/// Set a backlight of this seat.
pub(crate) async fn set_brightness(name: &str, value: u32) -> Result<()> {
    Ok(LOGIND.call(SESSION, SET_BRIGHTNESS, &("backlight", name, value)).await?)
}

#[cfg(test)]
pub(crate) const USES: &[&[bus::Use]] = &[&[
    CAN_SUSPEND.uses(),
    CAN_REBOOT.uses(),
    CAN_POWER_OFF.uses(),
    SUSPEND.uses(),
    REBOOT.uses(),
    POWER_OFF.uses(),
    SET_BRIGHTNESS.uses(),
]];
