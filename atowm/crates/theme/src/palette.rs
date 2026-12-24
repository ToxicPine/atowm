//! Named colour roles. The JSON format is the repository's generated palette.

use anyhow::{Context, Result};
use gtk::gdk;
use serde::Deserialize;
use std::{collections::BTreeMap, fmt::Write, fs, path::Path};

#[derive(Clone, Debug, Default, Deserialize)]
pub struct Palette {
    ui: BTreeMap<String, String>,
}

impl Palette {
    pub fn read(path: &Path) -> Result<Self> {
        let context = || format!("palette {}", path.display());
        let palette: Self =
            serde_json::from_slice(&fs::read(path).with_context(context)?).with_context(context)?;
        for role in palette.ui.keys() {
            palette.color(role)?;
        }
        Ok(palette)
    }

    pub fn is_empty(&self) -> bool {
        self.ui.is_empty()
    }

    pub fn color(&self, role: &str) -> Result<gdk::RGBA> {
        let value = self.ui.get(role).with_context(|| format!("The palette has no colour “{role}”"))?;
        gdk::RGBA::parse(value).ok().with_context(|| format!("“{value}” is not a colour"))
    }

    /// The same for GTK 3, which has named colours instead of variables.
    pub fn named_colors(&self) -> String {
        self.ui.iter().map(|(role, value)| format!("@define-color {role} {value};\n")).collect()
    }

    /// Each role becomes a variable of the same name.
    pub fn css(&self) -> String {
        if self.is_empty() {
            return String::new();
        }
        let mut css = String::from(":root {\n");
        for (role, value) in &self.ui {
            writeln!(css, "  --{role}: {value};").expect("writing to a string cannot fail");
        }
        css.push('}');
        css
    }
}
