//! Radios, brightness and sound, laid out like GNOME's quick settings.

use super::{
    frame::{self, Width},
    label, set_class,
};
use crate::{app::Msg, shell::Shell};
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::{
    Reading, Subscription,
    audio::{Audio, Direction},
    network::Link,
};
use atowm_theme::Icon;
use gtk::glib;
use std::{cell::Cell, rc::Rc};

pub fn dialog(shell: &Shell) -> adw::Dialog {
    let content =
        gtk::Box::builder().orientation(gtk::Orientation::Vertical).css_classes(["control-panel"]).build();
    let tiles = gtk::FlowBox::builder()
        .homogeneous(true)
        .min_children_per_line(1)
        .max_children_per_line(2)
        .selection_mode(gtk::SelectionMode::None)
        .css_classes(["tiles"])
        .build();
    content.append(&tiles);
    let mut watches = Vec::new();
    for (tile, watch) in [wifi(shell), bluetooth(shell), quiet(shell)] {
        // The tile takes the focus, not the cell around it.
        let cell = gtk::FlowBoxChild::builder().child(&tile.button).focusable(false).build();
        tile.button.bind_property("visible", &cell, "visible").sync_create().build();
        tiles.append(&cell);
        watches.extend(watch);
    }
    let (row, watch) = brightness(shell);
    content.append(&row);
    watches.push(watch);
    for direction in [Direction::Output, Direction::Input] {
        let (row, watch) = volume(shell, direction);
        content.append(&row);
        watches.push(watch);
    }
    let title = tr!("System Controls");
    let hints =
        [("Tab", tr!("Move")), ("Space", tr!("Toggle")), ("←→", tr!("Adjust")), ("Esc", tr!("Close"))];
    let (page, _) = frame::page(shell, &title, "", &content, &frame::footer(&hints, &[]));
    let dialog = frame::dialog(shell, &title, Width::Regular, &page);
    let watches = Cell::new(Some(watches));
    dialog.connect_closed(move |_| drop(watches.take()));
    dialog
}

struct Tile {
    button: gtk::ToggleButton,
    detail: gtk::Label,
    /// The state is catching up with the service, not with a click.
    syncing: Rc<Cell<bool>>,
}

impl Tile {
    fn new(shell: &Shell, icon: Icon, title: &str) -> Self {
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        let image = shell.icon(icon);
        image.add_css_class("tile-icon");
        line.append(&image);
        let text = gtk::Box::builder()
            .orientation(gtk::Orientation::Vertical)
            .valign(gtk::Align::Center)
            .css_classes(["tile-text"])
            .build();
        text.append(&label(title, &["title", "heading"]));
        let detail = label("", &["detail", "caption"]);
        detail.set_visible(false);
        text.append(&detail);
        line.append(&text);
        let button = gtk::ToggleButton::builder().child(&line).css_classes(["tile"]).build();
        button.update_property(&[gtk::accessible::Property::Label(title)]);
        Self { button, detail, syncing: Rc::default() }
    }

    fn show(&self) -> impl Fn(bool, &str) + 'static {
        let (button, detail, syncing) = (self.button.clone(), self.detail.clone(), Rc::clone(&self.syncing));
        move |on, text| {
            syncing.set(true);
            button.set_active(on);
            syncing.set(false);
            detail.set_text(text);
            detail.set_visible(!text.is_empty());
        }
    }

    /// Run a change. Put the switch back if the service refuses it.
    fn connect<F>(&self, shell: &Shell, problem: String, change: impl Fn(Shell, bool) -> F + 'static)
    where
        F: Future<Output = anyhow::Result<()>> + 'static,
    {
        let (shell, syncing) = (shell.clone(), Rc::clone(&self.syncing));
        self.button.connect_toggled(move |button| {
            if syncing.get() {
                return;
            }
            let on = button.is_active();
            let (change, button, syncing) = (change(shell.clone(), on), button.clone(), Rc::clone(&syncing));
            let (shell, problem) = (shell.clone(), problem.clone());
            glib::spawn_future_local(async move {
                if let Err(error) = change.await {
                    shell.send(Msg::Problem(problem, error.to_string()));
                    syncing.set(true);
                    button.set_active(!on);
                    syncing.set(false);
                }
            });
        });
    }
}

