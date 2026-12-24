//! Buttons that show a state: unread messages, what records, the keyboard layout and the battery.

use super::{action, describe, line, section};
use crate::{
    session::View,
    shell::Shell,
    ui::kit::{label, set_class},
};
use atowm_i18n::{tr, trn};
use atowm_services::{
    Reading, Subscription,
    audio::{Audio, Direction},
    battery::{Battery, Charge},
    waterfall::Phase,
};
use atowm_theme::Icon;
use gtk::{gdk, prelude::*};
use std::rc::Rc;

pub fn inbox(shell: &Shell, monitor: &gdk::Monitor) -> (gtk::Button, [Subscription; 2]) {
    let button = action(shell, monitor, "inbox", Icon::Notifications, &tr!("Notifications"));
    let picture = gtk::Overlay::builder().valign(gtk::Align::Center).build();
    let bell = shell.icon(Icon::Notifications);
    picture.set_child(Some(&bell));
    let dot = gtk::Box::builder()
        .css_classes(["unread-dot"])
        .halign(gtk::Align::End)
        .valign(gtk::Align::Start)
        .build();
    picture.add_overlay(&dot);
    button.set_child(Some(&picture));
    let refresh = {
        let (shell, button) = (shell.clone(), button.clone());
        Rc::new(move || {
            let (unread, quiet) = (shell.notifications.unread(), shell.notifications.quiet.get());
            let icon = if quiet { Icon::NotificationsQuiet } else { Icon::Notifications };
            bell.set_icon_name(Some(shell.theme.icon(icon)));
            dot.set_visible(unread > 0);
            let mut text = trn!("{n} unread notification", "{n} unread notifications", unread);
            if quiet {
                text = format!("{text}  ·  {}", tr!("Do Not Disturb"));
            }
            describe(&shell, &button, "inbox", &text);
        })
    };
    let quiet = Rc::clone(&refresh);
    let subscriptions = [
        shell.notifications.history.subscribe(move |_| refresh()),
        shell.notifications.quiet.subscribe(move |_| quiet()),
    ];
    (button, subscriptions)
}

/// Lit while something records the screen, the microphone or a camera.
pub fn lamps(shell: &Shell) -> (gtk::Box, Vec<Subscription>) {
    let idle = shell.theme.layout.show_idle;
    let screen = shell.icon(Icon::Screencast);
    for class in ["bar-item", "lamp", "screen"] {
        screen.add_css_class(class);
    }
    let microphone = lamp(shell, "microphone");
    let camera = lamp(shell, "camera");
    let group = section(&[screen.upcast_ref(), microphone.upcast_ref(), camera.upcast_ref()]);
    let show = {
        let shell = shell.clone();
        Rc::new(move || {
            let sharing = shell.waterfall.status.with(|status| status.phase == Phase::Sharing);
            let active = sharing || shell.screencast.get();
            set_class(&screen, "live", active);
            let text = match active {
                _ if sharing => tr!("Skydive sees the screen"),
                true => tr!("The screen is being recorded"),
                false => tr!("The screen is not being recorded"),
            };
            screen.set_tooltip_text(Some(&text));
            screen.set_visible(idle || active);
        })
    };
    let shared = Rc::clone(&show);
    let casts =
        [shell.screencast.subscribe(move |_| show()), shell.waterfall.status.subscribe(move |_| shared())];
    let themed = shell.clone();
    let sound = shell.sound.state.subscribe(move |reading: &Reading<Audio>| {
        let state = reading
            .clone()
            .map(|audio| audio.current(Direction::Input).map(|input| (audio.recording, input.muted)));
        let (recording, muted) = state.ready().copied().flatten().unwrap_or_default();
        let icon = if muted { Icon::MicrophoneMuted } else { Icon::Microphone };
        microphone.set_icon_name(themed.theme.icon(icon));
        set_class(&microphone, "live", recording && !muted);
        let text = match &state {
            Reading::Ready(None) => tr!("There is no microphone"),
            Reading::Ready(Some((true, false))) => tr!("The microphone is in use"),
            Reading::Ready(Some((_, true))) => tr!("The microphone is muted"),
            Reading::Ready(Some((false, false))) => tr!("The microphone is on"),
            Reading::Unknown => tr!("Checking…"),
            Reading::Unavailable | Reading::Failed(_) => tr!("The sound service is not running"),
        };
        describe(&themed, &microphone, "microphone", &text);
        microphone.set_sensitive(matches!(state, Reading::Ready(Some(_))));
        microphone.set_visible(idle || recording || muted);
    });
    let refresh = {
        let shell = shell.clone();
        Rc::new(move || {
            let (enabled, live) =
                (shell.camera.enabled.get(), shell.camera.live.get() == Reading::Ready(true));
            let off = enabled == Reading::Ready(false);
            camera.set_icon_name(shell.theme.icon(if off { Icon::CameraOff } else { Icon::Camera }));
            set_class(&camera, "live", live);
            let text = match &enabled {
                _ if live => tr!("A camera is in use"),
                Reading::Ready(true) => tr!("Cameras are on"),
                Reading::Ready(false) => tr!("Cameras are off"),
                Reading::Failed(_) => tr!("The camera service failed"),
                Reading::Unknown | Reading::Unavailable => tr!("There is no camera switch"),
            };
            describe(&shell, &camera, "camera", &text);
            camera.set_sensitive(matches!(enabled, Reading::Ready(_) | Reading::Failed(_)));
            camera.set_visible(idle || live || off);
        })
    };
    let again = Rc::clone(&refresh);
    let cameras =
        [shell.camera.enabled.subscribe(move |_| refresh()), shell.camera.live.subscribe(move |_| again())];
    (group, casts.into_iter().chain([sound]).chain(cameras).collect())
}

