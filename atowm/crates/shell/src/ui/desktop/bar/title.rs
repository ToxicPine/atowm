//! The bar while Super is down: one workspace, in the same sections and items as the usual bar.

use super::{
    Room, links,
    section::{end, item, section},
};
use crate::{
    session::Entry,
    shell::Shell,
    ui::kit::{keep, label, workspace},
};
use atowm_core::target::Target;
use atowm_services::State;
use atowm_theme::Icon;
use gtk::{pango::EllipsizeMode, prelude::*};

/// The title starts at the same place with and without a status. Where
/// it is needs the room for names.
pub fn page(shell: &Shell, entry: &Entry, number: Option<usize>, room: Room) -> gtk::Box {
    let task = &entry.task;
    let title = item("name");
    let slot = gtk::Box::builder().css_classes(["status-slot"]).build();
    if let Some(status) = workspace::status(shell, task) {
        slot.append(&status);
    }
    title.append(&slot);
    title.append(&label(&task.title, &["title", "heading"]));
    let about = section(&[title.upcast_ref(), place(shell, None, &task.project_name()).upcast_ref()]);
    if room.names {
        if let Ok(target) = Target::parse(&task.project) {
            let (server, watches) = links::server(shell, &target, &State::new(room));
            keep(&server, watches);
            about.append(&server);
        } else if let Some(branch) = &entry.branch {
            about.append(&place(shell, Some(Icon::Branch), branch));
        }
    }
    let about = end(&[&about]);
    about.set_hexpand(true);

    let page = gtk::Box::builder().css_classes(["bar-status", "workspace-title"]).build();
    page.append(&about);
    if let Some(number) = number {
        let digit = label(shell.keys.badge(number), &["bar-item", "digit", "title-4", "numeric"]);
        page.append(&end(&[&section(&[digit.upcast_ref()])]));
    }
    page
}

fn place(shell: &Shell, icon: Option<Icon>, text: &str) -> gtk::Box {
    let place = item("place");
    if let Some(icon) = icon {
        place.append(&shell.icon(icon));
    }
    let name = label(text, &["link-name", "dimmed"]);
    name.set_ellipsize(EllipsizeMode::Middle);
    place.append(&name);
    place
}
