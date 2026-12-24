//! Starting applications, and finding out which window belongs to which.
//!
//! The layout plugin hears about a launch before its process starts. Its first window then opens
//! in the right workspace and place, however fast it is and wherever the user has gone since.

use super::{
    Session,
    placement::{Broker, Channel, FOREIGN},
};
use crate::{app::Msg, control::Reply, spawn};
use anyhow::{Context, Result, ensure};
use atowm_core::{
    model::{Action, Outcome, Run, terminal_command},
    protocol::{Anchor, Refusal, Side},
    target::RemoteSession,
};
use atowm_hypr::Dispatch;
use atowm_i18n::tr;
use futures_channel::oneshot;
use gtk::glib;
use serde_json::json;
use std::path::Path;

/// Who started an application, and so who hears about a problem.
#[derive(Debug)]
pub(super) enum Goal {
    User,
    Controller(Reply),
    /// The next window of the preset with this number.
    Preset(u64),
}

pub(super) struct Job {
    pub task: String,
    pub command: Vec<String>,
    /// Instead of the workspace's own folder.
    pub folder: Option<String>,
    /// Beside the focused window. Otherwise wherever new windows go.
    pub side: Option<Side>,
    /// Beside this window, and in the background. The token is the controller that asked.
    pub anchor: Option<(Anchor, Option<String>)>,
    pub viewer: Option<RemoteSession>,
    /// The Take Action terminal may report a rejected Codex sign-in.
    pub action: bool,
    pub goal: Goal,
}

impl Job {
    pub fn new(task: &str, command: Vec<String>) -> Self {
        Self {
            task: task.into(),
            command,
            folder: None,
            side: None,
            anchor: None,
            viewer: None,
            action: false,
            goal: Goal::User,
        }
    }
}

pub(super) struct Launch {
    pub task: String,
    pub token: String,
    command: Vec<String>,
    folder: Option<String>,
    goal: Option<Goal>,
    pub viewer: Option<RemoteSession>,
    pub process: Option<u32>,
    pub window: Option<u64>,
    pub private: Option<Private>,
    exited: bool,
}

/// A launch with a display of its own.
pub(super) struct Private {
    pub controller: Option<String>,
    fork: bool,
    channel: Option<Channel>,
    /// Tells the wait for a placement that the launcher has gone.
    exit: Option<oneshot::Sender<()>>,
    waiting: bool,
}

impl Private {
    pub fn cancel(&self) {
        if let Some(channel) = &self.channel {
            channel.cancel();
        }
    }
}

impl Launch {
    /// Its window can still open.
    pub fn opening(&self) -> bool {
        match &self.private {
            Some(private) => private.waiting,
            None => !self.exited && self.window.is_none(),
        }
    }

    pub fn program(&self) -> &str {
        let program = self.command.first().map(String::as_str).unwrap_or_default();
        program.rsplit('/').next().unwrap_or_default()
    }

    /// Windows of a launcher that forks belong to somebody else.
    pub fn owns_its_window(&self) -> bool {
        self.private.as_ref().is_none_or(|private| !private.fork)
    }

    fn done(&self) -> bool {
        let held = |private: &Private| private.waiting || (private.fork && private.channel.is_some());
        self.exited && !self.private.as_ref().is_some_and(held)
    }
}

impl Session {
    pub fn open_terminal(&mut self, side: Option<Side>) {
        let Some(task) = self.current().cloned() else { return };
        self.cancel_cooperation(&task.id, false);
        self.launch(Job { side, ..Job::new(&task.id, terminal_command(&task.project, &[])) });
    }

    /// Open an application that the user chose in a workspace.
    pub fn launch_app(&mut self, task: &str, command: Vec<String>, folder: Option<String>) {
        self.cancel_cooperation(task, false);
        self.launch(Job { folder, ..Job::new(task, command) });
    }

    pub(super) fn launch(&mut self, mut job: Job) {
        let goal = std::mem::replace(&mut job.goal, Goal::User);
        let id = self.next_id();
        if let Err(error) = self.prepare(id, job) {
            self.launch_failed(goal, &error);
        } else if let Some(launch) = self.launches.get_mut(&id) {
            launch.goal = Some(goal);
        }
    }

