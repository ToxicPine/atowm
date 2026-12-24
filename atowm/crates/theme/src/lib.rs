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
//! theme is little more than a name. See `atowm/README.md` for the file format.

mod icons;
mod palette;
mod windows;

pub use icons::Icon;
pub use palette::Palette;

use anyhow::{Context, Result, bail, ensure};
use gtk::{gdk, prelude::*};
use serde::Deserialize;
use std::{
    collections::HashMap,
    env,
    fmt::Write,
    fs,
    path::{Path, PathBuf},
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

/// What a stylesheet cannot say: where the parts stand, and what they contain.
#[derive(Clone, Debug, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "kebab-case")]
pub struct Layout {
    /// The compositor keeps this much space free. The stylesheet has both as `--bar-height` and
    /// `--sidebar-width`.
    pub bar_height: i32,
    pub sidebar_width: i32,
    /// The sidebar covers the corner of the bar and has the button that hides it on its edge.
    /// Otherwise it starts below the bar, which has the button in that corner.
    pub full_height_sidebar: bool,
    /// Pad the number of workspaces in a section to this many digits.
    pub count_digits: usize,
    /// Start dialog titles at the edge instead of centring them.
    pub start_titles: bool,
    /// Keep indicators and switches in place while they are idle or the machine lacks them.
    pub show_idle: bool,
    /// Show an icon beside the name of who sent a notification.
    pub source_icons: bool,
    /// Steps in a notification's countdown, or 0 to leave it out.
    pub countdown_steps: u32,
}

impl Default for Layout {
    fn default() -> Self {
        Self {
            bar_height: 36,
            sidebar_width: 252,
            full_height_sidebar: false,
            count_digits: 1,
            start_titles: false,
            show_idle: false,
            source_icons: true,
            countdown_steps: 0,
        }
    }
}

impl Layout {
    fn css(&self) -> String {
        let Self { bar_height, sidebar_width, .. } = self;
        format!(":root {{ --bar-height: {bar_height}px; --sidebar-width: {sidebar_width}px; }}")
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "kebab-case")]
struct Manifest {
    /// Overrides the user's light or dark preference.
    color_scheme: Option<Scheme>,
    /// A JSON file with a `ui` object of colour roles.
    palette: Option<String>,
    /// Put a surface with the style class `backdrop` behind the windows.
    #[serde(default)]
    backdrop: bool,
    #[serde(default)]
    layout: Layout,
    #[serde(default)]
    icons: HashMap<Icon, String>,
    #[serde(default)]
    windows: Windows,
}

pub struct Theme {
    pub layout: Layout,
    pub backdrop: bool,
    scheme: Option<Scheme>,
    base: String,
    style: Option<PathBuf>,
    /// Rules for the remote window viewer, which runs on GTK 3.
    viewer: Option<PathBuf>,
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
            Some(directory) => Self::read(&directory)
                .with_context(|| format!("Cannot use the theme in {}", directory.display())),
            None if id == DEFAULT => Ok(Self::fallback()),
            None => bail!("There is no theme named “{id}”"),
        }
    }

    /// Plain libadwaita. It needs no files.
    pub fn fallback() -> Self {
        let manifest = toml::from_str(DEFAULT_MANIFEST).expect("the default theme is valid");
        Self::build(manifest, None).expect("the default theme needs no files")
    }

    fn read(directory: &Path) -> Result<Self> {
        // GTK reads images and icons when it first draws them. By then, a system update may have
        // pointed the links in this path at another version.
        let directory = directory.canonicalize()?;
        let manifest = fs::read_to_string(directory.join("theme.toml"))?;
        Self::build(toml::from_str(&manifest)?, Some(&directory))
    }

    fn build(manifest: Manifest, directory: Option<&Path>) -> Result<Self> {
        let file =
            |name: &str| directory.context("a built-in theme has no files").map(|path| path.join(name));
        let palette = match &manifest.palette {
            Some(name) => Palette::read(&file(name)?)?,
            None => Palette::default(),
        };
        manifest.windows.check(&palette)?;
        let layout = manifest.layout;
        Ok(Self {
            scheme: manifest.color_scheme,
            backdrop: manifest.backdrop,
            base: format!("{BASE}\n{}\n{}", layout.css(), palette.css()),
            layout,
            style: directory.map(|path| path.join("style.css")).filter(|path| path.is_file()),
            viewer: directory.map(|path| path.join("viewer.css")).filter(|path| path.is_file()),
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

    /// A GTK 3 stylesheet for the remote window viewer, with the colours that this widget has now.
    pub fn viewer(&self, widget: &impl IsA<gtk::Widget>) -> String {
        // GTK 4 still knows libadwaita's variables as named colours, with their current values.
        #[allow(deprecated)]
        let color = |name: &str| widget.style_context().lookup_color(name);
        let shared = [
            ("theme_bg_color", "window_bg_color"),
            ("theme_base_color", "popover_bg_color"),
            ("theme_fg_color", "popover_fg_color"),
            ("theme_selected_bg_color", "accent_bg_color"),
        ];
        let mut css = String::new();
        for (name, color) in shared.iter().filter_map(|(name, source)| Some((name, color(source)?))) {
            writeln!(css, "@define-color {name} {color};").expect("writing to a string cannot fail");
        }
        css.push_str(&self.palette.named_colors());
        if let Some(path) = &self.viewer {
            let uri = gtk::gio::File::for_path(path).uri();
            writeln!(css, "@import url(\"{uri}\");").expect("writing to a string cannot fail");
        }
        css
    }

    /// The stripe of the workspace on the monitor with this position in the session.
    pub fn output_color(&self, index: usize) -> String {
        match index {
            0 => "var(--accent-color)".into(),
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

    /// Every theme here and in `ATOWM_THEME_PATH` loads and only names colours that its palette has.
    #[test]
    fn themes_are_complete() {
        let mut roots = vec![Path::new(env!("CARGO_MANIFEST_DIR")).join("../../themes")];
        if let Some(paths) = env::var_os("ATOWM_THEME_PATH") {
            roots.extend(env::split_paths(&paths));
        }
        for entry in roots.iter().flat_map(|root| fs::read_dir(root).unwrap()) {
            let path = entry.unwrap().path();
            let theme = Theme::read(&path).unwrap();
            let style = theme.style.as_ref().map(|path| fs::read_to_string(path).unwrap());
            for role in style.unwrap_or_default().split("var(--").skip(1) {
                let role = role.split([')', ',']).next().unwrap();
                // libadwaita's own variables have a hyphen, and the palette's roles have none.
                if !role.contains('-') {
                    theme.palette.color(role).unwrap();
                }
            }
        }
    }

    #[test]
    fn rejects_paths_and_unknown_fields() {
        assert!(Theme::load("../adwaita").is_err());
        assert!(Theme::load("missing").is_err());
        assert!(toml::from_str::<Manifest>("layout.bar = 3").is_err());
        assert!(toml::from_str::<Manifest>("icons.unheard-of = \"a\"").is_err());
    }
}
