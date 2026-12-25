//! The root component. It owns the session and every surface, and routes messages between them.

use crate::{
    action::Prepared,
    apps,
    control::{Control, Reply},
    environment::Environment,
    session::{Channel, Session, Start},
    shell::{Shell, TrayMenu},
    ui::{
        desktop::{
            backdrop::Backdrops,
            bar::Bar,
            guide::{Goal, Guide},
            previews::Previews,
            sidebar::{self, Sidebar},
            skydive::{self, PromptKey},
            targets::{Kind, Targets},
            tray,
        },
        dialogs::{
            clipboard, composer, controls, create, help, history, inbox, keyboard, launcher, power,
            prompt::Prompts, recover, session_menu, switcher,
        },
        kit::{activation_token, confirm},
    },
};
use adw::prelude::*;
use anyhow::Result;
use atowm_core::{
    model::{Action, Catalogue, Launch, Task},
    protocol::{Request, Side},
    settings::{ColorScheme, Settings},
    target::RemoteSession,
};
use atowm_hypr::{Event, Hyprland, Listener, Node, Snapshot};
use atowm_i18n::tr;
use atowm_services::{
    Reading, Subscription,
    audio::Direction as Sound,
    codex::Access,
    events::{self, Events},
    logind::PowerAction,
    notifications::{Notice, Origin, Reason},
};
use atowm_theme::{Scheme, Theme};
use futures_channel::oneshot;
use gtk::{gdk, gio, glib};
use relm4::{Component, ComponentController, ComponentParts, ComponentSender, Controller, SimpleComponent};
use std::{collections::HashMap, rc::Rc};

pub struct Init {
    pub environment: Environment,
    pub settings: Settings,
    pub hyprland: Hyprland,
    pub theme: Theme,
    pub catalogue: Catalogue,
    pub control: Control,
    /// Something to tell the user once the desktop is up.
    pub problem: Option<String>,
}

#[derive(Debug)]
pub enum Msg {
    Compositor(Event),
    Snapshot(Result<Snapshot>),
    /// The windows that the guide asked about, and where they are.
    Windows(u32, Kind, Result<Node>),
    /// Something outside the compositor changed what a workspace shows.
    Refresh,
    /// The colour scheme or accent changed.
    Style,
    /// The user changed their wallpaper file.
    Wallpaper,
    /// Skydive's provider came, went or wants another shortcut for its prompt.
    PromptKey,
    /// A key, or a button that does the same thing.
    Shortcut(String),
    /// Open a dialog on this monitor instead of the focused one.
    ShortcutOn(String, gdk::Monitor),
    Control(Request, Reply),
    /// The process of launch `0` ended.
    Exited(u64),
    GiveUpClosing(String),
    /// The layout plugin knows about launch `0`.
    Prepared(u64, Result<Option<Channel>>),
    /// It decided where the launch's window goes: the window and its process.
    Placed(u64, Result<(u64, u32)>),
    /// The last window of a launch with its own display closed.
    Released(u64),
    /// Which windows of a workspace heard that they should close, for the close with this number.
    Asked(String, u64, Vec<(u64, Result<()>)>, Reply),
    CloseTimeout(String, u64),
    Problem(String, String),
    Open(String),
    Edit(String, Action),
    ConfirmClose(String),
    /// Ask this before anything else.
    Confirm(adw::AlertDialog),
    Close(String),
    Create(Box<Task>, Start),
    /// Take Action's chat has its request. The workspace opens in the background.
    Action(Box<Prepared>, oneshot::Sender<Result<()>>),
    /// Codex's sign-in changed while something waits for it, or it is ready.
    CodexChanged,
    Restore(Box<Launch>),
    /// Drop the entry that came from this workspace from the history.
    ForgetLaunch(String),
    /// Stop offering a folder or address.
    ForgetProject(String),
    /// Open an application in a workspace, perhaps in a folder of its own.
    Launch {
        task: String,
        command: Vec<String>,
        folder: Option<String>,
    },
    /// Start an application of the workspace's server: its desktop entry and its name.
    LaunchRemote {
        task: String,
        desktop: String,
        name: String,
    },
    Recover(Box<RemoteSession>),
    Power(PowerAction),
    LogOut,
    Layout(usize),
    /// The user chose an action of a notification, or the notification itself.
    Notice(u32, Option<String>),
    OpenApp(Rc<apps::App>),
    /// Open a web address.
    Browse(String),
    Dismiss,
    PromptClosed(u32),
    /// The menu of the tray opened or closed.
    TrayMenu,
    Monitors,
}

