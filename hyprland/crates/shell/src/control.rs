//! The socket that `atowmctl` and `atowm` use from inside a workspace.
//!
//! Every program that the shell starts gets a token for its own workspace. One program at a time
//! can hold the workspace's lock and report progress.

use crate::app::Msg;
use anyhow::{Context, Result, bail, ensure};
use atowm_core::protocol::{MAX_REQUEST_BYTES, Operation, Refusal, Request};
use futures_channel::oneshot;
use gtk::{gio, glib, prelude::*};
use serde_json::{Value, json};
use std::{
    collections::{HashMap, HashSet},
    fs,
    io::Read,
    os::unix::fs::DirBuilderExt,
    path::PathBuf,
    time::{Duration, Instant},
};

const PATIENCE: Duration = Duration::from_secs(30);
/// How long an ended controller can still save its launch from an exit hook.
const GRACE: Duration = Duration::from_secs(5);

/// Answers one request. Dropping it reports that the shell stopped.
#[derive(Debug)]
pub struct Reply(oneshot::Sender<Result<Value>>);

impl Reply {
    pub fn send(self, result: Result<Value>) {
        // The client may have gone.
        let _ = self.0.send(result);
    }
}

pub struct Control {
    directory: PathBuf,
    service: gio::SocketService,
    grants: HashMap<String, String>,
    owners: HashMap<String, String>,
    /// Tokens of Take Action terminals, which can report a rejected Codex sign-in.
    actions: HashSet<String>,
    departed: HashMap<String, (Instant, String)>,
}

fn random(bytes: usize) -> Result<String> {
    let mut buffer = vec![0; bytes];
    fs::File::open("/dev/urandom")?.read_exact(&mut buffer)?;
    Ok(buffer.iter().map(|byte| format!("{byte:02x}")).collect())
}

async fn read_line(input: &gio::InputStream) -> Result<Vec<u8>> {
    let mut line = Vec::new();
    loop {
        let chunk = input.read_bytes_future(64 * 1024, glib::Priority::DEFAULT).await?;
        line.extend_from_slice(&chunk);
        if let Some(end) = line.iter().position(|byte| *byte == b'\n') {
            line.truncate(end);
            return Ok(line);
        }
        ensure!(line.len() <= MAX_REQUEST_BYTES, "Request too large");
        ensure!(!chunk.is_empty(), "The request is incomplete");
    }
}

async fn answer(stream: &gio::SocketConnection, sender: &relm4::Sender<Msg>) -> Result<Value> {
    let line = glib::future_with_timeout(PATIENCE, read_line(&stream.input_stream()))
        .await
        .map_err(|_| anyhow::anyhow!("The request took too long"))??;
    let request = Request::parse(&line)?;
    let (reply, result) = oneshot::channel();
    sender.emit(Msg::Control(request, Reply(reply)));
    result.await.map_err(|_| anyhow::anyhow!("The desktop is shutting down"))?
}

async fn serve(stream: gio::SocketConnection, sender: relm4::Sender<Msg>) {
    let reply = match answer(&stream, &sender).await {
        Ok(result) => json!({ "result": result }),
        Err(error) => match error.downcast_ref::<Refusal>() {
            Some(refusal) => json!({ "error": refusal.to_string(), "outcome": refusal.outcome() }),
            None => json!({ "error": format!("{error:#}") }),
        },
    };
    let line = format!("{reply}\n").into_bytes();
    let written = stream.output_stream().write_all_future(line, glib::Priority::DEFAULT).await;
    if let Err((_, error)) = written {
        tracing::debug!(%error, "a controller left before its reply");
    }
    let _ = stream.close_future(glib::Priority::DEFAULT).await;
}

impl Control {
    pub fn start(sender: relm4::Sender<Msg>) -> Result<Self> {
        let directory = glib::user_runtime_dir().join(format!("atowm-{}", random(4)?));
        fs::DirBuilder::new().mode(0o700).create(&directory).context("Cannot create the control socket")?;
        let service = gio::SocketService::new();
        let address = gio::UnixSocketAddress::new(&directory.join("control"));
        service.add_address(
            &address,
            gio::SocketType::Stream,
            gio::SocketProtocol::Default,
            glib::Object::NONE,
        )?;
        service.connect_incoming(move |_, stream, _| {
            glib::spawn_future_local(serve(stream.clone(), sender.clone()));
            true
        });
        service.start();
        Ok(Self {
            directory,
            service,
            grants: HashMap::new(),
            owners: HashMap::new(),
            actions: HashSet::new(),
            departed: HashMap::new(),
        })
    }

    /// A token for one program in a workspace.
    pub fn grant(&mut self, task: &str, action: bool) -> Result<String> {
        let token = random(32)?;
        self.grants.insert(token.clone(), task.to_owned());
        if action {
            self.actions.insert(token.clone());
        }
        Ok(token)
    }

    pub fn socket(&self) -> String {
        self.directory.join("control").to_string_lossy().into_owned()
    }

    pub fn may_sign_in(&self, token: &str) -> bool {
        self.actions.contains(token)
    }

    /// Find the workspace a request is for, and check its lock.
    pub fn authorize(&mut self, request: &Request) -> Result<String> {
        let Some(task) = self.grants.get(&request.token).cloned() else {
            let late = matches!(request.operation, Operation::Remember { .. } | Operation::Unlock);
            if late
                && let Some((until, task)) = self.departed.remove(&request.token)
                && until > Instant::now()
            {
                return Ok(task);
            }
            bail!("Invalid or expired scope");
        };
        match self.owners.get(&task) {
            Some(owner) if *owner == request.token => Ok(task),
            Some(_) if request.operation == Operation::Lock => {
                bail!("Another application controls this workspace")
            }
            None if request.operation == Operation::Lock => Ok(task),
            _ => bail!("Controller lock required. Run atowmctl lock"),
        }
    }

    pub fn lock(&mut self, task: &str, token: &str) {
        self.owners.insert(task.to_owned(), token.to_owned());
        // An earlier controller's exit hook cannot overwrite its successor's history.
        self.departed.retain(|_, (_, other)| other != task);
    }

    /// Returns whether the token held the lock.
    pub fn unlock(&mut self, task: &str, token: &str) -> bool {
        let held = self.owners.get(task).is_some_and(|owner| owner == token);
        if held {
            self.owners.remove(task);
        }
        held
    }

    /// A program exited. Returns its workspace if it still held the lock.
    pub fn ended(&mut self, token: &str) -> Option<String> {
        let task = self.grants.remove(token)?;
        self.actions.remove(token);
        if !self.unlock(&task, token) {
            return None;
        }
        let now = Instant::now();
        self.departed.retain(|_, (until, _)| *until > now);
        self.departed.insert(token.to_owned(), (now + GRACE, task.clone()));
        Some(task)
    }

    pub fn forget(&mut self, task: &str) {
        self.grants.retain(|_, other| other != task);
        self.actions.retain(|token| self.grants.contains_key(token));
        self.owners.remove(task);
        self.departed.retain(|_, (_, other)| other != task);
    }
}

impl Drop for Control {
    fn drop(&mut self) {
        self.service.stop();
        let _ = fs::remove_dir_all(&self.directory);
    }
}
