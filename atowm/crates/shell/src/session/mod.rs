//! Workspaces and windows: what is open, what has focus and what a shortcut does to it.

mod closing;
mod launch;
mod placement;
mod presets;
mod remote;
mod requests;

use crate::{
    action::Prepared,
    app::Msg,
    apps::App,
    control::{Control, Scopes},
    git::Branches,
    shell::Shell,
};
use anyhow::{Context, Result};
use atowm_core::{
    model::{Action, Catalogue, Launch, Section, Task},
    settings::PresetWindow,
    target::Target,
};
use atowm_hypr::{Dispatch, Hyprland, Node, Snapshot, Workspace, WorkspaceRef};
use atowm_i18n::tr;
use atowm_services::notifications::{Lifetime, Notice, Origin, Urgency};
use futures_channel::{mpsc, oneshot};
use futures_util::{FutureExt, StreamExt, future::LocalBoxFuture};
use gtk::glib;
use std::{
    collections::{HashMap, VecDeque},
    path::Path,
    rc::Rc,
};

pub use closing::Step;
pub use placement::Channel;
pub use presets::local_command;
pub use remote::remote_title;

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
    /// What an entry's `output` refers to.
    pub number: usize,
    pub name: String,
    pub focused: bool,
    pub fullscreen: bool,
    /// The server of the workspace on this monitor.
    pub remote: Option<Target>,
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

/// What a new workspace opens with.
#[derive(Debug)]
pub enum Start {
    /// The command that the workspace was saved with.
    Command,
    Preset(Vec<PresetWindow>),
}

/// Commands run one at a time, in the order they were asked for.
struct Commands {
    queue: mpsc::UnboundedSender<LocalBoxFuture<'static, ()>>,
    hyprland: Hyprland,
    shell: Shell,
}

impl Commands {
    fn start(hyprland: Hyprland, shell: Shell) -> Self {
        let (queue, mut work) = mpsc::unbounded::<LocalBoxFuture<'static, ()>>();
        glib::spawn_future_local(async move {
            while let Some(work) = work.next().await {
                work.await;
            }
        });
        Self { queue, hyprland, shell }
    }

    fn push(&self, work: impl Future<Output = ()> + 'static) {
        self.queue.unbounded_send(work.boxed_local()).expect("the queue lives as long as the shell");
    }

    /// `title` says what failed.
    fn run(&self, title: String, batch: Vec<Dispatch>) {
        let (hyprland, shell) = (self.hyprland.clone(), self.shell.clone());
        self.push(async move {
            if let Err(error) = hyprland.dispatch(&batch).await {
                shell.report(title, &error);
            }
        });
    }

    /// Correct what the compositor shows. It can change in the meantime, and the next look tries
    /// again, so there is nothing to tell the user.
    fn settle(&self, command: Dispatch) {
        let hyprland = self.hyprland.clone();
        self.push(async move {
            if let Err(error) = hyprland.dispatch(&[command]).await {
                tracing::warn!(%error, "cannot update a workspace");
            }
        });
    }

    /// Ask the layout plugin for a change. `title` says what failed.
    fn change(&self, title: String, words: String) {
        let answer = self.layout(words);
        let shell = self.shell.clone();
        glib::spawn_future_local(async move {
            if let Err(error) = answer.await {
                shell.report(title, &error);
            }
        });
    }

    /// Ask the layout plugin. The request goes out even if nobody waits for the answer.
    fn layout(&self, words: String) -> impl Future<Output = Result<String>> + 'static {
        let (sender, answer) = oneshot::channel();
        let hyprland = self.hyprland.clone();
        self.push(async move {
            let _ = sender.send(hyprland.layout(&words).await);
        });
        async move { answer.await.context("The desktop is shutting down")? }
    }

    /// For requests about windows that may have gone in the meantime.
    fn quietly(&self, words: String) {
        let answer = self.layout(words);
        glib::spawn_future_local(async move {
            if let Err(error) = answer.await {
                tracing::debug!(%error, "the layout plugin refused");
            }
        });
    }

    fn forget(&self, launch: u64) {
        self.quietly(format!("forget {launch}"));
    }
}

pub struct Session {
    pub catalogue: Catalogue,
    shell: Shell,
    hyprland: Hyprland,
    commands: Commands,
    control: Control,
    scopes: Scopes,
    branches: Branches,
    snapshot: Snapshot,
    /// Monitors keep their colour for the whole session, in the order they first appeared.
    outputs: Vec<String>,
    /// Visited workspaces, most recent first.
    recent: Vec<String>,
    closing: HashMap<String, closing::Closing>,
    /// Steps of cooperative closes that wait for the current windows.
    steps: VecDeque<Step>,
    launches: HashMap<u64, launch::Launch>,
    presets: HashMap<u64, presets::Preset>,
    ids: u64,
    reading: bool,
    dirty: bool,
    /// Shortcuts that wait for the state of an earlier change.
    waiting: VecDeque<Shortcut>,
}

