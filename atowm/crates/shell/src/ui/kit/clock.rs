//! Elapsed times, with one timer for every label on screen.

use atowm_core::model::{Elapsed, Task};
use atowm_i18n::tr;
use gtk::{glib, prelude::*};
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
    time::{Duration, Instant},
};

#[derive(Default)]
struct Inner {
    labels: RefCell<Vec<(glib::WeakRef<gtk::Label>, Task)>>,
    timer: RefCell<Option<glib::SourceId>>,
    due: Cell<Option<Instant>>,
}

#[derive(Clone, Default)]
pub struct Clocks(Rc<Inner>);

fn text(elapsed: Elapsed) -> String {
    match elapsed {
        Elapsed::Seconds(seconds) => tr!("{n}s", n = seconds),
        Elapsed::Minutes(minutes) => tr!("{n}m", n = minutes),
        Elapsed::Hours(hours, minutes) => tr!("{hours}h {minutes}m", hours = hours, minutes = minutes),
    }
}

impl Clocks {
    /// A label that follows the task's running time while it is on screen.
    pub fn label(&self, task: &Task) -> gtk::Label {
        let label = gtk::Label::builder().css_classes(["elapsed", "caption", "numeric"]).build();
        if let Some((elapsed, _)) = task.elapsed(Instant::now()) {
            label.set_text(&text(elapsed));
        }
        let (clocks, task) = (self.clone(), task.clone());
        label.connect_map(move |label| {
            clocks.0.labels.borrow_mut().push((label.downgrade(), task.clone()));
            clocks.refresh();
        });
        let clocks = self.clone();
        label.connect_unmap(move |label| {
            clocks.0.labels.borrow_mut().retain(|(other, _)| other.upgrade().as_ref() != Some(label));
        });
        label
    }

    /// Update every label, then sleep until the next one changes.
    fn refresh(&self) {
        let now = Instant::now();
        let mut next: Option<Duration> = None;
        self.0.labels.borrow_mut().retain(|(label, task)| {
            let (Some(label), Some((elapsed, change))) = (label.upgrade(), task.elapsed(now)) else {
                return false;
            };
            // Unchanged text does not invalidate the label.
            label.set_text(&text(elapsed));
            next = Some(next.map_or(change, |next| next.min(change)));
            true
        });
        let Some(next) = next else { return };
        // Tasks that started at different moments share a wakeup.
        let due = now + next.max(Duration::from_secs(1));
        if self.0.due.get().is_some_and(|current| current > now && current <= due) {
            return;
        }
        if let Some(timer) = self.0.timer.take() {
            timer.remove();
        }
        let clocks = self.clone();
        self.0.due.set(Some(due));
        *self.0.timer.borrow_mut() = Some(glib::timeout_add_local_once(due - now, move || {
            clocks.0.timer.take();
            clocks.0.due.set(None);
            clocks.refresh();
        }));
    }
}
