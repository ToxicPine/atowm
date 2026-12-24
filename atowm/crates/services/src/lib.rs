//! System services as observable state.
//!
//! Each service follows its own events on the GLib main loop and keeps its latest reading in a
//! [`State`]. Widgets subscribe to readings, so opening a dialog never starts a query.

pub mod audio;
pub mod battery;
pub mod bluetooth;
pub mod brightness;
mod bus;
pub mod camera;
pub mod clipboard;
pub mod codex;
pub mod events;
pub mod logind;
pub mod network;
pub mod notifications;
pub mod power;
pub mod process;
pub mod remote;
pub mod screencast;
pub mod sounds;
mod state;
pub mod tray;
pub mod waterfall;

pub use state::{Reading, Refusals, State, Subscription};

/// Stops its work when dropped.
pub struct Work(glib::JoinHandle<()>);

impl Work {
    pub fn spawn(work: impl Future<Output = ()> + 'static) -> Self {
        Self(glib::spawn_future_local(work))
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        self.0.abort();
    }
}
