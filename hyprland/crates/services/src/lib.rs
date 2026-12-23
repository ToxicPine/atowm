//! System services as observable state.
//!
//! Each service follows its own events on the GLib main loop and keeps its latest reading in a
//! [`State`]. Widgets subscribe to readings, so opening a dialog never starts a query.

pub mod audio;
pub mod battery;
pub mod bluetooth;
pub mod brightness;
mod bus;
pub mod network;
pub mod notifications;
pub mod power;
pub mod session;
mod state;

pub use state::{Reading, State, Subscription};
