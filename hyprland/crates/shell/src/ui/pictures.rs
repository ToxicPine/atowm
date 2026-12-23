//! Pictures of applications, here and on servers.

use crate::shell::Shell;
use atowm_core::target::RemoteSession;
use atowm_services::{
    remote,
    ssh::{Connection, Menu},
};
use atowm_theme::Icon;
use gtk::{gdk, prelude::*};

/// Show an application's picture as soon as it arrives from its server.
pub fn follow(image: &gtk::Image, server: &Connection, key: &str, size: i32) {
    let (target, key) = (image.downgrade(), key.to_owned());
    let picture = server.icons.subscribe(move |icons| {
        let Some(image) = target.upgrade().filter(|image| image.paintable().is_none()) else { return };
        if let Some(pixels) = icons.get(&key).and_then(remote::unpack) {
            let side = remote::ICON_SIZE;
            let texture =
                gdk::MemoryTexture::new(side, side, gdk::MemoryFormat::R8g8b8a8, &pixels, 4 * side as usize);
            image.set_paintable(Some(&texture));
            image.set_pixel_size(size);
        }
    });
    // The handler, and the subscription with it, lives as long as the image.
    image.connect_map(move |_| {
        let _ = &picture;
    });
}

/// The picture of a window's application.
pub fn window(shell: &Shell, app: &str, viewer: Option<&RemoteSession>, size: i32) -> gtk::Image {
    let image = match shell.apps.icon(app).filter(|_| viewer.is_none()) {
        Some(icon) => gtk::Image::from_gicon(&icon),
        None => shell.icon(if viewer.is_some() { Icon::Display } else { Icon::Application }),
    };
    image.set_pixel_size(size);
    let Some(viewer) = viewer else { return image };
    if let Some(server) = shell.remotes.get(&viewer.target)
        && let Menu::Ready(apps) = server.menu.get()
        && let Some(key) =
            apps.iter().find(|app| app.desktop == viewer.desktop).and_then(|app| app.icon.as_ref())
    {
        follow(&image, &server, key, size);
    }
    image
}
