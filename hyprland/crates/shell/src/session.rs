//! Workspaces and windows: what is open, what has focus and what a shortcut does to it.

use crate::{
    app::Msg,
    branch::Branches,
    control::{Control, Reply},
    shell::Shell,
    spawn,
};
use anyhow::{Context, Result, bail, ensure};
use atowm_core::{
    home,
    model::{Action, Catalogue, Launch, Run, Section, Task, terminal_command},
    protocol::{Axis, Operation, Request, WindowAction},
};
use atowm_hypr::{Direction, Dispatch, Hyprland, Snapshot, Window};
use atowm_i18n::{tr, trn};
use atowm_services::notifications::{Lifetime, Notice, Origin, Urgency};
use futures_channel::mpsc;
use futures_util::StreamExt;
use gtk::glib;
use serde_json::{Value, json};
use std::{
    collections::{HashMap, VecDeque},
    path::Path,
    rc::Rc,
    time::Duration,
};

/// Finish saving within this time, or the workspace stays open.
const CLOSING: Duration = Duration::from_secs(10);

/// One workspace, ready to draw.
#[derive(Clone, Debug, PartialEq)]
pub struct Entry {
    pub task: Task,
    /// The branch of a linked worktree.
    pub branch: Option<String>,
    /// The monitor that shows it, by the order in which monitors first appeared.
    pub output: Option<usize>,
    pub focused: bool,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Output {
    pub name: String,
    pub focused: bool,
    /// The SSH command of the workspace on this monitor.
    pub remote: Option<String>,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct View {
    /// In sidebar order, which the number shortcuts follow.
    pub entries: Vec<Rc<Entry>>,
    pub outputs: Vec<Output>,
    /// A short code and the full name, if there is more than one layout.
    pub layout: Option<(String, String)>,
}

impl View {
    pub fn section(&self, section: Section) -> impl Iterator<Item = &Rc<Entry>> {
        self.entries.iter().filter(move |entry| entry.task.section() == section)
    }

    pub fn focused_output(&self) -> Option<&Output> {
        self.outputs.iter().find(|output| output.focused)
    }
}

/// Where a new window opens.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Place {
    Default,
    Tab,
    Beside,
    Below,
}

struct Pending {
    task: String,
    token: String,
    place: Place,
    /// A tab group made for this window, to undo if it never opens.
    group: Option<u64>,
    mapped: bool,
}

struct Closing {
    /// Ask each window only once. A save dialog must not get a second request.
    asked: bool,
    timeout: Option<glib::SourceId>,
}

/// Commands run one batch at a time, in the order they were asked for.
struct Commands(mpsc::UnboundedSender<(Vec<Dispatch>, Option<Reply>)>);

impl Commands {
    fn start(hyprland: Hyprland, shell: Shell) -> Self {
        let (sender, mut queue) = mpsc::unbounded::<(Vec<Dispatch>, Option<Reply>)>();
        glib::spawn_future_local(async move {
            while let Some((batch, reply)) = queue.next().await {
                let result = hyprland.dispatch(&batch).await;
                match reply {
                    Some(reply) => reply.send(result.map(|()| Value::Null)),
                    None => {
                        if let Err(error) = result {
                            shell.send(Msg::Problem(tr!("Shortcut failed"), error.to_string()));
                        }
                    }
                }
            }
        });
        Self(sender)
    }

    fn run(&self, batch: Vec<Dispatch>) {
        self.reply(batch, None);
    }

    fn reply(&self, batch: Vec<Dispatch>, reply: Option<Reply>) {
        self.0.unbounded_send((batch, reply)).expect("the queue lives as long as the shell");
    }
}

pub struct Session {
    pub catalogue: Catalogue,
    shell: Shell,
    hyprland: Hyprland,
    commands: Commands,
    control: Control,
    branches: Branches,
    snapshot: Snapshot,
    /// Monitors keep their colour for the whole session, in the order they first appeared.
    outputs: Vec<String>,
    /// Visited workspaces, most recent first.
    recent: Vec<String>,
    closing: HashMap<String, Closing>,
    pending: HashMap<u32, Pending>,
    reading: bool,
    dirty: bool,
    /// Shortcuts that wait for the state of an earlier change.
    waiting: VecDeque<String>,
}

impl Session {
    pub fn start(shell: Shell, hyprland: Hyprland, catalogue: Catalogue) -> Result<Self> {
        let changed = shell.clone();
        Ok(Self {
            catalogue,
            control: Control::start(shell.sender.clone())?,
            commands: Commands::start(hyprland.clone(), shell.clone()),
            branches: Branches::new(move || changed.send(Msg::Refresh)),
            shell,
            hyprland,
            snapshot: Snapshot::default(),
            outputs: Vec::new(),
            recent: Vec::new(),
            closing: HashMap::new(),
            pending: HashMap::new(),
            reading: false,
            dirty: false,
            waiting: VecDeque::new(),
        })
    }

