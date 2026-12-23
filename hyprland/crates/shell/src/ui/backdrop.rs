//! A plain surface behind the windows, for themes with a textured desktop.

use gtk::{gdk, prelude::*};
use gtk4_layer_shell::{Edge, Layer, LayerShell};

pub fn show(monitor: &gdk::Monitor) -> gtk::Window {
    let edges = [Edge::Top, Edge::Bottom, Edge::Left, Edge::Right];
    let window = super::surface("backdrop", Layer::Background, &edges);
    window.set_monitor(Some(monitor));
    window.set_exclusive_zone(-1);
    window.present();
    window
}
