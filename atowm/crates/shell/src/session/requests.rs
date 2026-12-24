//! What `atowmctl` and `atowm` ask for from inside a workspace.

use super::{
    Session,
    closing::Step,
    launch::{Goal, Job},
};
use crate::control::{Reply, Scope};
use anyhow::{Context, Result, anyhow, bail, ensure};
use atowm_core::{
    home,
    model::{Action, Launch, Task},
    protocol::{Anchor, Operation, Refusal, Request, Side, WindowCommand},
};
use atowm_hypr::Refused;
use atowm_i18n::tr;
use gtk::glib;
use serde_json::Value;
use std::{
    path::Path,
    time::{Duration, Instant},
};

/// Without a refusal from the plugin, a request may have reached it.
pub(super) fn lost(error: anyhow::Error) -> anyhow::Error {
    if error.is::<Refused>() {
        return error;
    }
    tracing::warn!(error = %format!("{error:#}"), "lost a reply from the compositor");
    Refusal::Unknown("Lost compositor reply. Inspect windows before retrying.".into()).into()
}

impl Session {
    pub fn request(&mut self, request: Request, reply: Reply) {
        let task = match self.scopes.authorize(&request.token, &request.operation) {
            Ok(Scope::Open(id)) => self.catalogue.task(&id).cloned().context("This workspace has closed"),
            Ok(Scope::Closed(task)) => Ok(task),
            Err(error) => Err(error),
        };
        let task = match task {
            Ok(task) => task,
            Err(error) => return reply.send(Err(error)),
        };
        let token = request.token;
        match request.operation {
            Operation::Cooperate { step, begun } => {
                self.cooperate(Step { task: task.id, token, step, begun, reply });
            }
            Operation::Tree => self.answer(format!("tree {}", task.workspace()), reply, |text| {
                serde_json::from_str(&text).context("Cannot read the window tree")
            }),
            Operation::Open { side, command, anchor } => {
                self.open_for(&task, token, side, command, anchor, reply)
            }
            Operation::Window(window, command) => self.command_window(&task, window, command, reply),
            Operation::Capture(window) => self.prepare_capture(&task, window, reply),
            operation => reply.send(self.operate(&task, &token, operation)),
        }
    }

    /// Ask the layout plugin, and pass on what it says.
    fn answer(&self, words: String, reply: Reply, read: impl FnOnce(String) -> Result<Value> + 'static) {
        let answer = self.commands.layout(words);
        glib::spawn_future_local(async move {
            reply.send(answer.await.map_err(lost).and_then(read));
        });
    }

    fn operate(&mut self, task: &Task, token: &str, operation: Operation) -> Result<Value> {
        let id = &task.id;
        match operation {
            Operation::Lock => {
                // A new controller replaces a close that an exit hook left behind.
                self.cancel_cooperation(id, false);
                self.scopes.lock(id, token)?;
            }
            Operation::Unlock => {
                if self.scopes.unlock(id, token) {
                    self.controller_ended(id, token);
                }
            }
            Operation::Status => return Ok(task.snapshot()),
            Operation::Close => self.close(id)?,
            Operation::Update(action) => {
                self.edit(id, action)?;
                let section = self.catalogue.task(id).map(Task::section);
                return Ok(section.map_or(Value::Null, |section| section.name().into()));
            }
            Operation::Remember { command, cwd, title, remote } => {
                self.remember(task, command, cwd, title, remote)?;
            }
            Operation::RefreshApps => {
                let target = task.remote().context("This workspace is local")?;
                self.shell.remotes.refresh(&target)?;
            }
            Operation::CodexSignIn { started, rejected } => {
                let codex = self.shell.codex.as_ref().filter(|_| self.scopes.may_sign_in(token));
                let codex = codex.context("Take Action controller required")?;
                // Both clocks are the monotonic one, but only one of them can be read as a number.
                let now = Duration::from_micros(glib::monotonic_time().unsigned_abs());
                let ago = now.saturating_sub(started);
                let started = Instant::now().checked_sub(ago).unwrap_or_else(Instant::now);
                codex.signed_out(&self.shell.settings.take_action.codex_home, rejected, started);
                self.edit(id, Action::Attention(tr!("Codex needs a new sign-in.")))?;
            }
            Operation::Tree
            | Operation::Cooperate { .. }
            | Operation::Open { .. }
            | Operation::Window(..)
            | Operation::Capture(_) => {
                unreachable!("these keep their reply")
            }
        }
        Ok(Value::Null)
    }

