//! How the bar is put together, so that anything can come and go without a gap or a stray divider.
//!
//! - The bar has two ends. The first one takes the room that is left.
//! - An end holds sections and nothing else. A section holds items that belong together and is out
//!   of sight while all of them are.
//! - Every item, whether a button, a label or a picture, has the class `bar-item`, which alone
//!   decides its height and the space around what it shows.
//! - What stands between sections is up to the theme, with `.bar-section + .bar-section`. CSS skips
//!   what is out of sight, so there is always one divider between two sections and none at an end.

use crate::ui::kit::keep;
use gtk::prelude::*;

pub fn end(sections: &[&gtk::Box]) -> gtk::Box {
    let end = gtk::Box::builder().css_classes(["bar-end"]).build();
    for section in sections {
        end.append(*section);
    }
    end
}

/// A section that follows its items. They can be added, removed, shown and hidden at any time.
pub fn section(items: &[&gtk::Widget]) -> gtk::Box {
    let section = gtk::Box::builder().css_classes(["bar-section"]).visible(false).build();
    let children = section.observe_children();
    let root = section.downgrade();
    let fit = move || {
        if let Some(root) = root.upgrade() {
            let mut items = std::iter::successors(root.first_child(), |item| item.next_sibling());
            root.set_visible(items.any(|item| item.get_visible()));
        }
    };
    children.connect_items_changed(move |children, start, _, added| {
        for index in start..start + added {
            let Some(item) = children.item(index).and_downcast::<gtk::Widget>() else { continue };
            let fit = fit.clone();
            item.connect_visible_notify(move |_| fit());
        }
        fit();
    });
    keep(&section, children);
    for item in items {
        section.append(*item);
    }
    section
}

/// What a button with more than a picture shows. It stands in the middle, also when it is narrower
/// than a button has to be.
pub fn line(parts: &[&gtk::Widget]) -> gtk::Box {
    let line = gtk::Box::builder().halign(gtk::Align::Center).build();
    for part in parts {
        line.append(*part);
    }
    line
}

/// An item that only shows something: a picture and its name.
pub fn item(name: &str) -> gtk::Box {
    gtk::Box::builder().css_classes(["bar-item", name]).build()
}
