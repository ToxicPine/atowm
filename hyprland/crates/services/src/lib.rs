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
pub mod network;
pub mod notifications;
pub mod power;
pub mod remote;
pub mod session;
pub mod ssh;
mod state;
pub mod tray;
pub mod waterfall;

pub use state::{Reading, State, Subscription};

/// Stops its work when dropped.
pub struct Work(pub glib::JoinHandle<()>);

impl Drop for Work {
    fn drop(&mut self) {
        self.0.abort();
    }
}
