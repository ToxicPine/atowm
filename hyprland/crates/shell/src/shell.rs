//! What every part of the interface shares.

use crate::{app::Msg, apps::Apps, session::View, ui::clock::Clocks};
use atowm_core::{keys::Keys, settings::Settings};
use atowm_services::{
    Reading, State,
    audio::Sound,
    battery::{self, Battery},
    bluetooth::Bluetooth,
    brightness::Brightness,
    network::Network,
    notifications::Notifications,
    power::PowerProfiles,
    session::Login,
};
use atowm_theme::{Icon, Theme};
use std::{ops::Deref, rc::Rc};

pub struct Shared {
    pub settings: Settings,
    pub keys: Keys,
    pub theme: Theme,
    pub sender: relm4::Sender<Msg>,
    /// The workspaces and monitors to draw.
    pub view: State<View>,
    pub clocks: Clocks,
    pub apps: Apps,
    pub notifications: Notifications,
    pub battery: State<Reading<Battery>>,
    pub bluetooth: Bluetooth,
    pub brightness: Brightness,
    pub login: Login,
    pub network: Network,
    pub power: PowerProfiles,
    pub sound: Sound,
    pub screencast: State<bool>,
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
            clocks: Clocks::default(),
            apps: Apps::follow(),
            notifications: Notifications::new(settings.notifications.limit),
            battery: battery::follow(),
            bluetooth: Bluetooth::follow(),
            brightness: Brightness::follow(),
            login: Login::follow(),
            network: Network::follow(),
            power: PowerProfiles::follow(),
            sound: Sound::follow(),
            screencast: State::default(),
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
