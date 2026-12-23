//! Suspend, restart and power off, from logind.

use crate::{State, bus};
use anyhow::Result;
use glib::variant::ToVariant;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PowerAction {
    Suspend,
    Restart,
    PowerOff,
}

impl PowerAction {
    const ALL: [Self; 3] = [Self::Suspend, Self::Restart, Self::PowerOff];

    fn method(self) -> &'static str {
        match self {
            Self::Suspend => "Suspend",
            Self::Restart => "Reboot",
            Self::PowerOff => "PowerOff",
        }
    }
}

#[derive(Clone, Default)]
pub struct Login {
    /// The actions this machine and user can take.
    pub available: State<Vec<PowerAction>>,
}

async fn manager() -> Result<gio::DBusProxy> {
    bus::system("org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager").await
}

impl Login {
    pub fn follow() -> Self {
        let this = Self::default();
        let available = this.available.clone();
        glib::spawn_future_local(async move {
            let Ok(manager) = manager().await else { return };
            let mut actions = Vec::new();
            for action in PowerAction::ALL {
                let method = format!("Can{}", action.method());
                let answer = bus::call(&manager, &method, None).await.ok();
                let answer = answer.and_then(|reply| reply.get::<(String,)>());
                if answer.is_some_and(|(text,)| text == "yes" || text == "challenge") {
                    actions.push(action);
                }
            }
            available.set(actions);
        });
        this
    }

    pub async fn run(&self, action: PowerAction) -> Result<()> {
        // Let the user approve through the authentication agent if policy asks for it.
        bus::call(&manager().await?, action.method(), Some(&(true,).to_variant())).await?;
        Ok(())
    }
}
