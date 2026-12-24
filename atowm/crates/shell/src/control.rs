//! The socket that `atowmctl` and `atowm` use from inside a workspace.
//!
//! Every program that the shell starts gets a token for its own workspace. One program at a time
//! can hold the workspace's lock and report progress.

use crate::app::Msg;
use anyhow::{Context, Result, bail, ensure};
use atowm_core::{
    model::Task,
    protocol::{MAX_REQUEST_BYTES, Operation, Refusal, Request},
    random_hex,
};
use futures_channel::oneshot;
use gtk::{gio, glib, prelude::*};
use serde_json::{Value, json};
use std::{
    collections::{HashMap, HashSet},
    fs,
    os::unix::fs::{DirBuilderExt, OpenOptionsExt},
    path::{Path, PathBuf},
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
    /// Make the socket. Nobody gets an answer before [`Control::serve`].
    pub fn bind() -> Result<Self> {
        let directory = glib::user_runtime_dir().join(format!("atowm-{}", random_hex(4)?));
        fs::DirBuilder::new().mode(0o700).create(&directory).context("Cannot create the control socket")?;
        let control = Self { directory, service: gio::SocketService::new() };
        control.service.stop();
        control.service.add_address(
            &gio::UnixSocketAddress::new(&control.directory.join("control")),
            gio::SocketType::Stream,
            gio::SocketProtocol::Default,
            glib::Object::NONE,
        )?;
        Ok(control)
    }

    pub fn serve(&self, sender: relm4::Sender<Msg>) {
        self.service.connect_incoming(move |_, stream, _| {
            glib::spawn_future_local(serve(stream.clone(), sender.clone()));
            true
        });
        self.service.start();
    }

    pub fn directory(&self) -> &Path {
        &self.directory
    }

    /// The stylesheet for viewers of remote windows.
    pub fn viewer_style(&self) -> PathBuf {
        self.directory.join("viewer.css")
    }

    pub fn socket(&self) -> String {
        self.directory.join("control").to_string_lossy().into_owned()
    }
}

impl Drop for Control {
    fn drop(&mut self) {
        self.service.stop();
        let _ = fs::remove_dir_all(&self.directory);
    }
}

/// Which program may do what: a token for each one, and a lock for each workspace.
///
/// Each lock also has a file beside the socket, and a new one each time. A program that comes back
/// after a crash can tell from it whether the lock is still the one that it took.
pub struct Scopes {
    directory: PathBuf,
    grants: HashMap<String, String>,
    owners: HashMap<String, String>,
    /// Tokens of Take Action terminals, which can report a rejected Codex sign-in.
    actions: HashSet<String>,
    departed: HashMap<String, Departed>,
}

/// A controller that held the lock when it ended, or when its workspace closed.
struct Departed {
    until: Instant,
    task: String,
    /// The workspace as it was when it closed.
    closed: Option<Task>,
}

/// The workspace that a request is for.
#[derive(Debug, PartialEq)]
pub enum Scope {
    Open(String),
    /// Only its history can still change.
    Closed(Task),
}

impl Scopes {
    pub fn new(directory: &Path) -> Self {
        Self {
            directory: directory.to_owned(),
            grants: HashMap::new(),
            owners: HashMap::new(),
            actions: HashSet::new(),
            departed: HashMap::new(),
        }
    }

    fn file(&self, task: &str) -> PathBuf {
        self.directory.join(format!("{task}.lock"))
    }

    /// A token for one program in a workspace.
    pub fn grant(&mut self, task: &str, action: bool) -> Result<String> {
        let token = random_hex(32)?;
        self.grants.insert(token.clone(), task.to_owned());
        if action {
            self.actions.insert(token.clone());
        }
        Ok(token)
    }

    pub fn may_sign_in(&self, token: &str) -> bool {
        self.actions.contains(token)
    }

    /// Find the workspace a request is for, and check its lock.
    pub fn authorize(&mut self, token: &str, operation: &Operation) -> Result<Scope> {
        let Some(task) = self.grants.get(token).cloned() else {
            let late = matches!(operation, Operation::Remember { .. } | Operation::Unlock);
            let departed = late.then(|| self.departed.remove(token)).flatten();
            let departed = departed.filter(|it| it.until > Instant::now());
            let departed = departed.context("Invalid or expired scope")?;
            return Ok(departed.closed.map_or(Scope::Open(departed.task), Scope::Closed));
        };
        match self.owners.get(&task) {
            Some(owner) if owner == token => Ok(Scope::Open(task)),
            Some(_) if *operation == Operation::Lock => {
                bail!("Another application controls this workspace")
            }
            None if *operation == Operation::Lock => Ok(Scope::Open(task)),
            _ => bail!("Controller lock required. Run atowmctl lock"),
        }
    }

