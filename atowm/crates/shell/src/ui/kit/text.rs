//! Text in lines.
//!
//! Whatever has a title with something above or below it uses [`lines`]. The stylesheet sets one
//! gap for all of them, `--line-gap`, so workspaces, notifications, clips, applications and
//! switches have the same rhythm.

use gtk::prelude::*;

/// One line, cut off where the space ends.
pub fn label(text: &str, classes: &[&str]) -> gtk::Label {
    gtk::Label::builder()
        .label(text)
        .xalign(0.0)
        .ellipsize(gtk::pango::EllipsizeMode::End)
        .css_classes(classes.iter().map(ToString::to_string).collect::<Vec<_>>())
        .build()
}

/// One line that never asks for more space than its surroundings have, so they decide the width.
pub fn filler(text: &str, classes: &[&str]) -> gtk::Label {
    let label = label(text, classes);
    label.set_max_width_chars(1);
    label
}

/// Text that continues on the next line. It is as wide as its surroundings, too.
pub fn paragraph(text: &str, classes: &[&str]) -> gtk::Label {
    let label = filler(text, classes);
    label.add_css_class("paragraph");
    label.set_ellipsize(gtk::pango::EllipsizeMode::None);
    label.set_wrap(true);
    label.set_wrap_mode(gtk::pango::WrapMode::WordChar);
    label
}

/// Lines below each other, in the middle of the space they get.
pub fn lines() -> gtk::Box {
    gtk::Box::builder()
        .orientation(gtk::Orientation::Vertical)
        .valign(gtk::Align::Center)
        .hexpand(true)
        .css_classes(["lines"])
        .build()
}

/// A text with room for more at the end of its line.
pub fn line(text: &gtk::Label) -> gtk::Box {
    text.set_hexpand(true);
    let line = gtk::Box::builder().css_classes(["line"]).build();
    line.append(text);
    line
}

/// Put texts of different sizes beside each other on one baseline.
pub fn align(line: &gtk::Box) {
    let mut child = line.first_child();
    while let Some(text) = child {
        text.set_valign(gtk::Align::BaselineCenter);
        child = text.next_sibling();
    }
}

/// Where something came from and when, above what it is called.
pub struct Headline {
    pub root: gtk::Box,
    /// The source and the time.
    pub first: gtk::Box,
    pub title: gtk::Label,
}

impl Headline {
    /// `icon` names a small icon for the source. A symbolic one has the same colour.
    pub fn new(icon: Option<&str>, source: &str, time: &str, title: &str) -> Self {
        let root = lines();
        let first = line(&filler(source, &["source", "caption-heading"]));
        if let Some(icon) = icon {
            let image = gtk::Image::from_icon_name(icon);
            image.add_css_class("source");
            first.prepend(&image);
        }
        first.append(&label(time, &["time", "caption", "dimmed", "numeric"]));
        let title = filler(title, &["subject", "heading"]);
        root.append(&first);
        root.append(&title);
        Self { root, first, title }
    }
}

/// What stands in place of a list without rows. It takes the keyboard if nothing else does.
pub fn empty(text: &str) -> gtk::Label {
    let classes = ["picker-empty", "dimmed"];
    gtk::Label::builder().label(text).css_classes(classes).wrap(true).focusable(true).build()
}