/// The action of the notification about Codex's sign-in.
const RECHECK: &str = "recheck-codex";

pub struct App {
    shell: Shell,
    session: Session,
    prompts: Prompts,
    previews: Previews,
    guide: Guide,
    sidebar: Controller<Sidebar>,
    bars: HashMap<gdk::Monitor, Controller<Bar>>,
    backdrops: Backdrops,
    monitors: gio::ListModel,
    prompt_key: PromptKey,
    _listener: Listener,
    _subscriptions: Vec<Subscription>,
    _events: Option<Events>,
    /// The notification about Codex's sign-in. Zero before the first one.
    codex_notice: u32,
}

impl SimpleComponent for App {
    type Init = Init;
    type Input = Msg;
    type Output = ();
    type Root = adw::ApplicationWindow;
    type Widgets = ();

    fn init_root() -> Self::Root {
        adw::ApplicationWindow::builder().title("atowm").build()
    }

    fn init(init: Init, root: Self::Root, sender: ComponentSender<Self>) -> ComponentParts<Self> {
        let display = gtk::prelude::WidgetExt::display(&root);
        let preference = match init.settings.appearance.color_scheme {
            ColorScheme::System => None,
            ColorScheme::Light => Some(Scheme::Light),
            ColorScheme::Dark => Some(Scheme::Dark),
        };
        init.theme.install(&display, preference);
        let input = sender.input_sender().clone();
        let shell = Shell::new(init.environment, init.settings, init.theme, input.clone());

        let session = Session::start(shell.clone(), init.hyprland.clone(), init.catalogue, init.control);
        let style = adw::StyleManager::for_display(&display);
        for property in ["dark", "accent-color"] {
            let input = input.clone();
            style.connect_notify_local(Some(property), move |_, _| {
                input.emit(Msg::Style);
            });
        }

        let monitors = display.monitors();
        let changed = input.clone();
        monitors.connect_items_changed(move |_, _, _, _| changed.emit(Msg::Monitors));
        let collapsed = session.catalogue.preference("collapsed", false);
        let sidebar = Sidebar::builder().launch((shell.clone(), collapsed)).detach();
        let events = input.clone();
        let failed = input.clone();
        shell.notifications.serve(move || {
            failed.emit(Msg::Problem(
                tr!("Notifications are unavailable"),
                tr!("Another program shows them. Stop it, then log in again."),
            ));
        });
        if shell.settings.top_bar.tray.enable {
            let sender = input.clone();
            shell.tray.serve(move |complaint| {
                let title = tr!("{name} did not respond", name = complaint.application);
                sender.emit(Msg::Problem(title, complaint.reason));
            });
        }
        if skydive::enabled(&shell) {
            shell.waterfall.follow();
        }
        let events_path = events::path(&shell.environment.runtime, &display.name());
        let served = Events::serve(
            events_path,
            events::Sources {
                battery: shell.battery.clone(),
                camera: shell.camera.live.clone(),
                link: shell.network.link.clone(),
                notifications: shell.notifications.clone(),
                screen: shell.screencast.live.clone(),
                sound: shell.sound.state.clone(),
                waterfall: shell.waterfall.status.clone(),
            },
        );
        let served = served.inspect_err(|error| tracing::warn!(%error, "cannot serve desktop events")).ok();
        let model = Self {
            _events: served,
            prompt_key: PromptKey::new(init.hyprland.clone()),
            _subscriptions: subscriptions(&shell),
            codex_notice: 0,
            prompts: Prompts::new(root, &shell),
            previews: Previews::new(&shell),
            guide: Guide::new(&shell),
            _listener: init.hyprland.listen(move |event| events.emit(Msg::Compositor(event))),
            sidebar,
            bars: HashMap::new(),
            backdrops: Backdrops::new(&shell),
            monitors,
            session,
            shell,
        };
        input.emit(Msg::Monitors);
        if let Some(problem) = init.problem {
            input.emit(Msg::Problem(tr!("Using the default theme"), problem));
        }
        model.style();
        ComponentParts { model, widgets: () }
    }

