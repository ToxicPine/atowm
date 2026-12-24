//! How a workspace is described, in the sidebar, the bar and dialogs alike.
//!
//! What it is about comes first: the project, the title and what it asks for. Where it is comes last.

use super::{align, label, line, lines};
use crate::{session::Entry, shell::Shell};
use atowm_core::{
    model::{Launch, Section, Status, Task},
    target::Target,
};
use atowm_i18n::tr;
use atowm_theme::Icon;
use gtk::{pango::EllipsizeMode, prelude::*};

/// The width that a title needs before its project fits beside it, and then its server or branch.
const PROJECT: i32 = 220;
const PLACE: i32 = 340;

pub fn section_name(section: Section) -> String {
    match section {
        Section::Pinned => tr!("Pinned"),
        Section::Active => tr!("Active"),
        Section::Working => tr!("Working"),
        Section::Snoozed => tr!("Snoozed"),
    }
}

pub fn status_name(status: Status) -> String {
    match status {
        Status::Attention => tr!("Needs input"),
        Status::Running => tr!("Working"),
        Status::Complete => tr!("Done"),
        Status::Stopped => tr!("Stopped"),
        Status::Failed => tr!("Failed"),
    }
}

/// The status glyph.
fn status(shell: &Shell, task: &Task) -> Option<gtk::Box> {
    let status = task.status()?;
    let (icon, class) = match status {
        Status::Attention => (Icon::Attention, "attention"),
        Status::Running => (Icon::Running, "running"),
        Status::Complete => (Icon::Complete, "complete"),
        Status::Stopped => (Icon::Stopped, "stopped"),
        Status::Failed => (Icon::Failed, "failed"),
    };
    let group = gtk::Box::builder().css_classes(["status", class]).build();
    let name = status_name(status);
    let tooltip = if task.attention.is_empty() { &name } else { &task.attention };
    group.set_tooltip_text(Some(tooltip));
    let image = shell.icon(icon);
    image.update_property(&[gtk::accessible::Property::Label(&name)]);
    group.append(&image);
    Some(group)
}

/// A small icon and one line, shortened in the middle so both ends stay readable.
fn detail(shell: &Shell, icon: Icon, text: &str) -> gtk::Box {
    let line = gtk::Box::builder().css_classes(["detail"]).build();
    line.append(&shell.icon(icon));
    let label = label(text, &["caption", "dimmed"]);
    label.set_ellipsize(EllipsizeMode::Middle);
    // The line's own baseline is that of its text.
    label.set_valign(gtk::Align::BaselineFill);
    line.append(&label);
    line
}

/// The server or the branch.
fn place(shell: &Shell, project: &str, branch: Option<&str>) -> Option<gtk::Box> {
    match Target::parse(project) {
        Ok(remote) => Some(detail(shell, Icon::Server, &remote.command_line())),
        Err(_) => branch.map(|branch| detail(shell, Icon::Branch, branch)),
    }
}

/// The lines about one workspace.
struct Lines {
    root: gtk::Box,
    /// The project, and what stands at the end of its line.
    first: gtk::Box,
    /// The title, and what stands at the end of its line.
    second: gtk::Box,
}

impl Lines {
    fn new(project: &str, title: &str) -> Self {
        let root = lines();
        root.add_css_class("workspace-labels");
        let project = label(project, &["project", "caption", "dimmed"]);
        project.set_ellipsize(EllipsizeMode::Middle);
        let [first, second] = [line(&project), line(&label(title, &["title", "heading"]))];
        root.append(&first);
        root.append(&second);
        Self { root, first, second }
    }

    fn of(shell: &Shell, entry: &Entry) -> Self {
        let task = &entry.task;
        let lines = Self::new(&task.project_name(), &task.title);
        if let Some(status) = status(shell, task) {
            if task.status() == Some(Status::Running) {
                status.append(&shell.clocks.label(task));
            }
            lines.first.append(&status);
        }
        if !task.attention.is_empty() {
            lines.root.append(&label(&task.attention, &["request", "caption", "warning"]));
        }
        if let Some(place) = place(shell, &task.project, entry.branch.as_deref()) {
            lines.root.append(&place);
        }
        lines
    }
}

pub fn row(shell: &Shell, entry: &Entry) -> gtk::Box {
    Lines::of(shell, entry).root
}

/// All of it on one line, for the bar, with its number at the end. The title starts at the same
/// place with and without a status. `room` is the width there is.
pub fn title(shell: &Shell, entry: &Entry, number: Option<usize>, room: i32) -> gtk::Box {
    let line = gtk::Box::builder().css_classes(["workspace-title"]).build();
    let slot = gtk::Box::builder().css_classes(["status-slot"]).build();
    if let Some(status) = status(shell, &entry.task) {
        slot.append(&status);
    }
    line.append(&slot);
    line.append(&label(&entry.task.title, &["title", "heading"]));
    if room >= PROJECT {
        line.append(&detail(shell, Icon::Folder, &entry.task.project_name()));
    }
    if room >= PLACE
        && let Some(place) = place(shell, &entry.task.project, entry.branch.as_deref())
    {
        line.append(&place);
    }
    if let Some(number) = number {
        let digit = label(shell.keys.badge(number), &["digit", "title-4", "numeric"]);
        digit.set_hexpand(true);
        digit.set_halign(gtk::Align::End);
        line.append(&digit);
    }
    align(&line);
    slot.set_valign(gtk::Align::Center);
    line
}

/// The same with what the sidebar shows by its order and its stripe: the section and the monitor.
pub fn listed(shell: &Shell, entry: &Entry) -> gtk::Box {
    let lines = Lines::of(shell, entry);
    let section = label(&section_name(entry.task.section()), &["section-name", "caption", "dimmed"]);
    // Pango would cut a label with letter spacing.
    section.set_ellipsize(EllipsizeMode::None);
    lines.first.append(&section);
    let place = if entry.focused {
        Some(tr!("Current"))
    } else {
        shell.view.with(|view| {
            let output = view.outputs.iter().find(|output| Some(output.number) == entry.output);
            output.map(|output| output.name.clone())
        })
    };
    if let Some(place) = place {
        lines.second.append(&label(&place, &["place", "caption"]));
        align(&lines.second);
    }
    lines.root
}

pub fn saved(shell: &Shell, launch: &Launch) -> gtk::Box {
    let project = Task::project_name_of(&launch.project);
    let lines = Lines::new(&project, &launch.title);
    let time = gtk::glib::DateTime::from_unix_local(launch.saved as i64);
    // The locale decides the order of the day and month.
    let time = time.and_then(|time| time.format(&tr!("%d %b  %H:%M"))).unwrap_or_default();
    lines.first.append(&label(&time, &["time", "caption", "dimmed", "numeric"]));
    let branch = Some(launch.branch.as_str()).filter(|branch| !branch.is_empty());
    if let Some(place) = place(shell, &launch.project, branch) {
        lines.root.append(&place);
    }
    lines.root
}
