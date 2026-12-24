//! The time of day.

use atowm_i18n::tr;
use gtk::{glib, prelude::*};
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
};

/// Wakes once a minute, on the minute.
pub struct Clock {
    pub label: gtk::Label,
    date: bool,
    shows_date: Rc<Cell<bool>>,
    timer: Rc<RefCell<Option<glib::SourceId>>>,
}

impl Clock {
    pub fn new(date: bool) -> Self {
        let label = gtk::Label::builder().css_classes(["bar-item", "clock", "numeric", "heading"]).build();
        let clock = Self { label, date, shows_date: Rc::default(), timer: Rc::default() };
        tick(&clock.label, &clock.shows_date, &clock.timer);
        clock
    }

    pub fn fit(&self, room: bool) {
        self.shows_date.set(self.date && room);
        write(&self.label, self.shows_date.get());
    }
}

impl Drop for Clock {
    fn drop(&mut self) {
        if let Some(timer) = self.timer.take() {
            timer.remove();
        }
    }
}

fn write(label: &gtk::Label, date: bool) -> Option<f64> {
    let now = glib::DateTime::now_local().ok()?;
    let format = if date { tr!("%d %b  %H:%M") } else { "%H:%M".into() };
    label.set_text(&now.format(&format).ok()?);
    label.set_tooltip_text(now.format(&tr!("%A, %d %B %Y · %Z")).ok().as_deref());
    Some(now.seconds())
}

fn tick(label: &gtk::Label, date: &Rc<Cell<bool>>, timer: &Rc<RefCell<Option<glib::SourceId>>>) {
    let seconds = write(label, date.get()).unwrap_or(0.0);
    // Follow the wall clock, so a suspended or adjusted clock catches up at the next tick.
    let wait = std::time::Duration::from_secs_f64((60.0 - seconds).clamp(0.05, 60.0));
    let (label, date, slot) = (label.clone(), Rc::clone(date), Rc::clone(timer));
    *timer.borrow_mut() = Some(glib::timeout_add_local_once(wait, move || {
        slot.take();
        tick(&label, &date, &slot);
    }));
}
