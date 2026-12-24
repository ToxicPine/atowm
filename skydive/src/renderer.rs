//! Keep rendering and platform overlay handles on one dedicated thread.
//! Acknowledge requests after the overlay commits the change.
use std::{collections::HashMap, thread, time::Duration};

use anyhow::{Context, Result, bail};
use futures_util::future::{select_all, try_join_all};
use serde_json::Value;
use tokio::runtime::Handle;
use tokio::{
    sync::{mpsc, oneshot, watch},
    time::timeout,
};

use crate::ink::{Ink, View};
use crate::{
    backend::wayland::{monitor::DisplayTarget, overlay::OutputTarget},
    ink::Tone,
    protocol::Screen,
};

/// Keep safety events distinct from labels and confirmation prompts even when
/// they have the same tone or an empty message.
#[derive(Clone, Copy, Debug)]
pub(crate) enum StatusKind {
    Message(Tone),
    SafetyCheck,
    SafetyBlocked,
    SafetyFinished,
}

impl StatusKind {
    pub fn tone(self) -> Tone {
        match self {
            Self::Message(tone) => tone,
            // A routine check is informational. Only a blocked action is an error.
            Self::SafetyCheck => Tone::Info,
            Self::SafetyBlocked => Tone::Error,
            Self::SafetyFinished => Tone::Info,
        }
    }
}
pub(crate) enum Request {
    Apply(Value, oneshot::Sender<Result<()>>),
    Status(String, StatusKind, oneshot::Sender<Result<()>>),
    Visible(bool, oneshot::Sender<Result<()>>),
    Reset(oneshot::Sender<Result<()>>),
    Typewriter(bool, oneshot::Sender<Result<()>>),
}

fn shown_output(display: &mut watch::Receiver<Option<DisplayTarget>>) -> Option<(String, Screen)> {
    let target = display.borrow_and_update();
    let monitor = &target.as_ref()?.monitor;
    Some((monitor.output.clone()?, monitor.area()))
}

/// One overlay on each monitor that has been in the large view. Drawings stay on the monitor that
/// they were made for.
struct Overlays<F> {
    make_ink: F,
    open: HashMap<String, Renderer>,
    current: String,
    status: Option<(String, StatusKind)>,
    typewriter: Option<bool>,
    visible: bool,
}

impl<F: Fn(Screen) -> Ink> Overlays<F> {
    async fn show(&mut self, name: String, area: Screen) -> Result<()> {
        // Unplugging a monitor closes its overlay.
        self.open.retain(|_, overlay| !overlay.is_closed());
        if name == self.current && self.open.contains_key(&name) {
            return Ok(());
        }
        let before = std::mem::replace(&mut self.current, name.clone());
        if let Some(before) = self.open.get(&before) {
            before.status("", Tone::Info).await?;
        }
        if !self.open.contains_key(&name) {
            let target = OutputTarget::Name(name.clone());
            let overlay = Renderer::wayland((self.make_ink)(area), Some(target)).await?;
            overlay.set_visible(self.visible).await?;
            if let Some(enabled) = self.typewriter {
                overlay.set_typewriter(enabled).await?;
            }
            self.open.insert(name, overlay);
        }
        if let Some((text, kind)) = &self.status {
            self.here()?.display_status(text, *kind).await?;
        }
        Ok(())
    }

    fn here(&self) -> Result<&Renderer> {
        let overlay = self.open.get(&self.current);
        overlay.context("No overlay on this monitor")
    }

    async fn answer(&mut self, request: Request) {
        let all = self.open.values();
        let (result, reply) = match request {
            Request::Apply(cmd, reply) if cmd["type"] == "annotations.clear" => {
                let results = try_join_all(all.map(|overlay| overlay.apply(&cmd))).await;
                (results.map(drop), reply)
            }
            Request::Apply(cmd, reply) => {
                let result = match self.here() {
                    Ok(overlay) => overlay.apply(&cmd).await,
                    Err(error) => Err(error),
                };
                (result, reply)
            }
            Request::Status(text, kind, reply) => {
                let result = match self.here() {
                    Ok(overlay) => overlay.display_status(&text, kind).await,
                    Err(error) => Err(error),
                };
                self.status = Some((text, kind));
                (result, reply)
            }
            Request::Typewriter(enabled, reply) => {
                let results = try_join_all(all.map(|o| o.set_typewriter(enabled))).await;
                self.typewriter = Some(enabled);
                (results.map(drop), reply)
            }
            Request::Visible(visible, reply) => {
                let results = try_join_all(all.map(|o| o.set_visible(visible))).await;
                self.visible = visible;
                (results.map(drop), reply)
            }
            Request::Reset(reply) => {
                let results = try_join_all(all.map(Renderer::reset)).await;
                self.status = None;
                (results.map(drop), reply)
            }
        };
        let _ = reply.send(result);
    }
}

#[derive(Clone)]
pub struct Renderer {
    send: mpsc::Sender<Request>,
}

impl Renderer {
    pub(crate) fn is_closed(&self) -> bool {
        self.send.is_closed()
    }