fn wifi(shell: &Shell) -> (Tile, Vec<Subscription>) {
    let tile = Tile::new(shell, Icon::Wifi, &tr!("Wi-Fi"));
    let (show, button, network) = (tile.show(), tile.button.clone(), shell.network.clone());
    let refresh = Rc::new(move || {
        let on = network.wifi.get();
        button.set_visible(on.ready().is_some());
        let name = match network.link.get() {
            Reading::Ready(Link::Wireless { ssid, .. }) => ssid,
            _ => String::new(),
        };
        show(on.ready() == Some(&true), &name);
    });
    let again = Rc::clone(&refresh);
    let watches = vec![
        shell.network.wifi.subscribe(move |_| refresh()),
        shell.network.link.subscribe(move |_| again()),
    ];
    tile.connect(shell, tr!("Cannot change Wi-Fi"), |shell, on| async move {
        shell.network.enable_wifi(on).await
    });
    (tile, watches)
}

fn bluetooth(shell: &Shell) -> (Tile, Vec<Subscription>) {
    let tile = Tile::new(shell, Icon::Bluetooth, &tr!("Bluetooth"));
    let (show, button) = (tile.show(), tile.button.clone());
    let watch = shell.bluetooth.state.subscribe(move |reading| {
        button.set_visible(reading.ready().is_some());
        if let Some(adapter) = reading.ready() {
            show(adapter.powered, &adapter.connected.join(", "));
        }
    });
    tile.connect(shell, tr!("Cannot change Bluetooth"), |shell, on| async move {
        shell.bluetooth.power(on).await
    });
    (tile, vec![watch])
}

fn quiet(shell: &Shell) -> (Tile, Vec<Subscription>) {
    let tile = Tile::new(shell, Icon::Suspend, &tr!("Do Not Disturb"));
    let show = tile.show();
    let watch = shell.notifications.quiet.subscribe(move |quiet| show(*quiet, ""));
    let state = shell.notifications.quiet.clone();
    tile.button.connect_toggled(move |button| state.set(button.is_active()));
    (tile, vec![watch])
}

/// An icon, a slider and an optional choice of device.
struct Level {
    root: gtk::Box,
    button: gtk::Button,
    scale: gtk::Scale,
    syncing: Rc<Cell<bool>>,
}

impl Level {
    fn new(shell: &Shell, icon: Icon, title: &str) -> Self {
        let root = gtk::Box::builder().css_classes(["level"]).build();
        let button = gtk::Button::builder()
            .icon_name(shell.theme.icon(icon))
            .css_classes(["flat", "level-icon"])
            .valign(gtk::Align::Center)
            .build();
        let scale = gtk::Scale::with_range(gtk::Orientation::Horizontal, 0.0, 1.0, 0.05);
        scale.set_hexpand(true);
        scale.set_draw_value(false);
        scale.update_property(&[gtk::accessible::Property::Label(title)]);
        root.append(&button);
        root.append(&scale);
        root.set_visible(false);
        Self { root, button, scale, syncing: Rc::default() }
    }

    fn connect(&self, change: impl Fn(f64) + 'static) {
        let syncing = Rc::clone(&self.syncing);
        self.scale.connect_value_changed(move |scale| {
            if !syncing.get() {
                change(scale.value());
            }
        });
    }

    fn show(&self) -> impl Fn(f64) + 'static {
        let (scale, syncing) = (self.scale.clone(), Rc::clone(&self.syncing));
        move |value| {
            // Leave the handle alone while the user holds it.
            if scale.state_flags().contains(gtk::StateFlags::ACTIVE) {
                return;
            }
            syncing.set(true);
            scale.set_value(value);
            syncing.set(false);
        }
    }
}

