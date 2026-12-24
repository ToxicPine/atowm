//! Numbers on the panes or tabs of the focused monitor.

use super::guide::PAGE;
use crate::{
    shell::Shell,
    ui::kit::{label, pictures, set_class, surface},
};
use atowm_core::target::RemoteSession;
use atowm_hypr::{Node, Rect};
use atowm_i18n::tr;
use gtk::{gdk, glib, prelude::*};
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};
use std::{cell::Cell, time::Duration};

/// The largest picture of an application, and the smallest worth showing.
const PICTURE: (i32, i32) = (12, 72);
/// A title with less room than this cannot show a number.
const TITLE: (i32, i32) = (48, 20);
/// A keyboard that disconnects never reports that Super was released.
const PATIENCE: Duration = Duration::from_secs(15);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Panes,
    Tabs,
}

struct Target {
    /// The window that gets the keyboard.
    window: u64,
    title: String,
    /// The pane or the title, relative to the monitor.
    area: Option<Rect>,
}

pub struct Targets {
    shell: Shell,
    window: gtk::Window,
    canvas: gtk::Fixed,
    kind: Kind,
    all: Vec<Target>,
    index: usize,
    initial: usize,
    /// The widgets that show the current page's numbers.
    numbers: Vec<gtk::Widget>,
    timer: Cell<Option<glib::SourceId>>,
}

fn whole(a: Rect, b: Rect) -> Rect {
    let (x, y) = (a.x.min(b.x), a.y.min(b.y));
    let (right, bottom) = ((a.x + a.width).max(b.x + b.width), (a.y + a.height).max(b.y + b.height));
    Rect { x, y, width: right - x, height: bottom - y }
}

/// A child's title. Only a child of a group shares its strip with others.
fn title(parent: &Node, child: &Node) -> Option<Rect> {
    let deco = child.deco_rect;
    (deco.width > 0).then(|| Rect { x: parent.rect.x + deco.x, y: parent.rect.y + deco.y, ..deco })
}

/// The frames to dim: every visible window with its title, and each group as one.
fn frames(node: &Node, out: &mut Vec<Rect>) {
    for child in node.nodes.iter().chain(&node.floating_nodes) {
        if child.is_window() {
            if child.visible {
                out.push(title(node, child).map_or(child.rect, |title| whole(child.rect, title)));
            }
        } else if child.is_group() && child.windows().iter().any(|window| window.visible) {
            let strip = child.nodes.iter().filter_map(|tab| title(child, tab));
            out.push(strip.fold(child.rect, whole));
        } else {
            frames(child, out);
        }
    }
}

fn targets(tree: &Node, kind: Kind) -> (Vec<Target>, usize) {
    match kind {
        Kind::Panes => {
            let windows: Vec<_> = tree.windows().into_iter().filter(|window| window.visible).collect();
            let initial = windows.iter().position(|window| window.focused).unwrap_or(0);
            let target = |window: &Node| Target {
                window: window.id,
                title: window.name.clone().unwrap_or_default(),
                area: Some(window.rect),
            };
            (windows.into_iter().map(target).collect(), initial)
        }
        Kind::Tabs => {
            let Some((group, initial)) = tree.group() else { return (Vec::new(), 0) };
            let target = |tab: &Node| {
                let front = tab.front()?;
                let name = front.name.clone().filter(|name| !name.is_empty());
                let area = title(group, tab).filter(|area| area.width >= TITLE.0 && area.height >= TITLE.1);
                Some(Target { window: front.id, title: name.unwrap_or_else(|| tr!("Split")), area })
            };
            (group.nodes.iter().filter_map(target).collect(), initial)
        }
    }
}

impl Targets {
    /// None if there is nothing to choose from.
    pub fn open(
        shell: &Shell,
        kind: Kind,
        tree: &Node,
        monitor: &gdk::Monitor,
        viewer: impl Fn(u64) -> Option<RemoteSession>,
    ) -> Option<Self> {
        let origin = monitor.geometry();
        let local = |rect: Rect| Rect { x: rect.x - origin.x(), y: rect.y - origin.y(), ..rect };
        let (mut all, initial) = targets(tree, kind);
        if all.is_empty() {
            return None;
        }
        for target in &mut all {
            target.area = target.area.map(local);
        }

        let window = surface("guide", Layer::Overlay, &[Edge::Top, Edge::Bottom, Edge::Left, Edge::Right]);
        window.set_monitor(Some(monitor));
        window.set_exclusive_zone(-1);
        // Letters typed now must not reach the window behind.
        window.set_keyboard_mode(KeyboardMode::Exclusive);
        let keys = gtk::EventControllerKey::new();
        let sender = shell.clone();
        keys.connect_key_pressed(move |_, key, _, _| {
            let action = match key {
                gdk::Key::Escape => "hide-notifications",
                gdk::Key::Return | gdk::Key::KP_Enter => "guide-accept",
                gdk::Key::Left | gdk::Key::Up => "guide-previous",
                gdk::Key::Right | gdk::Key::Down => "guide-next",
                _ => match key.to_unicode().filter(char::is_ascii_digit) {
                    Some(digit) => {
                        sender.shortcut(&digit.to_string());
                        return glib::Propagation::Stop;
                    }
                    None => return glib::Propagation::Stop,
                },
            };
            sender.shortcut(action);
            glib::Propagation::Stop
        });
        window.add_controller(keys);

        // Frames can reach past the monitor. They must not enlarge the surface.
        let layers = gtk::Overlay::builder().child(&gtk::Box::default()).build();
        let shades = gtk::Fixed::new();
        let mut areas = Vec::new();
        frames(tree, &mut areas);
        for area in areas.into_iter().map(local) {
            let shade = gtk::Box::builder().css_classes(["guide-shade"]).build();
            shade.set_size_request(area.width, area.height);
            shades.put(&shade, area.x.into(), area.y.into());
        }
        for pane in tree.windows().into_iter().filter(|window| window.visible) {
            let area = local(pane.rect);
            let size = PICTURE.1.min(area.width / 2).min(area.height / 2);
            if size >= PICTURE.0 {
                let image = pictures::window(shell, &pane.app_id, viewer(pane.id).as_ref(), size);
                let middle = |start, room| f64::from(start + (room - size) / 2);
                shades.put(&image, middle(area.x, area.width), middle(area.y, area.height));
            }
        }
        layers.add_overlay(&shades);
        let canvas = gtk::Fixed::new();
        layers.add_overlay(&canvas);
        window.set_child(Some(&layers));

        let mut this = Self {
            shell: shell.clone(),
            window,
            canvas,
            kind,
            all,
            index: initial,
            initial,
            numbers: Vec::new(),
            timer: Cell::new(None),
        };
        this.watch();
        this.draw();
        this.window.present();
        Some(this)
    }