    pub(crate) fn channel() -> (Self, mpsc::Receiver<Request>) {
        let (send, requests) = mpsc::channel(8);
        (Self { send }, requests)
    }

    #[cfg(test)]
    pub(crate) fn recording() -> (Self, mpsc::UnboundedReceiver<Value>) {
        let (renderer, mut requests) = Self::channel();
        let (record, recorded) = mpsc::unbounded_channel();
        tokio::spawn(async move {
            while let Some(request) = requests.recv().await {
                let reply = match request {
                    Request::Apply(cmd, reply) => {
                        let _ = record.send(cmd);
                        reply
                    }
                    Request::Status(_, _, reply)
                    | Request::Reset(reply)
                    | Request::Visible(_, reply)
                    | Request::Typewriter(_, reply) => reply,
                };
                let _ = reply.send(Ok(()));
            }
        });
        (renderer, recorded)
    }

    pub(crate) async fn x11(
        desktop: std::sync::Arc<crate::backend::x11::Desktop>,
        opts: &crate::options::Options,
    ) -> Result<Self> {
        let (renderer, requests) = Self::channel();
        let bounds = desktop.layout.bounds;
        let offset = (bounds.x, bounds.y);
        let size = bounds.size();
        let screen = desktop.layout.screen;
        let runtime = Handle::current();
        let mic = opts.mic();
        let (started, ready) = oneshot::channel();
        thread::Builder::new()
            .name("x11-overlay".into())
            .spawn(
                move || match crate::backend::x11::overlay::X11Overlay::open(offset, size) {
                    Ok(mut overlay) => {
                        overlay.attach(desktop, mic);
                        if started.send(Ok(())).is_ok() {
                            overlay.run(screen, requests, runtime);
                        }
                    }
                    Err(e) => {
                        let _ = started.send(Err(e));
                    }
                },
            )?;
        timeout(Duration::from_secs(4), ready)
            .await
            .context("X11 overlay startup timed out")???;
        Ok(renderer)
    }

    pub async fn wayland(ink: Ink, target: Option<OutputTarget>) -> Result<Self> {
        Self::wayland_view(ink, target, None).await
    }

    /// One layer surface per output, each showing its part of the shared video.
    pub async fn wayland_outputs(
        outputs: Vec<(String, View)>,
        make_ink: impl Fn() -> Ink,
    ) -> Result<Self> {
        anyhow::ensure!(!outputs.is_empty(), "No Wayland outputs to share");
        let mut children = Vec::with_capacity(outputs.len());
        for (name, view) in outputs {
            children.push(
                Self::wayland_view(
                    make_ink(),
                    Some(OutputTarget::Name(name.clone())),
                    Some(view),
                )
                .await
                .with_context(|| format!("Overlay on {name}"))?,
            );
        }
        Ok(Self::fan_out(children))
    }

    fn fan_out(children: Vec<Self>) -> Self {
        let (renderer, mut requests) = Self::channel();
        tokio::spawn(async move {
            loop {
                let request = tokio::select! {
                    request = requests.recv() => request,
                    _ = select_all(children.iter().map(|c| Box::pin(c.send.closed()))) => None,
                };
                let Some(request) = request else { break };
                match request {
                    Request::Apply(cmd, reply) => {
                        let results = try_join_all(children.iter().map(|c| c.apply(&cmd))).await;
                        let _ = reply.send(results.map(drop));
                    }
                    Request::Status(text, tone, reply) => {
                        let results =
                            try_join_all(children.iter().map(|c| c.display_status(&text, tone)))
                                .await;
                        let _ = reply.send(results.map(drop));
                    }

                    Request::Typewriter(enabled, reply) => {
                        let results =
                            try_join_all(children.iter().map(|c| c.set_typewriter(enabled))).await;
                        let _ = reply.send(results.map(drop));
                    }
                    Request::Visible(visible, reply) => {
                        let results =
                            try_join_all(children.iter().map(|c| c.set_visible(visible))).await;
                        let _ = reply.send(results.map(drop));
                    }
                    Request::Reset(reply) => {
                        let results = try_join_all(children.iter().map(Self::reset)).await;
                        let _ = reply.send(results.map(drop));
                    }
                }
            }
        });
        renderer
    }

    /// Overlays that follow the large view of an overview from one monitor to the next.
    pub(crate) async fn overview(
        mut display: watch::Receiver<Option<DisplayTarget>>,
        make_ink: impl Fn(Screen) -> Ink + Send + Sync + 'static,
    ) -> Result<Self> {
        let (name, area) = shown_output(&mut display).context("No monitor to draw on")?;
        let mut overlays = Overlays {
            make_ink,
            open: HashMap::new(),
            current: String::new(),
            status: None,
            typewriter: None,
            visible: true,
        };
        overlays.show(name, area).await?;
        let (renderer, mut requests) = Self::channel();
        tokio::spawn(async move {
            loop {
                let request = tokio::select! {
                    changed = display.changed() => match changed {
                        Ok(()) => None,
                        Err(_) => break,
                    },
                    request = requests.recv() => match request {
                        Some(request) => Some(request),
                        None => break,
                    },
                };
                // While a hidden workspace is in view, the last monitor shows the replies.
                if let Some((name, area)) = shown_output(&mut display)
                    && let Err(error) = overlays.show(name, area).await
                {
                    crate::failure::report("moving the overlay", None, &error);
                }
                if let Some(request) = request {
                    overlays.answer(request).await;
                }
            }
        });
        Ok(renderer)
    }

