//! Themes as data.
//!
//! Styles compose in four layers, each on top of the last:
//!
//! 1. libadwaita's own stylesheet, including the user's colour scheme and accent.
//! 2. `base.css`, the shell's structure. It only uses libadwaita's variables and style classes.
//! 3. The theme's palette, as variables.
//! 4. The theme's `style.css`. It can refer to images beside it.
//!
//! A theme is a directory with a `theme.toml`. Everything else in it is optional, so the default
//! theme is little more than a name. See `hyprland/README.md` for the file format.

mod enamel;
mod icons;
mod paint;
mod palette;
mod windows;

pub use enamel::Enamel;
pub use icons::Icon;
pub use palette::Palette;

use anyhow::{Context, Result, bail, ensure};
use gtk::gdk;
use serde::Deserialize;
use std::{
    collections::HashMap,
    env, fs,
    path::{Path, PathBuf},
    rc::Rc,
};
use windows::Windows;

const BASE: &str = include_str!("base.css");
const DEFAULT: &str = "adwaita";
const DEFAULT_MANIFEST: &str = include_str!("../../../themes/adwaita/theme.toml");

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Scheme {
    Light,
    Dark,
}

/// Sizes that code needs. Everything else belongs in the stylesheet.
#[derive(Clone, Debug, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "kebab-case")]
pub struct Metrics {
    pub bar_height: i32,
    pub sidebar_width: i32,
    /// The sidebar reaches the top of the screen, and the handle on its edge hides it. Otherwise
    /// the bar spans the screen and starts with the button.
    pub tall_sidebar: bool,
    /// Space around the sidebar's rows, outside any painted frame.
    pub sidebar_inset: i32,
    /// Pad the number of workspaces in a section to this many digits.
    pub count_digits: usize,
    /// Start dialog titles at the edge instead of centring them.
    pub start_titles: bool,
    /// Keep indicators and switches in place while they are idle or the machine lacks them.
    pub show_idle: bool,
    pub preview_width: i32,
    /// Steps in a notification's countdown, or 0 to leave it out.
    pub preview_steps: u32,
}

impl Default for Metrics {
    fn default() -> Self {
        Self {
            bar_height: 36,
            sidebar_width: 252,
            tall_sidebar: false,
            sidebar_inset: 0,
            count_digits: 1,
            start_titles: false,
            show_idle: false,
            preview_width: 366,
            preview_steps: 0,
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "kebab-case")]
struct Manifest {
    name: String,
    /// Overrides the user's light or dark preference.
    color_scheme: Option<Scheme>,
    /// A JSON file with a `ui` object of colour roles.
    palette: Option<String>,
    painter: Option<String>,
    /// Put a surface with the style class `backdrop` behind the windows.
    #[serde(default)]
    backdrop: bool,
    #[serde(default)]
    metrics: Metrics,
    #[serde(default)]
    icons: HashMap<Icon, String>,
    #[serde(default)]
    windows: Windows,
}

/// Draws what CSS cannot, such as frames that join across widgets. Everything goes through GSK
/// render nodes, so the GPU does the work.
pub trait Painter {
    fn bar(&self, snapshot: &gtk::Snapshot, width: f32, height: f32);
    fn sidebar(&self, snapshot: &gtk::Snapshot, width: f32, height: f32, bands: &[Band]);
    fn legend(&self, snapshot: &gtk::Snapshot, width: f32, height: f32, notched: bool);
    fn grip(&self, snapshot: &gtk::Snapshot, width: f32, height: f32, hover: bool, collapsed: bool);
}

/// A section header's place in the sidebar.
#[derive(Clone, Copy, Debug)]
pub struct Band {
    pub y: f32,
    pub height: f32,
    pub hover: bool,
}

pub struct Theme {
    pub id: String,
    pub name: String,
    pub metrics: Metrics,
    pub painter: Option<Rc<dyn Painter>>,
    pub backdrop: bool,
    scheme: Option<Scheme>,
    base: String,
    style: Option<PathBuf>,
    icon_directory: Option<PathBuf>,
    icons: HashMap<Icon, String>,
    palette: Palette,
    windows: Windows,
}

/// User themes come first, then installed ones. `ATOWM_THEME_PATH` outranks both.
fn directories() -> Vec<PathBuf> {
    let mut paths: Vec<PathBuf> =
        env::var_os("ATOWM_THEME_PATH").map(|value| env::split_paths(&value).collect()).unwrap_or_default();
    let data = std::iter::once(gtk::glib::user_data_dir()).chain(gtk::glib::system_data_dirs());
    paths.extend(data.map(|path| path.join("atowm/themes")));
    paths
}

impl Theme {
    pub fn load(id: &str) -> Result<Self> {
        ensure!(!id.is_empty() && !id.starts_with('.') && !id.contains('/'), "“{id}” is not a theme name");
        let found = directories()
            .into_iter()
            .map(|directory| directory.join(id))
            .find(|directory| directory.join("theme.toml").is_file());
        match found {
            Some(directory) => Self::read(id, &directory)
                .with_context(|| format!("Cannot use the theme in {}", directory.display())),
            None if id == DEFAULT => Ok(Self::fallback()),
            None => bail!("There is no theme named “{id}”"),
        }
    }