    fn update(&mut self, message: Msg, _sender: ComponentSender<Self>) {
        match message {
            Msg::Compositor(event) => self.compositor(event),
            Msg::Snapshot(result) => {
                for action in self.session.received(result) {
                    self.press(&action);
                }
                self.sidebar.emit(sidebar::Input::Monitor(self.shell.focused_monitor()));
            }
            Msg::Windows(serial, kind, tree) => self.number_windows(serial, kind, tree),
            Msg::Refresh => self.session.publish(),
            Msg::Wallpaper => {
                self.backdrops.reload();
                self.backdrops.sync(&self.present());
            }
            Msg::Style => self.style(),
            Msg::PromptKey => self.prompt_key.sync(&self.shell),
            Msg::Shortcut(action) => self.press(&action),
            Msg::ShortcutOn(action, monitor) => self.shortcut(&action, Some(monitor)),
            Msg::Control(request, reply) => self.session.request(request, reply),
            Msg::Exited(id) => self.session.exited(id),
            Msg::GiveUpClosing(id) => self.session.give_up_closing(&id),
            Msg::Problem(title, detail) => {
                tracing::info!(title, detail, "reported a problem");
                self.shell.notifications.post(Notice::new(Origin::Shell, title, detail));
            }
            Msg::Open(id) => self.session.open(&id),
            Msg::Edit(id, action) => self.session.change(&id, action),
            Msg::ConfirmClose(id) => self.confirm_close(&id),
            Msg::Confirm(question) => self.show("question", None, question.upcast()),
            Msg::Close(id) => {
                if let Err(error) = self.session.close(&id) {
                    self.shell.report(tr!("Cannot close the workspace"), &error);
                }
            }
            Msg::Prepared(id, result) => self.session.prepared(id, result),
            Msg::Placed(id, result) => self.session.placed(id, result),
            Msg::Released(id) => self.session.released(id),
            Msg::Asked(id, job, results, reply) => self.session.asked(&id, job, results, reply),
            Msg::CloseTimeout(id, waiter) => self.session.close_timed_out(&id, waiter),
            Msg::Create(task, start) => {
                if let Err(error) = self.session.add(*task, start) {
                    self.shell.report(tr!("Cannot create a workspace"), &error);
                }
            }
            Msg::Action(prepared, reply) => drop(reply.send(self.session.start_action(*prepared))),
            Msg::CodexChanged => match self.shell.codex.as_ref().map(|codex| codex.access.get()) {
                Some(Access::Ready) => {
                    self.shell.notifications.remove(self.codex_notice, Reason::Withdrawn);
                }
                Some(access @ (Access::SignedOut { .. } | Access::Failed(_))) => self.codex_problem(&access),
                Some(Access::Checking) | None => {}
            },
            Msg::Restore(launch) => self.session.restore(&launch),
            Msg::ForgetLaunch(origin) => {
                let result = self.session.catalogue.forget_launch(&origin);
                self.forgot(tr!("Cannot remove the entry"), result);
            }
            Msg::ForgetProject(project) => {
                let result = self.session.catalogue.forget_project(&project);
                self.forgot(tr!("Cannot remove the project"), result);
            }
            Msg::Launch { task, command, folder } => self.session.launch_app(&task, command, folder),
            Msg::LaunchRemote { task, desktop, name } => {
                self.session.launch_remote(&task, &desktop, &name);
            }
            Msg::Recover(window) => self.session.recover(*window),
            Msg::Power(action) => self.power(action),
            Msg::LogOut => self.session.log_out(),
            Msg::Layout(index) => self.session.select_layout(index),
            Msg::Notice(id, action) => self.open_notice(id, action),
            Msg::OpenApp(app) => self.session.open_app(&app),
            Msg::Browse(address) => self.browse(&address),
            Msg::Dismiss => self.dismiss(),
            Msg::PromptClosed(serial) => {
                if self.prompts.closed(serial) {
                    self.cover();
                }
            }
            Msg::TrayMenu => self.cover(),
            Msg::Monitors => self.sync_monitors(),
        }
    }

    fn shutdown(&mut self, _widgets: &mut Self::Widgets, _output: relm4::Sender<()>) {
        self.prompts.dismiss();
    }
}

