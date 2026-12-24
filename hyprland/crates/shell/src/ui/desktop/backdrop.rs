//! What is behind the windows: a wallpaper, or the theme's textured desktop.

use crate::{
    app::Msg,
    shell::Shell,
    ui::kit::{set_class, surface},
};
use atowm_core::wallpaper::{self, Background, Rule};
use atowm_i18n::tr;
use atowm_services::{State, Subscription};
use gtk::{gdk, gio, glib, prelude::*};
use gtk4_layer_shell::{Edge, Layer, LayerShell};
use std::collections::HashMap;

/// Outputs with the same wallpaper share its pixels.
type Image = State<Option<gdk::Texture>>;

struct Surface {
    /// Nothing for the theme's own.
    background: Option<Background>,
    window: gtk::Window,
    _image: Option<Subscription>,
}

pub struct Backdrops {
    shell: Shell,
    /// The user's own lines for the Sway session.
    rules: Vec<Rule>,
    surfaces: HashMap<gdk::Monitor, Surface>,
    images: HashMap<String, Image>,
    file: gio::File,
    _watch: Option<gio::FileMonitor>,
}

impl Backdrops {
    pub fn new(shell: &Shell) -> Self {
        let file = gio::File::for_path(glib::user_config_dir().join("atowm/wallpaper.conf"));
        let watch = file.monitor_file(gio::FileMonitorFlags::WATCH_MOVES, gio::Cancellable::NONE).ok();
        if let Some(watch) = &watch {
            let shell = shell.clone();
            watch.connect_changed(move |_, _, _, event| {
                if event != gio::FileMonitorEvent::Changed {
                    shell.send(Msg::Wallpaper);
                }
            });
        }
        let mut this = Self {
            shell: shell.clone(),
            rules: Vec::new(),
            surfaces: HashMap::new(),
            images: HashMap::new(),
            file,
            _watch: watch,
        };
        this.reload();
        this
    }

    /// Read the personal file. It is usually missing.
    pub fn reload(&mut self) {
        let text = self.file.path().and_then(|path| std::fs::read_to_string(path).ok());
        self.rules = wallpaper::rules(&text.unwrap_or_default());
    }

    pub fn sync(&mut self, monitors: &[gdk::Monitor]) {
        let mut kept = std::mem::take(&mut self.surfaces);
        for monitor in monitors {
            let connector = monitor.connector().unwrap_or_default();
            let description = monitor.description().unwrap_or_default();
            let wanted = self.shell.settings.wallpaper.of(&self.rules, &connector, &description);
            let surface = match kept.remove(monitor) {
                Some(surface) if surface.background == wanted => surface,
                old => {
                    let new = self.open(monitor, wanted);
                    // The new one is up before the old one goes.
                    if let Some(old) = old {
                        old.window.destroy();
                    }
                    match new {
                        Some(new) => new,
                        None => continue,
                    }
                }
            };
            self.surfaces.insert(monitor.clone(), surface);
        }
        for surface in kept.into_values() {
            surface.window.destroy();
        }
        let used: Vec<_> =
            self.surfaces.values().filter_map(|it| it.background.as_ref()?.image.as_ref()).collect();
        self.images.retain(|path, _| used.contains(&path));
    }

    fn open(&mut self, monitor: &gdk::Monitor, background: Option<Background>) -> Option<Surface> {
        if background.is_none() && !self.shell.theme.backdrop {
            return None;
        }
        let edges = [Edge::Top, Edge::Bottom, Edge::Left, Edge::Right];
        let name = if background.is_some() { "wallpaper" } else { "backdrop" };
        let window = surface(name, Layer::Background, &edges);
        set_class(&window, "backdrop", background.is_none());
        window.set_monitor(Some(monitor));
        window.set_exclusive_zone(-1);
        let image = background.as_ref().and_then(|own| {
            let canvas = canvas::Canvas::default();
            canvas.set_color(own.color.as_ref().and_then(|color| gdk::RGBA::parse(color).ok()));
            window.set_child(Some(&canvas));
            let (path, mode) = (own.image.as_ref()?, own.mode);
            Some(self.image(path).subscribe(move |texture| canvas.set_image(texture.clone(), mode)))
        });
        window.present();
        Some(Surface { background, window, _image: image })
    }

