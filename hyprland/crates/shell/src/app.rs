//! The root component. It owns the session and every surface, and routes messages between them.

use crate::{
    control::Reply,
    session::{Place, Session},
    shell::Shell,
    ui::{
        backdrop,
        bar::Bar,
        confirm, controls, create,
        guide::Guide,
        help, history, inbox, keyboard, launcher, power,
        previews::Previews,
        prompt::Prompts,
        session_menu,
        sidebar::{self, Sidebar},
        switcher,
    },
};
use adw::prelude::*;
use anyhow::Result;
use atowm_core::{
    model::{Action, Catalogue, Launch, Task},
    protocol::Request,
    settings::{ColorScheme, Settings},
};
use atowm_hypr::{Event, Hyprland, Listener, Snapshot};
use atowm_i18n::tr;
use atowm_services::{
    audio::Direction as Sound,
    notifications::{Notice, Origin},
    session::PowerAction,
};
use atowm_theme::{Scheme, Theme};
use gtk::{gdk, gio, glib};
use relm4::{Component, ComponentController, ComponentParts, ComponentSender, Controller, SimpleComponent};
use std::collections::HashMap;

pub struct Init {
    pub settings: Settings,
    pub hyprland: Hyprland,
    pub theme: Theme,
    pub catalogue: Catalogue,
    /// Something to tell the user once the desktop is up.
    pub problem: Option<String>,
}

#[derive(Debug)]
pub enum Msg {
    Compositor(Event),
    Snapshot(Result<Snapshot>),
    /// Something outside the compositor changed what a workspace shows.
    Refresh,
    /// A key, or a button that does the same thing.
    Shortcut(String),
    /// Open a dialog on this monitor instead of the focused one.
    ShortcutOn(String, gdk::Monitor),
    Control(Request, Reply),
    Exited(u32),
    GiveUpClosing(String),
    Problem(String, String),
    Open(String),
    Edit(String, Action),
    ConfirmClose(String),
    Close(String),
    Create(Task, bool),
    Restore(Box<Launch>),
    Launch(Vec<String>),
    Power(PowerAction),
    LogOut,
    Layout(usize),
    Notice(u32, String),
    Dismiss,
    PromptClosed(u32),
    Monitors,
}

pub struct App {
    shell: Shell,
    session: Session,
    prompts: Prompts,
    previews: Previews,
    guide: Guide,
    sidebar: Controller<Sidebar>,
    bars: HashMap<gdk::Monitor, (Controller<Bar>, Option<gtk::Window>)>,
    monitors: gio::ListModel,
    _listener: Listener,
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
        let shell = Shell::new(init.settings, init.theme, input.clone());

