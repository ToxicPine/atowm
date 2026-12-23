//! A private display for one launch, whose first window opens beside a chosen one.
//!
//! The layout plugin accepts or refuses that window and says which it was. Losing its answer is
//! different from a refusal, because the window may be there.

use crate::spawn;
use anyhow::{Context, Result, bail};
use atowm_core::protocol::{Anchor, Refusal, Side};
use futures_channel::oneshot;
use futures_util::{FutureExt, future::Either, pin_mut};
use gtk::{
    gio::{self, prelude::SocketExtManual},
    glib,
    prelude::*,
};
use std::{fs, io::Read, path::PathBuf, time::Duration};

/// The plugin gives up after 12 s, and answers a cancelled launch at once.
const PATIENCE: Duration = Duration::from_secs(16);
const LAST_WORD: Duration = Duration::from_secs(4);
/// Variables that would let an application reach another display.
pub const FOREIGN: [&str; 5] =
    ["XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID", "WAYLAND_SOCKET", "DISPLAY", "XAUTHORITY"];

pub struct Broker {
    pub display: String,
    listener: gio::Socket,
    path: PathBuf,
}

/// The plugin's end of an accepted reservation.
#[derive(Clone, Debug)]
pub struct Channel {
    pub display: String,
    socket: gio::Socket,
}

fn socket() -> Result<gio::Socket> {
    let kind = gio::SocketType::Seqpacket;
    let socket = gio::Socket::new(gio::SocketFamily::Unix, kind, gio::SocketProtocol::Default)?;
    socket.set_blocking(false);
    Ok(socket)
}

impl Broker {
    pub fn new() -> Result<Self> {
        let mut bytes = [0; 16];
        fs::File::open("/dev/urandom")?.read_exact(&mut bytes)?;
        let name: String = bytes.iter().map(|byte| format!("{byte:02x}")).collect();
        let display = format!("atowm-{name}");
        let path = glib::user_runtime_dir().join(format!("{display}.ctl"));
        let listener = socket()?;
        listener.bind(&gio::UnixSocketAddress::new(&path), false)?;
        listener.listen()?;
        Ok(Self { display, listener, path })
    }

    pub fn command(&self, workspace: &str, side: Side, anchor: &Anchor) -> String {
        let mode = match side {
            Side::Tab => "tab",
            Side::Right => "horizontal",
            Side::Below => "vertical",
        };
        let lifetime = if anchor.fork { "fork" } else { "direct" };
        let floating = if anchor.wait_for_tiled { "wait" } else { "strict" };
        format!("reserve {workspace} {} {mode} {} {lifetime} {floating}", anchor.window, self.display)
    }

    /// The plugin connects before it accepts a reservation, so this never waits.
    pub fn accept(self) -> Result<Channel> {
        let socket =
            self.listener.accept(gio::Cancellable::NONE).context("Cannot reach the layout plugin")?;
        socket.set_blocking(false);
        Ok(Channel { display: self.display.clone(), socket })
    }
}

impl Drop for Broker {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.path);
    }
}

impl Channel {
    /// Close our side only. The plugin may already have placed the window and said so.
    pub fn cancel(&self) {
        let _ = self.socket.shutdown(false, true);
    }

    async fn readable(&self) {
        let (input, priority) = (glib::IOCondition::IN, glib::Priority::DEFAULT);
        SocketExtManual::create_source_future(&self.socket, input, gio::Cancellable::NONE, priority).await;
    }

    /// Wait until every client of the private display has left.
    pub async fn closed(self) {
        self.readable().await;
    }

    async fn reply(&self, exit: &mut oneshot::Receiver<()>, fork: bool) -> Result<String> {
        if fork {
            glib::future_with_timeout(PATIENCE, self.readable()).await?;
        } else {
            // Without the launcher, nobody is left to open the window.
            let early = {
                let answer = self.readable();
                let end = glib::future_with_timeout(PATIENCE, exit);
                pin_mut!(answer, end);
                matches!(futures_util::future::select(answer, end).await, Either::Right(_))
            };
            if early {
                self.cancel();
            }
            glib::future_with_timeout(LAST_WORD, self.readable()).await?;
        }
        let mut buffer = [0; 256];
        let size = self.socket.receive(&mut buffer, gio::Cancellable::NONE)?;
        Ok(String::from_utf8(buffer[..size].to_vec())?)
    }

    /// The new window and the process that opened it.
    pub async fn outcome(
        self,
        process: u32,
        mut exit: oneshot::Receiver<()>,
        fork: bool,
    ) -> Result<(u64, u32)> {
        let lost = || Refusal::Unknown("Lost placement reply. Inspect windows before retrying.".into());
        let reply = self.reply(&mut exit, fork).await.map_err(|error| {
            tracing::warn!(%error, "lost a placement reply");
            lost()
        })?;
        if let Some((window, owner)) = reply.strip_prefix("OK ").and_then(|ids| ids.split_once(' ')) {
            return Ok((window.parse().map_err(|_| lost())?, owner.parse().map_err(|_| lost())?));
        }
        let Some(reason) = reply.strip_prefix("ERROR ") else { bail!(lost()) };
        // Only the plugin's refusal allows this. A placed window must survive.
        spawn::stop(process, false);
        if exit.now_or_never().is_none() {
            glib::timeout_future(Duration::from_secs(1)).await;
            spawn::stop(process, true);
        }
        bail!(Refusal::NotPlaced(reason.into()))
    }
}
