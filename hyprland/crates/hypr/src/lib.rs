//! Hyprland IPC on the GLib main loop.
//!
//! Requests and events use non-blocking sockets, so the shell needs no extra thread and never
//! waits for the compositor. Shortcuts arrive as `custom` events without spawning a process.

mod command;
mod event;
mod state;

pub use command::{Direction, Dispatch, Lua, quote};
pub use event::Event;
pub use state::{Keyboard, Monitor, Snapshot, Window, Workspace};

use anyhow::{Context, Result, ensure};
use gio::prelude::*;
use std::{env, path::PathBuf, time::Duration};

#[derive(Clone, Debug)]
pub struct Hyprland {
    directory: PathBuf,
}

impl Hyprland {
    pub fn from_env() -> Result<Self> {
        let var = |name: &str| {
            env::var_os(name)
                .filter(|value| !value.is_empty())
                .with_context(|| format!("{name} is not set. Start atowm-shell inside Hyprland"))
        };
        let directory =
            PathBuf::from(var("XDG_RUNTIME_DIR")?).join("hypr").join(var("HYPRLAND_INSTANCE_SIGNATURE")?);
        ensure!(
            directory.join(".socket.sock").exists(),
            "Hyprland is not running at {}",
            directory.display()
        );
        Ok(Self { directory })
    }

    async fn connect(&self, socket: &str) -> Result<gio::SocketConnection> {
        let address = gio::UnixSocketAddress::new(&self.directory.join(socket));
        Ok(gio::SocketClient::new().connect_future(&address).await?)
    }

    async fn request(&self, text: &str) -> Result<Vec<u8>> {
        let connection = self.connect(".socket.sock").await?;
        connection
            .output_stream()
            .write_all_future(text.as_bytes().to_vec(), glib::Priority::DEFAULT)
            .await
            .map_err(|(_, error)| error)?;
        let input = connection.input_stream();
        let mut reply = Vec::new();
        loop {
            let chunk = input.read_bytes_future(64 * 1024, glib::Priority::DEFAULT).await?;
            if chunk.is_empty() {
                return Ok(reply);
            }
            reply.extend_from_slice(&chunk);
        }
    }

    /// Read monitors, workspaces, windows and keyboards in one round trip.
    pub async fn snapshot(&self) -> Result<Snapshot> {
        let reply = self.request("[[BATCH]]j/monitors;j/workspaces;j/clients;j/devices").await?;
        Snapshot::parse(&reply)
    }

    /// Run commands in order as one request. Stops at the first failure.
    pub async fn dispatch(&self, commands: &[Dispatch]) -> Result<()> {
        if commands.is_empty() {
            return Ok(());
        }
        self.eval(&Lua::sequence(commands)).await
    }

    /// Select an XKB layout on every keyboard, by its position.
    pub async fn select_layout(&self, index: usize) -> Result<()> {
        self.command(&format!("switchxkblayout all {index}")).await
    }

    pub async fn eval(&self, code: &str) -> Result<()> {
        self.command(&format!("eval {code}")).await
    }

    async fn command(&self, text: &str) -> Result<()> {
        let reply = self.request(text).await?;
        let reply = String::from_utf8_lossy(&reply);
        ensure!(reply.trim() == "ok", "{}", command::explain(&reply));
        Ok(())
    }

    /// Deliver events until the returned handle is dropped. Reconnects after an interruption.
    pub fn listen(&self, handler: impl Fn(Event) + 'static) -> Listener {
        let this = self.clone();
        Listener(glib::spawn_future_local(async move {
            let mut delay = Duration::from_millis(250);
            loop {
                match this.follow(&handler, &mut delay).await {
                    Ok(()) => tracing::warn!("the Hyprland event stream ended"),
                    Err(error) => tracing::warn!(%error, "the Hyprland event stream failed"),
                }
                handler(Event::Disconnected);
                glib::timeout_future(delay).await;
                delay = (delay * 2).min(Duration::from_secs(5));
            }
        }))
    }

    async fn follow(&self, handler: &impl Fn(Event), delay: &mut Duration) -> Result<()> {
        let connection = self.connect(".socket2.sock").await?;
        *delay = Duration::from_millis(250);
        // Anything may have changed before this subscription existed.
        handler(Event::Connected);
        let lines = gio::DataInputStream::new(&connection.input_stream());
        while let Some(line) = lines.read_line_future(glib::Priority::DEFAULT).await? {
            if let Some(event) = Event::parse(&String::from_utf8_lossy(&line)) {
                handler(event);
            }
        }
        Ok(())
    }
}

/// Stops the event stream when dropped.
#[derive(Debug)]
pub struct Listener(glib::JoinHandle<()>);

impl Drop for Listener {
    fn drop(&mut self) {
        self.0.abort();
    }
}
