//! What the machine and its workspaces are connected to.

use super::section::item;
use crate::{
    session::View,
    shell::Shell,
    ui::kit::{label, set_class},
};
use atowm_core::target::Target;
use atowm_i18n::tr;
use atowm_services::{Subscription, network::Link, ssh};
use atowm_theme::Icon;
use gtk::{gdk, prelude::*};
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
};

fn link_icon(link: &Link) -> Icon {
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

/// The connection: its signal, and its name if there is room or no signal to show.
pub struct Network {
    pub root: gtk::Box,
    image: gtk::Image,
    name: gtk::Label,
    named: Rc<Cell<bool>>,
    _watch: Subscription,
}

impl Network {
    pub fn new(shell: &Shell) -> Self {
        let root = item("network");
        let image = shell.icon(Icon::Offline);
        let name = label("", &["link-name"]);
        name.set_max_width_chars(26);
        root.append(&image);
        root.append(&name);
        let named = Rc::new(Cell::new(true));
        let (group, picture, text, room, themed) =
            (root.clone(), image.clone(), name.clone(), Rc::clone(&named), shell.clone());
        let watch = shell.network.link.subscribe(move |reading| {
            // A missing service is not the same as being offline, so it shows nothing.
            let Some(link) = reading.ready() else { return group.set_visible(false) };
            let (title, tip) = describe(link);
            let icon = themed.theme.icon(link_icon(link));
            picture.set_icon_name(Some(icon));
            picture.set_visible(!icon.is_empty());
            text.set_text(&title);
            text.set_visible(room.get() || icon.is_empty());
            group.set_tooltip_text(Some(&tip));
            group.set_visible(true);
        });
        Self { root, image, name, named, _watch: watch }
    }

    pub fn fit(&self, room: bool) {
        self.named.set(room);
        self.name.set_visible(room || !self.image.get_visible());
    }
}

/// The name of a connection, and what to say about it.
fn describe(link: &Link) -> (String, String) {
    match link {
        Link::Offline => (tr!("Offline"), tr!("Not Connected")),
        Link::Connecting => (tr!("Connecting…"), tr!("Connecting…")),
        Link::Wired { name } => (tr!("Ethernet"), name.clone()),
        Link::Wireless { ssid, strength: Some(strength) } => {
            (ssid.clone(), tr!("{name}, {percent}% signal", name = ssid, percent = strength))
        }
        Link::Wireless { ssid, strength: None } => (ssid.clone(), ssid.clone()),
        Link::Other { name } => (name.clone(), name.clone()),
    }
}

/// Name the server of an SSH workspace on this monitor, in the colour of its connection.
pub fn remote(shell: &Shell, monitor: &gdk::Monitor) -> (gtk::Box, Subscription) {
    let group = item("remote");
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