/// What happens in the services without anyone asking for it.
fn subscriptions(shell: &Shell) -> Vec<Subscription> {
    let sender = |shell: &Shell| shell.sender.clone();
    let (screencast, sound, brightness) = (shell.screencast.clone(), sender(shell), sender(shell));
    let mut subscriptions = vec![
        shell.camera.screen.subscribe(move |on| screencast.share(*on)),
        shell.sound.refusals.subscribe(move |reason| {
            sound.emit(Msg::Problem(tr!("Cannot change the sound"), reason.to_owned()));
        }),
        shell.brightness.refusals.subscribe(move |reason| {
            brightness.emit(Msg::Problem(tr!("Cannot change the brightness"), reason.to_owned()));
        }),
    ];
    let covered = sender(shell);
    subscriptions.push(shell.tray_menu.subscribe(move |_| covered.emit(Msg::TrayMenu)));
    if skydive::enabled(shell) {
        let sender = sender(shell);
        subscriptions.push(shell.waterfall.status.subscribe(move |_| sender.emit(Msg::PromptKey)));
    }
    if let Some(codex) = &shell.codex {
        let sender = sender(shell);
        subscriptions.push(codex.access.subscribe(move |access| {
            if *access == Access::Ready {
                sender.emit(Msg::CodexChanged);
            }
        }));
    }
    subscriptions
}

/// These act on the shell alone, so they never wait for the compositor.
fn needs_state(action: &str) -> bool {
    !matches!(
        action,
        "sidebar"
            | "hide-notifications"
            | "microphone"
            | "camera"
            | "super-hold"
            | "super-release"
            | "inbox"
            | "controls"
            | "tray"
            | "clipboard"
    )
}

impl App {
    /// The workspace a shortcut acts on must be the one on screen, and shortcuts keep their order.
    fn press(&mut self, action: &str) {
        if !self.session.wait(action, needs_state(action)) {
            self.shortcut(action, None);
        }
    }

    /// Hyprland and the remote windows' viewer need the colours too.
    fn style(&self) {
        let widget = self.sidebar.widget();
        let theme = &self.shell.theme;
        self.session.style(theme.compositor(&WidgetExt::display(widget)), &theme.viewer(widget));
    }

    fn compositor(&mut self, event: Event) {
        match event {
            Event::Shortcut(action) => return self.shell.send(Msg::Shortcut(action)),
            Event::Screencast(true) => return self.shell.screencast.started(),
            Event::Screencast(false) => return self.shell.screencast.ended(),
            Event::Launched { launch, window } => return self.session.launched(launch, window),
            Event::Connected | Event::ConfigReloaded => {
                self.style();
                if event == Event::Connected {
                    self.shell.screencast.reset();
                }
                if event == Event::ConfigReloaded {
                    self.prompt_key.forget();
                }
                self.prompt_key.sync(&self.shell);
            }
            Event::Disconnected => return,
            Event::Urgent(window) => {
                let process = self.session.process(window);
                if process.is_some_and(|process| self.shell.tray.raises(process)) {
                    self.session.raise(window);
                }
            }
            Event::Changed => {}
        }
        self.session.read();
    }

    fn present(&self) -> Vec<gdk::Monitor> {
        self.monitors.iter::<gdk::Monitor>().flatten().filter(gdk::Monitor::is_valid).collect()
    }

    fn sync_monitors(&mut self) {
        let present = self.present();
        if self.shell.tray_menu.with(|menu| menu.as_ref().is_some_and(|it| !present.contains(&it.monitor))) {
            self.shell.tray_menu.set(None);
        }
        self.backdrops.sync(&present);
        self.bars.retain(|monitor, bar| {
            let keep = present.contains(monitor);
            if !keep {
                bar.widget().destroy();
            }
            keep
        });
        for monitor in present {
            self.bars.entry(monitor).or_insert_with_key(|monitor| {
                Bar::builder().launch((self.shell.clone(), monitor.clone())).detach()
            });
        }
        // Displays that come later just appear.
        self.shell.arriving.set(false);
        let displays: Vec<_> = self
            .bars
            .keys()
            .filter_map(|monitor| {
                let output = monitor.connector()?.to_string();
                let name = monitor.model().filter(|model| !model.is_empty());
                Some((output.clone(), name.map_or(output, String::from)))
            })
            .collect();
        self.shell.brightness.follow(&displays);
        self.session.read();
    }

