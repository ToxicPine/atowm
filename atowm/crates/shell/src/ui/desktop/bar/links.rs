//! What the machine and its workspaces are connected to.

use super::{
    Room,
    section::{item, section},
};
use crate::{
    session::View,
    shell::Shell,
    ui::kit::{label, set_class},
};
use atowm_core::target::Target;
use atowm_i18n::tr;
use atowm_services::{State, Subscription, network::Link, remote};
use atowm_theme::Icon;
use gtk::{gdk, prelude::*};
use std::{cell::RefCell, rc::Rc};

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
pub fn network(shell: &Shell, room: &State<Room>) -> (gtk::Box, [Subscription; 2]) {
    let root = item("network");
    let image = shell.icon(Icon::Offline);
    let name = label("", &["link-name"]);
    name.set_max_width_chars(26);
    root.append(&image);
    root.append(&name);
    let refresh = {
        let (shell, root, room) = (shell.clone(), root.clone(), room.clone());
        Rc::new(move || {
            let link = shell.network.link.get();
            // A missing service is not the same as being offline, so it shows nothing.
            let Some(link) = link.ready() else { return root.set_visible(false) };
            let (title, tip) = describe(link);
            let icon = shell.theme.icon(link_icon(link));
            image.set_icon_name(Some(icon));
            image.set_visible(!icon.is_empty());
            name.set_text(&title);
            name.set_visible(room.get().names || icon.is_empty());
            root.set_tooltip_text(Some(&tip));
            root.set_visible(true);
        })
    };
    let again = Rc::clone(&refresh);
    (root, [shell.network.link.subscribe(move |_| refresh()), room.subscribe(move |_| again())])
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

/// Name the server of the SSH workspace on this monitor.
pub fn remote(shell: &Shell, monitor: &gdk::Monitor, room: &State<Room>) -> (gtk::Box, Subscription) {
    let section = section(&[]);
    let (root, monitor, shell2, room) = (section.clone(), monitor.clone(), shell.clone(), room.clone());
    let shown = RefCell::new((None, Vec::new()));
    let subscription = shell.view.subscribe(move |view: &View| {
        let output =
            view.outputs.iter().find(|output| Some(output.name.as_str()) == monitor.connector().as_deref());
        let target = output.and_then(|output| output.remote.as_ref()).map(Target::endpoint);
        if shown.borrow().0 == target {
            return;
        }
        if let Some(server) = root.first_child() {
            root.remove(&server);
        }
        let watches = target.as_ref().map(|target| {
            let (item, watches) = server(&shell2, target, &room);
            root.append(&item);
            watches
        });
        *shown.borrow_mut() = (target, watches.unwrap_or_default());
    });
    (section, subscription)
}

/// A server, in the colour of its connection if there is one.
pub fn server(shell: &Shell, target: &Target, room: &State<Room>) -> (gtk::Box, Vec<Subscription>) {
    let root = item("remote");
    root.append(&shell.icon(Icon::Connection));
    let name = label("", &["link-name"]);
    name.set_max_width_chars(32);
    name.set_ellipsize(gtk::pango::EllipsizeMode::Middle);
    root.append(&name);
    let text = name.clone();
    let mut watches = vec![room.subscribe(move |room| text.set_visible(room.names))];
    let port = target.port.map(|port| format!(":{port}")).unwrap_or_default();
    let login = shell.remotes.login(target);
    let connection = shell.remotes.get(target);
    let refresh = {
        let (root, login, connection) = (root.clone(), login.clone(), connection.clone());
        Rc::new(move || {
            let text = format!("{}{port}", login.get());
            let link = connection.as_ref().map(|connection| connection.link.get());
            let (class, state) = match link {
                None => ("", String::new()),
                Some(remote::Link::Connecting) => ("connecting", tr!("Connecting…")),
                Some(remote::Link::Connected) => ("connected", tr!("Connected")),
                Some(remote::Link::Unreachable) => ("unreachable", tr!("Unreachable")),
            };
            for state in ["connecting", "connected", "unreachable"] {
                set_class(&root, state, state == class);
            }
            let about = if state.is_empty() { String::new() } else { format!(" · {state}") };
            root.set_tooltip_text(Some(&format!("SSH · {text}{about}")));
            name.set_text(&text);
        })
    };
    let again = Rc::clone(&refresh);
    watches.push(login.subscribe(move |_| refresh()));
    watches.extend(connection.map(|connection| connection.link.subscribe(move |_| again())));
    (root, watches)
}