    async fn wayland_view(
        ink: Ink,
        target: Option<OutputTarget>,
        view: Option<View>,
    ) -> Result<Self> {
        let (renderer, requests) = Self::channel();
        let (started, ready) = oneshot::channel();
        let runtime = Handle::current();
        thread::Builder::new()
            .name("overlay".into())
            .spawn(move || {
                match crate::backend::wayland::overlay::Overlay::open(
                    ink,
                    target.as_ref(),
                    view,
                    true,
                ) {
                    Ok(overlay) => {
                        if started.send(Ok(())).is_ok()
                            && let Err(e) = runtime.block_on(overlay.run(requests))
                        {
                            crate::failure::report("rendering overlay", None, &e);
                        }
                    }
                    Err(e) => {
                        let _ = started.send(Err(e));
                    }
                }
            })?;
        timeout(Duration::from_secs(4), ready)
            .await
            .context("Overlay startup timed out")???;
        Ok(renderer)
    }

    pub async fn gnome_dbus(ink: Ink, rect: Option<(i32, i32, u32, u32)>) -> Result<Self> {
        let (renderer, requests) = Self::channel();
        let (started, ready) = oneshot::channel();
        let runtime = Handle::current();
        thread::Builder::new()
            .name("gnome-overlay".into())
            .spawn(move || {
                match runtime.block_on(crate::backend::wayland::gnome::GnomeOverlay::open(
                    ink, rect,
                )) {
                    Ok(overlay) => {
                        if started.send(Ok(())).is_ok()
                            && let Err(e) = runtime.block_on(overlay.run(requests))
                        {
                            crate::failure::report("rendering overlay", None, &e);
                        }
                    }
                    Err(e) => {
                        let _ = started.send(Err(e));
                    }
                }
            })?;
        timeout(Duration::from_secs(4), ready)
            .await
            .context("GNOME overlay startup timed out")???;
        Ok(renderer)
    }

    async fn request<T>(
        &self,
        message: impl FnOnce(oneshot::Sender<Result<T>>) -> Request,
    ) -> Result<T> {
        timeout(Duration::from_secs(3), async {
            let (reply, wait) = oneshot::channel();
            if self.send.send(message(reply)).await.is_err() {
                bail!("Renderer unavailable");
            }
            wait.await.context("Renderer closed")?
        })
        .await
        .context("Renderer timed out")?
    }

    pub async fn apply(&self, cmd: &Value) -> Result<()> {
        self.request(|reply| Request::Apply(cmd.clone(), reply))
            .await
    }

    pub async fn status(&self, text: &str, tone: Tone) -> Result<()> {
        self.display_status(text, StatusKind::Message(tone)).await
    }
    pub(crate) async fn display_status(&self, text: &str, kind: StatusKind) -> Result<()> {
        self.request(|reply| Request::Status(text.to_owned(), kind, reply))
            .await
    }

    pub async fn set_visible(&self, visible: bool) -> Result<()> {
        self.request(|reply| Request::Visible(visible, reply)).await
    }

    pub async fn set_typewriter(&self, enabled: bool) -> Result<()> {
        self.request(|reply| Request::Typewriter(enabled, reply))
            .await
    }

    pub async fn reset(&self) -> Result<()> {
        self.request(Request::Reset).await
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn child() -> (Renderer, tokio::task::JoinHandle<usize>) {
        let (renderer, mut requests) = Renderer::channel();
        let served = tokio::spawn(async move {
            let mut served = 0;
            while let Some(request) = requests.recv().await {
                served += 1;
                match request {
                    Request::Apply(_, reply) => {
                        let _ = reply.send(Ok(()));
                    }
                    Request::Typewriter(enabled, reply) => {
                        assert!(enabled);
                        let _ = reply.send(Ok(()));
                    }
                    Request::Reset(reply) => {
                        return served + usize::from(reply.send(Ok(())).is_ok());
                    }
                    _ => {}
                }
            }
            served
        });
        (renderer, served)
    }

    #[tokio::test]
    async fn fan_out_reaches_every_output_and_closes_with_any_of_them() -> Result<()> {
        let (a, a_served) = child();
        let (b, b_served) = child();
        let renderer = Renderer::fan_out(vec![a, b]);
        renderer.apply(&serde_json::json!({})).await?;
        renderer.set_typewriter(true).await?;
        renderer.reset().await?;
        assert_eq!((a_served.await?, b_served.await?), (4, 4));
        timeout(Duration::from_secs(1), renderer.send.closed()).await?;
        Ok(())
    }
}