    /// Decoding takes a while, so it happens on another thread.
    fn image(&mut self, path: &str) -> Image {
        if let Some(image) = self.images.get(path) {
            return image.clone();
        }
        let image = Image::default();
        self.images.insert(path.into(), image.clone());
        let (shell, path, loaded) = (self.shell.clone(), path.to_owned(), image.clone());
        glib::spawn_future_local(async move {
            let file = path.clone();
            let texture = gio::spawn_blocking(move || gdk::Texture::from_filename(file)).await;
            match texture {
                Ok(Ok(texture)) => loaded.set(Some(texture)),
                Ok(Err(error)) => {
                    // Some of these messages name the file.
                    let detail = match error.message() {
                        named if named.contains(&path) => named.to_owned(),
                        other => format!("{path}: {other}"),
                    };
                    shell.send(Msg::Problem(tr!("Cannot show the wallpaper"), detail));
                }
                Err(_) => tracing::error!(path, "decoding the wallpaper panicked"),
            }
        });
        image
    }
}

/// A colour with an image on it.
mod canvas {
    use atowm_core::wallpaper::Mode;
    use gtk::{gdk, glib, graphene::Rect, gsk, prelude::*, subclass::prelude::*};
    use std::cell::{Cell, RefCell};

    #[derive(Default)]
    pub struct Imp {
        color: Cell<Option<gdk::RGBA>>,
        image: RefCell<Option<(gdk::Texture, Mode)>>,
    }

    #[glib::object_subclass]
    impl ObjectSubclass for Imp {
        const NAME: &'static str = "AtowmWallpaper";
        type Type = Canvas;
        type ParentType = gtk::Widget;
    }

    impl ObjectImpl for Imp {}

    impl WidgetImpl for Imp {
        fn snapshot(&self, snapshot: &gtk::Snapshot) {
            let canvas = self.obj();
            let area = Rect::new(0.0, 0.0, canvas.width() as f32, canvas.height() as f32);
            // Without a colour, the compositor's own background shows. It is the theme's.
            if let Some(color) = self.color.get() {
                snapshot.append_color(&color, &area);
            }
            if let Some((image, mode)) = &*self.image.borrow() {
                canvas.place(snapshot, &area, image, *mode);
            }
        }
    }

    glib::wrapper! {
        pub struct Canvas(ObjectSubclass<Imp>)
            @extends gtk::Widget,
            @implements gtk::Accessible, gtk::Buildable, gtk::ConstraintTarget;
    }

    impl Default for Canvas {
        fn default() -> Self {
            glib::Object::builder().property("overflow", gtk::Overflow::Hidden).build()
        }
    }

    impl Canvas {
        pub fn set_color(&self, color: Option<gdk::RGBA>) {
            self.imp().color.set(color);
        }

        pub fn set_image(&self, image: Option<gdk::Texture>, mode: Mode) {
            self.imp().image.replace(image.map(|image| (image, mode)));
            self.queue_draw();
        }

        fn place(&self, snapshot: &gtk::Snapshot, area: &Rect, image: &gdk::Texture, mode: Mode) {
            // One pixel of the image is one pixel of the screen, unless it is scaled to fit.
            let density = self.native().and_then(|native| native.surface()).map_or(1.0, |it| it.scale());
            let (wide, high) =
                (image.width() as f32 / density as f32, image.height() as f32 / density as f32);
            let (across, down) = (area.width() / wide, area.height() / high);
            let (x, y) = match mode {
                Mode::Fill => (across.max(down), across.max(down)),
                Mode::Fit => (across.min(down), across.min(down)),
                Mode::Stretch => (across, down),
                Mode::Center => (1.0, 1.0),
                Mode::Tile => {
                    let tile = Rect::new(0.0, 0.0, wide, high);
                    snapshot.push_repeat(area, Some(&tile));
                    snapshot.append_texture(image, &tile);
                    return snapshot.pop();
                }
            };
            let (wide, high) = (wide * x, high * y);
            let place = Rect::new((area.width() - wide) / 2.0, (area.height() - high) / 2.0, wide, high);
            snapshot.append_scaled_texture(image, gsk::ScalingFilter::Trilinear, &place);
        }
    }
}
