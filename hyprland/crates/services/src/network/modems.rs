//! The carrier of a mobile connection, from ModemManager.

use crate::{
    Reading,
    bus::{self, Bus, Reader, Service, interface},
};

const SERVICE: Service = Service { bus: Bus::System, name: "org.freedesktop.ModemManager1", start: false };
const ROOT: &str = "/org/freedesktop/ModemManager1";
/// `MM_MODEM_STATE_CONNECTED`
const CONNECTED: i32 = 11;

interface! {
    Modem: "org.freedesktop.ModemManager1.Modem" {
        state: i32 = "State",
        technologies: u32 = "AccessTechnologies",
    }
}

interface! {
    Carrier: "org.freedesktop.ModemManager1.Modem.Modem3gpp" { name: String = "OperatorName" }
}

/// Publish the carrier and the technology of the connected modem. Empty without one.
pub fn follow(publish: impl Fn(Vec<String>) + 'static) {
    bus::follow(SERVICE, read, move |reading| {
        publish(match reading {
            Reading::Ready(parts) => parts,
            _ => Vec::new(),
        });
    });
}

async fn read(manager: &Reader) -> bus::Result<Vec<String>> {
    let modems = manager.all::<Modem>(ROOT).await?;
    let Some((path, modem)) = modems.into_iter().find(|(_, modem)| modem.state == CONNECTED) else {
        return Ok(Vec::new());
    };
    let carrier = manager.all::<Carrier>(ROOT).await?.remove(&path);
    let name = carrier.map(|carrier| carrier.name.trim().to_owned()).filter(|name| !name.is_empty());
    let technology = generation(modem.technologies).map(String::from);
    Ok(name.into_iter().chain(technology).collect())
}

/// ModemManager's flags for access technologies. A phone on 5G often reports 4G beside it.
fn generation(flags: u32) -> Option<&'static str> {
    [(1 << 15, "5G"), (1 << 14 | 1 << 16 | 1 << 17, "4G"), (0x3FE0, "3G"), (0x1E, "2G")]
        .into_iter()
        .find_map(|(mask, name)| (flags & mask != 0).then_some(name))
}

#[cfg(test)]
pub(crate) const USES: &[&[bus::Use]] = &[<Modem as bus::Interface>::USES, <Carrier as bus::Interface>::USES];