    /// Give up after a while, unless Super is still down.
    fn watch(&self) {
        let (shell, display) = (self.shell.clone(), gtk::prelude::WidgetExt::display(&self.window));
        self.timer.set(Some(glib::timeout_add_local(PATIENCE, move || {
            let keyboard = display.default_seat().and_then(|seat| seat.keyboard());
            let held = keyboard
                .is_some_and(|keyboard| keyboard.modifier_state().contains(gdk::ModifierType::SUPER_MASK));
            if !held {
                shell.shortcut("hide-notifications");
            }
            glib::ControlFlow::Continue
        })));
    }

    fn page(&self) -> usize {
        self.index / PAGE * PAGE
    }

    fn draw(&mut self) {
        while let Some(child) = self.canvas.first_child() {
            self.canvas.remove(&child);
        }
        let page: Vec<&Target> = self.all.iter().skip(self.page()).take(PAGE).collect();
        let badge = |number: usize| {
            let badge = label(self.shell.keys.badge(number), &["guide-number", "numeric"]);
            badge.set_xalign(0.5);
            badge.set_halign(gtk::Align::End);
            badge
        };
        // Narrow titles and those scrolled out of view still need visible numbers.
        let listed = self.kind == Kind::Tabs && page.iter().any(|target| target.area.is_none());
        let list = gtk::Box::builder()
            .orientation(gtk::Orientation::Vertical)
            .css_classes(["guide-list", "card"])
            .halign(gtk::Align::Center)
            .valign(gtk::Align::Center)
            .build();
        let mut numbers = Vec::new();
        for (index, target) in page.iter().enumerate() {
            let number = badge(index + 1);
            match target.area.filter(|_| !listed) {
                Some(area) => {
                    let cell = gtk::Overlay::builder().child(&gtk::Box::default()).build();
                    cell.set_size_request(area.width, area.height);
                    if self.kind == Kind::Panes {
                        number.set_css_classes(&["guide-number", "numeric", "pane", "title-2"]);
                        number.set_valign(gtk::Align::End);
                    } else {
                        number.add_css_class("tab");
                    }
                    cell.add_overlay(&number);
                    self.canvas.put(&cell, area.x.into(), area.y.into());
                }
                None => {
                    let line = gtk::Box::builder().css_classes(["guide-line"]).build();
                    let title = label(&target.title, &["title"]);
                    title.set_hexpand(true);
                    title.set_max_width_chars(34);
                    line.append(&title);
                    line.append(&number);
                    list.append(&line);
                }
            }
            numbers.push(number.upcast());
        }
        if listed {
            let area = gtk::Box::builder().build();
            let monitor = self.window.monitor().map(|monitor| monitor.geometry());
            let (width, height) = monitor.map_or((0, 0), |area| (area.width(), area.height()));
            area.set_size_request(width, height);
            list.set_hexpand(true);
            area.append(&list);
            self.canvas.put(&area, 0.0, 0.0);
        }
        self.numbers = numbers;
        self.mark();
    }

    fn mark(&self) {
        for (index, number) in self.numbers.iter().enumerate() {
            set_class(number, "target", self.page() + index == self.index);
        }
    }

    fn select(&mut self, index: usize) {
        let before = self.page();
        self.index = index;
        if before == self.page() {
            self.mark();
        } else {
            self.draw();
        }
    }

    pub fn step(&mut self, step: isize) {
        self.select((self.index as isize + step).rem_euclid(self.all.len() as isize) as usize);
    }

    pub fn next_page(&mut self) {
        if self.all.len() > PAGE {
            let next = self.page() + PAGE;
            self.select(if next < self.all.len() { next } else { 0 });
        }
    }

    /// The window with this number on the current page.
    pub fn numbered(&self, number: usize) -> Option<u64> {
        self.all.get(self.page() + number - 1).map(|target| target.window)
    }

    pub fn chosen(&self) -> u64 {
        self.all[self.index].window
    }

    /// Looking without choosing leaves the focus alone.
    pub fn moved(&self) -> bool {
        self.index != self.initial
    }
}

impl Drop for Targets {
    fn drop(&mut self) {
        if let Some(timer) = self.timer.take() {
            timer.remove();
        }
        self.window.destroy();
    }
}