    fn prepare(&mut self, id: u64, job: Job) -> Result<()> {
        let task = self.catalogue.task(&job.task).context("This workspace has closed")?;
        ensure!(!self.closing.contains_key(&task.id), "This workspace is closing");
        let folder = job.folder.as_deref().unwrap_or(&task.cwd);
        ensure!(Path::new(folder).is_dir(), "{} no longer exists", atowm_core::short_path(folder));
        let workspace = task.workspace();
        let sender = self.shell.sender.clone();
        let private = match job.anchor {
            Some((anchor, controller)) => {
                let broker = Broker::new(&self.shell.environment.runtime)?;
                let side = job.side.context("Provide a side to open on")?;
                let reserved = self.commands.layout(broker.command(&workspace, side, &anchor));
                glib::spawn_future_local(async move {
                    let result = reserved.await.and_then(|_| broker.accept().map(Some));
                    sender.emit(Msg::Prepared(id, result));
                });
                Some(Private { controller, fork: anchor.fork, channel: None, exit: None, waiting: true })
            }
            None => None,
        };
        let token = self.scopes.grant(&task.id, job.action)?;
        if private.is_none() {
            let anchor = self.active_tile(&workspace);
            let place = match (job.side, anchor) {
                (Some(Side::Tab), Some(anchor)) => format!("tab {anchor}"),
                (Some(Side::Right), Some(anchor)) => format!("right {anchor}"),
                (Some(Side::Below), Some(anchor)) => format!("below {anchor}"),
                _ => "- -".into(),
            };
            let expected = self.commands.layout(format!("expect {id} {token} {workspace} {place}"));
            let sender = self.shell.sender.clone();
            glib::spawn_future_local(async move {
                sender.emit(Msg::Prepared(id, expected.await.map(|_| None)));
            });
        }
        let launch = Launch {
            task: job.task,
            token,
            command: job.command,
            folder: job.folder,
            goal: None,
            viewer: job.viewer,
            process: None,
            window: None,
            private,
            exited: false,
        };
        self.launches.insert(id, launch);
        Ok(())
    }

    /// The layout plugin knows about the launch, so the process can start.
    pub fn prepared(&mut self, id: u64, result: Result<Option<Channel>>) {
        let started = result.and_then(|channel| self.start_process(id, channel));
        if let Err(error) = started
            && let Some(launch) = self.launches.remove(&id)
        {
            self.commands.forget(id);
            self.scopes.ended(&launch.token);
            self.launch_failed(launch.goal.unwrap_or(Goal::User), &error);
            self.read();
        }
    }

    fn start_process(&mut self, id: u64, channel: Option<Channel>) -> Result<()> {
        let Some(launch) = self.launches.get_mut(&id) else { return Ok(()) };
        let task = self.catalogue.task(&launch.task).context("This workspace has closed")?;
        ensure!(!self.closing.contains_key(&task.id), "This workspace is closing");
        let mut environment = vec![
            ("ATOWM_SOCKET", self.control.socket()),
            ("ATOWM_TOKEN", launch.token.clone()),
            ("ATOWM_TASK", task.id.clone()),
            ("ATOWM_CWD", task.cwd.clone()),
        ];
        environment.extend(task.remote().iter().flat_map(|target| target.environment()));
        if launch.viewer.is_some() {
            let style = self.control.viewer_style().to_string_lossy().into_owned();
            environment.push(("ATOWM_VIEWER_STYLE", style));
        }
        environment.extend(channel.iter().map(|channel| ("WAYLAND_DISPLAY", channel.display.clone())));
        let without = if channel.is_some() { &FOREIGN[..] } else { &[] };
        let folder = launch.folder.as_deref().unwrap_or(&task.cwd);
        let sender = self.shell.sender.clone();
        let process = spawn::start(&launch.command, Path::new(folder), &environment, without, move || {
            sender.emit(Msg::Exited(id));
        })?;
        launch.process = Some(process);
        if let (Some(private), Some(channel)) = (&mut launch.private, channel) {
            let (exit, gone) = oneshot::channel();
            private.exit = Some(exit);
            private.channel = Some(channel.clone());
            let (fork, sender) = (private.fork, self.shell.sender.clone());
            glib::spawn_future_local(async move {
                sender.emit(Msg::Placed(id, channel.outcome(process, gone, fork).await));
            });
        } else if matches!(launch.goal, Some(Goal::Controller(_)))
            && let Some(Goal::Controller(reply)) = launch.goal.take()
        {
            reply.send(Ok(process.into()));
        }
        Ok(())
    }

    fn launch_failed(&mut self, goal: Goal, error: &anyhow::Error) {
        match goal {
            Goal::User => self.shell.report(tr!("Cannot open the application"), error),
            Goal::Controller(reply) => {
                // Keep the outcome that tells an agent whether to try again.
                let text = format!("{error:#}");
                reply.send(Err(match error.downcast_ref::<Refusal>() {
                    Some(Refusal::Unknown(_)) => Refusal::Unknown(text).into(),
                    Some(Refusal::NotPlaced(_)) => Refusal::NotPlaced(text).into(),
                    None => anyhow::anyhow!(text),
                }));
            }
            Goal::Preset(preset) => self.preset_failed(preset, error),
        }
    }

    /// The first window of an ordinary launch opened.
    pub fn launched(&mut self, id: u64, window: u64) {
        self.opened(id, window);
        self.read();
    }

