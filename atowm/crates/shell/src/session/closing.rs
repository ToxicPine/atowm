//! Closing a workspace, either at once or together with the program that controls it.

use super::Session;
use crate::{app::Msg, control::Reply, spawn};
use anyhow::{Context, Result, bail, ensure};
use atowm_core::{model::Task, protocol::CloseStep};
use atowm_hypr::{Refused, Window};
use atowm_i18n::{tr, trn};
use gtk::glib;
use serde_json::{Value, json};
use std::{collections::HashSet, time::Duration};

/// Finish saving within this time, or the workspace stays open.
const PATIENCE: Duration = Duration::from_secs(10);
/// Forced applications get this long to go away.
const FORCED: Duration = Duration::from_secs(3);
const CANCELLED: &str = "Workspace close cancelled";
const REMAINING: &str = "Windows or launches remain. Check atowm close status";

pub(super) enum Closing {
    Plain {
        /// Ask each window only once. A save dialog must not get a second request.
        asked: bool,
        timeout: Option<glib::SourceId>,
    },
    Cooperative(Cooperative),
}

/// The controller stays in the workspace and answers the prompts of its other windows.
pub(super) struct Cooperative {
    /// Marks requests in the compositor, so save dialogs open beside their windows.
    id: u64,
    /// Process of the controller's own terminal.
    host: u32,
    /// Windows from the start that no request has reached. New windows are never asked.
    unasked: Option<HashSet<u64>>,
    asked: HashSet<u64>,
    /// Everything else is closed. The workspace goes when the controller does.
    armed: bool,
    forcing: bool,
    waiting: Vec<Waiter>,
}

struct Waiter {
    id: u64,
    reply: Reply,
    /// Report the first status that differs from this one. None waits for a forced close.
    since: Option<Value>,
    timeout: Option<glib::SourceId>,
}

/// A step that needs a fresh look at the windows first.
pub struct Step {
    pub task: String,
    pub token: String,
    pub step: CloseStep,
    /// It may only continue a close that has begun.
    pub begun: bool,
    pub reply: Reply,
}

impl Session {
    pub fn can_close(&self, id: &str) -> bool {
        self.catalogue.tasks().iter().any(|task| task.id != id && !self.closing.contains_key(&task.id))
    }

    pub fn windows(&self, id: &str) -> usize {
        self.catalogue.task(id).map_or(0, |task| self.snapshot.on(&task.workspace()).count())
    }

    /// Ask every window to close. The workspace goes once they have.
    pub fn close(&mut self, id: &str) -> Result<()> {
        ensure!(self.catalogue.task(id).is_some(), "This workspace has closed");
        if matches!(self.closing.get(id), Some(Closing::Plain { .. })) {
            return Ok(());
        }
        ensure!(self.can_close(id), "Create another workspace first");
        self.cancel_cooperation(id, false);
        // A window that has not opened yet must not come back into a workspace that is gone.
        self.stop_opening(id, None);
        self.close_when_empty(id, false);
        self.read();
        Ok(())
    }

    fn stop_opening(&self, id: &str, except: Option<u32>) {
        let opening = self.launches.values().filter(|launch| launch.task == id && launch.opening());
        for launch in opening.filter(|launch| except.is_none() || launch.process != except) {
            match (&launch.private, launch.process) {
                (Some(private), _) => private.cancel(),
                (None, Some(process)) => spawn::stop(process, false),
                (None, None) => {}
            }
        }
    }

    fn close_when_empty(&mut self, id: &str, asked: bool) {
        let (sender, task) = (self.shell.sender.clone(), id.to_owned());
        let timeout = glib::timeout_add_local_once(PATIENCE, move || sender.emit(Msg::GiveUpClosing(task)));
        self.closing.insert(id.to_owned(), Closing::Plain { asked, timeout: Some(timeout) });
    }

    /// Look at every close again. Only a fresh look at the windows can tell that they have gone.
    pub(super) fn closing_changed(&mut self) {
        let ids: Vec<String> = self.closing.keys().cloned().collect();
        for id in ids {
            let Some(task) = self.catalogue.task(&id).cloned() else {
                self.stop_closing(&id);
                continue;
            };
            match self.closing.get_mut(&id) {
                Some(Closing::Cooperative(_)) => self.answer_waiting(&task, None),
                Some(Closing::Plain { asked, .. }) => {
                    let name = task.workspace();
                    let windows: Vec<u64> = self.snapshot.on(&name).map(|window| window.id).collect();
                    let first = !std::mem::replace(asked, true);
                    if first {
                        for window in &windows {
                            // One that has gone in the meantime needs no request.
                            self.commands.quietly(format!("window {name} {window} kill"));
                        }
                    }
                    if windows.is_empty() && !self.launching(&id) {
                        self.closed(&id);
                    }
                }
                None => {}
            }
        }
    }

