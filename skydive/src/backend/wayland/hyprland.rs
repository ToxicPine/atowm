//! Requests to Hyprland over its own socket. A frame needs several of them, and starting `hyprctl`
//! takes longer than all the answers together.
use anyhow::{Context, Result};
use serde::de::DeserializeOwned;
use std::time::Duration;
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::UnixStream,
    time::timeout,
};

const LIMIT: Duration = Duration::from_secs(3);

async fn connect(socket: &str) -> Result<UnixStream> {
    let display = &crate::environment::get().display;
    let dir = display.hyprland.as_deref().context("No Hyprland session")?;
    UnixStream::connect(dir.join(socket))
        .await
        .context("Connecting to Hyprland")
}

async fn answer(request: &str) -> Result<String> {
    let mut reply = String::new();
    timeout(LIMIT, async {
        let mut stream = connect(".socket.sock").await?;
        stream.write_all(request.as_bytes()).await?;
        stream.read_to_string(&mut reply).await?;
        anyhow::Ok(())
    })
    .await
    .context("Hyprland timed out")??;
    reply.truncate(reply.trim_end().len());
    Ok(reply)
}

/// What `hyprctl` prints for these words. Hyprland describes a failure in the same way as a result.
pub(super) async fn request(words: &str) -> Result<String> {
    answer(&format!("/{words}")).await
}

pub(super) async fn read<T: DeserializeOwned>(what: &str) -> Result<T> {
    let reply = answer(&format!("j/{what}")).await?;
    serde_json::from_str(&reply).with_context(|| format!("Invalid Hyprland {what}"))
}

/// One line for each change of a window, workspace or monitor.
pub(super) async fn events() -> Result<UnixStream> {
    connect(".socket2.sock").await
}
