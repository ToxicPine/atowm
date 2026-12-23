//! One status bar per monitor. They all follow the same readings.

use super::{label, painted::Painted, set_class, skydive, surface, tray};
use crate::{app::Msg, session::View, shell::Shell};
use atowm_core::target::Target;
use atowm_i18n::{tr, trn};
use atowm_services::{
    Reading, Subscription,
    audio::{Audio, Direction},
    battery::{Battery, Charge},
    network::Link,
    ssh,
    waterfall::Phase,
};
use atowm_theme::Icon;
use gtk::{gdk, glib, prelude::*};
use gtk4_layer_shell::{Edge, Layer, LayerShell};
use relm4::{ComponentParts, ComponentSender, SimpleComponent};
use std::{cell::RefCell, rc::Rc};

/// Below these widths the bar tightens its gaps, drops the date, then drops names.
const COMPACT: i32 = 576;
const DATE: i32 = 520;
const NARROW: i32 = 440;

/// As in the stylesheet.
const PADDING: i32 = 6;

#[derive(Debug)]
pub enum Input {
    Resized,
}

pub struct Bar {
    bar: Painted,
    network: gtk::Label,
    percent: Option<gtk::Label>,
    clock: Option<Clock>,
    tray: Option<tray::Area>,
    monitor: gdk::Monitor,
    _subscriptions: Vec<Subscription>,
}

impl SimpleComponent for Bar {
    type Init = (Shell, gdk::Monitor);
    type Input = Input;
    type Output = ();
    type Root = gtk::Window;
    type Widgets = ();

    fn init_root() -> gtk::Window {
        surface("bar", Layer::Bottom, &[Edge::Top, Edge::Left, Edge::Right])
    }

    fn init(
        (shell, monitor): Self::Init,
        window: gtk::Window,
        sender: ComponentSender<Self>,
    ) -> ComponentParts<Self> {
        window.set_monitor(Some(&monitor));
        window.auto_exclusive_zone_enable();
        if shell.theme.metrics.tall_sidebar {
            // Hyprland gives lower layers their edges first, and the sidebar is one below.
            window.set_layer(Layer::Top);
        }
        let bar = Painted::new(gtk::Orientation::Horizontal);
        bar.add_css_class("bar");
        bar.set_size_request(-1, shell.theme.metrics.bar_height);
        if let Some(painter) = shell.theme.painter.clone() {
            bar.paint(move |bar, snapshot| {
                let (width, height) = bar.size();
                painter.bar(snapshot, width, height);
            });
        }
        window.set_child(Some(&bar));
        super::arrive(&shell, &window);
        let mut subscriptions = Vec::new();

        if !shell.theme.metrics.tall_sidebar {
            let (above, subscription) = above_sidebar(&shell, &monitor);
            subscriptions.push(subscription);
            bar.append(&above);
        }
        let start = section(&["links"]);
        start.set_hexpand(true);
        let (link, network, subscription) = network(&shell);
        subscriptions.push(subscription);
        start.append(&link);
        let (remote, subscription) = remote(&shell, &monitor);
        subscriptions.push(subscription);
        start.append(&remote);
        bar.append(&start);

        let tray = shell.settings.top_bar.tray.enable.then(|| {
            let more = action(&shell, &monitor, "tray", Icon::Unfold, &tr!("More Icons"));
            let mut area = tray::Area::new(&shell, more);
            subscriptions.extend(area.watch.take());
            bar.append(&area.root);
            area
        });
        if skydive::enabled(&shell) {
            let (button, subscription) = skydive::button(&shell);
            subscriptions.push(subscription);
            bar.append(&button);
        }
        let (inbox, mine) = inbox(&shell, &monitor);
        subscriptions.extend(mine);
        bar.append(&inbox);
        let controls = action(&shell, &monitor, "controls", Icon::Controls, &tr!("System Controls"));
        bar.append(&controls);
        let (lamps, mine) = lamps(&shell);
        subscriptions.extend(mine);
        bar.append(&lamps);
        if shell.settings.top_bar.keyboard.enable {
            let (keyboard, subscription) = keyboard(&shell, &monitor);
            subscriptions.push(subscription);
            bar.append(&keyboard);
        }
        let mut percent = None;
        if shell.settings.top_bar.battery.enable {
            let (battery, text, subscription) = battery(&shell, &monitor);
            subscriptions.push(subscription);
            bar.append(&battery);
            percent = shell.settings.top_bar.battery.show_percentage.then_some(text);
        }
        let clock = shell.settings.top_bar.clock.enable.then(|| {
            let clock = Clock::new(shell.settings.top_bar.clock.show_date);
            bar.append(&clock.label);
            clock
        });

        let resized = sender.input_sender().clone();
        monitor.connect_geometry_notify(move |_| {
            // The monitor can outlive its bar for a moment.
            let _ = resized.send(Input::Resized);
        });
        let model = Self { bar, network, percent, clock, tray, monitor, _subscriptions: subscriptions };
        model.fit();
        window.present();
        ComponentParts { model, widgets: () }
    }

