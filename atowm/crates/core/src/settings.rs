//! Session settings, read once from the JSON file that the NixOS module writes.
//!
//! An option that this version does not know is an error, so a typo cannot go unnoticed.

use crate::{keys::Keys, model::Limits, protocol::Side, target::Target, wallpaper::Wallpaper};
use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Deserializer, de::Error};
use std::{
    collections::{BTreeMap, HashMap},
    path::Path,
};

const DEFAULT_KEYS: &str = include_str!(concat!(env!("CARGO_MANIFEST_DIR"), "/keybindings.json"));
/// Only a session in a window has this shortcut.
const NESTED_FULLSCREEN: &str = "nestedFullscreen";

fn bundled_keys() -> HashMap<String, Vec<String>> {
    serde_json::from_str(DEFAULT_KEYS).expect("the bundled shortcuts are valid")
}

fn is_color(text: &str) -> bool {
    let digits = text.strip_prefix('#');
    digits.is_some_and(|digits| digits.len() == 6 && digits.bytes().all(|byte| byte.is_ascii_hexdigit()))
}

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum ColorScheme {
    #[default]
    System,
    Light,
    Dark,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "camelCase")]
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
#[serde(default, deny_unknown_fields, rename_all = "camelCase")]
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
#[serde(default, deny_unknown_fields, rename_all = "camelCase")]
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

#[derive(Clone, Debug, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "camelCase")]
pub struct Tray {
    pub enable: bool,
    /// Icons to show before the rest move into a menu.
    pub max_icons: Option<usize>,
}

impl Default for Tray {
    fn default() -> Self {
        Self { enable: true, max_icons: None }
    }
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct TopBar {
    pub tray: Tray,
    pub keyboard: BarItem,
    pub clock: BarItem,
    pub battery: BarItem,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Notifications {
    /// Previews on screen at once.
    pub visible: usize,
    /// Entries kept in session memory.
    pub limit: usize,
    /// Seconds a preview stays visible.
    pub timeout: u32,
    /// Play the sounds that applications ask for.
    pub sounds: bool,
}

impl Default for Notifications {
    fn default() -> Self {
        Self { visible: 2, limit: 100, timeout: 7, sounds: true }
    }
}

/// Clipboard history. It stays in memory.
#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "camelCase")]
pub struct Clipboard {
    pub enable: bool,
    pub images: bool,
    /// Entries to keep.
    pub limit: usize,
    pub max_bytes: usize,
    /// How long to keep an entry.
    pub minutes: u64,
}

impl Default for Clipboard {
    fn default() -> Self {
        Self { enable: false, images: true, limit: 50, max_bytes: 32 << 20, minutes: 60 }
    }
}

/// Saved launches.
#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(default)]
pub struct History {
    /// Entries to keep.
    pub limit: usize,
}

impl Default for History {
    fn default() -> Self {
        Self { limit: 200 }
    }
}

/// Saved folders and SSH addresses.
#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(default)]
pub struct Projects {
    /// Entries to keep.
    pub limit: usize,
}

impl Default for Projects {
    fn default() -> Self {
        Self { limit: 100 }
    }
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "camelCase")]
pub struct TakeAction {
    pub enable: bool,
    pub codex_home: Option<String>,
    pub profile: Option<String>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "camelCase")]
pub struct Autocomplete {
    pub codex_home: Option<String>,
    pub model: String,
    pub reasoning_effort: String,
    pub debounce_ms: u64,
    /// Hide suggestions that the model is less sure about.
    pub min_confidence: f64,
    pub timeout_seconds: u64,
}

impl Default for Autocomplete {
    fn default() -> Self {
        Self {
            codex_home: None,
            model: "gpt-6-luna".into(),
            reasoning_effort: "low".into(),
            debounce_ms: 420,
            min_confidence: 0.85,
            timeout_seconds: 25,
        }
    }
}

/// One window of a workspace preset. The first one has no neighbour.
#[derive(Clone, Debug, Default, Deserialize, PartialEq)]
#[serde(default, deny_unknown_fields, rename_all = "camelCase")]
pub struct PresetWindow {
    pub local_app: Option<String>,
    pub local_command: Option<Vec<String>>,
    pub remote_app: Option<String>,
    pub remote_command: Option<Vec<String>>,
    pub right_of: Option<usize>,
    pub below: Option<usize>,
    pub tab_with: Option<usize>,
    /// Percent of the space it shares with its neighbour.
    pub size: Option<u8>,
}