    fn confirm_close(&mut self, id: &str) {
        let Some(task) = self.session.catalogue.task(id).cloned() else { return };
        if !self.session.can_close(id) {
            let keys: Vec<&str> =
                ["new", "home"].iter().filter_map(|action| self.shell.keys.first(action)).collect();
            let detail = match keys.as_slice() {
                [] => tr!("Create another workspace first."),
                [key] => tr!("Create another workspace first with {key}.", key = key),
                [first, second, ..] => tr!(
                    "Create another workspace first with {first} or {second}.",
                    first = first,
                    second = second
                ),
            };
            return self.shell.send(Msg::Problem(tr!("Cannot close the last workspace"), detail));
        }
        let windows = self.session.windows(id);
        let dialog = confirm::close(&self.shell, &task, windows);
        self.show("close-workspace", None, dialog);
    }

    fn power(&self, action: PowerAction) {
        let shell = self.shell.clone();
        glib::spawn_future_local(async move {
            if let Err(error) = shell.login.run(action).await {
                let title = match action {
                    PowerAction::Suspend => tr!("Cannot suspend"),
                    PowerAction::Restart => tr!("Cannot restart"),
                    PowerAction::PowerOff => tr!("Cannot power off"),
                };
                shell.report(title, &error);
            }
        });
    }

    fn open_notice(&mut self, id: u32, button: Option<String>) {
        let Some(notice) = self.shell.notifications.find(id) else { return };
        if let Origin::Workspace(task) = &notice.origin {
            self.session.open(&task.clone());
        }
        if button.as_deref() == Some(RECHECK)
            && let Some(codex) = &self.shell.codex
        {
            codex.recheck();
        }
        // The inbox shows how a resident notification changes.
        let stays = notice.resident && button.is_some();
        let action = button.or_else(|| notice.default.clone());
        let app = inbox::sender(&self.shell, &notice);
        if let (None, Some(app)) = (&action, &app) {
            self.session.open_app(app);
            self.shell.notifications.visited(&notice);
        }
        let (token, shell) = (activation_token(), self.shell.clone());
        self.shell.notifications.activate(id, action.as_deref(), token.as_deref(), move || {
            app.into_iter().for_each(|app| shell.send(Msg::OpenApp(app)));
        });
        if !stays {
            self.prompts.dismiss();
        }
    }

    fn browse(&mut self, address: &str) {
        let Some(task) = self.session.current().map(|task| task.id.clone()) else { return };
        match apps::browser(address) {
            Ok(command) => self.session.launch_app(&task, command, None),
            Err(error) => self.shell.report(tr!("Cannot open the link"), &error),
        }
        self.prompts.dismiss();
    }

    fn show(&mut self, name: &str, monitor: Option<gdk::Monitor>, dialog: adw::Dialog) {
        self.guide.end();
        self.shell.tray_menu.set(None);
        self.previews.cover(true);
        let monitor = monitor.or_else(|| self.shell.focused_monitor());
        self.prompts.show(name, monitor.as_ref(), dialog);
    }

