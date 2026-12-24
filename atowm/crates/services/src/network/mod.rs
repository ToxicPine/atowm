//! The connection in use and the radio switches.
//!
//! A [`Manager`] is the program that runs the network. To support another one, implement the trait
//! and pick it in [`Network::follow`]. The widgets only see [`Network`].

mod modems;
mod network_manager;

use crate::{Reading, State, bus};
use futures_util::future::LocalBoxFuture;
use gio::prelude::*;
use std::{cell::RefCell, rc::Rc};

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
#[derive(Clone, Debug, PartialEq, Eq)]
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

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Radio {
    Wifi,
    Mobile,
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct Status {
    /// Nothing if the manager did not set up the connection. The kernel then knows more.
    link: Option<Link>,
    /// Nothing without an adapter.
    wifi: Option<bool>,
    /// Nothing without a modem.
    mobile: Option<Mobile>,
}

/// A program that runs the network, such as NetworkManager.
trait Manager {
    /// Publish the status now and after each change. Unavailable while the program does not run.
    fn follow(&self, publish: Box<dyn Fn(Reading<Status>)>);

    fn switch(&self, radio: Radio, on: bool) -> LocalBoxFuture<'static, bus::Result<()>>;
}

#[derive(Clone)]
pub struct Network {
    pub link: State<Reading<Link>>,
    /// Unavailable without a Wi-Fi adapter.
    pub wifi: State<Reading<bool>>,
    /// Unavailable without a modem.
    pub mobile: State<Reading<Mobile>>,
    manager: Rc<dyn Manager>,
}

impl Network {
    pub fn follow() -> Self {
        Self::with(Rc::new(network_manager::NetworkManager))
    }

    fn with(manager: Rc<dyn Manager>) -> Self {
        let this = Self {
            link: State::default(),
            wifi: State::default(),
            mobile: State::default(),
            manager: Rc::clone(&manager),
        };
        let latest = Rc::new(RefCell::new(Reading::Unknown));
        let (shown, known) = (this.clone(), Rc::clone(&latest));
        gio::NetworkMonitor::default()
            .connect_network_changed(move |_, _| shown.show_link(&known.borrow().clone()));
        let shown = this.clone();
        manager.follow(Box::new(move |status| {
            latest.replace(status.clone());
            shown.show_link(&status);
            shown.wifi.set(having(status.clone().map(|status| status.wifi)));
            shown.mobile.set(having(status.map(|status| status.mobile)));
        }));
        this
    }

    fn show_link(&self, status: &Reading<Status>) {
        self.link.set(match status {
            Reading::Unknown => Reading::Unknown,
            Reading::Failed(reason) => Reading::Failed(reason.clone()),
            Reading::Ready(Status { link: Some(link), .. }) => Reading::Ready(link.clone()),
            Reading::Ready(_) | Reading::Unavailable => Reading::Ready(kernel()),
        });
    }

    pub async fn enable_wifi(&self, on: bool) -> anyhow::Result<()> {
        Ok(self.manager.switch(Radio::Wifi, on).await?)
    }

    pub async fn enable_mobile(&self, on: bool) -> anyhow::Result<()> {
        Ok(self.manager.switch(Radio::Mobile, on).await?)
    }
}

fn having<T>(reading: Reading<Option<T>>) -> Reading<T> {
    match reading {
        Reading::Unknown => Reading::Unknown,
        Reading::Failed(reason) => Reading::Failed(reason),
        Reading::Ready(Some(value)) => Reading::Ready(value),
        Reading::Ready(None) | Reading::Unavailable => Reading::Unavailable,
    }
}

/// The interface with the default route, for networks that the manager does not know.
fn kernel() -> Link {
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

#[cfg(test)]
pub(crate) const USES: [&[&[bus::Use]]; 2] = [network_manager::USES, modems::USES];
