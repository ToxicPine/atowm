//! The button that hides and shows the sidebar. The theme decides where it stands: over the
//! sidebar in the bar, or on the sidebar's own edge.

use crate::{
    shell::Shell,
    ui::kit::{keep, set_class},
};
use atowm_i18n::tr;
use atowm_theme::Icon;
use gtk::prelude::*;

pub fn button(shell: &Shell) -> gtk::Button {
    let button = gtk::Button::builder()
        .child(&shell.icon(Icon::Collapse))
        .css_classes(["flat", "sidebar-toggle"])
        .focusable(false)
        .build();
    let sender = shell.clone();
    button.connect_clicked(move |_| sender.shortcut("sidebar"));
    let (root, keys) = (button.downgrade(), shell.keys.clone());
    let watch = shell.sidebar.subscribe(move |sidebar| {
        let Some(button) = root.upgrade() else { return };
        let text = if sidebar.collapsed { tr!("Show Sidebar") } else { tr!("Hide Sidebar") };
        button.set_tooltip_text(Some(&keys.hint("sidebar", &text)));
        button.update_property(&[gtk::accessible::Property::Label(&text)]);
        set_class(&button, "collapsed", sidebar.collapsed);
    });
    keep(&button, watch);
    button
}
