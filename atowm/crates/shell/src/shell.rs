//! What every part of the interface shares.

use crate::{
    app::Msg,
    apps::Apps,
    environment::Environment,
    session::{Output, View},
    ui::{desktop::guide::Browse, kit::Clocks},
};
use atowm_core::{keys::Keys, model::Remembered, settings::Settings};
use atowm_services::{
    Reading, State,
    audio::Sound,
    battery::{self, Battery},
    bluetooth::Bluetooth,
    brightness::Brightness,
    camera::Camera,
    clipboard::Clipboard,
    codex::Codex,
    logind::Login,
    network::Network,
    notifications::Notifications,
    power::PowerProfiles,
    remote::Connections,
    screencast::Screencast,
    sounds::Sounds,
    tray::Tray,
    waterfall::Waterfall,
};
use atowm_theme::{Icon, Theme};
use gtk::{gdk, prelude::*};
use std::{cell::Cell, ops::Deref, rc::Rc};

/// Where the menu of the tray is open.
#[derive(Clone, PartialEq)]
pub struct TrayMenu {
    pub monitor: gdk::Monitor,
    /// It stands for every icon, so the bar shows none.
    pub folded: bool,
}

/// Where the sidebar is.
#[derive(Clone, Default, PartialEq)]
pub struct Place {
    pub monitor: Option<gdk::Monitor>,
    /// The user hid it.
    pub collapsed: bool,
    /// The guide shows a collapsed one for a moment.
    pub visible: bool,
}

pub struct Shared {
    pub environment: Environment,
    pub settings: Settings,
    pub keys: Keys,
    pub theme: Theme,
    pub sender: relm4::Sender<Msg>,
    /// The workspaces and monitors to draw.
    pub view: State<View>,
    /// The saved launches and projects to offer.
    pub remembered: State<Rc<Remembered>>,
    pub sidebar: State<Place>,
    /// The workspaces that have a number, while Super is down.
    pub guide: State<Option<Browse>>,
    pub tray_menu: State<Option<TrayMenu>>,
    pub clocks: Clocks,
    pub apps: Apps,
    pub notifications: Notifications,
    /// What the focused window calls its application.
    pub focused_app: State<String>,
    pub battery: State<Reading<Battery>>,
    pub bluetooth: Bluetooth,
    pub brightness: Brightness,
    pub camera: Camera,
    pub clipboard: Clipboard,
    /// None if Take Action is off.
    pub codex: Option<Rc<Codex>>,
    pub login: Login,
    pub network: Network,
    pub power: PowerProfiles,
    pub sound: Sound,
    /// Short ones, for events.
    pub sounds: Sounds,
    pub screencast: Screencast,
    pub tray: Tray,
    pub waterfall: Waterfall,
    /// Servers of the visible workspaces.
    pub remotes: Rc<Connections>,
    /// The first surfaces continue the login screen's animation.
    pub arriving: Cell<bool>,
}

#[derive(Clone)]
pub struct Shell(Rc<Shared>);

impl Deref for Shell {
    type Target = Shared;

    fn deref(&self) -> &Shared {
        &self.0
    }
}

impl Shell {
    pub fn new(
        environment: Environment,
        settings: Settings,
        theme: Theme,
        sender: relm4::Sender<Msg>,
    ) -> Self {
        Self(Rc::new(Shared {
            keys: settings.keys(),
            theme,
            sender,
            view: State::default(),
            remembered: State::default(),
            sidebar: State::default(),
            guide: State::default(),
            tray_menu: State::default(),
            clocks: Clocks::default(),
            apps: Apps::follow(),
            notifications: Notifications::new(settings.notifications.limit),
            focused_app: State::default(),
            battery: battery::follow(),
            bluetooth: Bluetooth::follow(),
            brightness: Brightness::default(),
            camera: Camera::follow(&environment.state),
            clipboard: Clipboard::follow(settings.clipboard),
            codex: Codex::follow(&settings, &environment.codex),
            login: if settings.nested { Login::default() } else { Login::follow() },
            network: Network::follow(),
            power: PowerProfiles::follow(),
            sound: Sound::follow(),
            sounds: Sounds::new(&environment.data),
            screencast: Screencast::default(),
            tray: Tray::default(),
            waterfall: Waterfall::default(),
            remotes: Rc::new(Connections::new(&environment.runtime)),
            arriving: Cell::new(environment.arriving),
            environment,
            settings,
        }))
    }

    pub fn send(&self, message: Msg) {
        self.sender.emit(message);
    }

    /// Tell the user what failed, and why.
    pub fn report(&self, title: String, error: &anyhow::Error) {
        self.send(Msg::Problem(title, format!("{error:#}")));
    }

    pub fn shortcut(&self, action: &str) {
        self.send(Msg::Shortcut(action.to_owned()));
    }

    /// Close the open dialog.
    pub fn dismiss(&self) {
        self.send(Msg::Dismiss);
    }

    /// The monitor with the keyboard.
    pub fn focused_monitor(&self) -> Option<gdk::Monitor> {
        let name = self.view.with(|view| view.focused_output().map(|output| output.name.clone()))?;
        let monitors = gdk::Display::default()?.monitors();
        let mut monitors = monitors.iter::<gdk::Monitor>().flatten();
        monitors.find(|monitor| monitor.connector().is_some_and(|connector| connector == name))
    }

    /// What a monitor shows. None before the compositor's first answer.
    pub fn output(&self, monitor: &gdk::Monitor) -> Option<Output> {
        let name = monitor.connector()?;
        self.view.with(|view| view.outputs.iter().find(|output| output.name == name).cloned())
    }

    /// Whether a window covers the monitor, with everything below the overlay layer.
    pub fn fullscreen(&self, monitor: Option<&gdk::Monitor>) -> bool {
        monitor.and_then(|monitor| self.output(monitor)).is_some_and(|output| output.fullscreen)
    }

    /// An image for one of the theme's icons. Hidden if the theme leaves it out.
    pub fn icon(&self, icon: Icon) -> gtk::Image {
        let name = self.theme.icon(icon);
        let image = gtk::Image::from_icon_name(name);
        image.set_visible(!name.is_empty());
        image
    }
}