    fn closed(&mut self, id: &str) {
        if self.recent.first().is_some_and(|recent| recent == id) {
            self.leave(id);
        }
        self.stop_closing(id);
        if let Some(task) = self.catalogue.task(id) {
            self.scopes.closed(task);
        }
        self.shell.notifications.withdraw(id);
        if let Err(error) = self.catalogue.close(id) {
            self.shell.report(tr!("Cannot close the workspace"), &error);
        }
        self.recent.retain(|other| other != id);
    }

    fn stop_closing(&mut self, id: &str) {
        if let Some(Closing::Plain { timeout: Some(timeout), .. }) = self.closing.remove(id) {
            timeout.remove();
        }
    }

    pub fn give_up_closing(&mut self, id: &str) {
        // This runs from the timeout itself, which GLib has already removed.
        if !matches!(self.closing.get(id), Some(Closing::Plain { .. })) {
            return;
        }
        self.closing.remove(id);
        let title = self.catalogue.task(id).map(|task| task.title.clone()).unwrap_or_default();
        let count = self.windows(id);
        self.shell.send(Msg::Problem(
            tr!("“{title}” is still open", title = title),
            trn!(
                "Finish with its open window, then close it again.",
                "Finish with its {n} open windows, then close it again.",
                count
            ),
        ));
        self.publish();
    }

    // Together with the controller.

    /// Take a step once the windows are known.
    pub(super) fn cooperate(&mut self, step: Step) {
        self.steps.push_back(step);
        self.read();
    }

    /// The windows are unknown, so nothing can happen to them.
    pub(super) fn refuse_steps(&mut self, error: &anyhow::Error) {
        for step in self.steps.drain(..) {
            step.reply.send(Err(anyhow::anyhow!("{error:#}")));
        }
    }

    pub(super) fn take_steps(&mut self) {
        while let Some(step) = self.steps.pop_front() {
            let reply = step.reply;
            match self.take_step(&step.task, &step.token, step.step, step.begun) {
                Ok(Next::Done(value)) => reply.send(Ok(value)),
                Err(error) => reply.send(Err(error)),
                Ok(Next::Wait(time, since)) => self.wait_for_close(&step.task, reply, time, since),
                Ok(Next::Ask(windows)) => self.ask(&step.task, windows, reply),
                Ok(Next::Force(windows)) => self.force(&step.task, windows, reply),
            }
        }
    }

    fn take_step(&mut self, id: &str, token: &str, step: CloseStep, begun: bool) -> Result<Next> {
        let task = self.catalogue.task(id).cloned().context("This workspace has closed")?;
        let active = match self.closing.get(id) {
            Some(Closing::Plain { .. }) => bail!("Workspace is already closing"),
            Some(Closing::Cooperative(_)) => true,
            None => false,
        };
        if step == CloseStep::Cancel {
            self.cancel_cooperation(id, false);
            return Ok(Next::Done(Value::Null));
        }
        let host = match self.launches.values().find(|launch| launch.token == token) {
            Some(launch) if launch.owns_its_window() => launch.process,
            _ => None,
        };
        let host = host.context("Cannot identify the controller launch")?;
        match step {
            CloseStep::Status { wait } => {
                let status = self.close_status(&task, host)?;
                let settled = !active || status["ready"] == true;
                Ok(match wait.filter(|_| !settled) {
                    Some(time) => Next::Wait(time, Some(status)),
                    None => Next::Done(status),
                })
            }
            CloseStep::Begin => {
                ensure!(self.can_close(id), "Create another workspace first");
                let peers = self.peers(&task, host)?;
                let job = self.cooperation(id, host);
                if job.armed || job.unasked.as_ref().is_some_and(HashSet::is_empty) {
                    return Ok(Next::Done(Value::Null));
                }
                let present: HashSet<u64> = peers.into_iter().collect();
                let ask = match &job.unasked {
                    None => present,
                    Some(left) => left.intersection(&present).copied().collect(),
                };
                // Out of the list for as long as their request is on its way.
                job.unasked = Some(HashSet::new());
                Ok(if ask.is_empty() {
                    Next::Done(Value::Null)
                } else {
                    Next::Ask(ask.into_iter().collect())
                })
            }
            CloseStep::Finish { force } => {
                ensure!(self.can_close(id), "Create another workspace first");
                ensure!(active || !begun, "Run atowm close begin first");
                let ready = self.ready(&task, host)?;
                let peers = self.peers(&task, host)?;
                let viewed = peers.iter().any(|window| self.is_viewer(*window));
                let job = self.cooperation(id, host);
                if force && job.forcing {
                    return Ok(Next::Wait(FORCED, None));
                }
                if ready {
                    job.armed = true;
                    self.answer_waiting(&task, None);
                    return Ok(Next::Done(Value::Null));
                }
                ensure!(force, REMAINING);
                ensure!(!viewed, "Resolve remote windows before forcing a close");
                job.armed = false;
                job.forcing = true;
                // A later begin must not ask a window that appeared after this one.
                job.unasked.get_or_insert_with(|| peers.iter().copied().collect());
                Ok(Next::Force(peers))
            }
            CloseStep::Cancel => unreachable!("handled above"),
        }
    }