    /// Read the compositor's state. Changes during a read cause one more read, not one each.
    pub fn read(&mut self) {
        if self.reading {
            self.dirty = true;
            return;
        }
        self.reading = true;
        let (hyprland, sender) = (self.hyprland.clone(), self.shell.sender.clone());
        glib::spawn_future_local(async move {
            sender.emit(Msg::Snapshot(hyprland.snapshot().await));
        });
    }

    /// Hold a shortcut until the shell has seen the change before it.
    pub fn wait(&mut self, action: &str) -> bool {
        if self.reading {
            self.waiting.push_back(action.to_owned());
        }
        self.reading
    }

    /// Returns the shortcuts that can run now.
    pub fn received(&mut self, result: Result<Snapshot>) -> Vec<String> {
        self.reading = false;
        match result {
            Ok(snapshot) => self.apply(snapshot),
            Err(error) => {
                // Never run a delayed shortcut against an unknown workspace.
                self.waiting.clear();
                tracing::warn!(error = %format!("{error:#}"), "cannot read the compositor's state");
            }
        }
        if std::mem::take(&mut self.dirty) {
            self.read();
            return Vec::new();
        }
        self.waiting.drain(..).collect()
    }

    fn apply(&mut self, mut snapshot: Snapshot) {
        let mut renames = Vec::new();
        for workspace in &mut snapshot.workspaces {
            if workspace.name.starts_with("special") || self.catalogue.by_workspace(&workspace.name).is_some()
            {
                continue;
            }
            let Some(name) = self.adopt(&renames) else { continue };
            for monitor in &mut snapshot.monitors {
                if monitor.active_workspace.id == workspace.id {
                    monitor.active_workspace.name.clone_from(&name);
                }
            }
            for window in &mut snapshot.windows {
                if window.workspace.id == workspace.id {
                    window.workspace.name.clone_from(&name);
                }
            }
            workspace.name.clone_from(&name);
            renames.push(Dispatch::RenameWorkspace { id: workspace.id, name });
        }
        if !renames.is_empty() {
            self.commands.run(renames);
        }
        for monitor in &snapshot.monitors {
            if !self.outputs.contains(&monitor.name) {
                self.outputs.push(monitor.name.clone());
            }
        }
        self.snapshot = snapshot;
        self.visit();
        self.place_new_windows();
        self.finish_closing();
        self.publish();
    }

    /// Give a workspace that the compositor made to a waiting Home workspace, or to a new one.
    fn adopt(&mut self, renames: &[Dispatch]) -> Option<String> {
        let taken = |name: &str| {
            self.snapshot.workspaces.iter().any(|workspace| workspace.name == name)
                || renames.iter().any(
                    |rename| matches!(rename, Dispatch::RenameWorkspace { name: other, .. } if other == name),
                )
        };
        let waiting = self.catalogue.tasks().iter().find(|task| {
            task.is_home()
                && !task.snoozed
                && !self.closing.contains_key(&task.id)
                && !taken(&task.workspace())
        });
        if let Some(task) = waiting {
            return Some(task.workspace());
        }
        let task = match self.catalogue.new_home(&tr!("Home")) {
            Ok(task) => task,
            Err(error) => {
                self.problem(tr!("Cannot create a workspace"), &error);
                return None;
            }
        };
        let name = task.workspace();
        if let Err(error) = self.catalogue.adopt(task) {
            self.problem(tr!("Cannot save workspaces"), &error);
        }
        Some(name)
    }

    fn visit(&mut self) {
        let focused = self.snapshot.focused_monitor().map(|monitor| &monitor.active_workspace.name);
        let Some(id) = focused.and_then(|name| self.catalogue.by_workspace(name)).map(|task| task.id.clone())
        else {
            return;
        };
        let changed = self.recent.first() != Some(&id);
        self.recent.retain(|other| *other != id && self.catalogue.task(other).is_some());
        self.recent.insert(0, id.clone());
        if changed {
            self.change(&id, Action::Activate);
        }
    }