    /// Reply with the identifier that screen capture tools know the window by.
    fn prepare_capture(&self, task: &Task, window: u64, reply: Reply) {
        let woken = self.commands.layout(format!("window {} {window} wake", task.workspace()));
        glib::spawn_future_local(async move {
            let woken = woken.await.map_err(lost);
            // A window that nobody sees needs a moment to draw what has changed.
            if woken.as_ref().is_ok_and(|state| state == "waking") {
                glib::timeout_future(Duration::from_millis(200)).await;
            }
            reply.send(woken.map(|_| format!("{window:x}").into()));
        });
    }

    fn open_for(
        &mut self,
        task: &Task,
        token: String,
        side: Side,
        command: Vec<String>,
        anchor: Option<Anchor>,
        reply: Reply,
    ) {
        if self.closing.contains_key(&task.id) {
            return reply.send(Err(anyhow!("Workspace is closing")));
        }
        if anchor.is_none() && self.current().is_none_or(|current| current.id != task.id) {
            return reply.send(Err(anyhow!("Focus this workspace before opening native windows")));
        }
        self.launch(Job {
            side: Some(side),
            anchor: anchor.map(|anchor| (anchor, Some(token))),
            goal: Goal::Controller(reply),
            ..Job::new(&task.id, command)
        });
    }

    fn command_window(&mut self, task: &Task, window: u64, command: WindowCommand, reply: Reply) {
        let place = format!("{} {window}", task.workspace());
        let words = match command {
            WindowCommand::Edit(_) if self.closing.contains_key(&task.id) => {
                return reply.send(Err(anyhow!("Workspace is closing")));
            }
            WindowCommand::Edit(edit) => format!("edit {place} {edit}"),
            WindowCommand::Input(gesture) => format!("input {place} {gesture}"),
            WindowCommand::Act { foreground: true, .. }
                if self.current().is_none_or(|current| current.id != task.id) =>
            {
                return reply.send(Err(anyhow!("Focus this workspace before using this action")));
            }
            WindowCommand::Act { action, .. } if action == "kill" && self.is_cooperative(&task.id) => {
                return self.ask_one(&task.id, window, reply);
            }
            WindowCommand::Act { action, .. } => format!("window {place} {action}"),
        };
        self.answer(words, reply, |_| Ok(Value::Null));
    }

    fn remember(
        &mut self,
        task: &Task,
        command: Vec<String>,
        cwd: Option<String>,
        title: Option<String>,
        remote: bool,
    ) -> Result<()> {
        let mut launch = Launch::from_task(task);
        if let Some(title) = title.filter(|title| !title.trim().is_empty()) {
            launch.title = title;
        }
        if remote {
            ensure!(task.remote().is_some(), "An SSH controller can only save a remote launch");
            let folder = cwd.filter(|folder| !folder.is_empty());
            if let Some(folder) = &folder {
                ensure!(
                    folder.starts_with('/') && !folder.chars().any(char::is_control),
                    "Invalid remote directory"
                );
            }
            if command.first().is_some_and(|program| program.chars().any(char::is_control)) {
                bail!("Invalid remote executable");
            }
            // Fix the local executable and keep the peer's arguments behind the separator.
            launch.command = vec!["on-remote".into()];
            launch.command.extend(folder.into_iter().flat_map(|folder| ["--cwd".into(), folder]));
            launch.command.push("--".into());
            launch.command.extend(command);
            launch.cwd = home().to_string_lossy().into_owned();
        } else {
            if let Some(cwd) = cwd {
                ensure!(Path::new(&cwd).is_absolute(), "A resume directory must be an absolute path");
                launch.cwd = cwd;
            }
            if !command.is_empty() {
                launch.command = command;
            }
            launch.branch = self.branches.get(&launch.cwd).unwrap_or_default();
        }
        self.catalogue.remember(launch)?;
        self.publish();
        Ok(())
    }
}