struct Shortcut {
    action: String,
    /// It acts on what the compositor shows, not on the shell alone.
    needs_state: bool,
}

impl Session {
    pub fn start(shell: Shell, hyprland: Hyprland, catalogue: Catalogue, control: Control) -> Self {
        let changed = shell.clone();
        control.serve(shell.sender.clone());
        Self {
            catalogue,
            scopes: Scopes::new(control.directory()),
            control,
            commands: Commands::start(hyprland.clone(), shell.clone()),
            branches: Branches::new(move || changed.send(Msg::Refresh)),
            shell,
            hyprland,
            snapshot: Snapshot::default(),
            outputs: Vec::new(),
            recent: Vec::new(),
            closing: HashMap::new(),
            steps: VecDeque::new(),
            launches: HashMap::new(),
            presets: HashMap::new(),
            ids: 0,
            reading: false,
            dirty: false,
            waiting: VecDeque::new(),
        }
    }

    fn next_id(&mut self) -> u64 {
        self.ids += 1;
        self.ids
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

    /// Hold a shortcut until the shell has seen the change before it, or while others wait.
    pub fn wait(&mut self, action: &str, needs_state: bool) -> bool {
        let wait = !self.waiting.is_empty() || (needs_state && self.reading);
        if wait {
            self.waiting.push_back(Shortcut { action: action.to_owned(), needs_state });
        }
        wait
    }

    /// Returns the shortcuts that can run now.
    pub fn received(&mut self, result: Result<Snapshot>) -> Vec<String> {
        self.reading = false;
        let failure = result.map(|snapshot| self.apply(snapshot)).err();
        if let Some(error) = &failure {
            tracing::warn!(error = %format!("{error:#}"), "cannot read the compositor's state");
        }
        if std::mem::take(&mut self.dirty) {
            self.read();
            return Vec::new();
        }
        if let Some(error) = failure {
            // Never act on a workspace or a window that may have changed.
            self.waiting.retain(|shortcut| !shortcut.needs_state);
            self.refuse_steps(&error);
        } else {
            self.closing_changed();
            self.take_steps();
        }
        self.waiting.drain(..).map(|shortcut| shortcut.action).collect()
    }

    fn apply(&mut self, mut snapshot: Snapshot) {
        self.name_workspaces(&mut snapshot);
        for monitor in &snapshot.monitors {
            if !self.outputs.contains(&monitor.name) {
                self.outputs.push(monitor.name.clone());
            }
        }
        let monitors = |snapshot: &Snapshot| -> Vec<_> {
            snapshot.monitors.iter().map(|monitor| monitor.name.clone()).collect()
        };
        let moved = monitors(&self.snapshot) != monitors(&snapshot);
        self.snapshot = snapshot;
        self.visit();
        if let Some(name) = self.current().map(Task::workspace)
            && (moved || self.snapshot.monitors.iter().any(|it| it.active_workspace.name != name))
            && let Some(words) = self.spread(&name)
        {
            self.commands.quietly(words);
        }
        self.find_new_windows();
        self.publish();
    }

    /// Every workspace belongs to one in the catalogue, also those that the compositor made.
    fn name_workspaces(&mut self, snapshot: &mut Snapshot) {
        let known = |name: &str| self.catalogue.by_workspace(name).is_some();
        let mut shown = snapshot.monitors.iter().any(|monitor| known(&monitor.active_workspace.name));
        let strange =
            |workspace: &&Workspace| !workspace.name.starts_with("special") && !known(&workspace.name);
        let strangers: Vec<_> = snapshot.workspaces.iter().filter(strange).cloned().collect();
        for Workspace { id, name: made, .. } in strangers {
            // A new monitor gets a part of the workspace on the others, and none of its own.
            if self.shell.settings.extend_workspaces && shown {
                continue;
            }
            // The last look may have named it already, and the compositor is about to.
            let before = self.snapshot.workspaces.iter().find(|workspace| workspace.id == id);
            let before = before.map(|workspace| workspace.name.clone());
            let before = before.filter(|name| self.catalogue.by_workspace(name).is_some());
            let Some(name) = before.or_else(|| self.adopt(snapshot)) else { continue };
            shown = true;
            snapshot.rename(id, &name);
            self.commands
                .settle(Dispatch::RenameWorkspace { workspace: WorkspaceRef { id, name: made }, name });
        }
    }

    /// Give a workspace that the compositor made to a waiting Home workspace, or to a new one.
    fn adopt(&mut self, snapshot: &Snapshot) -> Option<String> {
        let taken = |name: &str| self.snapshot.has_workspace(name) || snapshot.has_workspace(name);
        let waiting = self
            .catalogue
            .tasks()
            .iter()
            .find(|task| task.is_home() && self.available(task) && !taken(&task.workspace()));
        if let Some(task) = waiting {
            return Some(task.workspace());
        }
        let task = match self.catalogue.new_home(&tr!("Home")) {
            Ok(task) => task,
            Err(error) => {
                self.shell.report(tr!("Cannot create a workspace"), &error);
                return None;
            }
        };
        let name = task.workspace();
        if let Err(error) = self.catalogue.adopt(task) {
            self.shell.report(tr!("Cannot save workspaces"), &error);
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
        let outputs: Vec<Output> = self
            .snapshot
            .monitors
            .iter()
            .map(|monitor| Output {
                number: self.outputs.iter().position(|output| *output == monitor.name).unwrap_or(usize::MAX),
                name: monitor.name.clone(),
                focused: monitor.focused,
                fullscreen: self.snapshot.covered(monitor),
                remote: self.catalogue.by_workspace(&monitor.active_workspace.name).and_then(Task::remote),
            })
            .collect();
        self.shell.remotes.sync(outputs.iter().filter_map(|output| output.remote.as_ref()));
        self.shell.view.set(View { entries, outputs, layout: self.layout() });
        self.shell.focused_app.set(self.focused_app());
        self.shell.remembered.set(Rc::clone(self.catalogue.remembered()));
    }

    /// Nothing if the workspace is empty, although some window had the focus last.
    fn focused_app(&self) -> String {
        let monitor = self.snapshot.monitors.iter().find(|monitor| monitor.focused);
        let windows =
            monitor.into_iter().flat_map(|monitor| self.snapshot.on(&monitor.active_workspace.name));
        let mut focused = windows.filter(|window| window.focus_order == 0);
        focused.next().map(|window| window.class.clone()).unwrap_or_default()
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

    /// The tiled window that had focus last.
    fn active_tile(&self, workspace: &str) -> Option<u64> {
        let tiles = self.snapshot.on(workspace).filter(|window| !window.floating);
        tiles.min_by_key(|window| window.focus_order).map(|window| window.id)
    }

    fn available(&self, task: &Task) -> bool {
        !task.snoozed && !self.closing.contains_key(&task.id)
    }

    // Workspaces.

    pub fn open(&mut self, id: &str) {
        let Some(task) = self.catalogue.task(id) else { return };
        let (title, name) = (tr!("Cannot open the workspace"), task.workspace());
        match self.spread(&name) {
            Some(words) => self.commands.change(title, words),
            // One on another monitor stays there, and any other comes to the user.
            None if self.snapshot.monitors.iter().any(|monitor| monitor.active_workspace.name == name) => {
                self.commands.run(title, vec![Dispatch::Workspace(name)]);
            }
            None => self.commands.run(title, vec![Dispatch::BringWorkspace(name)]),
        }
        if task.snoozed {
            self.change(id, Action::Wake);
        }
        self.read();
    }

    /// The request to show a workspace on every monitor, if the user wants that. The one that came
    /// first has the workspace itself, and keeps it when others come and go.
    fn spread(&self, workspace: &str) -> Option<String> {
        if !self.shell.settings.extend_workspaces {
            return None;
        }
        let connected = |name: &&String| self.snapshot.monitors.iter().any(|it| it.name == **name);
        let first = self.outputs.iter().find(connected)?;
        Some(format!("spread {workspace} {first}"))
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

    /// Open a Home workspace with this preset, or with the user's default one.
    pub fn new_home(&mut self, preset: Option<&str>) {
        let settings = &self.shell.settings;
        if let Some(name) = preset.filter(|name| settings.preset_names().all(|other| other != *name)) {
            let title = tr!("Cannot create a workspace");
            return self
                .shell
                .send(Msg::Problem(title, tr!("There is no preset named {name}.", name = name)));
        }
        let windows = settings.preset(preset.or(settings.default_preset(false)), false);
        self.home(windows);
    }

    pub fn home(&mut self, preset: Vec<PresetWindow>) {
        let result =
            self.catalogue.new_home(&tr!("Home")).and_then(|task| self.add(task, Start::Preset(preset)));
        if let Err(error) = result {
            self.shell.report(tr!("Cannot create a workspace"), &error);
        }
    }

    /// Save a workspace and go to it.
    pub fn add(&mut self, mut task: Task, start: Start) -> Result<()> {
        if let Start::Preset(entries) = &start
            && let Some(first) = entries.first().filter(|_| task.remote().is_none())
        {
            // The history restores the first window.
            task.command = local_command(first)?;
        }
        self.catalogue.add(task.clone())?;
        self.open(&task.id);
        match start {
            Start::Command => self.launch(launch::Job::new(&task.id, task.command.clone())),
            Start::Preset(entries) => self.start_preset(&task, entries),
        }
        self.publish();
        Ok(())
    }

    /// Open a Codex chat in a workspace of its own, while the user stays in this one.
    pub fn start_action(&mut self, prepared: Prepared) -> Result<()> {
        let task = &prepared.task;
        // A server's terminal cannot save its own command before the connection stands.
        let entry = task.remote().map(|_| Launch::from_task(task));
        self.catalogue.add_from(task.clone(), prepared.project, entry)?;
        let action = task.remote().is_none();
        self.launch(launch::Job { action, ..launch::Job::new(&task.id, prepared.command) });
        self.publish();
        Ok(())
    }

    pub fn restore(&mut self, launch: &Launch) {
        if let Err(error) = launch.recreate().and_then(|task| self.add(task, Start::Command)) {
            self.shell.report(tr!("Cannot restore the workspace"), &error);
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
            self.shell.report(tr!("Cannot update the workspace"), &error);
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
            None => self.home(Vec::new()),
        }
    }

    // The compositor.

    /// The windows on the focused monitor and how they are arranged.
    pub fn tree(&self) -> Option<impl Future<Output = Result<Node>> + 'static> {
        let answer = self.commands.layout(format!("tree {}", self.current()?.workspace()));
        Some(async move { Node::parse(&answer.await?) })
    }

    /// Focus a window of the current workspace, if it is still there.
    pub fn focus_window(&self, window: u64) {
        if let Some(task) = self.current() {
            self.commands.quietly(format!("window {} {window} focus", task.workspace()));
        }
    }

    /// The process of a window, by the address in Hyprland's events.
    pub fn process(&self, address: u64) -> Option<u32> {
        let window = self.snapshot.windows.iter().find(|window| window.address == address)?;
        window.pid.try_into().ok()
    }

    pub fn raise(&self, address: u64) {
        self.commands.run(tr!("Cannot show the window"), vec![Dispatch::FocusWindow(address)]);
    }

    /// Go to the window of an application that had the focus last, or open one here.
    pub fn open_app(&mut self, app: &App) {
        let windows = self.snapshot.windows.iter().filter(|window| app.has_window(&window.class));
        if let Some(window) = windows.min_by_key(|window| window.focus_order) {
            let (address, workspace) = (window.address, window.workspace.name.clone());
            let snoozed = self.catalogue.by_workspace(&workspace).filter(|task| task.snoozed);
            if let Some(id) = snoozed.map(|task| task.id.clone()) {
                self.change(&id, Action::Wake);
            }
            return self.raise(address);
        }
        let task = self.current().map(|task| task.id.clone());
        if let (Some(task), Some(command)) = (task, app.command.clone()) {
            self.launch_app(&task, command, app.folder.clone());
        }
    }

    /// The same as the shortcut that the compositor runs itself.
    pub fn step_tab(&self, forward: bool) {
        let step = if forward { "next" } else { "previous" };
        self.run_layout(format!("hl.plugin.atowm.run(\"tab {step}\")"));
    }

    pub fn log_out(&self) {
        self.commands.run(tr!("Cannot log out"), vec![Dispatch::Exit]);
    }

    /// Style the window frames and the remote windows' viewer to match the theme.
    pub fn style(&self, frames: String, viewer: &str) {
        self.run_layout(frames);
        // Open viewers read it again. Replacing it as a whole never shows them a part of it.
        if let Err(error) = glib::file_set_contents(self.control.viewer_style(), viewer.as_bytes()) {
            tracing::warn!(%error, "cannot style remote windows");
        }
    }

    fn run_layout(&self, code: String) {
        let hyprland = self.hyprland.clone();
        glib::spawn_future_local(async move {
            if let Err(error) = hyprland.eval(&code).await {
                tracing::warn!(%error, "the layout plugin refused");
            }
        });
    }

    pub fn keyboards(&self) -> &[atowm_hypr::Keyboard] {
        &self.snapshot.keyboards
    }

    pub fn select_layout(&self, index: usize) {
        let (hyprland, shell) = (self.hyprland.clone(), self.shell.clone());
        glib::spawn_future_local(async move {
            if let Err(error) = hyprland.select_layout(index).await {
                shell.report(tr!("Cannot change the keyboard layout"), &error);
            }
        });
    }
}