    fn opened(&mut self, id: u64, window: u64) {
        let Some(launch) = self.launches.get_mut(&id) else { return };
        launch.window = Some(window);
        if let Some(Goal::Preset(preset)) = launch.goal.take_if(|goal| matches!(goal, Goal::Preset(_))) {
            self.preset_opened(preset, window);
        }
    }

    /// The plugin decided about a launch with an anchor.
    pub fn placed(&mut self, id: u64, result: Result<(u64, u32)>) {
        let Some(launch) = self.launches.get_mut(&id) else { return };
        let goal = launch.goal.take().unwrap_or(Goal::User);
        let private = launch.private.as_mut().expect("only these wait for a placement");
        private.waiting = false;
        match result {
            Ok((window, process)) => {
                launch.window = Some(window);
                let channel = private.channel.take();
                if private.fork
                    && let Some(channel) = channel
                {
                    // The launcher may have gone, but its application still has the grant.
                    private.channel = Some(channel.clone());
                    let sender = self.shell.sender.clone();
                    glib::spawn_future_local(async move {
                        channel.closed().await;
                        sender.emit(Msg::Released(id));
                    });
                }
                match goal {
                    Goal::Controller(reply) => reply.send(Ok(json!({ "pid": process, "window": window }))),
                    Goal::Preset(preset) => self.preset_opened(preset, window),
                    Goal::User => {}
                }
            }
            Err(error) => {
                private.channel = None;
                self.launch_failed(goal, &error);
            }
        }
        self.finish_launch(id);
        self.read();
    }

    /// The last client of a private display left.
    pub fn released(&mut self, id: u64) {
        if let Some(private) = self.launches.get_mut(&id).and_then(|launch| launch.private.as_mut()) {
            private.channel = None;
        }
        self.finish_launch(id);
    }

    pub fn exited(&mut self, id: u64) {
        let Some(launch) = self.launches.get_mut(&id) else { return };
        launch.exited = true;
        // Dropping it is the signal.
        launch.private.as_mut().and_then(|private| private.exit.take());
        self.finish_launch(id);
    }

    fn finish_launch(&mut self, id: u64) {
        self.read();
        let Some(launch) = self.launches.get(&id).filter(|launch| launch.done()) else { return };
        let (task, preset) = (launch.task.clone(), matches!(launch.goal, Some(Goal::Preset(_))));
        // Before the launch goes, so the workspace still knows its controller.
        self.controller_left(&task, id);
        let launch = self.launches.remove(&id).expect("found above");
        self.commands.forget(id);
        if preset && let Some(Goal::Preset(preset)) = launch.goal {
            self.preset_failed(
                preset,
                &anyhow::anyhow!(tr!("The application closed before it opened a window.")),
            );
        }
        if let Some(task) = self.scopes.ended(&launch.token) {
            self.controller_ended(&task, &launch.token);
        }
    }

    /// A controller gave up its lock. A task that was still working did not finish.
    pub(super) fn controller_ended(&mut self, id: &str, token: &str) {
        self.cancel_cooperation(id, true);
        for launch in self.launches.values().filter(|launch| launch.task == id) {
            if let Some(private) = &launch.private
                && private.controller.as_deref() == Some(token)
            {
                private.cancel();
            }
        }
        if self.catalogue.task(id).is_some_and(|task| matches!(task.run, Run::Working { .. })) {
            self.change(id, Action::End(Outcome::Stopped));
        }
    }

    pub(super) fn launching(&self, task: &str) -> bool {
        self.launches.values().any(|launch| launch.task == task && launch.opening())
    }

    /// Some sandboxes hide the token that the plugin looks for. Their windows still belong to a
    /// process that this shell started.
    pub(super) fn find_new_windows(&mut self) {
        let (mut moves, mut opened) = (Vec::new(), Vec::new());
        let known: Vec<u64> = self.launches.values().filter_map(|launch| launch.window).collect();
        for (id, launch) in self.launches.iter().filter(|(_, it)| it.private.is_none() && it.window.is_none())
        {
            let Some(process) = launch.process else { continue };
            let window = self.snapshot.windows.iter().find(|window| {
                !known.contains(&window.id)
                    && u32::try_from(window.pid).is_ok_and(|child| spawn::descends(child, process))
            });
            let Some(window) = window else { continue };
            opened.push((*id, window.id));
            let Some(task) = self.catalogue.task(&launch.task) else { continue };
            let workspace = task.workspace();
            if window.workspace.name != workspace {
                moves.push(Dispatch::MoveToWorkspace { window: window.address, workspace });
            }
        }
        if !moves.is_empty() {
            self.commands.run(tr!("Cannot move the window"), moves);
        }
        for (id, window) in opened {
            self.opened(id, window);
        }
    }

    pub(super) fn is_viewed(&self, session: &str) -> bool {
        self.launches.values().any(|launch| launch.viewer.as_ref().is_some_and(|it| it.session == session))
    }
}