impl PresetWindow {
    /// The position of its neighbour, starting at 1, and the side to open on.
    pub fn place(&self) -> (usize, Side) {
        match (self.right_of, self.below, self.tab_with) {
            (Some(other), ..) => (other, Side::Right),
            (_, Some(other), _) => (other, Side::Below),
            (.., other) => (other.unwrap_or(1), Side::Tab),
        }
    }

    /// Whether it can be window `position` of a preset for this kind of project.
    fn fits(&self, position: usize, remote: bool) -> bool {
        let commands = [&self.local_command, &self.remote_command];
        let targets = commands.iter().filter(|it| it.is_some()).count()
            + [&self.local_app, &self.remote_app].iter().filter(|it| it.is_some()).count();
        targets == 1
            && commands.into_iter().flatten().all(|it| it.first().is_some_and(|name| !name.is_empty()))
            && (remote || (self.remote_app.is_none() && self.remote_command.is_none()))
            && (position == 1 || (1..position).contains(&self.place().0))
            && self.size.is_none_or(|size| (1..=99).contains(&size))
    }
}

/// A named arrangement, for projects here and on a server.
#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
struct Preset {
    local: Vec<PresetWindow>,
    remote: Vec<PresetWindow>,
}

impl Preset {
    fn windows(&self, remote: bool) -> &Vec<PresetWindow> {
        if remote { &self.remote } else { &self.local }
    }
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
struct DefaultPreset {
    local: Option<String>,
    remote: Option<String>,
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "camelCase")]
pub struct Settings {
    pub autocomplete: Autocomplete,
    pub take_action: TakeAction,
    pub clipboard: Clipboard,
    pub history: History,
    pub projects: Projects,
    /// Top bar entries of enabled integrations.
    pub status_items: Vec<String>,
    /// The servers to offer, in the user's order. The user can still name any other.
    #[serde(deserialize_with = "hosts")]
    pub ssh_hosts: Vec<Target>,
    /// In alphabetical order.
    workspace_presets: BTreeMap<String, Preset>,
    default_workspace_preset: DefaultPreset,
    pub appearance: Appearance,
    pub sidebar: Sidebar,
    pub top_bar: TopBar,
    pub wallpaper: Wallpaper,
    pub notifications: Notifications,
    /// Every monitor shows the same workspace, with windows of its own.
    pub extend_workspaces: bool,
    /// Runs in a window of another desktop, which keeps power and keyboard layouts to itself.
    pub nested: bool,
    keybindings: Option<HashMap<String, Vec<String>>>,
}

