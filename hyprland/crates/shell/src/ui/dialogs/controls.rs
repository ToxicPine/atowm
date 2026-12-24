//! Radios, brightness and sound, laid out like GNOME's quick settings.

use crate::{
    shell::Shell,
    ui::kit::{
        frame::{self, Hints, Page, Width},
        label, lines, set_class,
    },
};
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::{
    Reading, State, Subscription,
    audio::{Audio, Direction},
    network::{Block, Link},
};
use atowm_theme::Icon;
use gtk::glib;
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
};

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
    for (tile, watch) in [wifi(shell), bluetooth(shell), mobile(shell), quiet(shell)] {
        // The tile takes the focus, not the cell around it.
        let cell = gtk::FlowBoxChild::builder().child(&tile.button).focusable(false).build();
        tile.button.bind_property("visible", &cell, "visible").sync_create().build();
        tiles.append(&cell);
        watches.extend(watch);
    }
    // The sliders end at the same place, and so do the menus beside them.
    let menus = gtk::SizeGroup::new(gtk::SizeGroupMode::Horizontal);
    let (row, watch) = brightness(shell, &menus);
    content.append(&row);
    watches.extend(watch);
    for direction in [Direction::Output, Direction::Input] {
        let (row, watch) = volume(shell, direction, &menus);
        content.append(&row);
        watches.push(watch);
    }
    let title = tr!("System Controls");
    let hints = Hints::default();
    let page = Page::new(shell, &title, "", &content, &hints, None);
    hints.set(vec![
        ("Tab", tr!("Move")),
        ("Space", tr!("Toggle")),
        ("←→", tr!("Adjust")),
        ("Esc", tr!("Close")),
    ]);
    let dialog = frame::dialog(shell, &title, Width::Regular, &page.root);
    let watches = Cell::new(Some(watches));
    dialog.connect_closed(move |_| drop(watches.take()));
    dialog
}