fn brightness(shell: &Shell) -> (gtk::Box, Subscription) {
    let level = Level::new(shell, Icon::Brightness, &tr!("Brightness"));
    level.button.set_can_target(false);
    level.button.set_focusable(false);
    let (show, root) = (level.show(), level.root.clone());
    let watch = shell.brightness.level.subscribe(move |reading| {
        root.set_visible(reading.ready().is_some());
        if let Some(value) = reading.ready() {
            show(*value);
        }
    });
    let service = shell.brightness.clone();
    level.connect(move |value| service.set(value));
    (level.root, watch)
}

fn volume(shell: &Shell, direction: Direction) -> (gtk::Box, Subscription) {
    let (icon, title) = match direction {
        Direction::Output => (Icon::VolumeHigh, tr!("Volume")),
        Direction::Input => (Icon::Microphone, tr!("Microphone")),
    };
    let level = Level::new(shell, icon, &title);
    let device = gtk::MenuButton::builder()
        .always_show_arrow(true)
        .css_classes(["flat", "device"])
        .valign(gtk::Align::Center)
        .build();
    let name = label("", &["caption"]);
    name.set_max_width_chars(16);
    name.set_width_chars(10);
    device.set_child(Some(&name));
    level.root.append(&device);

    let current: Rc<Cell<bool>> = Rc::default();
    let (show, root, button) = (level.show(), level.root.clone(), level.button.clone());
    let (themed, muted) = (shell.clone(), Rc::clone(&current));
    let watch = shell.sound.state.subscribe(move |reading: &Reading<Audio>| {
        let endpoint = reading.ready().and_then(|audio| audio.current(direction));
        root.set_visible(endpoint.is_some());
        let (Some(audio), Some(endpoint)) = (reading.ready(), endpoint) else { return };
        muted.set(endpoint.muted);
        show(endpoint.volume.min(1.0));
        set_class(&root, "muted", endpoint.muted);
        let icon = match (direction, endpoint.muted) {
            (Direction::Input, false) => Icon::Microphone,
            (Direction::Input, true) => Icon::MicrophoneMuted,
            (Direction::Output, true) => Icon::VolumeMuted,
            (Direction::Output, false) if endpoint.volume < 0.5 => Icon::VolumeLow,
            (Direction::Output, false) => Icon::VolumeHigh,
        };
        button.set_icon_name(themed.theme.icon(icon));
        let text = if endpoint.muted { tr!("Unmute") } else { tr!("Mute") };
        button.set_tooltip_text(Some(&text));
        name.set_text(&endpoint.label);
        device.set_tooltip_text(Some(&endpoint.label));
        // One device leaves nothing to choose.
        device.set_visible(audio.all(direction).len() > 1);
        device.set_popover(Some(&devices(&themed, audio, direction)));
    });
    let sound = shell.sound.clone();
    level.button.connect_clicked(move |_| sound.mute(direction, !current.get()));
    let sound = shell.sound.clone();
    level.connect(move |value| sound.set_volume(direction, value));
    (level.root, watch)
}

fn devices(shell: &Shell, audio: &Audio, direction: Direction) -> gtk::Popover {
    let popover = gtk::Popover::builder().css_classes(["menu"]).build();
    let list = gtk::Box::new(gtk::Orientation::Vertical, 0);
    let chosen = audio.current(direction).map(|endpoint| endpoint.name.clone());
    let mut group: Option<gtk::CheckButton> = None;
    for endpoint in audio.all(direction) {
        let choice = gtk::CheckButton::builder()
            .label(&endpoint.label)
            .active(chosen.as_ref() == Some(&endpoint.name))
            .build();
        choice.set_group(group.as_ref());
        let (sound, name, menu) = (shell.sound.clone(), endpoint.name.clone(), popover.downgrade());
        choice.connect_toggled(move |choice| {
            if choice.is_active() {
                sound.select(direction, &name);
                if let Some(menu) = menu.upgrade() {
                    menu.popdown();
                }
            }
        });
        list.append(&choice);
        group.get_or_insert(choice);
    }
    popover.set_child(Some(&list));
    popover
}