    fn shortcut(&mut self, action: &str, monitor: Option<gdk::Monitor>) {
        // The same key closes the dialog it opened.
        if self.prompts.dismiss_if(action) {
            return;
        }
        // Super comes up again after it helped to open the menu.
        if !matches!(action, "super-hold" | "super-release") {
            let open = self.shell.tray_menu.get().is_some();
            self.shell.tray_menu.set(None);
            if open && action == "tray" {
                return;
            }
        }
        // A confirmation needs an answer before anything else happens.
        let question = matches!(self.prompts.current(), Some("close-workspace" | "question"));
        if question && action != "hide-notifications" {
            return;
        }
        match action {
            "super-hold" | "workspaces" => {
                if !self.busy() {
                    self.guide.start();
                }
                return;
            }
            "panes" => return self.ask_for_windows(Kind::Panes),
            "tabs" => return self.ask_for_windows(Kind::Tabs),
            "super-release" => {
                let goal = self.guide.release();
                return self.go(goal);
            }
            "guide-accept" => {
                let goal = self.guide.accept();
                return self.go(goal);
            }
            // The plain arrows and Enter have other meanings with Super down.
            "terminal" if self.guide.shows_windows() => return self.shortcut("guide-accept", None),
            "previous-tab" if self.guide.shows_windows() => return self.guide.step(-1),
            "next-tab" if self.guide.shows_windows() => return self.guide.step(1),
            "workspace-previous" | "guide-previous" => return self.guide.step(-1),
            "workspace-next" | "guide-next" => return self.guide.step(1),
            "0" => return self.guide.next_page(),
            "hide-notifications" if self.guide.active() => {
                self.guide.end();
                return self.go(None);
            }
            // The dialog below them stays.
            "hide-notifications" if self.previews.hide_above() => return,
            _ => {}
        }
        if let Some(number) = action.parse::<usize>().ok().filter(|number| (1..=9).contains(number)) {
            let goal = self.guide.pick(number);
            if goal.is_some() {
                self.prompts.dismiss();
            }
            return self.go(goal);
        }
        self.guide.end();
        if let Some(dialog) = self.dialog(action) {
            if let Some(dialog) = dialog {
                self.show(action, monitor, dialog);
            }
            return;
        }
        self.prompts.dismiss();
        match action {
            "home" => self.session.new_home(None),
            "empty-home" => self.session.home(Vec::new()),
            "back" => self.session.open_previous(),
            "close-workspace" => {
                if let Some(id) = self.session.current().map(|task| task.id.clone()) {
                    self.confirm_close(&id);
                }
            }
            "terminal" => self.session.open_terminal(None),
            "tab" => self.session.open_terminal(Some(Side::Tab)),
            "horizontal" => self.session.open_terminal(Some(Side::Right)),
            "previous-tab" => self.session.step_tab(false),
            "next-tab" => self.session.step_tab(true),
            "vertical" => self.session.open_terminal(Some(Side::Below)),
            "sidebar" => self.toggle_sidebar(),
            "tray" => self.open_tray(monitor),
            "hide-notifications" => self.previews.hide(),
            "microphone" => self.toggle_microphone(),
            "camera" => self.toggle_camera(),
            other => match other.strip_prefix("new ") {
                Some(preset) => self.session.new_home(Some(preset)),
                None => tracing::warn!(action = other, "unknown shortcut"),
            },
        }
    }

    fn toggle_microphone(&self) {
        let muted = self.shell.sound.state.with(|reading| match reading {
            Reading::Ready(audio) => Ok(audio.current(Sound::Input).map(|input| input.muted)),
            Reading::Unknown => Ok(None),
            Reading::Unavailable => Err(tr!("The sound server is not running.")),
            Reading::Failed(reason) => Err(reason.clone()),
        });
        match muted {
            Ok(Some(muted)) => self.shell.sound.mute(Sound::Input, !muted),
            Ok(None) => {}
            Err(reason) => self.shell.send(Msg::Problem(tr!("Cannot switch the microphone"), reason)),
        }
    }

    fn toggle_camera(&self) {
        let on = match self.shell.camera.enabled.get() {
            Reading::Ready(on) => !on,
            // Starting it again is all there is to try.
            Reading::Failed(_) => true,
            Reading::Unknown => return,
            Reading::Unavailable => {
                let detail = tr!("atowm needs PipeWire with WirePlumber to switch them.");
                return self.shell.send(Msg::Problem(tr!("There is no camera switch"), detail));
            }
        };
        let shell = self.shell.clone();
        glib::spawn_future_local(async move {
            if let Err(error) = shell.camera.enable(on).await {
                let title = if on { tr!("Cameras are still off") } else { tr!("Cameras are still on") };
                shell.report(title, &error);
            }
        });
    }

    fn go(&mut self, goal: Option<Goal>) {
        match goal {
            Some(Goal::Workspace(id)) => self.session.open(&id),
            Some(Goal::Window(id)) => self.session.focus_window(id),
            None => {}
        }
        self.cover();
    }

    /// Close whatever has the keyboard.
    fn dismiss(&self) {
        self.prompts.dismiss();
        self.shell.tray_menu.set(None);
    }

    fn busy(&self) -> bool {
        self.prompts.current().is_some() || self.shell.tray_menu.with(Option::is_some)
    }

    /// Previews make way for what has the keyboard.
    fn cover(&self) {
        self.previews.cover(self.busy());
    }

    fn ask_for_windows(&mut self, kind: Kind) {
        let Some(tree) = self.session.tree() else { return };
        self.prompts.dismiss();
        let (serial, sender) = (self.guide.wait(), self.shell.sender.clone());
        glib::spawn_future_local(async move {
            sender.emit(Msg::Windows(serial, kind, tree.await));
        });
    }