fn hosts<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Vec<Target>, D::Error> {
    let names = Vec::<String>::deserialize(deserializer)?;
    let host = |name: &String| {
        Target::host_only(name).map_err(|error| D::Error::custom(format!("sshHosts: {name}: {error}")))
    };
    names.iter().map(host).collect()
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
        let autocomplete = &settings.autocomplete;
        ensure!(
            (0.0..=1.0).contains(&autocomplete.min_confidence),
            "autocomplete.minConfidence must be from 0 to 1"
        );
        ensure!(autocomplete.timeout_seconds > 0, "autocomplete.timeoutSeconds must be positive");
        for (name, home) in
            [("autocomplete", &autocomplete.codex_home), ("takeAction", &settings.take_action.codex_home)]
        {
            let absolute = home.as_ref().is_none_or(|home| Path::new(home).is_absolute());
            ensure!(absolute, "{name}.codexHome must be an absolute path");
        }
        for color in settings.wallpaper.colors() {
            ensure!(is_color(color), "wallpaper has the colour {color}, which is not like #1a2b3c");
        }
        if let Some(keys) = &settings.keybindings {
            let mut known = bundled_keys();
            if settings.nested {
                known.insert(NESTED_FULLSCREEN.into(), Vec::new());
            }
            let strange = keys.keys().find(|name| !known.contains_key(*name));
            ensure!(strange.is_none(), "keybindings.{} is not a shortcut", strange.map_or("", |name| name));
        }
        let clipboard = &settings.clipboard;
        ensure!(
            clipboard.limit > 0 && clipboard.max_bytes > 0 && clipboard.minutes > 0,
            "clipboard limits must be positive"
        );
        ensure!(
            settings.history.limit > 0 && settings.projects.limit > 0,
            "history.limit and projects.limit must be positive"
        );
        for (name, preset) in &settings.workspace_presets {
            for remote in [false, true] {
                let mut windows = preset.windows(remote).iter().enumerate();
                ensure!(
                    windows.all(|(index, window)| window.fits(index + 1, remote)),
                    "workspacePresets.{name} is invalid"
                );
            }
        }
        let defaults = &settings.default_workspace_preset;
        for name in [&defaults.local, &defaults.remote].into_iter().flatten() {
            ensure!(settings.workspace_presets.contains_key(name), "{name} is not a workspace preset");
        }
        Ok(settings)
    }

    pub fn limits(&self) -> Limits {
        Limits { history: self.history.limit, projects: self.projects.limit, hosts: self.ssh_hosts.clone() }
    }

    pub fn preset_names(&self) -> impl Iterator<Item = &str> {
        self.workspace_presets.keys().map(String::as_str)
    }

    pub fn default_preset(&self, remote: bool) -> Option<&str> {
        let defaults = &self.default_workspace_preset;
        if remote { defaults.remote.as_deref() } else { defaults.local.as_deref() }
    }

    /// What a preset opens. An unknown name opens nothing.
    pub fn preset(&self, name: Option<&str>, remote: bool) -> Vec<PresetWindow> {
        let preset = name.and_then(|name| self.workspace_presets.get(name));
        preset.map(|preset| preset.windows(remote).clone()).unwrap_or_default()
    }

    pub fn keys(&self) -> Keys {
        Keys(self.keybindings.clone().unwrap_or_else(bundled_keys))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_the_module_settings_and_reports_bad_values() {
        let settings = Settings::parse(
            r#"{"takeAction":{"enable":false},"statusItems":[],
                "topBar":{"clock":{"enable":true,"showDate":true},"tray":{"enable":true,"maxIcons":null}},
                "sidebar":{"maxDockedRows":2,"showToggleButton":false,"showShortcutHints":true},
                "defaultWorkspacePreset":{"local":null,"remote":null},
                "autocomplete":{"codexHome":null,"minConfidence":1},
                "keybindings":{"launcher":["Alt+F2"]}}"#,
        )
        .unwrap();
        assert!(settings.top_bar.clock.show_date && !settings.sidebar.show_toggle_button);
        assert_eq!(settings.appearance.theme, "adwaita");
        assert_eq!(settings.keys().first("launcher"), Some("Alt+F2"));
        let limits = Settings::parse(r#"{"history":{"limit":7}}"#).unwrap().limits();
        assert_eq!((limits.history, limits.projects), (7, 100));
        let hosts = Settings::parse(r#"{"sshHosts":["dev","sam@atlas:2222"]}"#).unwrap().ssh_hosts;
        assert_eq!(hosts.iter().map(Target::name).collect::<Vec<_>>(), ["dev", "sam@atlas:2222"]);
        let presets = Settings::parse(
            r#"{"workspacePresets":{"Dev":{"remote":[{"localCommand":["nvim"]},{"remoteApp":"x","below":1}]}},
                "defaultWorkspacePreset":{"remote":"Dev"}}"#,
        )
        .unwrap();
        assert_eq!(presets.preset(presets.default_preset(true), true)[1].place(), (1, Side::Below));
        assert!(presets.preset(Some("Dev"), false).is_empty());
        for bad in [
            r#"{"sidebar":{"width":300}}"#,
            r#"{"sidebar":{"maxDockedRows":0}}"#,
            r#"{"sshHosts":["dev/srv"]}"#,
            r#"{"history":{"limit":0}}"#,
            r#"{"notifications":{"visible":9,"limit":3}}"#,
            r#"{"appearance":{"colorScheme":"sepia"}}"#,
            r#"{"autocomplete":{"minConfidence":1.5}}"#,
            r#"{"takeAction":{"codexHome":"codex"}}"#,
            r#"{"wallpaper":{"outputs":{"DP-1":{"color":"burgundy"}}}}"#,
            r#"{"keybindings":{"launchre":["Alt+F2"]}}"#,
            r#"{"keybindings":{"nestedFullscreen":["F11"]}}"#,
            r#"{"defaultWorkspacePreset":{"local":"Missing"}}"#,
            r#"{"workspacePresets":{"A":{"local":[{"localApp":"a"},{"localApp":"b","rightOf":2}]}}}"#,
            r#"{"workspacePresets":{"A":{"local":[{"remoteApp":"b"}]}}}"#,
        ] {
            assert!(Settings::parse(bad).is_err(), "{bad}");
        }
    }
}
