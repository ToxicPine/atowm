//! Everything on screen.
//!
//! - [`kit`] has the parts. Text, lists, dialogs and surfaces come from here, so that the same
//!   thing has the same places, gaps and keys wherever it appears.
//! - [`desktop`] has what is always there: the wallpaper, the bar, the sidebar, the numbers and
//!   the notifications.
//! - [`dialogs`] has one file for each dialog, and the surface that they open on.
//!
//! The widgets carry style classes and no sizes. `base.css` in the theme crate says how they look
//! on top of libadwaita, and a theme says the rest.

pub mod desktop;
pub mod dialogs;
pub mod kit;
