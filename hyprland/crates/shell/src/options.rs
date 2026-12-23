//! Command-line options.

use anyhow::{Result, bail};
use std::{ffi::OsString, path::PathBuf};

const HELP: &str = "\
Usage: atowm-shell [--config FILE]

Run the atowm desktop inside a Hyprland session.

  --config FILE  Settings, as JSON
  --help         Show this help
  --version      Show the version";

#[derive(Debug, Default)]
pub struct Options {
    pub config: Option<PathBuf>,
    /// Text to print instead of starting.
    pub answer: Option<String>,
}

impl Options {
    pub fn parse(arguments: impl Iterator<Item = OsString>) -> Result<Self> {
        let mut options = Self::default();
        let mut arguments = arguments;
        while let Some(argument) = arguments.next() {
            match argument.to_str() {
                Some("--config") => match arguments.next() {
                    Some(path) if !path.is_empty() => options.config = Some(path.into()),
                    _ => bail!("--config needs a file"),
                },
                Some("--help" | "-h") => options.answer = Some(HELP.into()),
                Some("--version") => {
                    options.answer = Some(format!("atowm-shell {}", env!("CARGO_PKG_VERSION")));
                }
                _ => bail!("Unknown argument: {}", argument.to_string_lossy()),
            }
        }
        Ok(options)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reports_usage_errors() {
        let parse = |list: &[&str]| Options::parse(list.iter().map(OsString::from));
        assert_eq!(parse(&["--config", "a b"]).unwrap().config, Some("a b".into()));
        assert!(parse(&["--config"]).is_err());
        assert!(parse(&["extra"]).is_err());
    }
}
