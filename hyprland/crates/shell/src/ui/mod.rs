//! Everything on screen.

pub mod backdrop;
pub mod bar;
pub mod clipboard;
pub mod clock;
pub mod composer;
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
mod pictures;
pub mod power;
pub mod previews;
pub mod prompt;
pub mod recover;
pub mod session_menu;
pub mod sidebar;
pub mod skydive;
pub mod switcher;
pub mod targets;
pub mod tray;
mod unfolding;

use crate::shell::Shell;
use adw::prelude::*;
use gtk::gdk;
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

/// Continue the login screen's animation, if there was one.
fn arrive(shell: &Shell, window: &gtk::Window) {
    if !shell.arriving.get() {
        return;
    }
    window.set_opacity(0.0);
    let animation = adw::TimedAnimation::builder()
        .widget(window)
        .value_from(0.0)
        .value_to(1.0)
        .duration(280)
        .easing(adw::Easing::EaseOutCubic)
        .target(&adw::PropertyAnimationTarget::new(window, "opacity"))
        .build();
    // Without animations, this ends at once.
    window.connect_map(move |_| {
        if animation.state() == adw::AnimationState::Idle {
            animation.play();
        }
    });
}

/// Lets an application raise its window in response to this click or key.
pub fn activation_token() -> Option<String> {
    let context = gdk::Display::default()?.app_launch_context();
    context.startup_notify_id(gtk::gio::AppInfo::NONE, &[]).map(String::from)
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
