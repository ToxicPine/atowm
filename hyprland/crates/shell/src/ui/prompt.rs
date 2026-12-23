//! The surface that holds dialogs.
//!
//! It covers a monitor, so libadwaita can dim the desktop, place the dialog and turn it into a
//! bottom sheet on a small screen, just as it does inside an application window.

use super::attach;
use crate::{app::Msg, shell::Shell};
use adw::prelude::*;
use gtk::gdk;
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};

pub struct Prompts {
    window: adw::ApplicationWindow,
    shell: Shell,
    open: Option<(&'static str, adw::Dialog)>,
    /// Counts dialogs, so a late signal from an old one cannot close its successor.
    serial: u32,
}

impl Prompts {
    pub fn new(window: adw::ApplicationWindow, shell: &Shell) -> Self {
        let edges = [Edge::Top, Edge::Bottom, Edge::Left, Edge::Right];
        attach(&window, "prompt", Layer::Overlay, &edges);
        window.add_css_class("prompt");
        window.set_exclusive_zone(-1);
        window.set_content(Some(&gtk::Box::new(gtk::Orientation::Vertical, 0)));
        Self { window, shell: shell.clone(), open: None, serial: 0 }
    }

    pub fn current(&self) -> Option<&'static str> {
        self.open.as_ref().map(|(name, _)| *name)
    }

    pub fn show(&mut self, name: &'static str, monitor: Option<&gdk::Monitor>, dialog: adw::Dialog) {
        if let Some((_, old)) = self.open.take()
            && old.is_mapped()
        {
            old.force_close();
        }
        self.serial += 1;
        let serial = self.serial;
        self.window.set_monitor(monitor);
        let sender = self.shell.sender.clone();
        dialog.connect_closed(move |_| sender.emit(Msg::PromptClosed(serial)));
        self.window.set_keyboard_mode(KeyboardMode::Exclusive);
        self.window.present();
        dialog.present(Some(&self.window));
        self.open = Some((name, dialog));
    }

    /// Hide the surface once its last dialog has gone. Returns whether it did.
    pub fn closed(&mut self, serial: u32) -> bool {
        let last = serial == self.serial;
        if last {
            self.open = None;
            self.window.set_visible(false);
        }
        last
    }

    pub fn dismiss(&mut self) {
        if let Some((_, dialog)) = &self.open {
            // Give the keyboard back now, not after the closing animation.
            self.window.set_keyboard_mode(KeyboardMode::None);
            dialog.close();
        }
    }

    pub fn dismiss_if(&mut self, name: &str) -> bool {
        let matches = self.current() == Some(name);
        if matches {
            self.dismiss();
        }
        matches
    }
}