    fn cooperation(&mut self, id: &str, host: u32) -> &mut Cooperative {
        let number = self.next_id();
        let job = self.closing.entry(id.to_owned()).or_insert_with(|| {
            Closing::Cooperative(Cooperative {
                id: number,
                host,
                unasked: None,
                asked: HashSet::new(),
                armed: false,
                forcing: false,
                waiting: Vec::new(),
            })
        });
        match job {
            Closing::Cooperative(job) => job,
            Closing::Plain { .. } => unreachable!("checked before"),
        }
    }

    /// Every window except the controller's own.
    fn peers(&self, task: &Task, host: u32) -> Result<Vec<u64>> {
        let owned = |window: &&Window| u32::try_from(window.pid) == Ok(host);
        let workspace = task.workspace();
        let hosts: Vec<_> = self.snapshot.windows.iter().filter(owned).collect();
        ensure!(
            hosts.len() == 1 && hosts[0].workspace.name == workspace,
            "Expected one controller window in this workspace"
        );
        Ok(self.snapshot.on(&workspace).filter(|window| !owned(window)).map(|window| window.id).collect())
    }

    fn is_viewer(&self, window: u64) -> bool {
        self.launches.values().any(|launch| launch.viewer.is_some() && launch.window == Some(window))
    }

    fn ready(&self, task: &Task, host: u32) -> Result<bool> {
        let peers = self.peers(task, host)?;
        Ok(peers.is_empty() && !self.launching(&task.id))
    }

    fn close_status(&self, task: &Task, host: u32) -> Result<Value> {
        let peers = self.peers(task, host)?;
        let job = match self.closing.get(&task.id) {
            Some(Closing::Cooperative(job)) => Some(job),
            _ => None,
        };
        let state = job.map_or("open", |job| if job.armed { "armed" } else { "closing" });
        let mut opening: Vec<_> = self
            .launches
            .values()
            .filter(|it| it.task == task.id && it.opening() && it.process.is_some())
            .collect();
        opening.sort_by_key(|launch| launch.process);
        let windows = peers.iter().filter_map(|id| self.snapshot.window(*id));
        Ok(json!({
            "state": state,
            "ready": job.is_some() && peers.is_empty() && opening.is_empty(),
            "remaining": windows.map(|window| json!({
                "id": window.id,
                "app": window.class,
                "title": window.title,
                "close_requested": job.is_some_and(|job| job.asked.contains(&window.id)),
            })).collect::<Vec<_>>(),
            "pending": opening.iter()
                .map(|launch| json!({ "pid": launch.process, "app": launch.program() }))
                .collect::<Vec<_>>(),
        }))
    }

    /// Ask one more window to close, for a controller that is closing its workspace.
    pub(super) fn ask_one(&mut self, id: &str, window: u64, reply: Reply) {
        self.ask(id, vec![window], reply);
    }

    pub(super) fn is_cooperative(&self, id: &str) -> bool {
        matches!(self.closing.get(id), Some(Closing::Cooperative(_)))
    }

    fn ask(&mut self, id: &str, windows: Vec<u64>, reply: Reply) {
        let (Some(task), Some(Closing::Cooperative(job))) = (self.catalogue.task(id), self.closing.get(id))
        else {
            return;
        };
        let requests: Vec<_> = windows
            .into_iter()
            .map(|window| {
                let words = format!("close {} {window} request {}", task.workspace(), job.id);
                (window, self.commands.layout(words))
            })
            .collect();
        let (sender, id, job) = (self.shell.sender.clone(), id.to_owned(), job.id);
        glib::spawn_future_local(async move {
            let mut results = Vec::new();
            for (window, request) in requests {
                results.push((window, request.await.map(drop)));
            }
            sender.emit(Msg::Asked(id, job, results, reply));
        });
    }

    /// The requests of one step have an answer.
    pub fn asked(&mut self, id: &str, number: u64, results: Vec<(u64, Result<()>)>, reply: Reply) {
        let job = match self.closing.get_mut(id) {
            Some(Closing::Cooperative(job)) if job.id == number => job,
            _ => return reply.send(Err(anyhow::anyhow!(CANCELLED))),
        };
        let mut failure = None;
        for (window, result) in results {
            match result {
                Ok(()) => drop(job.asked.insert(window)),
                // Only a refusal means that the window never heard about it.
                Err(error) if error.is::<Refused>() => {
                    if self.snapshot.window(window).is_some() {
                        job.unasked.get_or_insert_default().insert(window);
                        failure = Some(error);
                    }
                }
                Err(error) => failure = Some(super::requests::lost(error)),
            }
        }
        reply.send(failure.map_or(Ok(Value::Null), Err));
        self.read();
    }

