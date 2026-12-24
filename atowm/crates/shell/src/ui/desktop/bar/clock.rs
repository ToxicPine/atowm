//! The time of day.

use super::Room;
use crate::ui::kit::label;
use atowm_i18n::tr;
use atowm_services::{State, Subscription};
use gtk::{glib, prelude::*};
use std::{cell::Cell, rc::Rc, time::Duration};

/// It wakes once a minute, on the minute, until the label is gone.
pub fn clock(date: bool, room: &State<Room>) -> (gtk::Label, Subscription) {
    let clock = label("", &["bar-item", "clock", "numeric", "heading"]);
    clock.set_ellipsize(gtk::pango::EllipsizeMode::None);
    let dated = Rc::new(Cell::new(false));
    let (text, shown) = (clock.clone(), Rc::clone(&dated));
    let subscription = room.subscribe(move |room| {
        shown.set(date && room.date);
        write(&text, shown.get());
    });
    tick(&clock, dated);
    (clock, subscription)
}

fn write(label: &gtk::Label, date: bool) -> Option<f64> {
    let now = glib::DateTime::now_local().ok()?;
    let format = if date { tr!("%d %b  %H:%M") } else { "%H:%M".into() };
    label.set_text(&now.format(&format).ok()?);
    label.set_tooltip_text(now.format(&tr!("%A, %d %B %Y · %Z")).ok().as_deref());
    Some(now.seconds())
}

fn tick(label: &gtk::Label, date: Rc<Cell<bool>>) {
    let seconds = write(label, date.get()).unwrap_or(0.0);
    // Follow the wall clock, so a suspended or adjusted clock catches up at the next tick.
    let wait = Duration::from_secs_f64((60.0 - seconds).clamp(0.05, 60.0));
    let label = label.downgrade();
    glib::timeout_add_local_once(wait, move || {
        if let Some(label) = label.upgrade() {
            tick(&label, date);
        }
    });
}