        let session = Session::start(shell.clone(), init.hyprland.clone(), init.catalogue)
            .unwrap_or_else(|error| panic!("cannot start the control socket: {error:#}"));
        let style = adw::StyleManager::for_display(&display);
        session.style(shell.theme.compositor(&display));
        for property in ["dark", "accent-color"] {
            let input = input.clone();
            style.connect_notify_local(Some(property), move |_, _| {
                input.emit(Msg::Compositor(Event::ConfigReloaded));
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
        let model = Self {
            prompts: Prompts::new(root, &shell),
            previews: Previews::new(&shell),
            guide: Guide::new(&shell, sidebar.sender().clone()),
            _listener: init.hyprland.listen(move |event| events.emit(Msg::Compositor(event))),
            sidebar,
            bars: HashMap::new(),
            monitors,
            session,
            shell,
        };
        input.emit(Msg::Monitors);
        if let Some(problem) = init.problem {
            input.emit(Msg::Problem(tr!("Using the default theme"), problem));
        }
        ComponentParts { model, widgets: () }
    }

    fn update(&mut self, message: Msg, _sender: ComponentSender<Self>) {
        match message {
            Msg::Compositor(event) => self.compositor(event),
            Msg::Snapshot(result) => {
                for action in self.session.received(result) {
                    self.shortcut(&action, None);
                }
                self.sidebar.emit(sidebar::Input::Monitor(self.focused_monitor()));
            }
            Msg::Refresh => self.session.publish(),
            Msg::Shortcut(action) => {
                // The workspace a shortcut acts on must be the one on screen.
                if !needs_state(&action) || !self.session.wait(&action) {
                    self.shortcut(&action, None);
                }
            }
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
            Msg::Close(id) => {
                if let Err(error) = self.session.close(&id) {
                    self.report(tr!("Cannot close the workspace"), &error);
                }
            }
            Msg::Create(task, launch) => {
                if let Err(error) = self.session.add(task, launch) {
                    self.report(tr!("Cannot create a workspace"), &error);
                }
            }
            Msg::Restore(launch) => self.session.restore(&launch),
            Msg::Launch(command) => self.session.launch_here(&command),
            Msg::Power(action) => self.power(action),
            Msg::LogOut => self.session.log_out(),
            Msg::Layout(index) => self.session.select_layout(index),
            Msg::Notice(id, action) => self.open_notice(id, &action),
            Msg::Dismiss => self.prompts.dismiss(),
            Msg::PromptClosed(serial) => {
                if self.prompts.closed(serial) {
                    self.previews.cover(false);
                }
            }
            Msg::Monitors => self.sync_monitors(),
        }
    }

    fn shutdown(&mut self, _widgets: &mut Self::Widgets, _output: relm4::Sender<()>) {
        self.prompts.dismiss();
    }
}

/// These act on the shell alone, so they never wait for the compositor.
fn needs_state(action: &str) -> bool {
    !matches!(
        action,
        "sidebar"
            | "hide-notifications"
            | "microphone"
            | "super-hold"
            | "super-release"
            | "inbox"
            | "controls"
    )
}

impl App {
    fn report(&self, title: String, error: &anyhow::Error) {
        self.shell.send(Msg::Problem(title, format!("{error:#}")));
    }

    fn compositor(&mut self, event: Event) {
        match event {
            Event::Shortcut(action) => return self.shell.send(Msg::Shortcut(action)),
            Event::Screencast(active) => return self.shell.screencast.set(active),
            Event::Connected | Event::ConfigReloaded => {
                let display = gdk::Display::default().expect("GTK has started");
                self.session.style(self.shell.theme.compositor(&display));
            }
            Event::Disconnected => return,
            Event::WindowOpened(_)
            | Event::WindowClosed(_)
            | Event::Urgent(_)
            | Event::KeyboardLayout
            | Event::MonitorsChanged
            | Event::Changed => {}
        }
        self.session.read();
    }

    fn focused_monitor(&self) -> Option<gdk::Monitor> {
        let name = self.shell.view.with(|view| view.focused_output().map(|output| output.name.clone()))?;
        self.bars
            .keys()
            .find(|monitor| monitor.connector().is_some_and(|connector| connector == name))
            .cloned()
    }

    fn sync_monitors(&mut self) {
        let present: Vec<gdk::Monitor> =
            self.monitors.iter::<gdk::Monitor>().flatten().filter(gdk::Monitor::is_valid).collect();
        self.bars.retain(|monitor, (bar, backdrop)| {
            let keep = present.contains(monitor);
            if !keep {
                bar.widget().destroy();
                if let Some(backdrop) = backdrop {
                    backdrop.destroy();
                }
            }
            keep
        });
        for monitor in present {
            self.bars.entry(monitor).or_insert_with_key(|monitor| {
                let bar = Bar::builder().launch((self.shell.clone(), monitor.clone())).detach();
                let backdrop = self.shell.theme.backdrop.then(|| backdrop::show(monitor));
                (bar, backdrop)
            });
        }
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
                shell.send(Msg::Problem(title, format!("{error:#}")));
            }
        });
    }

    fn open_notice(&mut self, id: u32, action: &str) {
        let Some(notice) = self.shell.notifications.find(id) else { return };
        if let Origin::Workspace(task) = &notice.origin {
            self.session.open(&task.clone());
        }
        let context = gdk::Display::default().map(|display| display.app_launch_context());
        let token = context.and_then(|context| context.startup_notify_id(gio::AppInfo::NONE, &[]));
        self.shell.notifications.activate(id, action, token.as_deref());
        self.prompts.dismiss();
    }

    fn show(&mut self, name: &'static str, monitor: Option<gdk::Monitor>, dialog: adw::Dialog) {
        self.guide.end();
        self.previews.cover(true);
        let monitor = monitor.or_else(|| self.focused_monitor());
        self.prompts.show(name, monitor.as_ref(), dialog);
    }

    fn shortcut(&mut self, action: &str, monitor: Option<gdk::Monitor>) {
        // The same key closes the dialog it opened.
        if self.prompts.dismiss_if(action) {
            return;
        }
        // A confirmation needs an answer before anything else happens.
        if self.prompts.current() == Some("close-workspace") && action != "hide-notifications" {
            return;
        }
        match action {
            "super-hold" | "workspaces" => {
                if self.prompts.current().is_none() {
                    self.guide.start();
                }
                return;
            }
            "super-release" | "guide-accept" => {
                if let Some(id) = self.guide.accept() {
                    self.session.open(&id);
                }
                return;
            }
            "workspace-previous" | "guide-previous" => return self.guide.step(-1),
            "workspace-next" | "guide-next" => return self.guide.step(1),
            "0" => return self.guide.next_page(),
            "hide-notifications" if self.guide.active() => return self.guide.end(),
            _ => {}
        }
        if let Some(number) = action.parse::<usize>().ok().filter(|number| (1..=9).contains(number)) {
            if let Some(id) = self.guide.pick(number) {
                self.prompts.dismiss();
                self.session.open(&id);
            }
            return;
        }
        self.guide.end();
        if let Some(dialog) = self.dialog(action) {
            if let (name, Some(dialog)) = dialog {
                self.show(name, monitor, dialog);
            }
            return;
        }
        self.prompts.dismiss();
        match action {
            "home" => self.session.new_home(),
            "back" => self.session.open_previous(),
            "close-workspace" => {
                if let Some(id) = self.session.current().map(|task| task.id.clone()) {
                    self.confirm_close(&id);
                }
            }
            "terminal" => self.session.open_terminal(Place::Default),
            "tab" => self.session.open_terminal(Place::Tab),
            "horizontal" => self.session.open_terminal(Place::Beside),
            "vertical" => self.session.open_terminal(Place::Below),
            "previous-tab" => self.session.step_tab(-1),
            "next-tab" => self.session.step_tab(1),
            "sidebar" => self.toggle_sidebar(),
            "hide-notifications" => self.previews.hide(),
            "microphone" => {
                let muted = self.shell.sound.state.with(|reading| {
                    reading.ready().and_then(|audio| audio.current(Sound::Input)).map(|input| input.muted)
                });
                if let Some(muted) = muted {
                    self.shell.sound.mute(Sound::Input, !muted);
                }
            }
            other => tracing::warn!(action = other, "unknown shortcut"),
        }
    }

    /// Build the dialog for an action. The dialog is missing if there is nothing to show in it.
    fn dialog(&mut self, action: &str) -> Option<(&'static str, Option<adw::Dialog>)> {
        let shell = &self.shell;
        Some(match action {
            "new" => ("new", Some(create::dialog(shell, &self.session.catalogue))),
            "switch" => ("switch", Some(switcher::dialog(shell))),
            "apps" => ("apps", Some(launcher::dialog(shell))),
            "history" => ("history", Some(history::dialog(shell, self.session.catalogue.history()))),
            "controls" => ("controls", Some(controls::dialog(shell))),
            "inbox" => ("inbox", Some(inbox::dialog(shell))),
            "power" => ("power", power::dialog(shell)),
            "keyboard" => ("keyboard", keyboard::dialog(shell, self.session.keyboards())),
            "session" => ("session", Some(session_menu::dialog(shell))),
            "help" => ("help", Some(help::dialog(shell))),
            _ => return None,
        })
    }

    fn toggle_sidebar(&mut self) {
        let collapsed = !self.session.catalogue.preference("collapsed", false);
        self.sidebar.emit(sidebar::Input::Collapse(collapsed));
        if let Err(error) = self.session.catalogue.set_preference("collapsed", collapsed) {
            self.report(tr!("Cannot save the setting"), &error);
        }
    }
}
