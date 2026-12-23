//! Everything on screen.

pub mod backdrop;
pub mod bar;
pub mod clock;
pub mod confirm;
pub mod controls;
pub mod create;
mod frame;
pub mod guide;
pub mod help;
pub mod history;
pub mod inbox;
pub mod keyboard;
mod labels;
pub mod launcher;
mod painted;
mod picker;
pub mod power;
pub mod previews;
pub mod prompt;
pub mod session_menu;
pub mod sidebar;
pub mod switcher;

use gtk::{gdk, prelude::*};
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};

/// A surface along the given edges of a monitor. It never takes the keyboard by default.
fn surface(name: &str, layer: Layer, edges: &[Edge]) -> gtk::Window {
    let window = gtk::Window::builder().title(name).decorated(false).css_classes([name]).build();
    attach(&window, name, layer, edges);
    window
}

fn attach(window: &impl IsA<gtk::Window>, name: &str, layer: Layer, edges: &[Edge]) {
    let window = window.upcast_ref::<gtk::Window>();
    window.init_layer_shell();
    window.set_namespace(Some(name));
    window.set_layer(layer);
    window.set_keyboard_mode(KeyboardMode::None);
    for edge in edges {
        window.set_anchor(*edge, true);
    }
}

fn set_class(widget: &impl IsA<gtk::Widget>, class: &str, on: bool) {
    if on {
        widget.add_css_class(class);
    } else {
        widget.remove_css_class(class);
    }
}

fn label(text: &str, classes: &[&str]) -> gtk::Label {
    gtk::Label::builder()
        .label(text)
        .xalign(0.0)
        .ellipsize(gtk::pango::EllipsizeMode::End)
        .css_classes(classes.iter().map(ToString::to_string).collect::<Vec<_>>())
        .build()
}

fn monitor_width(monitor: Option<&gdk::Monitor>) -> i32 {
    monitor.map_or(1280, |monitor| monitor.geometry().width())
}