    fn update(&mut self, input: Input, _sender: ComponentSender<Self>) {
        match input {
            Input::Resized => self.fit(),
        }
    }
}

impl Bar {
    fn fit(&self) {
        let width = super::monitor_width(Some(&self.monitor));
        set_class(&self.bar, "compact", width < COMPACT);
        self.network.set_visible(width >= NARROW);
        if let Some(percent) = &self.percent {
            percent.set_visible(width >= NARROW);
        }
        if let Some(tray) = &self.tray {
            tray.fit(width);
        }
        if let Some(clock) = &self.clock {
            clock.fit(width >= DATE);
        }
    }
}

pub fn section(classes: &[&str]) -> gtk::Box {
    let section = gtk::Box::builder().css_classes(["bar-section"]).build();
    for class in classes {
        section.add_css_class(class);
    }
    section
}

/// The part of the bar over the sidebar. The rest starts at the sidebar's edge, or moves up to
/// the button while the sidebar is hidden or on another monitor.
fn above_sidebar(shell: &Shell, monitor: &gdk::Monitor) -> (gtk::Box, Subscription) {
    let part = gtk::Box::new(gtk::Orientation::Horizontal, 0);
    let button = super::sidebar::toggle(shell, false);
    part.append(&button);
    let (root, themed, here) = (part.clone(), shell.clone(), monitor.clone());
    let subscription = shell.sidebar.subscribe(move |(monitor, collapsed)| {
        let present = monitor.as_ref() == Some(&here);
        root.set_visible(present);
        // The bar's own padding comes first.
        root.set_size_request(if *collapsed { -1 } else { themed.theme.metrics.sidebar_width - PADDING }, -1);
        button.set_visible(themed.settings.sidebar.show_toggle_button);
        super::sidebar::describe_toggle(&themed, &button, *collapsed);
    });
    (part, subscription)
}

/// A button that opens a dialog on its own monitor.
fn action(shell: &Shell, monitor: &gdk::Monitor, name: &'static str, icon: Icon, text: &str) -> gtk::Button {
    let button = gtk::Button::builder()
        .icon_name(shell.theme.icon(icon))
        .css_classes(["flat", "bar-button", name])
        .focusable(false)
        .tooltip_text(shell.keys.hint(name, text))
        .build();
    button.update_property(&[gtk::accessible::Property::Label(text)]);
    let (shell, monitor) = (shell.clone(), monitor.clone());
    button.connect_clicked(move |_| shell.send(Msg::ShortcutOn(name.into(), monitor.clone())));
    button
}

pub fn link_icon(link: &Link) -> Icon {
    match link {
        Link::Offline => Icon::Offline,
        Link::Connecting => Icon::Connecting,
        Link::Wired { .. } => Icon::Wired,
        Link::Other { .. } => Icon::Vpn,
        Link::Wireless { strength, .. } => match strength {
            None => Icon::Wifi,
            Some(80..) => Icon::SignalExcellent,
            Some(55..) => Icon::SignalGood,
            Some(30..) => Icon::SignalOk,
            Some(5..) => Icon::SignalWeak,
            Some(_) => Icon::SignalNone,
        },
    }
}

fn network(shell: &Shell) -> (gtk::Box, gtk::Label, Subscription) {
    let group = section(&["network"]);
    let image = shell.icon(Icon::Offline);
    let name = label("", &["link-name"]);
    name.set_max_width_chars(26);
    group.append(&image);
    group.append(&name);
    let (root, text, themed) = (group.clone(), name.clone(), shell.clone());
    let subscription = shell.network.link.subscribe(move |reading| {
        // A missing service is not the same as being offline, so it shows nothing.
        let Some(link) = reading.ready() else { return root.set_visible(false) };
        let icon = themed.theme.icon(link_icon(link));
        image.set_icon_name(Some(icon));
        image.set_visible(!icon.is_empty());
        let (title, tip) = match link {
            Link::Offline => (tr!("Offline"), tr!("Not Connected")),
            Link::Connecting => (tr!("Connecting…"), tr!("Connecting…")),
            Link::Wired { name } => (tr!("Ethernet"), name.clone()),
            Link::Wireless { ssid, strength: Some(strength) } => {
                (ssid.clone(), tr!("{name}, {percent}% signal", name = ssid, percent = strength))
            }
            Link::Wireless { ssid, strength: None } => (ssid.clone(), ssid.clone()),
            Link::Other { name } => (name.clone(), name.clone()),
        };
        text.set_text(&title);
        root.set_tooltip_text(Some(&tip));
        root.set_visible(true);
    });
    (group, name, subscription)
}

