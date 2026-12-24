//! Whether something records the screen.

use crate::State;
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
    time::Duration,
};

/// Hyprland announces every capture, and ends one after half a second without another image. So a
/// screenshot is over before this, and so is each image of a recorder that takes one a second.
const SUSTAINED: Duration = Duration::from_secs(1);

#[derive(Clone, Default)]
pub struct Screencast {
    pub live: State<bool>,
    /// Whether the desktop portal shares the screen. Hyprland's captures pause while the screen is
    /// still, but this lasts.
    shared: Rc<Cell<bool>>,
    captures: Rc<Cell<usize>>,
    timer: Rc<RefCell<Option<glib::SourceId>>>,
}

impl Screencast {
    pub fn share(&self, on: bool) {
        self.shared.set(on);
        self.live.set(on || self.sustained());
    }

    fn sustained(&self) -> bool {
        self.captures.get() > 0 && self.timer.borrow().is_none()
    }

    pub fn started(&self) {
        let before = self.captures.replace(self.captures.get() + 1);
        if before > 0 {
            return;
        }
        let this = self.clone();
        *self.timer.borrow_mut() = Some(glib::timeout_add_local_once(SUSTAINED, move || {
            this.timer.take();
            this.live.set(true);
        }));
    }

    pub fn ended(&self) {
        // One that began before the shell did is not counted.
        self.captures.set(self.captures.get().saturating_sub(1));
        if self.captures.get() == 0 {
            self.reset();
        }
    }

    /// Forget the captures whose end could have been missed.
    pub fn reset(&self) {
        self.captures.set(0);
        if let Some(timer) = self.timer.take() {
            timer.remove();
        }
        self.live.set(self.shared.get());
    }
}
