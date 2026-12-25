//! Pictures of applications, here and on servers.
//!
//! A large picture is the application's own, in its own colours. For one as small as the text beside
//! it, use [`small`], which prefers the symbolic drawing.

use crate::shell::Shell;
use atowm_core::target::RemoteSession;
use atowm_services::{
    notifications::{Picture, Pixels, Thumbnail},
    remote,
    remote::{Connection, Menu},
};
use atowm_theme::Icon;
use gtk::{gdk, gio, prelude::*};

/// The icon to show as small as text: the symbolic drawing, which takes the text's colour, or else
/// the usual icon.
pub fn small(theme: &gtk::IconTheme, name: &str) -> Option<String> {
    let symbolic = format!("{}-symbolic", name.strip_suffix("-symbolic").unwrap_or(name));
    [symbolic, name.to_owned()].into_iter().find(|name| theme.has_icon(name))
}

/// The names that an icon goes by, the most specific first.
pub fn names(icon: &gio::Icon) -> Vec<String> {
    let themed = icon.downcast_ref::<gio::ThemedIcon>();
    themed.map(|icon| icon.names().iter().map(ToString::to_string).collect()).unwrap_or_default()
}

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
    super::keep(image, picture);
}

/// The picture of a notification, as soon as it is there.
pub fn thumbnail(picture: &Picture, size: i32) -> gtk::Image {
    let image = gtk::Image::builder()
        .pixel_size(size)
        .valign(gtk::Align::Start)
        .overflow(gtk::Overflow::Hidden)
        .css_classes(["thumbnail"])
        .build();
    let target = image.downgrade();
    let shown = picture.thumbnail.subscribe(move |thumbnail| {
        let Some(image) = target.upgrade() else { return };
        image.set_visible(*thumbnail != Thumbnail::Failed);
        if let Thumbnail::Ready(Pixels { width, height, stride, alpha, data }) = thumbnail {
            let format = if *alpha { gdk::MemoryFormat::R8g8b8a8 } else { gdk::MemoryFormat::R8g8b8 };
            let texture = gdk::MemoryTexture::new(*width, *height, format, data, *stride as usize);
            image.set_paintable(Some(&texture));
        }
    });
    super::keep(&image, shown);
    image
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
