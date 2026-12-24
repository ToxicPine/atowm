//! One status bar per monitor. They all follow the same readings.
//!
//! ```text
//! bar                      the surface
//!   .bar
//!     .bar-start           as wide as the sidebar, with its button
//!     stack
//!       .bar-status        the usual bar
//!         .bar-end         what the machine is connected to
//!         .bar-end         everything else, up to the clock
//!           .bar-section   what belongs together
//!             .bar-item
//!       .workspace-title   the workspace, while Super is down
//! ```

mod clock;
mod indicators;
mod links;
mod section;

use super::{skydive, toggle, tray};
use crate::{
    app::Msg,
    session::Entry,
    shell::Shell,
    ui::kit::{arrive, monitor_width, set_class, surface, workspace},
};
use atowm_i18n::tr;
use atowm_services::Subscription;
use atowm_theme::Icon;
use clock::Clock;
use gtk::{gdk, prelude::*};
use gtk4_layer_shell::{Edge, Layer, LayerShell};
use relm4::{ComponentParts, ComponentSender, SimpleComponent};
pub use section::{line, section};
use std::{cell::Cell, rc::Rc};

/// With less room than this beside the sidebar, the bar tightens its gaps, drops the date, then
/// drops names.
const COMPACT: i32 = 576;
const DATE: i32 = 520;
const NARROW: i32 = 440;

/// How long the bar takes to change into the workspace's title.
const TURN: u32 = 90;

#[derive(Debug)]
pub enum Input {
    /// The monitor or the sidebar changed.
    Resized,
    /// The guide or the workspaces changed.
    Title,
}

pub struct Bar {
    shell: Shell,
    window: gtk::Window,
    bar: gtk::Box,
    pages: gtk::Stack,
    status: gtk::Box,
    /// The workspace in the bar while Super is down, and its number.
    title: Option<(Rc<Entry>, Option<usize>)>,
    network: links::Network,
    battery: Option<indicators::Level>,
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
        surface("bar", Layer::Top, &[Edge::Top, Edge::Left, Edge::Right])
    }

    fn init(
        (shell, monitor): Self::Init,
        window: gtk::Window,
        sender: ComponentSender<Self>,
    ) -> ComponentParts<Self> {
        window.set_monitor(Some(&monitor));
        window.auto_exclusive_zone_enable();
        let bar = gtk::Box::builder().css_classes(["bar"]).build();
        window.set_child(Some(&bar));
        arrive(&shell, &window);
        let mut subscriptions = Vec::new();

        let (start, subscription) = start(&shell, &monitor);
        subscriptions.push(subscription);
        bar.append(&start);
        let status = gtk::Box::builder().css_classes(["bar-status"]).build();
        let pages = gtk::Stack::builder()
            .hexpand(true)
            .hhomogeneous(false)
            .transition_type(gtk::StackTransitionType::Crossfade)
            .build();
        pages.add_child(&status);
        // A title is made for one workspace and goes once it is out of sight.
        let kept = status.clone();
        pages.connect_transition_running_notify(move |pages| {
            if !pages.is_transition_running() {
                let shown = pages.visible_child();
                let children = std::iter::successors(pages.first_child(), |child| child.next_sibling());
                for child in children.collect::<Vec<_>>() {
                    if child != *kept.upcast_ref::<gtk::Widget>() && Some(&child) != shown.as_ref() {
                        pages.remove(&child);
                    }
                }
            }
        });
        bar.append(&pages);

        let options = &shell.settings.top_bar;
        let network = links::Network::new(&shell);
        let (remote, subscription) = links::remote(&shell, &monitor);
        subscriptions.push(subscription);
        let links = section::end(&[&section(&[network.root.upcast_ref()]), &section(&[remote.upcast_ref()])]);
        links.set_hexpand(true);
        status.append(&links);

        // The icons of applications come first, so that they never move what is always there.
        let mut sections = Vec::new();
        let tray = options.tray.enable.then(|| {
            tray::Area::new(&shell, action(&shell, &monitor, "tray", Icon::Unfold, &tr!("More Icons")))
        });
        sections.extend(tray.as_ref().map(|tray| tray.root.clone()));
        if skydive::enabled(&shell) {
            let (button, subscription) = skydive::button(&shell);
            subscriptions.push(subscription);
            sections.push(section(&[button.upcast_ref()]));
        }
        let (inbox, mine) = indicators::inbox(&shell, &monitor);
        subscriptions.extend(mine);
        sections.push(section(&[inbox.upcast_ref()]));
        let controls = action(&shell, &monitor, "controls", Icon::Controls, &tr!("System Controls"));
        sections.push(section(&[controls.upcast_ref()]));
        let (lamps, mine) = indicators::lamps(&shell);
        subscriptions.extend(mine);
        sections.push(lamps);
        if options.keyboard.enable {
            let (keyboard, subscription) = indicators::keyboard(&shell, &monitor);
            subscriptions.push(subscription);
            sections.push(section(&[keyboard.upcast_ref()]));
        }
        let battery = options.battery.enable.then(|| indicators::Level::new(&shell, &monitor));
        sections.extend(battery.as_ref().map(|battery| section(&[battery.button.upcast_ref()])));
        let clock = options.clock.enable.then(|| Clock::new(options.clock.show_date));
        sections.extend(clock.as_ref().map(|clock| section(&[clock.label.upcast_ref()])));
        status.append(&section::end(&sections.iter().collect::<Vec<_>>()));

        let resized = sender.input_sender().clone();
        monitor.connect_geometry_notify(move |_| {
            // The monitor can outlive its bar for a moment.
            let _ = resized.send(Input::Resized);
        });
        let moved = sender.input_sender().clone();
        subscriptions.push(shell.sidebar.subscribe(move |_| moved.emit(Input::Resized)));
        let (guide, view, guided) =
            (sender.input_sender().clone(), sender.input_sender().clone(), shell.guide.clone());
        subscriptions.push(shell.guide.subscribe(move |_| guide.emit(Input::Title)));
        subscriptions.push(shell.view.subscribe(move |_| {
            if guided.with(Option::is_some) {
                view.emit(Input::Title);
            }
        }));
        let model = Self {
            shell,
            window: window.clone(),
            bar,
            pages,
            status,
            title: None,
            network,
            battery,
            clock,
            tray,
            monitor,
            _subscriptions: subscriptions,
        };
        model.fit();
        window.present();
        ComponentParts { model, widgets: () }
    }

    fn update(&mut self, input: Input, _sender: ComponentSender<Self>) {
        match input {
            Input::Resized => self.fit(),
            Input::Title => self.turn(),
        }
    }
}