struct Tile {
    button: gtk::ToggleButton,
    title: String,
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
        let text = lines();
        text.append(&label(title, &["title", "heading"]));
        let detail = label("", &["detail", "caption"]);
        detail.set_visible(false);
        text.append(&detail);
        line.append(&text);
        let button = gtk::ToggleButton::builder().child(&line).css_classes(["tile"]).build();
        Self { button, title: title.to_owned(), detail, syncing: Rc::default() }
    }

    /// Draw whether it is on, with a detail. A machine without it hides it, or greys it out.
    fn show(&self, shell: &Shell) -> impl Fn(Reading<(bool, String)>) + 'static {
        let (button, detail, syncing) = (self.button.clone(), self.detail.clone(), Rc::clone(&self.syncing));
        let (idle, title) = (shell.theme.layout.show_idle, self.title.clone());
        move |reading| {
            let ready = reading.ready().is_some();
            let (on, text) = match reading {
                Reading::Ready(state) => state,
                Reading::Unknown => (false, tr!("Checking…")),
                Reading::Unavailable => (false, tr!("Not available")),
                Reading::Failed(reason) => (false, reason),
            };
            syncing.set(true);
            button.set_active(on);
            syncing.set(false);
            button.set_sensitive(ready);
            button.set_visible(ready || idle);
            detail.set_visible(!text.is_empty());
            detail.set_text(&text);
            let name = if text.is_empty() { title.clone() } else { format!("{title}, {text}") };
            button.update_property(&[gtk::accessible::Property::Label(&name)]);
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
                    shell.report(problem, &error);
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
    let (show, network) = (tile.show(shell), shell.network.clone());
    let refresh = Rc::new(move || {
        let name = match network.link.get() {
            Reading::Ready(Link::Wireless { ssid, .. }) => ssid,
            _ => String::new(),
        };
        show(network.wifi.get().map(|on| (on, name)));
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

fn mobile(shell: &Shell) -> (Tile, Vec<Subscription>) {
    let tile = Tile::new(shell, Icon::Mobile, &tr!("Mobile Data"));
    let (show, button) = (tile.show(shell), tile.button.clone());
    let watch = shell.network.mobile.subscribe(move |reading| {
        show(reading.clone().map(|mobile| {
            let detail = match mobile.blocked {
                Some(Block::Hardware) => tr!("Blocked by a hardware switch"),
                Some(Block::Networking) => tr!("Networking is off"),
                None if !mobile.on => String::new(),
                None if mobile.connection.is_empty() => tr!("Not Connected"),
                None => mobile.connection.join(" · "),
            };
            (mobile.on && mobile.blocked.is_none(), detail)
        }));
        button.set_sensitive(reading.ready().is_some_and(|mobile| mobile.blocked.is_none()));
    });
    tile.connect(shell, tr!("Cannot change mobile data"), |shell, on| async move {
        shell.network.enable_mobile(on).await
    });
    (tile, vec![watch])
}

fn bluetooth(shell: &Shell) -> (Tile, Vec<Subscription>) {
    let tile = Tile::new(shell, Icon::Bluetooth, &tr!("Bluetooth"));
    let show = tile.show(shell);
    let watch = shell.bluetooth.state.subscribe(move |reading| {
        show(reading.clone().map(|adapter| (adapter.powered, adapter.connected.join(", "))));
    });
    tile.connect(shell, tr!("Cannot change Bluetooth"), |shell, on| async move {
        shell.bluetooth.power(on).await
    });
    (tile, vec![watch])
}

fn quiet(shell: &Shell) -> (Tile, Vec<Subscription>) {
    let tile = Tile::new(shell, Icon::Suspend, &tr!("Do Not Disturb"));
    let show = tile.show(shell);
    let watch =
        shell.notifications.quiet.subscribe(move |quiet| show(Reading::Ready((*quiet, String::new()))));
    let state = shell.notifications.quiet.clone();
    tile.button.connect_toggled(move |button| state.set(button.is_active()));
    (tile, vec![watch])
}

fn percent(level: f64) -> String {
    tr!("{percent}%", percent = (level * 100.0).round())
}

/// An icon, a slider and an optional choice of device.
struct Level {
    root: gtk::Box,
    button: gtk::Button,
    scale: gtk::Scale,
    title: String,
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
        Self { root, button, scale, title: title.to_owned(), syncing: Rc::default() }
    }

    fn connect(&self, change: impl Fn(f64) + 'static) {
        let syncing = Rc::clone(&self.syncing);
        let title = self.title.clone();
        self.scale.connect_value_changed(move |scale| {
            scale.set_tooltip_text(Some(&format!("{title} · {}", percent(scale.value()))));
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

fn brightness(shell: &Shell, menus: &gtk::SizeGroup) -> (gtk::Box, Vec<Subscription>) {
    let level = Level::new(shell, Icon::Brightness, &tr!("Brightness"));
    level.button.set_can_target(false);
    level.button.set_focusable(false);
    let (show, root, menu) = (level.show(), level.root.clone(), Menu::new(&level.root, menus));
    // It starts with the display that has the keyboard.
    let focused = shell.view.with(|view| view.focused_output().map(|output| output.name.clone()));
    let wanted = State::new(focused);
    let shown: Rc<RefCell<Option<String>>> = Rc::default();
    let draw = {
        let (shell, wanted, shown) = (shell.clone(), wanted.clone(), Rc::clone(&shown));
        Rc::new(move || {
            let mut displays = shell.brightness.displays.get();
            displays.retain(|display| !matches!(display.level, Reading::Unknown | Reading::Unavailable));
            displays.sort_by_key(|display| (!display.builtin, display.output.clone()));
            let wanted_output = wanted.get();
            let current = displays
                .iter()
                .find(|display| Some(&display.output) == wanted_output.as_ref())
                .or(displays.first());
            *shown.borrow_mut() = current.map(|display| display.output.clone());
            root.set_visible(current.is_some());
            let Some(current) = current else { return menu.clear() };
            root.set_sensitive(current.level.ready().is_some());
            root.set_tooltip_text(match &current.level {
                Reading::Failed(reason) => Some(reason),
                _ => None,
            });
            if let Some(value) = current.level.ready() {
                show(*value);
            }
            let options = displays.iter().map(|display| MenuItem {
                id: display.output.clone(),
                label: if display.builtin { tr!("Built-in display") } else { display.name.clone() },
                level: display.level.ready().copied(),
                chosen: display.output == current.output,
            });
            let wanted = wanted.clone();
            menu.fill(options.collect(), move |output| wanted.set(Some(output.to_owned())));
        })
    };
    let again = Rc::clone(&draw);
    let watches =
        vec![shell.brightness.displays.subscribe(move |_| draw()), wanted.subscribe(move |_| again())];
    let service = shell.brightness.clone();
    level.connect(move |value| {
        let output = shown.borrow().clone();
        if let Some(output) = output {
            service.set(&output, value);
        }
    });
    (level.root, watches)
}

fn volume(shell: &Shell, direction: Direction, menus: &gtk::SizeGroup) -> (gtk::Box, Subscription) {
    let (icon, title) = match direction {
        Direction::Output => (Icon::VolumeHigh, tr!("Volume")),
        Direction::Input => (Icon::Microphone, tr!("Microphone")),
    };
    let level = Level::new(shell, icon, &title);
    let menu = Menu::new(&level.root, menus);

    let current: Rc<Cell<bool>> = Rc::default();
    let (show, root, button) = (level.show(), level.root.clone(), level.button.clone());
    let (themed, muted) = (shell.clone(), Rc::clone(&current));
    let watch = shell.sound.state.subscribe(move |reading: &Reading<Audio>| {
        let endpoint = reading.ready().and_then(|audio| audio.current(direction));
        root.set_visible(endpoint.is_some());
        let (Some(audio), Some(endpoint)) = (reading.ready(), endpoint) else { return menu.clear() };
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
        let options = audio.all(direction).iter().map(|other| MenuItem {
            id: other.name.clone(),
            label: other.label.clone(),
            level: Some(other.volume),
            chosen: other.name == endpoint.name,
        });
        let sound = themed.sound.clone();
        menu.fill(options.collect(), move |name| sound.select(direction, name));
    });
    let sound = shell.sound.clone();
    level.button.connect_clicked(move |_| sound.mute(direction, !current.get()));
    let sound = shell.sound.clone();
    level.connect(move |value| sound.set_volume(direction, value));
    (level.root, watch)
}

/// The device that a slider moves, and a menu of the others. While any slider has a choice of
/// devices, they all name theirs, so that they stay equally long.
struct Menu {
    button: gtk::MenuButton,
    name: gtk::Label,
    all: gtk::SizeGroup,
}

struct MenuItem {
    id: String,
    label: String,
    level: Option<f64>,
    chosen: bool,
}

impl Menu {
    fn new(root: &gtk::Box, all: &gtk::SizeGroup) -> Self {
        let button = gtk::MenuButton::builder()
            .css_classes(["flat", "device"])
            .sensitive(false)
            .visible(false)
            .valign(gtk::Align::Center)
            .build();
        let name = label("", &["caption"]);
        // The same width for every name. A longer one ends in an ellipsis.
        name.set_width_chars(14);
        name.set_max_width_chars(14);
        button.set_child(Some(&name));
        root.append(&button);
        all.add_widget(&button);
        Self { button, name, all: all.clone() }
    }

    fn clear(&self) {
        self.offer(false);
    }

    fn offer(&self, choice: bool) {
        self.button.set_sensitive(choice);
        self.button.set_always_show_arrow(choice);
        let all = self.all.widgets();
        let shown = all.iter().any(|button| button.get_sensitive());
        for button in all {
            button.set_visible(shown);
        }
    }

    fn fill(&self, items: Vec<MenuItem>, choose: impl Fn(&str) + 'static) {
        self.offer(items.len() > 1);
        let current = items.iter().find(|item| item.chosen).map(|item| item.label.as_str());
        self.name.set_text(current.unwrap_or_default());
        self.button.set_tooltip_text(current);
        let choose: Rc<dyn Fn(&str)> = Rc::new(choose);
        // A slider in motion fills this many times a second, so build the menu when it opens.
        self.button.set_create_popup_func(move |button| button.set_popover(Some(&popover(&items, &choose))));
    }
}

fn popover(items: &[MenuItem], choose: &Rc<dyn Fn(&str)>) -> gtk::Popover {
    let popover = gtk::Popover::builder().css_classes(["menu"]).build();
    let list = gtk::Box::new(gtk::Orientation::Vertical, 0);
    let mut group: Option<gtk::CheckButton> = None;
    for item in items {
        let line = gtk::Box::builder().css_classes(["device-row"]).build();
        let title = label(&item.label, &[]);
        title.set_hexpand(true);
        title.set_max_width_chars(32);
        line.append(&title);
        if let Some(level) = item.level {
            line.append(&label(&percent(level), &["dimmed", "numeric"]));
        }
        let choice = gtk::CheckButton::builder().child(&line).active(item.chosen).build();
        choice.set_group(group.as_ref());
        let (choose, menu, id) = (Rc::clone(choose), popover.downgrade(), item.id.clone());
        choice.connect_toggled(move |choice| {
            if choice.is_active() {
                if let Some(menu) = menu.upgrade() {
                    menu.popdown();
                }
                choose(&id);
            }
        });
        list.append(&choice);
        group.get_or_insert(choice);
    }
    popover.set_child(Some(&list));
    popover
}