/// Name the server of an SSH workspace on this monitor, in the colour of its connection.
fn remote(shell: &Shell, monitor: &gdk::Monitor) -> (gtk::Box, Subscription) {
    let group = section(&["remote"]);
    group.append(&shell.icon(Icon::Server));
    let name = label("", &["link-name"]);
    name.set_max_width_chars(32);
    name.set_ellipsize(gtk::pango::EllipsizeMode::Middle);
    group.append(&name);
    let (root, monitor, shell2) = (group.clone(), monitor.clone(), shell.clone());
    let shown = RefCell::new((None, Vec::new()));
    let subscription = shell.view.subscribe(move |view: &View| {
        let output =
            view.outputs.iter().find(|output| Some(output.name.as_str()) == monitor.connector().as_deref());
        let target = output.and_then(|output| output.remote.as_ref()).map(Target::endpoint);
        root.set_visible(target.is_some());
        if shown.borrow().0 == target {
            return;
        }
        let watches = target.as_ref().map(|target| server(&shell2, target, &root, &name)).unwrap_or_default();
        *shown.borrow_mut() = (target, watches);
    });
    (group, subscription)
}

fn server(shell: &Shell, target: &Target, group: &gtk::Box, name: &gtk::Label) -> Vec<Subscription> {
    let port = target.port.map(|port| format!(":{port}")).unwrap_or_default();
    let login = shell.remotes.login(target);
    let connection = shell.remotes.get(target);
    let refresh = {
        let (group, name, login, connection) =
            (group.clone(), name.clone(), login.clone(), connection.clone());
        Rc::new(move || {
            let text = format!("{}{port}", login.get());
            let link = connection.as_ref().map(|connection| connection.link.get()).unwrap_or_default();
            let state = match link {
                ssh::Link::Connecting => tr!("Connecting…"),
                ssh::Link::Connected => tr!("Connected"),
                ssh::Link::Unreachable => tr!("Unreachable"),
            };
            set_class(&group, "connected", link == ssh::Link::Connected);
            set_class(&group, "unreachable", link == ssh::Link::Unreachable);
            group.set_tooltip_text(Some(&format!("SSH · {text} · {state}")));
            name.set_text(&text);
        })
    };
    let again = Rc::clone(&refresh);
    let mut watches = vec![login.subscribe(move |_| refresh())];
    watches.extend(connection.map(|connection| connection.link.subscribe(move |_| again())));
    watches
}

fn inbox(shell: &Shell, monitor: &gdk::Monitor) -> (gtk::Button, [Subscription; 2]) {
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
fn lamps(shell: &Shell) -> (gtk::Box, Vec<Subscription>) {
    let idle = shell.theme.metrics.show_idle;
    let group = section(&["lamps"]);
    let screen = shell.icon(Icon::Screencast);
    screen.add_css_class("lamp");
    screen.add_css_class("screen");
    let microphone = lamp(shell, "microphone");
    let camera = lamp(shell, "camera");
    group.append(&screen);
    group.append(&microphone);
    group.append(&camera);
    let fit = {
        let (group, lamps) = (
            group.clone(),
            [screen.clone().upcast(), microphone.clone().upcast(), camera.clone().upcast::<gtk::Widget>()],
        );
        Rc::new(move || group.set_visible(lamps.iter().any(|lamp| lamp.get_visible())))
    };
    let changed = Rc::clone(&fit);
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
            changed();
        })
    };
    let shared = Rc::clone(&show);
    let casts =
        [shell.screencast.subscribe(move |_| show()), shell.waterfall.status.subscribe(move |_| shared())];
    let (themed, changed) = (shell.clone(), Rc::clone(&fit));
    let sound = shell.sound.state.subscribe(move |reading: &Reading<Audio>| {
        let state =
            reading.ready().and_then(|audio| Some((audio.recording, audio.current(Direction::Input)?.muted)));
        let (recording, muted) = state.unwrap_or_default();
        let icon = if muted { Icon::MicrophoneMuted } else { Icon::Microphone };
        microphone.set_icon_name(themed.theme.icon(icon));
        set_class(&microphone, "live", recording && !muted);
        let text = match (state, recording, muted) {
            (None, ..) => tr!("There is no microphone"),
            (_, true, false) => tr!("The microphone is in use"),
            (_, _, true) => tr!("The microphone is muted"),
            (_, false, false) => tr!("The microphone is on"),
        };
        describe(&themed, &microphone, "microphone", &text);
        microphone.set_sensitive(state.is_some());
        microphone.set_visible(idle || recording || muted);
        changed();
    });
    let refresh = {
        let shell = shell.clone();
        Rc::new(move || {
            let (enabled, live) = (shell.camera.enabled.get(), shell.camera.live.get());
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
            fit();
        })
    };
    let again = Rc::clone(&refresh);
    let cameras =
        [shell.camera.enabled.subscribe(move |_| refresh()), shell.camera.live.subscribe(move |_| again())];
    (group, casts.into_iter().chain([sound]).chain(cameras).collect())
}