    /// Plain libadwaita. It needs no files.
    pub fn fallback() -> Self {
        let manifest = toml::from_str(DEFAULT_MANIFEST).expect("the default theme is valid");
        Self::build(DEFAULT, manifest, None).expect("the default theme needs no files")
    }

    fn read(id: &str, directory: &Path) -> Result<Self> {
        let manifest = fs::read_to_string(directory.join("theme.toml"))?;
        Self::build(id, toml::from_str(&manifest)?, Some(directory))
    }

    fn build(id: &str, manifest: Manifest, directory: Option<&Path>) -> Result<Self> {
        let file =
            |name: &str| directory.context("a built-in theme has no files").map(|path| path.join(name));
        let palette = match &manifest.palette {
            Some(name) => Palette::read(&file(name)?)?,
            None => Palette::default(),
        };
        let painter: Option<Rc<dyn Painter>> = match manifest.painter.as_deref() {
            None => None,
            Some("enamel") => Some(Rc::new(Enamel::new(&palette)?)),
            Some(other) => bail!("Unknown painter “{other}”"),
        };
        manifest.windows.check(&palette)?;
        Ok(Self {
            id: id.into(),
            name: manifest.name,
            metrics: manifest.metrics,
            painter,
            scheme: manifest.color_scheme,
            backdrop: manifest.backdrop,
            base: format!("{BASE}\n{}", palette.css()),
            style: directory.map(|path| path.join("style.css")).filter(|path| path.is_file()),
            icon_directory: directory.map(|path| path.join("icons")).filter(|path| path.is_dir()),
            icons: manifest.icons,
            palette,
            windows: manifest.windows,
        })
    }

    /// Style every window on this display.
    pub fn install(&self, display: &gdk::Display, preference: Option<Scheme>) {
        let style = adw::StyleManager::for_display(display);
        style.set_color_scheme(match self.scheme.or(preference) {
            Some(Scheme::Dark) => adw::ColorScheme::ForceDark,
            Some(Scheme::Light) => adw::ColorScheme::ForceLight,
            None => adw::ColorScheme::Default,
        });
        gtk::gio::resources_register_include!("atowm.gresource").expect("the resources are bundled");
        let icons = gtk::IconTheme::for_display(display);
        icons.add_resource_path(icons::RESOURCES);
        if let Some(path) = &self.icon_directory {
            icons.add_search_path(path);
        }
        let layer = |priority: u32| {
            let provider = gtk::CssProvider::new();
            provider.connect_parsing_error(|_, section, error| {
                tracing::error!(at = %section.to_str(), %error, "invalid theme style");
            });
            gtk::style_context_add_provider_for_display(
                display,
                &provider,
                gtk::STYLE_PROVIDER_PRIORITY_APPLICATION + priority,
            );
            provider
        };
        layer(0).load_from_string(&self.base);
        if let Some(path) = &self.style {
            // Loading by path lets the style refer to images beside it.
            layer(1).load_from_path(path);
        }
    }

    /// The icon name to use, or nothing if this theme leaves the icon out.
    pub fn icon(&self, icon: Icon) -> &str {
        self.icons.get(&icon).map_or_else(|| icon.adwaita(), String::as_str)
    }

    /// Window frames and tab bars, as code for Hyprland's `eval`.
    pub fn compositor(&self, display: &gdk::Display) -> String {
        let style = adw::StyleManager::for_display(display);
        self.windows.lua(&self.palette, style.is_dark(), &style.accent_color_rgba())
    }

    /// The stripe of the workspace on the monitor with this position in the session.
    pub fn output_color(&self, index: usize) -> String {
        match index {
            0 if self.palette.is_empty() => "var(--accent-color)".into(),
            0 => "var(--info)".into(),
            // Step by the golden angle, so any number of monitors stays distinct.
            _ => {
                let hue = (195.0 - 137.508 * index as f64).rem_euclid(360.0);
                format!("oklch(0.84 0.072 {hue:.1})")
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Every bundled theme loads and only names colours that its palette has.
    #[test]
    fn bundled_themes_are_complete() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../themes");
        for entry in fs::read_dir(root).unwrap() {
            let path = entry.unwrap().path();
            let id = path.file_name().unwrap().to_str().unwrap();
            let theme = Theme::read(id, &path).unwrap();
            let style = theme.style.as_ref().map(|path| fs::read_to_string(path).unwrap());
            for role in style.unwrap_or_default().split("var(--").skip(1) {
                let role = role.split([')', ',']).next().unwrap();
                if role.chars().any(char::is_uppercase) {
                    theme.palette.color(role).unwrap();
                }
            }
        }
    }

    #[test]
    fn rejects_paths_and_unknown_fields() {
        assert!(Theme::load("../adwaita").is_err());
        assert!(Theme::load("missing").is_err());
        assert!(toml::from_str::<Manifest>("name = \"x\"\nmetrics.bar = 3").is_err());
        assert!(toml::from_str::<Manifest>("name = \"x\"\nicons.unheard-of = \"a\"").is_err());
    }
}
