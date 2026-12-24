//! State and rules shared by every front end. Nothing here draws or talks to a compositor.

pub mod keys;
pub mod model;
pub mod protocol;
pub mod settings;
pub mod target;
pub mod wallpaper;

use std::{
    io::Read,
    path::{Path, PathBuf},
};

pub fn home() -> PathBuf {
    std::env::var_os("HOME").map_or_else(|| "/".into(), PathBuf::from)
}

/// An unpredictable name or key, as twice this many hexadecimal digits.
pub fn random_hex(bytes: usize) -> std::io::Result<String> {
    let mut buffer = vec![0; bytes];
    std::fs::File::open("/dev/urandom")?.read_exact(&mut buffer)?;
    Ok(buffer.iter().map(|byte| format!("{byte:02x}")).collect())
}

/// Replace the home directory with `~`.
pub fn short_path(path: &str) -> String {
    match Path::new(path).strip_prefix(home()) {
        Ok(rest) if rest.as_os_str().is_empty() => "~".into(),
        Ok(rest) => format!("~/{}", rest.display()),
        Err(_) => path.into(),
    }
}

/// Expand `~` in a typed path.
pub fn expand_path(path: &str) -> PathBuf {
    match path.strip_prefix('~') {
        Some("") => home(),
        Some(rest) if rest.starts_with('/') => home().join(&rest[1..]),
        _ => path.into(),
    }
}