    /// Draw the current state.
    pub fn publish(&mut self) {
        let folders = self.catalogue.tasks().iter().filter(|task| !task.project.starts_with("ssh://"));
        self.branches.sync(folders.map(|task| Path::new(&task.cwd)));
        let shown = |task: &Task| {
            let name = task.workspace();
            let monitor =
                self.snapshot.monitors.iter().find(|monitor| monitor.active_workspace.name == name)?;
            self.outputs.iter().position(|output| *output == monitor.name)
        };
        let entries = self
            .catalogue
            .ordered()
            .into_iter()
            .map(|task| {
                Rc::new(Entry {
                    branch: self.branches.get(&task.cwd),
                    output: shown(task),
                    focused: self.recent.first() == Some(&task.id),
                    task: task.clone(),
                })
            })
            .collect();
        let outputs = self
            .snapshot
            .monitors
            .iter()
            .map(|monitor| Output {
                name: monitor.name.clone(),
                focused: monitor.focused,
                remote: self
                    .catalogue
                    .by_workspace(&monitor.active_workspace.name)
                    .and_then(Task::remote)
                    .map(|target| target.command_line()),
            })
            .collect();
        self.shell.view.set(View { entries, outputs, layout: self.layout() });
    }

    fn layout(&self) -> Option<(String, String)> {
        let keyboard = self.snapshot.keyboards.iter().find(|keyboard| keyboard.main)?;
        let codes: Vec<&str> = keyboard.layout.split(',').map(str::trim).collect();
        let code = codes.get(keyboard.active_layout_index).filter(|_| codes.len() > 1)?;
        Some((code.to_uppercase(), keyboard.active_keymap.clone()))
    }

    pub fn current(&self) -> Option<&Task> {
        self.catalogue.task(self.recent.first()?)
    }

    fn active_window(&self) -> Option<&Window> {
        let workspace = self.current()?.workspace();
        self.snapshot.active_window(&workspace)
    }

    fn problem(&self, title: String, error: &anyhow::Error) {
        self.shell.send(Msg::Problem(title, format!("{error:#}")));
    }

    fn available(&self, task: &Task) -> bool {
        !task.snoozed && !self.closing.contains_key(&task.id)
    }

    // Workspaces.

    pub fn open(&mut self, id: &str) {
        let Some(task) = self.catalogue.task(id) else { return };
        self.commands.run(vec![Dispatch::Workspace(task.workspace())]);
        if task.snoozed {
            self.change(id, Action::Wake);
        }
        self.read();
    }

    pub fn open_previous(&mut self) {
        let previous = self
            .recent
            .iter()
            .skip(1)
            .find(|id| self.catalogue.task(id).is_some_and(|task| self.available(task)));
        if let Some(id) = previous.cloned() {
            self.open(&id);
        }
    }

    pub fn new_home(&mut self) {
        let result = self.catalogue.new_home(&tr!("Home")).and_then(|task| self.add(task, false));
        if let Err(error) = result {
            self.problem(tr!("Cannot create a workspace"), &error);
        }
    }

    /// Save a workspace and go to it. `launch` also runs its command.
    pub fn add(&mut self, task: Task, launch: bool) -> Result<()> {
        let id = task.id.clone();
        self.catalogue.add(task.clone())?;
        self.open(&id);
        if launch {
            self.spawn(&task, &task.command, Place::Default)?;
        }
        self.publish();
        Ok(())
    }

    pub fn restore(&mut self, launch: &Launch) {
        if let Err(error) = launch.recreate().and_then(|task| self.add(task, true)) {
            self.problem(tr!("Cannot restore the workspace"), &error);
        }
    }

    pub fn edit(&mut self, id: &str, action: Action) -> Result<()> {
        let current = self.current().is_some_and(|task| task.id == id);
        let snooze = action == Action::Snooze;
        let wake = action == Action::Wake;
        let attention = match &action {
            Action::Attention(message) => Some(message.clone()),
            _ => None,
        };
        let changed = self.catalogue.update(id, action)?;
        if let (true, Some(message)) = (changed, attention) {
            self.announce(id, message);
        }
        if self.catalogue.task(id).is_some_and(|task| task.attention.is_empty()) {
            self.shell.notifications.withdraw(id);
        }
        if wake {
            self.open(id);
        } else if snooze && current {
            self.leave(id);
        }
        self.publish();
        Ok(())
    }

