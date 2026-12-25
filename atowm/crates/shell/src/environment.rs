//! What the shell takes from its environment. `main` reads it once and hands it on, so nothing else
//! looks at a variable. `clippy.toml` lists the calls that would.
#![expect(clippy::disallowed_methods, reason = "this is where they belong")]

use anyhow::{Context, Result, anyhow, ensure};
use gtk::glib;
use std::{
    env,
    path::{Path, PathBuf},
};
use tracing_subscriber::EnvFilter;

const THEMES: &str = "ATOWM_THEME_PATH";
const LOG: &str = "ATOWM_LOG";
/// The login screen sets this to 1 when it animates.
const ARRIVAL: &str = "ATOWM_LOGIN_ANIMATION";

/// Variables that would mislead the programs that the shell starts.
pub const PRIVATE: [&str; 4] = [THEMES, LOG, "GSK_RENDERER", ARRIVAL];

pub struct Environment {
    /// Sockets and locks. They end with the login.
    pub runtime: PathBuf,
    /// What atowm remembers.
    pub state: PathBuf,
    /// The user's own files for atowm.
    pub config: PathBuf,
    /// Folders of shared data. The user's own comes first.
    pub data: Vec<PathBuf>,
    /// Folders of themes. The first one that has a theme wins.
    pub themes: Vec<PathBuf>,
    /// Where Codex keeps its account, unless the settings name another folder.
    pub codex: PathBuf,
    /// The login screen hands over with an animation.
    pub arriving: bool,
}

/// Without a value, a variable is as good as missing.
fn path(name: &str) -> Option<PathBuf> {
    env::var_os(name).filter(|value| !value.is_empty()).map(PathBuf::from)
}

fn absolute(name: &str, path: &Path) -> Result<()> {
    ensure!(path.is_absolute(), "{name} must be an absolute path, not “{}”", path.display());
    Ok(())
}

impl Environment {
    /// Also settles [`atowm_core::home`].
    pub fn read() -> Result<Self> {
        let home = path("HOME").context("HOME is not set")?;
        let (runtime, state, config) =
            (glib::user_runtime_dir(), glib::user_state_dir(), glib::user_config_dir());
        for (name, path) in [
            ("HOME", &home),
            ("XDG_RUNTIME_DIR", &runtime),
            ("XDG_STATE_HOME", &state),
            ("XDG_CONFIG_HOME", &config),
        ] {
            absolute(name, path)?;
        }
        // A user's themes come before installed ones, and those of a developer before both.
        let mut themes: Vec<PathBuf> =
            env::var_os(THEMES).map(|paths| env::split_paths(&paths).collect()).unwrap_or_default();
        let data: Vec<PathBuf> =
            std::iter::once(glib::user_data_dir()).chain(glib::system_data_dirs()).collect();
        themes.extend(data.iter().map(|path| path.join("atowm/themes")));
        let codex = path("CODEX_HOME").unwrap_or_else(|| home.join(".codex"));
        atowm_core::set_home(home);
        Ok(Self {
            runtime,
            state: state.join("atowm"),
            config: config.join("atowm"),
            data,
            themes,
            codex,
            arriving: env::var_os(ARRIVAL).is_some_and(|value| value == "1"),
        })
    }
}

/// What to log. Only warnings, unless the user asks for more.
pub fn log_filter() -> Result<EnvFilter> {
    let wanted = env::var_os(LOG).filter(|value| !value.is_empty()).unwrap_or_else(|| "warn".into());
    let wanted = wanted.to_string_lossy();
    EnvFilter::try_new(&wanted).map_err(|error| anyhow!("{LOG} makes no sense: {error}"))
}
