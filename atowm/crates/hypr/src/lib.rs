//! Hyprland IPC on the GLib main loop.
//!
//! Requests and events use non-blocking sockets, so the shell needs no extra thread and never
//! waits for the compositor. Shortcuts arrive as `custom` events without spawning a process.

mod command;
mod event;
mod state;
mod tree;

pub use command::{Dispatch, quote};
pub use event::Event;
pub use state::{Keyboard, Monitor, Snapshot, Window, Workspace, WorkspaceRef};
pub use tree::{Node, Rect};

use anyhow::{Context, Result, bail, ensure};
use gio::prelude::*;
use std::{
    env,
    io::{Read, Write},
    net::Shutdown,
    os::unix::net::UnixStream,
    path::PathBuf,
    time::Duration,
};

/// The layout plugin's own reason for not doing something. Nothing changed.
#[derive(Debug, PartialEq, Eq)]
pub struct Refused(pub String);

impl std::fmt::Display for Refused {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        out.write_str(&self.0)
    }
}

impl std::error::Error for Refused {}

#[derive(Clone, Debug)]
pub struct Hyprland {
    directory: PathBuf,
}

impl Hyprland {
    /// The session that this process runs in.
    #[expect(clippy::disallowed_methods, reason = "the start of the shell calls this once")]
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

    fn ask(&self, text: &str) -> Result<UnixStream> {
        let mut stream = UnixStream::connect(self.directory.join(".socket.sock"))?;
        stream.write_all(text.as_bytes())?;
        stream.shutdown(Shutdown::Write)?;
        Ok(stream)
    }

    /// Hyprland repeats what applications call themselves, and that can be any bytes.
    async fn request(&self, text: &str) -> Result<String> {
        // Hyprland stops everything until a new client has said what it wants. Do that at once, or
        // GTK could meanwhile wait for Hyprland. A local socket takes a request without blocking.
        let connection = gio::Socket::from_fd(self.ask(text)?.into())?.connection_factory_create_connection();
        let input = connection.input_stream();
        let mut reply = Vec::new();
        loop {
            let chunk = input.read_bytes_future(64 * 1024, glib::Priority::DEFAULT).await?;
            if chunk.is_empty() {
                return Ok(String::from_utf8_lossy(&reply).into_owned());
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
        self.eval(&command::sequence(commands)).await
    }

    /// Select an XKB layout on every keyboard, by its position.
    pub async fn select_layout(&self, index: usize) -> Result<()> {
        self.command(&format!("switchxkblayout all {index}")).await
    }

    pub async fn eval(&self, code: &str) -> Result<()> {
        self.command(&format!("eval {code}")).await
    }

    /// Ask atowm's layout plugin. Fails with [`Refused`] if the plugin said no.
    pub async fn layout(&self, words: &str) -> Result<String> {
        let reply = self.request(&format!("atowm {words}")).await?;
        if let Some(reason) = reply.strip_prefix("error: ") {
            bail!(Refused(reason.trim_end().into()));
        }
        ensure!(reply != "unknown request", Refused("Hyprland did not load atowm’s plugin".into()));
        Ok(reply)
    }

    async fn command(&self, text: &str) -> Result<()> {
        let reply = self.request(text).await?;
        ensure!(reply.trim() == "ok", "{}", command::explain(&reply));
        Ok(())
    }

    /// Show a message without any surface, for a shell that cannot start. This waits for Hyprland.
    pub fn alarm(&self, text: &str) -> Result<()> {
        let line = text.replace(['\n', '\0'], " ");
        self.ask(&format!("notify 3 600000 0 {line}"))?.read_to_end(&mut Vec::new())?;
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
        let address = gio::UnixSocketAddress::new(&self.directory.join(".socket2.sock"));
        let connection = gio::SocketClient::new().connect_future(&address).await?;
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