    /// An edit from the interface, which has nobody else to report a failure to.
    pub fn change(&mut self, id: &str, action: Action) {
        if let Err(error) = self.edit(id, action) {
            self.problem(tr!("Cannot update the workspace"), &error);
        }
    }

    fn announce(&self, id: &str, message: String) {
        let Some(task) = self.catalogue.task(id) else { return };
        // Someone looking at the workspace already sees the request.
        if self.recent.first().is_some_and(|recent| recent == id) {
            return;
        }
        self.shell.notifications.withdraw(id);
        let mut notice = Notice::new(Origin::Workspace(id.to_owned()), task.title.clone(), message);
        notice.app = task.project_name();
        notice.urgency = Urgency::Critical;
        notice.lifetime = Lifetime::Default;
        self.shell.notifications.post(notice);
    }

    /// Show another workspace on the focused monitor before this one goes away.
    fn leave(&mut self, id: &str) {
        let elsewhere: Vec<&str> = self
            .snapshot
            .monitors
            .iter()
            .filter(|monitor| !monitor.focused)
            .map(|monitor| monitor.active_workspace.name.as_str())
            .collect();
        let usable = |task: &&Task| {
            task.id != id && self.available(task) && !elsewhere.contains(&task.workspace().as_str())
        };
        let recent = self.recent.iter().filter_map(|other| self.catalogue.task(other)).find(usable);
        match recent.or_else(|| self.catalogue.tasks().iter().find(usable)).map(|task| task.id.clone()) {
            Some(next) => self.open(&next),
            None => self.new_home(),
        }
    }

    pub fn can_close(&self, id: &str) -> bool {
        self.catalogue.tasks().iter().any(|task| task.id != id && !self.closing.contains_key(&task.id))
    }

    pub fn windows(&self, id: &str) -> usize {
        self.catalogue.task(id).map_or(0, |task| self.snapshot.on(&task.workspace()).count())
    }

    /// Ask every window to close. The workspace goes once they have.
    pub fn close(&mut self, id: &str) -> Result<()> {
        ensure!(self.catalogue.task(id).is_some(), "This workspace has closed");
        if self.closing.contains_key(id) {
            return Ok(());
        }
        ensure!(self.can_close(id), "Create another workspace first");
        let (sender, task) = (self.shell.sender.clone(), id.to_owned());
        let timeout = glib::timeout_add_local_once(CLOSING, move || sender.emit(Msg::GiveUpClosing(task)));
        self.closing.insert(id.to_owned(), Closing { asked: false, timeout: Some(timeout) });
        self.read();
        Ok(())
    }

    fn finish_closing(&mut self) {
        let ids: Vec<String> = self.closing.keys().cloned().collect();
        for id in ids {
            let Some(name) = self.catalogue.task(&id).map(Task::workspace) else {
                self.stop_closing(&id);
                continue;
            };
            let windows: Vec<u64> = self.snapshot.on(&name).map(|window| window.address).collect();
            let opening = self.pending.values().any(|pending| pending.task == id && !pending.mapped);
            if windows.is_empty() && !opening {
                if self.recent.first() == Some(&id) {
                    self.leave(&id);
                }
                self.stop_closing(&id);
                self.control.forget(&id);
                self.shell.notifications.withdraw(&id);
                if let Err(error) = self.catalogue.close(&id) {
                    self.problem(tr!("Cannot close the workspace"), &error);
                }
                self.recent.retain(|other| *other != id);
                continue;
            }
            let closing = self.closing.get_mut(&id).expect("listed above");
            if !windows.is_empty() && !std::mem::replace(&mut closing.asked, true) {
                self.commands.run(windows.into_iter().map(Dispatch::CloseWindow).collect());
            }
        }
    }

    fn stop_closing(&mut self, id: &str) {
        if let Some(timeout) = self.closing.remove(id).and_then(|closing| closing.timeout) {
            timeout.remove();
        }
    }