    pub fn lock(&mut self, task: &str, token: &str) -> Result<()> {
        if self.owners.get(task).is_some_and(|owner| owner == token) {
            return Ok(());
        }
        let mut file = fs::OpenOptions::new();
        file.write(true).create_new(true).mode(0o600);
        file.open(self.file(task)).context("Cannot create the controller lock")?;
        self.owners.insert(task.to_owned(), token.to_owned());
        // An earlier controller's exit hook cannot overwrite its successor's history.
        self.departed.retain(|_, other| other.task != task);
        Ok(())
    }

    fn release(&mut self, task: &str) -> Option<String> {
        let owner = self.owners.remove(task)?;
        if let Err(error) = fs::remove_file(self.file(task)) {
            tracing::warn!(%error, "cannot remove a controller lock");
        }
        Some(owner)
    }

    /// Returns whether the token held the lock.
    pub fn unlock(&mut self, task: &str, token: &str) -> bool {
        let held = self.owners.get(task).is_some_and(|owner| owner == token);
        if held {
            self.release(task);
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
        self.depart(token.to_owned(), task.clone());
        Some(task)
    }

    fn depart(&mut self, token: String, task: String) {
        let now = Instant::now();
        self.departed.retain(|_, other| other.until > now);
        self.departed.insert(token, Departed { until: now + GRACE, task, closed: None });
    }

    /// A workspace closed. Its controller can still save its launch.
    pub fn closed(&mut self, task: &Task) {
        self.grants.retain(|_, other| *other != task.id);
        self.actions.retain(|token| self.grants.contains_key(token));
        if let Some(owner) = self.release(&task.id) {
            self.depart(owner, task.id.clone());
        }
        for departed in self.departed.values_mut().filter(|it| it.task == task.id) {
            departed.closed = Some(task.clone());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Folder(PathBuf);

    impl Folder {
        fn new() -> Self {
            let path = std::env::temp_dir().join(format!("atowm-{}", random_hex(8).unwrap()));
            fs::create_dir(&path).unwrap();
            Self(path)
        }
    }

    impl Drop for Folder {
        fn drop(&mut self) {
            fs::remove_dir_all(&self.0).unwrap();
        }
    }

    #[test]
    fn a_controller_can_save_once_after_its_workspace_closed() {
        let task = Task::new("Review".into(), String::new(), "/".into()).unwrap();
        let save = Operation::Remember { command: Vec::new(), cwd: None, title: None, remote: false };
        let folder = Folder::new();
        let mut scopes = Scopes::new(&folder.0);
        let token = scopes.grant(&task.id, false).unwrap();
        let other = scopes.grant(&task.id, false).unwrap();
        assert_eq!(scopes.authorize(&token, &Operation::Lock).unwrap(), Scope::Open(task.id.clone()));
        scopes.lock(&task.id, &token).unwrap();
        scopes.closed(&task);
        assert!(scopes.authorize(&token, &Operation::Close).is_err());
        assert!(scopes.authorize(&other, &save).is_err());
        assert_eq!(scopes.authorize(&token, &save).unwrap(), Scope::Closed(task));
        assert!(scopes.authorize(&token, &save).is_err());
    }

    #[test]
    fn a_new_controller_takes_the_place_of_one_that_ended() {
        let folder = Folder::new();
        let mut scopes = Scopes::new(&folder.0);
        let first = scopes.grant("task", false).unwrap();
        scopes.lock("task", &first).unwrap();
        let file = folder.0.join("task.lock");
        let kept = folder.0.join("kept");
        fs::hard_link(&file, &kept).unwrap();
        let same = || {
            use std::os::unix::fs::MetadataExt;
            fs::metadata(&file).is_ok_and(|now| now.ino() == fs::metadata(&kept).unwrap().ino())
        };
        // Claiming it again keeps the lock and its file.
        scopes.lock("task", &first).unwrap();
        assert!(same());
        assert_eq!(scopes.ended(&first).as_deref(), Some("task"));
        assert!(!file.exists());
        let second = scopes.grant("task", false).unwrap();
        scopes.lock("task", &second).unwrap();
        assert!(file.exists() && !same());
        assert!(scopes.authorize(&first, &Operation::Unlock).is_err());
        assert!(scopes.authorize(&second, &Operation::Unlock).is_ok());
    }
}
