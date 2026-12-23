//! Resolved shortcuts, as labels. Nix gives Hyprland and the shell the same catalogue.

use std::collections::HashMap;

#[derive(Clone, Debug, Default)]
pub struct Keys(pub HashMap<String, Vec<String>>);

impl Keys {
    pub fn all(&self, action: &str) -> &[String] {
        self.0.get(action).map_or(&[], Vec::as_slice)
    }

    pub fn first(&self, action: &str) -> Option<&str> {
        self.all(action).first().map(String::as_str)
    }

    /// Append the action's first shortcut to a tooltip.
    pub fn hint(&self, action: &str, text: &str) -> String {
        match self.first(action) {
            Some(key) => format!("{text}  ·  {key}"),
            None => text.into(),
        }
    }

    /// The key to press for a numbered guide entry while Super is held.
    pub fn badge(&self, number: usize) -> &str {
        let key = self.first(&format!("workspace{number}")).unwrap_or_default();
        key.strip_prefix("Super+").unwrap_or(key)
    }
}