    fn number_windows(&mut self, serial: u32, kind: Kind, tree: Result<Node>) {
        if !self.guide.expects(serial) {
            return;
        }
        let tree = tree.inspect_err(|error| self.shell.report(tr!("Cannot number the windows"), error)).ok();
        let targets = tree.zip(self.shell.focused_monitor()).and_then(|(tree, monitor)| {
            Targets::open(&self.shell, kind, &tree, &monitor, |window| self.session.viewer(window))
        });
        self.previews.cover(targets.is_some());
        self.guide.show(targets);
    }

    /// Build the dialog for an action. The dialog is missing if there is nothing to show in it.
    fn dialog(&mut self, action: &str) -> Option<Option<adw::Dialog>> {
        let shell = &self.shell;
        Some(match action {
            "new" => Some(create::dialog(shell, self.session.catalogue.tasks())),
            "switch" => Some(switcher::dialog(shell)),
            "apps" => launcher::dialog(shell),
            "history" => Some(history::dialog(shell)),
            "recover" => Some(recover::dialog(shell, &self.session)),
            "controls" => Some(controls::dialog(shell)),
            "inbox" => Some(inbox::dialog(shell)),
            "power" => power::dialog(shell),
            "keyboard" => keyboard::dialog(shell, self.session.keyboards()),
            "session" => Some(session_menu::dialog(shell)),
            "clipboard" => self.clipboard(),
            "take-action" => self.take_action(),
            "help" => Some(help::dialog(shell)),
            _ => return None,
        })
    }

    fn clipboard(&self) -> Option<adw::Dialog> {
        let dialog = clipboard::dialog(&self.shell);
        if dialog.is_none() {
            self.shell.send(match self.shell.clipboard.board.get() {
                Reading::Failed(reason) => Msg::Problem(tr!("The clipboard history stopped"), reason),
                _ => {
                    let detail = tr!("Turn it on with programs.atowm.clipboard.enable.");
                    Msg::Problem(tr!("The clipboard history is off"), detail)
                }
            });
        }
        dialog
    }

    /// The editor only opens once Codex can answer. Otherwise a notification says what to do.
    fn take_action(&mut self) -> Option<adw::Dialog> {
        let Some(codex) = &self.shell.codex else {
            let detail = tr!("Turn it on with programs.atowm.takeAction.enable.");
            self.shell.send(Msg::Problem(tr!("Take Action is off"), detail));
            return None;
        };
        let access = codex.access.get();
        if access != Access::Ready {
            self.codex_problem(&access);
            return None;
        }
        let current = self.session.current()?;
        Some(composer::dialog(&self.shell, current, self.session.catalogue.projects()))
    }

    fn codex_problem(&mut self, access: &Access) {
        let Some((title, detail)) = composer::problem(access) else { return };
        let mut notice = Notice::new(Origin::Shell, title, detail);
        if *access == Access::Checking {
            notice.transient = true;
        } else {
            notice.actions = vec![(RECHECK.into(), tr!("Check again"))];
        }
        notice.id = self.codex_notice;
        self.codex_notice = self.shell.notifications.post(notice);
    }

    fn forgot(&mut self, problem: String, result: Result<()>) {
        match result {
            Ok(()) => self.session.publish(),
            Err(error) => self.shell.report(problem, &error),
        }
    }

    /// A key folds every icon into the menu. The button leaves the bar as it is, and so stays
    /// under the pointer.
    fn open_tray(&self, button: Option<gdk::Monitor>) {
        if let Some(reason) = tray::nothing(&self.shell) {
            return self.shell.send(Msg::Problem(tr!("No tray icons"), reason));
        }
        let folded = button.is_none();
        let monitor = button.or_else(|| self.shell.focused_monitor());
        self.shell.tray_menu.set(monitor.map(|monitor| TrayMenu { monitor, folded }));
    }

    fn toggle_sidebar(&mut self) {
        // What the user sees. The saved preference stays behind if it cannot be written.
        let collapsed = !self.shell.sidebar.with(|sidebar| sidebar.collapsed);
        self.sidebar.emit(sidebar::Input::Collapse(collapsed));
        if let Err(error) = self.session.catalogue.set_preference("collapsed", collapsed) {
            self.shell.report(tr!("Cannot save the setting"), &error);
        }
    }
}