    pub fn give_up_closing(&mut self, id: &str) {
        // This runs from the timeout itself, which GLib has already removed.
        if self.closing.remove(id).is_none() {
            return;
        }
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

    // Windows.

    pub fn open_terminal(&mut self, place: Place) {
        let Some(task) = self.current().cloned() else { return };
        self.launch(&task, &terminal_command(&task.project), place);
    }

    pub fn launch_here(&mut self, command: &[String]) {
        if let Some(task) = self.current().cloned() {
            self.launch(&task, command, Place::Default);
        }
    }

    fn launch(&mut self, task: &Task, command: &[String], place: Place) {
        if let Err(error) = self.spawn(task, command, place) {
            self.problem(tr!("Cannot open the application"), &error);
        }
    }

    fn spawn(&mut self, task: &Task, command: &[String], place: Place) -> Result<u32> {
        ensure!(!self.closing.contains_key(&task.id), "This workspace is closing");
        let folder = Path::new(&task.cwd);
        ensure!(folder.is_dir(), "{} no longer exists", atowm_core::short_path(&task.cwd));
        let (token, socket) = self.control.grant(&task.id)?;
        let mut environment = vec![
            ("ATOWM_SOCKET", socket),
            ("ATOWM_TOKEN", token.clone()),
            ("ATOWM_TASK", task.id.clone()),
            ("ATOWM_CWD", task.cwd.clone()),
        ];
        environment.extend(task.remote().iter().flat_map(|target| target.environment()));
        let mut group = None;
        let workspace = task.workspace();
        let anchor = self.snapshot.active_window(&workspace);
        match (place, anchor) {
            // New windows join the focused window's group.
            (Place::Tab, Some(window)) if window.grouped.is_empty() => {
                group = Some(window.address);
                self.commands.run(vec![Dispatch::Group(window.address)]);
            }
            (Place::Beside, Some(_)) => self.commands.run(vec![Dispatch::Preselect(Direction::Right)]),
            (Place::Below, Some(_)) => self.commands.run(vec![Dispatch::Preselect(Direction::Down)]),
            _ => {}
        }
        let sender = self.shell.sender.clone();
        let exited = move |id| sender.emit(Msg::Exited(id));
        match spawn::start(command, folder, &environment, exited) {
            Ok(id) => {
                let pending = Pending { task: task.id.clone(), token, place, group, mapped: false };
                self.pending.insert(id, pending);
                Ok(id)
            }
            Err(error) => {
                self.control.ended(&token);
                self.ungroup(group);
                Err(error)
            }
        }
    }

    fn ungroup(&self, group: Option<u64>) {
        if let Some(address) = group.filter(|address| self.snapshot.window(*address).is_some()) {
            self.commands.run(vec![Dispatch::Group(address)]);
        }
    }

    pub fn exited(&mut self, id: u32) {
        let Some(pending) = self.pending.remove(&id) else { return };
        if !pending.mapped {
            self.ungroup(pending.group);
        }
        if let Some(task) = self.control.ended(&pending.token) {
            self.stopped(&task);
        }
        self.read();
    }

    /// A controller left. A task that was still working did not finish.
    fn stopped(&mut self, id: &str) {
        if self.catalogue.task(id).is_some_and(|task| matches!(task.run, Run::Working { .. })) {
            self.change(id, Action::End(atowm_core::model::Outcome::Stopped));
        }
    }

    /// Keep each new window in the workspace that asked for it, even after a quick switch.
    fn place_new_windows(&mut self) {
        let mut moves = Vec::new();
        for (process, pending) in self.pending.iter_mut().filter(|(_, pending)| !pending.mapped) {
            let window =
                self.snapshot.windows.iter().filter(|window| Some(window.address) != pending.group).find(
                    |window| u32::try_from(window.pid).is_ok_and(|child| spawn::descends(child, *process)),
                );
            let Some(window) = window else { continue };
            pending.mapped = true;
            let Some(task) = self.catalogue.task(&pending.task) else { continue };
            let workspace = task.workspace();
            if window.workspace.name != workspace {
                moves.push(Dispatch::MoveToWorkspace { window: window.address, workspace });
            } else if matches!(pending.place, Place::Beside | Place::Below) && window.grouped.len() > 1 {
                // Hyprland adds every new window to a focused group. A split belongs beside it.
                let direction =
                    if pending.place == Place::Beside { Direction::Right } else { Direction::Down };
                moves.push(Dispatch::OutOfGroup { window: window.address, direction });
            }
        }
        if !moves.is_empty() {
            self.commands.run(moves);
        }
    }

    pub fn step_tab(&mut self, step: isize) {
        let Some(window) = self.active_window() else { return };
        let count = window.grouped.len();
        let Some(index) = window.grouped.iter().position(|address| *address == window.address) else {
            return;
        };
        let next = (index as isize + step).rem_euclid(count as isize) as usize;
        self.commands.run(vec![Dispatch::SelectTab { window: window.address, index: next + 1 }]);
    }

    pub fn log_out(&self) {
        self.commands.run(vec![Dispatch::Exit]);
    }

    /// Style the window frames to match the theme.
    pub fn style(&self, code: String) {
        let hyprland = self.hyprland.clone();
        glib::spawn_future_local(async move {
            if let Err(error) = hyprland.eval(&code).await {
                tracing::warn!(%error, "cannot style the window frames");
            }
        });
    }

    pub fn keyboards(&self) -> &[atowm_hypr::Keyboard] {
        &self.snapshot.keyboards
    }

    pub fn select_layout(&self, index: usize) {
        let (hyprland, sender) = (self.hyprland.clone(), self.shell.sender.clone());
        glib::spawn_future_local(async move {
            if let Err(error) = hyprland.select_layout(index).await {
                sender.emit(Msg::Problem(tr!("Cannot change the keyboard layout"), error.to_string()));
            }
        });
    }

    // Controllers.

    pub fn request(&mut self, request: Request, reply: Reply) {
        let task = match self.control.authorize(&request) {
            Ok(task) => task,
            Err(error) => return reply.send(Err(error)),
        };
        if let Operation::Window(address, action) = request.operation {
            return self.window_action(&task, address, action, reply);
        }
        reply.send(self.operate(&task, request));
    }

    fn operate(&mut self, id: &str, request: Request) -> Result<Value> {
        let task = self.catalogue.task(id).cloned().context("This workspace has closed")?;
        match request.operation {
            Operation::Lock => self.control.lock(id, &request.token),
            Operation::Unlock => {
                if self.control.unlock(id, &request.token) {
                    self.stopped(id);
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
                self.remember(&task, command, cwd, title, remote)?;
            }
            Operation::Windows => return Ok(self.list(&task)),
            Operation::Tab(command) => return self.open_for(&task, &command, Place::Tab),
            Operation::Split(axis, command) => {
                let place = if axis == Axis::Horizontal { Place::Beside } else { Place::Below };
                return self.open_for(&task, &command, place);
            }
            Operation::Window(..) => unreachable!("handled with its own reply"),
        }
        Ok(Value::Null)
    }

    fn open_for(&mut self, task: &Task, command: &[String], place: Place) -> Result<Value> {
        ensure!(
            self.current().is_some_and(|current| current.id == task.id),
            "Focus this workspace before opening native windows"
        );
        Ok(self.spawn(task, command, place)?.into())
    }

    fn list(&self, task: &Task) -> Value {
        let workspace = task.workspace();
        let (floating, tiled): (Vec<_>, Vec<_>) =
            self.snapshot.on(&workspace).partition(|window| window.floating);
        let node = |window: &Window| {
            json!({
                "id": window.address,
                "app_id": window.class,
                "name": window.title,
                "pid": window.pid,
                "focused": window.focus_order == 0,
                "floating": window.floating,
                "visible": !window.hidden,
                "rect": {
                    "x": window.at[0], "y": window.at[1],
                    "width": window.size[0], "height": window.size[1],
                },
                "tabs": window.grouped,
            })
        };
        let nodes = |windows: Vec<&Window>| windows.into_iter().map(node).collect::<Value>();
        json!({
            "type": "workspace",
            "name": workspace,
            "nodes": nodes(tiled),
            "floating_nodes": nodes(floating),
        })
    }

    fn window_action(&mut self, id: &str, address: u64, action: WindowAction, reply: Reply) {
        // Focus and placement can change between the check and the command, but not the address.
        let owned = self.catalogue.task(id).is_some_and(|task| {
            self.snapshot.window(address).is_some_and(|window| window.workspace.name == task.workspace())
        });
        if !owned {
            return reply.send(Err(anyhow::anyhow!("This window is not in the workspace")));
        }
        let command = match action {
            WindowAction::Focus => Dispatch::FocusWindow(address),
            WindowAction::Kill => Dispatch::CloseWindow(address),
            WindowAction::Fullscreen => Dispatch::ToggleFullscreen(address),
            WindowAction::Float => Dispatch::ToggleFloating(address),
        };
        self.commands.reply(vec![command], Some(reply));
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
        self.catalogue.remember(launch)
    }
}
