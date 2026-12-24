//! Surfaces outside of windows, and what is known about the monitor they are on.

use crate::shell::Shell;
use adw::prelude::*;
use gtk::gdk;
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};

/// A surface along the given edges of a monitor. It never takes the keyboard by default.
pub fn surface(name: &str, layer: Layer, edges: &[Edge]) -> gtk::Window {
    let window = gtk::Window::builder().title(name).decorated(false).build();
    attach(&window, name, layer, edges);
    window
}

pub fn attach(window: &impl IsA<gtk::Window>, name: &str, layer: Layer, edges: &[Edge]) {
    let window = window.upcast_ref::<gtk::Window>();
    window.add_css_class("surface");
    window.init_layer_shell();
    window.set_namespace(Some(name));
    window.set_layer(layer);
    window.set_keyboard_mode(KeyboardMode::None);
    for edge in edges {
        window.set_anchor(*edge, true);
    }
}

/// Continue the login screen's animation, if there was one.
pub fn arrive(shell: &Shell, window: &gtk::Window) {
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

/// The monitor of the surface that a widget is on.
pub fn monitor_of(widget: &impl IsA<gtk::Widget>) -> Option<gdk::Monitor> {
    widget.root().and_downcast::<gtk::Window>()?.monitor()
}

pub fn monitor_width(monitor: Option<&gdk::Monitor>) -> i32 {
    monitor.map_or(1280, |monitor| monitor.geometry().width())
}
