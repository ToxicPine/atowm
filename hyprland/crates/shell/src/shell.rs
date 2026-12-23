//! What every part of the interface shares.

use crate::{app::Msg, apps::Apps, session::View, spawn::ARRIVAL, ui::clock::Clocks};
use atowm_core::{keys::Keys, settings::Settings};
use atowm_services::{
    Reading, State,
    audio::Sound,
    battery::{self, Battery},
    bluetooth::Bluetooth,
    brightness::Brightness,
    camera::Camera,
    clipboard::Clipboard,
    codex::Codex,
    network::Network,
    notifications::Notifications,
    power::PowerProfiles,
    session::Login,
    ssh::Connections,
    tray::Tray,
    waterfall::Waterfall,
};
use atowm_theme::{Icon, Theme};
use std::{cell::Cell, ops::Deref, rc::Rc};

pub struct Shared {
    pub settings: Settings,
    pub keys: Keys,
    pub theme: Theme,
    pub sender: relm4::Sender<Msg>,
    /// The workspaces and monitors to draw.
    pub view: State<View>,
    /// Where the sidebar is, and whether it is hidden.
    pub sidebar: State<(Option<gtk::gdk::Monitor>, bool)>,
    pub clocks: Clocks,
    pub apps: Apps,
    pub notifications: Notifications,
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
    pub screencast: State<bool>,
    pub tray: Tray,
    pub waterfall: Waterfall,
    /// Servers of the visible workspaces.
    pub remotes: Rc<Connections>,
    /// The login screen hands over with an animation, which the first surfaces continue.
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
    pub fn new(settings: Settings, theme: Theme, sender: relm4::Sender<Msg>) -> Self {
        Self(Rc::new(Shared {
            keys: settings.keys(),
            theme,
            sender,
            view: State::default(),
            sidebar: State::default(),
            clocks: Clocks::default(),
            apps: Apps::follow(),
            notifications: Notifications::new(settings.notifications.limit),
            battery: battery::follow(),
            bluetooth: Bluetooth::follow(),
            brightness: Brightness::default(),
            camera: Camera::follow(),
            clipboard: Clipboard::follow(settings.clipboard),
            codex: Codex::follow(&settings),
            login: if settings.nested { Login::default() } else { Login::follow() },
            network: Network::follow(),
            power: PowerProfiles::follow(),
            sound: Sound::follow(),
            screencast: State::default(),
            tray: Tray::default(),
            waterfall: Waterfall::default(),
            remotes: Rc::default(),
            arriving: Cell::new(std::env::var_os(ARRIVAL).is_some_and(|value| value == "1")),
            settings,
        }))
    }

    pub fn send(&self, message: Msg) {
        self.sender.emit(message);
    }

    pub fn shortcut(&self, action: &str) {
        self.send(Msg::Shortcut(action.to_owned()));
    }

    /// Close the open dialog.
    pub fn dismiss(&self) {
        self.send(Msg::Dismiss);
    }

    /// An image for one of the theme's icons. Hidden if the theme leaves it out.
    pub fn icon(&self, icon: Icon) -> gtk::Image {
        use gtk::prelude::*;
        let name = self.theme.icon(icon);
        let image = gtk::Image::from_icon_name(name);
        image.set_visible(!name.is_empty());
        image
    }
}