fn lamp(shell: &Shell, name: &'static str) -> gtk::Button {
    let lamp =
        gtk::Button::builder().css_classes(["flat", "bar-button", "lamp", name]).focusable(false).build();
    let shell = shell.clone();
    lamp.connect_clicked(move |_| shell.shortcut(name));
    lamp
}

/// Say what a button shows, to a pointer and to a screen reader.
pub fn describe(shell: &Shell, button: &gtk::Button, action: &str, text: &str) {
    button.set_tooltip_text(Some(&shell.keys.hint(action, text)));
    button.update_property(&[gtk::accessible::Property::Label(text)]);
}

fn keyboard(shell: &Shell, monitor: &gdk::Monitor) -> (gtk::Button, Subscription) {
    let button = action(shell, monitor, "keyboard", Icon::Keyboard, &tr!("Keyboard Layout"));
    let code = label("", &["layout-code"]);
    button.set_child(Some(&code));
    let (root, shell2) = (button.clone(), shell.clone());
    let subscription = shell.view.subscribe(move |view: &View| {
        let layout = view.layout.as_ref();
        root.set_visible(layout.is_some());
        if let Some((short, name)) = layout {
            code.set_text(short);
            root.set_tooltip_text(Some(&shell2.keys.hint("keyboard", name)));
        }
    });
    (button, subscription)
}

fn battery(shell: &Shell, monitor: &gdk::Monitor) -> (gtk::Button, gtk::Label, Subscription) {
    let button = action(shell, monitor, "power", Icon::PowerOff, &tr!("Power Mode"));
    let line = gtk::Box::new(gtk::Orientation::Horizontal, 0);
    let image = gtk::Image::new();
    let percent = label("", &["numeric"]);
    percent.set_visible(shell.settings.top_bar.battery.show_percentage);
    line.append(&image);
    line.append(&percent);
    button.set_child(Some(&line));
    button.add_css_class("battery");
    let (root, text, keys) = (button.clone(), percent.clone(), shell.clone());
    let subscription = shell.battery.subscribe(move |reading: &Reading<Battery>| {
        let Some(battery) = reading.ready() else { return root.set_visible(false) };
        image.set_icon_name(Some(&battery.icon()));
        text.set_text(&tr!("{n}%", n = battery.percent));
        set_class(&root, "low", battery.low());
        root.set_tooltip_text(Some(&keys.keys.hint("power", &charge(battery))));
        root.set_visible(true);
    });
    (button, percent, subscription)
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

/// Wakes once a minute, on the minute.
struct Clock {
    label: gtk::Label,
    date: bool,
    shows_date: Rc<std::cell::Cell<bool>>,
    timer: Rc<RefCell<Option<glib::SourceId>>>,
}

impl Clock {
    fn new(date: bool) -> Self {
        let label = gtk::Label::builder().css_classes(["clock", "numeric", "heading"]).build();
        let clock = Self { label, date, shows_date: Rc::default(), timer: Rc::default() };
        tick(&clock.label, &clock.shows_date, &clock.timer);
        clock
    }

    fn fit(&self, room: bool) {
        self.shows_date.set(self.date && room);
        write(&self.label, self.shows_date.get());
    }
}

impl Drop for Clock {
    fn drop(&mut self) {
        if let Some(timer) = self.timer.take() {
            timer.remove();
        }
    }
}

fn write(label: &gtk::Label, date: bool) -> Option<f64> {
    let now = glib::DateTime::now_local().ok()?;
    let format = if date { tr!("%d %b  %H:%M") } else { "%H:%M".into() };
    label.set_text(&now.format(&format).ok()?);
    label.set_tooltip_text(now.format(&tr!("%A, %d %B %Y · %Z")).ok().as_deref());
    Some(now.seconds())
}

fn tick(label: &gtk::Label, date: &Rc<std::cell::Cell<bool>>, timer: &Rc<RefCell<Option<glib::SourceId>>>) {
    let seconds = write(label, date.get()).unwrap_or(0.0);
    // Follow the wall clock, so a suspended or adjusted clock catches up at the next tick.
    let wait = std::time::Duration::from_secs_f64((60.0 - seconds).clamp(0.05, 60.0));
    let (label, date, slot) = (label.clone(), Rc::clone(date), Rc::clone(timer));
    *timer.borrow_mut() = Some(glib::timeout_add_local_once(wait, move || {
        slot.take();
        tick(&label, &date, &slot);
    }));
}