impl Bar {
    fn fit(&self) {
        let width = self.room(false);
        set_class(&self.bar, "compact", width < COMPACT);
        self.network.fit(width >= NARROW);
        if let Some(battery) = &self.battery {
            battery.fit(width >= NARROW);
        }
        if let Some(tray) = &self.tray {
            tray.fit(width);
        }
        if let Some(clock) = &self.clock {
            clock.fit(width >= DATE);
        }
    }

    /// Show the workspace while Super is down, and the usual bar otherwise.
    fn turn(&mut self) {
        let title = self.wanted();
        if title == self.title {
            return;
        }
        // The guide also shows over a window that fills the screen.
        let raised = title.is_some() && self.shell.fullscreen(Some(&self.monitor));
        self.window.set_layer(if raised { Layer::Overlay } else { Layer::Top });
        let page = match &title {
            Some((entry, number)) => self.page(entry, *number).upcast(),
            None => self.status.clone().upcast::<gtk::Widget>(),
        };
        if title.is_some() {
            self.pages.add_child(&page);
        }
        // Browsing goes from one title to the next at once.
        let browsing = title.is_some() && self.title.is_some();
        self.pages.set_transition_duration(if browsing { 0 } else { TURN });
        self.pages.set_visible_child(&page);
        self.title = title;
    }

    /// The workspace that the user browsed to, or the one on this monitor.
    fn wanted(&self) -> Option<(Rc<Entry>, Option<usize>)> {
        let browse = self.shell.guide.get()?;
        let sidebar = self.shell.sidebar.with(|sidebar| sidebar.monitor.as_ref() == Some(&self.monitor));
        let target = browse.target.as_ref().filter(|_| sidebar);
        let output = self.shell.output(&self.monitor)?.number;
        self.shell.view.with(|view| {
            let (index, entry) = view.entries.iter().enumerate().find(|(_, entry)| match target {
                Some(target) => entry.task.id == *target,
                None => entry.output == Some(output),
            })?;
            Some((Rc::clone(entry), browse.number(index)))
        })
    }

    /// The room beside the sidebar, or beside the one that shows while Super is down.
    fn room(&self, borrowed: bool) -> i32 {
        let covered = self.shell.sidebar.with(|sidebar| {
            sidebar.monitor.as_ref() == Some(&self.monitor)
                && sidebar.visible
                && (borrowed || !sidebar.collapsed)
        });
        let sidebar = if covered { self.shell.theme.layout.sidebar_width } else { 0 };
        monitor_width(Some(&self.monitor)) - sidebar
    }

    fn page(&self, entry: &Entry, number: Option<usize>) -> gtk::Box {
        workspace::title(&self.shell, entry, number, self.room(true))
    }
}

/// The corner of the bar that belongs to the sidebar. The rest starts beside it. A sidebar of the
/// full height covers the corner. One below the bar has its button there.
fn start(shell: &Shell, monitor: &gdk::Monitor) -> (gtk::Box, Subscription) {
    let part = gtk::Box::builder().css_classes(["bar-start"]).build();
    if !shell.theme.layout.full_height_sidebar && shell.settings.sidebar.show_toggle_button {
        let button = toggle::button(shell);
        button.add_css_class("bar-item");
        part.append(&button);
        part.add_css_class("with-button");
    }
    let (root, here, was) = (part.clone(), monitor.clone(), Cell::new(None));
    let subscription = shell.sidebar.subscribe(move |sidebar| {
        root.set_visible(sidebar.monitor.as_ref() == Some(&here));
        // Only the user moves the sidebar. The guide shows and hides it at once.
        let moved = was.replace(Some(sidebar.collapsed)).is_some_and(|was| was != sidebar.collapsed);
        set_class(&root, "gliding", moved);
        set_class(&root, "covered", sidebar.visible);
    });
    (part, subscription)
}

/// A button that opens a dialog on its own monitor.
fn action(shell: &Shell, monitor: &gdk::Monitor, name: &'static str, icon: Icon, text: &str) -> gtk::Button {
    let button = gtk::Button::builder()
        .icon_name(shell.theme.icon(icon))
        .css_classes(["flat", "bar-item", name])
        .focusable(false)
        .tooltip_text(shell.keys.hint(name, text))
        .build();
    button.update_property(&[gtk::accessible::Property::Label(text)]);
    let (shell, monitor) = (shell.clone(), monitor.clone());
    button.connect_clicked(move |_| shell.send(Msg::ShortcutOn(name.into(), monitor.clone())));
    button
}

/// Say what a button shows, to a pointer and to a screen reader.
pub fn describe(shell: &Shell, button: &gtk::Button, action: &str, text: &str) {
    button.set_tooltip_text(Some(&shell.keys.hint(action, text)));
    button.update_property(&[gtk::accessible::Property::Label(text)]);
}
