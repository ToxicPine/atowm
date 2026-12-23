//! Session settings, read once from the JSON file that the NixOS module writes.
//!
//! The file is shared with the Sway desktop. Sections that only it uses are ignored here.

use crate::keys::Keys;
use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use std::{collections::HashMap, path::Path};

const DEFAULT_KEYS: &str = include_str!(concat!(env!("CARGO_MANIFEST_DIR"), "/keybindings.json"));

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum ColorScheme {
    #[default]
    System,
    Light,
    Dark,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Appearance {
    pub theme: String,
    pub color_scheme: ColorScheme,
}

impl Default for Appearance {
    fn default() -> Self {
        Self { theme: "adwaita".into(), color_scheme: ColorScheme::System }
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Sidebar {
    pub max_docked_rows: usize,
    pub show_toggle_button: bool,
    pub show_shortcut_hints: bool,
}

impl Default for Sidebar {
    fn default() -> Self {
        Self { max_docked_rows: 3, show_toggle_button: true, show_shortcut_hints: true }
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct BarItem {
    pub enable: bool,
    pub show_date: bool,
    pub show_percentage: bool,
}

impl Default for BarItem {
    fn default() -> Self {
        Self { enable: true, show_date: false, show_percentage: false }
    }
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default)]
pub struct TopBar {
    pub keyboard: BarItem,
    pub clock: BarItem,
    pub battery: BarItem,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(default)]
pub struct Notifications {
    /// Previews on screen at once.
    pub visible: usize,
    /// Entries kept in session memory.
    pub limit: usize,
    /// Seconds a preview stays visible.
    pub timeout: u32,
}

impl Default for Notifications {
    fn default() -> Self {
        Self { visible: 2, limit: 100, timeout: 7 }
    }
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Settings {
    pub appearance: Appearance,
    pub sidebar: Sidebar,
    pub top_bar: TopBar,
    pub notifications: Notifications,
    keybindings: Option<HashMap<String, Vec<String>>>,
}

impl Settings {
    pub fn load(path: Option<&Path>) -> Result<Self> {
        let Some(path) = path else {
            return Ok(Self::default());
        };
        let context = || format!("Cannot use settings from {}", path.display());
        let text = std::fs::read_to_string(path).with_context(context)?;
        Self::parse(&text).with_context(context)
    }

    fn parse(text: &str) -> Result<Self> {
        let settings: Self = serde_json::from_str(text)?;
        ensure!(settings.sidebar.max_docked_rows > 0, "sidebar.maxDockedRows must be positive");
        ensure!(
            settings.notifications.visible > 0 && settings.notifications.timeout > 0,
            "notifications.visible and notifications.timeout must be positive"
        );
        ensure!(
            settings.notifications.visible <= settings.notifications.limit,
            "notifications.visible cannot exceed notifications.limit"
        );
        Ok(settings)
    }

    pub fn keys(&self) -> Keys {
        Keys(
            self.keybindings.clone().unwrap_or_else(|| {
                serde_json::from_str(DEFAULT_KEYS).expect("the bundled shortcuts are valid")
            }),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_the_sway_settings_file_and_reports_bad_values() {
        let settings = Settings::parse(
            r#"{"takeAction":{"enable":false},"statusItems":[],
                "topBar":{"clock":{"enable":true,"showDate":true},"tray":{"enable":true,"maxIcons":null}},
                "sidebar":{"maxDockedRows":2,"showToggleButton":false,"showShortcutHints":true},
                "defaultWorkspacePreset":{"local":null,"remote":null},
                "keybindings":{"launcher":["Alt+F2"]}}"#,
        )
        .unwrap();
        assert!(settings.top_bar.clock.show_date && !settings.sidebar.show_toggle_button);
        assert_eq!(settings.appearance.theme, "adwaita");
        assert_eq!(settings.keys().first("launcher"), Some("Alt+F2"));
        for bad in [
            r#"{"sidebar":{"maxDockedRows":0}}"#,
            r#"{"notifications":{"visible":9,"limit":3}}"#,
            r#"{"appearance":{"colorScheme":"sepia"}}"#,
        ] {
            assert!(Settings::parse(bad).is_err(), "{bad}");
        }
    }
}
