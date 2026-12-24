//! The parts that everything on screen is made of.

mod clock;
pub mod confirm;
pub mod frame;
pub mod picker;
pub mod pictures;
mod surface;
mod text;
pub mod unfolding;
pub mod workspace;

pub use clock::Clocks;
pub use surface::{activation_token, arrive, attach, monitor_of, monitor_width, surface};
pub use text::{Headline, align, empty, filler, label, line, lines, paragraph};

use adw::prelude::*;

pub fn set_class(widget: &impl IsA<gtk::Widget>, class: &str, on: bool) {
    if on {
        widget.add_css_class(class);
    } else {
        widget.remove_css_class(class);
    }
}

pub fn children(widget: &impl IsA<gtk::Widget>) -> Vec<gtk::Widget> {
    std::iter::successors(widget.first_child(), WidgetExt::next_sibling).collect()
}

/// Keep something, such as a subscription, for as long as a widget exists.
pub fn keep(widget: &impl IsA<gtk::Widget>, kept: impl std::any::Any) {
    widget.connect_map(move |_| {
        let _ = &kept;
    });
}

/// Run something for a key, wherever the focus is inside the widget.
pub fn on_key(widget: &impl IsA<gtk::Widget>, trigger: &str, run: impl Fn() + 'static) {
    let shortcuts = gtk::ShortcutController::new();
    shortcuts.set_propagation_phase(gtk::PropagationPhase::Capture);
    let action = gtk::CallbackAction::new(move |_, _| {
        run();
        gtk::glib::Propagation::Stop
    });
    shortcuts.add_shortcut(gtk::Shortcut::new(gtk::ShortcutTrigger::parse_string(trigger), Some(action)));
    widget.add_controller(shortcuts);
}