fn lamp(shell: &Shell, name: &'static str) -> gtk::Button {
    let lamp =
        gtk::Button::builder().css_classes(["flat", "bar-item", "lamp", name]).focusable(false).build();
    let shell = shell.clone();
    lamp.connect_clicked(move |_| shell.shortcut(name));
    lamp
}

pub fn keyboard(shell: &Shell, monitor: &gdk::Monitor) -> (gtk::Button, Subscription) {
    let button = action(shell, monitor, "keyboard", Icon::Keyboard, &tr!("Keyboard Layout"));
    let code = label("", &["layout-code"]);
    button.set_child(Some(&line(&[code.upcast_ref()])));
    let (root, shell2) = (button.clone(), shell.clone());
    let subscription = shell.view.subscribe(move |view: &View| {
        let layout = view.layout.as_ref();
        root.set_visible(layout.is_some());
        if let Some((short, name)) = layout {
            code.set_text(short);
            describe(&shell2, &root, "keyboard", name);
        }
    });
    (button, subscription)
}

/// How full the battery is.
pub struct Level {
    pub button: gtk::Button,
    percent: gtk::Label,
    show: bool,
    _watch: Subscription,
}

impl Level {
    pub fn new(shell: &Shell, monitor: &gdk::Monitor) -> Self {
        let button = action(shell, monitor, "power", Icon::PowerOff, &tr!("Power Mode"));
        button.add_css_class("battery");
        let image = gtk::Image::new();
        let percent = label("", &["numeric"]);
        button.set_child(Some(&line(&[image.upcast_ref(), percent.upcast_ref()])));
        let (root, text, themed) = (button.clone(), percent.clone(), shell.clone());
        let watch = shell.battery.subscribe(move |reading: &Reading<Battery>| {
            let Some(battery) = reading.ready() else { return root.set_visible(false) };
            image.set_icon_name(Some(&battery.icon()));
            text.set_text(&tr!("{n}%", n = battery.percent));
            set_class(&root, "low", battery.low());
            describe(&themed, &root, "power", &charge(battery));
            root.set_visible(true);
        });
        Self { button, percent, show: shell.settings.top_bar.battery.show_percentage, _watch: watch }
    }

    pub fn fit(&self, room: bool) {
        self.percent.set_visible(self.show && room);
    }
}

fn charge(battery: &Battery) -> String {
    let n = battery.percent;
    let time = battery.remaining.map(|seconds| {
        let minutes = seconds / 60;
        tr!("{hours}h {minutes}m", hours = minutes / 60, minutes = minutes % 60)
    });
    match (battery.charge, time) {
        (Charge::Charging, Some(time)) => tr!("{n}%, full in {time}", n = n, time = time),
        (Charge::Charging, None) => tr!("{n}%, charging", n = n),
        (Charge::Discharging, Some(time)) => tr!("{n}%, {time} left", n = n, time = time),
        (Charge::Discharging, None) => tr!("{n}%", n = n),
        (Charge::Full, _) => tr!("Fully charged"),
        (Charge::Idle, _) => tr!("{n}%, plugged in", n = n),
    }
}