    /// Disconnect the applications of these windows. They cannot save anything.
    fn force(&mut self, id: &str, windows: Vec<u64>, reply: Reply) {
        let Some(name) = self.catalogue.task(id).map(Task::workspace) else { return };
        for window in windows {
            // Several windows can share a connection, and then the first request ends them all.
            self.commands.quietly(format!("close {name} {window} force"));
        }
        let host = match self.closing.get(id) {
            Some(Closing::Cooperative(job)) => Some(job.host),
            _ => None,
        };
        self.stop_opening(id, host);
        self.wait_for_close(id, reply, FORCED, None);
        self.read();
    }

    fn wait_for_close(&mut self, id: &str, reply: Reply, time: Duration, since: Option<Value>) {
        let number = self.next_id();
        let (sender, task) = (self.shell.sender.clone(), id.to_owned());
        let timeout =
            glib::timeout_add_local_once(time, move || sender.emit(Msg::CloseTimeout(task, number)));
        if let Some(Closing::Cooperative(job)) = self.closing.get_mut(id) {
            job.waiting.push(Waiter { id: number, reply, since, timeout: Some(timeout) });
        }
    }

    pub fn close_timed_out(&mut self, id: &str, waiter: u64) {
        if let Some(task) = self.catalogue.task(id).cloned() {
            self.answer_waiting(&task, Some(waiter));
        }
    }

    /// Answer the requests that have something new to report, and the one that ran out of time.
    fn answer_waiting(&mut self, task: &Task, expired: Option<u64>) {
        let Some(Closing::Cooperative(job)) = self.closing.get(&task.id) else { return };
        if job.waiting.is_empty() {
            return;
        }
        let (host, forcing, can_close) = (job.host, job.forcing, self.can_close(&task.id));
        let status = self.close_status(task, host);
        let Some(Closing::Cooperative(job)) = self.closing.get_mut(&task.id) else { return };
        let ready = matches!(&status, Ok(status) if status["ready"] == true);
        // Arm it before anyone hears that it is ready.
        job.armed |= forcing && ready && can_close;
        let status = status.map(|mut status| {
            if job.armed {
                status["state"] = "armed".into();
            }
            status
        });
        let armed = job.armed;
        for mut waiter in std::mem::take(&mut job.waiting) {
            let late = expired == Some(waiter.id);
            let news = match (&status, &waiter.since) {
                (Err(_), _) => true,
                (Ok(status), Some(since)) => status != since,
                (Ok(_), None) => ready,
            };
            if !late && !news {
                job.waiting.push(waiter);
                continue;
            }
            if let Some(timeout) = waiter.timeout.take().filter(|_| !late) {
                timeout.remove();
            }
            if waiter.since.is_none() {
                job.forcing = false;
            }
            waiter.reply.send(match (&status, waiter.since) {
                (Err(error), _) => Err(anyhow::anyhow!("{error:#}")),
                (Ok(status), Some(_)) => Ok(status.clone()),
                (Ok(_), None) if ready && armed => Ok(Value::Null),
                (Ok(_), None) => Err(anyhow::anyhow!(REMAINING)),
            });
        }
    }

    /// Give the workspace back to the user. Once it is armed, unlocking is part of closing.
    pub(super) fn cancel_cooperation(&mut self, id: &str, unlocking: bool) {
        match self.closing.get(id) {
            Some(Closing::Cooperative(job)) if !(unlocking && job.armed) => {}
            _ => return,
        }
        self.release(id);
    }

    fn release(&mut self, id: &str) {
        let Some(Closing::Cooperative(job)) = self.closing.remove(id) else { return };
        for mut waiter in job.waiting {
            if let Some(timeout) = waiter.timeout.take() {
                timeout.remove();
            }
            waiter.reply.send(Err(anyhow::anyhow!(CANCELLED)));
        }
        self.commands.quietly(format!("close-clear {}", job.id));
    }

    /// The terminal of a controller exited.
    pub(super) fn controller_left(&mut self, id: &str, launch: u64) {
        let process = self.launches.get(&launch).and_then(|launch| launch.process);
        let armed = match self.closing.get(id) {
            Some(Closing::Cooperative(job)) if Some(job.host) == process => job.armed,
            _ => return,
        };
        self.release(id);
        if armed {
            // Its window can outlive it for a moment.
            self.close_when_empty(id, true);
        }
    }
}

enum Next {
    Done(Value),
    Wait(Duration, Option<Value>),
    Ask(Vec<u64>),
    Force(Vec<u64>),
}
