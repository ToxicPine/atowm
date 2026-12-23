//! Window frames, gaps and tab bars. Hyprland draws these, from the same colour roles.

use crate::Palette;
use anyhow::{Context, Result};
use gtk::gdk;
use serde::Deserialize;

/// `accent`, a palette role, or a colour with separate light and dark values.
#[derive(Clone, Debug, Deserialize)]
#[serde(untagged)]
pub(crate) enum Color {
    One(String),
    Pair { light: String, dark: String },
}

impl Color {
    fn both(value: &str) -> Self {
        Self::One(value.into())
    }

    fn resolve(&self, palette: &Palette, dark: bool, accent: &gdk::RGBA) -> Result<gdk::RGBA> {
        let name = match self {
            Self::One(name) => name,
            Self::Pair { light, dark: night } => {
                if dark {
                    night
                } else {
                    light
                }
            }
        };
        if name == "accent" {
            return Ok(*accent);
        }
        if name.starts_with(['#', 'r'])
            && let Ok(color) = gdk::RGBA::parse(name)
        {
            return Ok(color);
        }
        palette.color(name).with_context(|| format!("window colour “{name}”"))
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "kebab-case")]
pub(crate) struct Tabs {
    height: u32,
    rounding: u32,
    font: String,
    font_size: u32,
    text: Color,
    inactive_text: Color,
    active: Color,
    inactive: Color,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "kebab-case")]
pub(crate) struct Windows {
    gap: u32,
    border: u32,
    rounding: u32,
    shadow: bool,
    active_border: Color,
    inactive_border: Color,
    background: Color,
    tabs: Tabs,
}

fn pair(light: &str, dark: &str) -> Color {
    Color::Pair { light: light.into(), dark: dark.into() }
}

impl Default for Tabs {
    fn default() -> Self {
        Self {
            height: 28,
            rounding: 9,
            font: "Adwaita Sans".into(),
            font_size: 11,
            text: pair("rgba(0,0,6,0.8)", "#ffffff"),
            inactive_text: pair("rgba(0,0,6,0.55)", "rgba(255,255,255,0.55)"),
            active: pair("#ffffff", "#434347"),
            inactive: pair("#e4e4e8", "#2e2e32"),
        }
    }
}

impl Default for Windows {
    fn default() -> Self {
        Self {
            gap: 8,
            border: 2,
            rounding: 12,
            shadow: true,
            active_border: Color::both("accent"),
            inactive_border: pair("rgba(0,0,6,0.12)", "rgba(255,255,255,0.1)"),
            // libadwaita's sidebar colour, which the bar and the sidebar use.
            background: pair("#ebebed", "#2e2e32"),
            tabs: Tabs::default(),
        }
    }
}

fn hex(color: gdk::RGBA) -> String {
    let byte = |value: f32| (value.clamp(0.0, 1.0) * 255.0).round() as u8;
    format!(
        "\"rgba({:02x}{:02x}{:02x}{:02x})\"",
        byte(color.red()),
        byte(color.green()),
        byte(color.blue()),
        byte(color.alpha())
    )
}

impl Windows {
    pub(crate) fn check(&self, palette: &Palette) -> Result<()> {
        for dark in [false, true] {
            self.render(palette, dark, &gdk::RGBA::BLACK)?;
        }
        Ok(())
    }

    pub(crate) fn lua(&self, palette: &Palette, dark: bool, accent: &gdk::RGBA) -> String {
        self.render(palette, dark, accent).expect("checked when the theme loaded")
    }

    fn render(&self, palette: &Palette, dark: bool, accent: &gdk::RGBA) -> Result<String> {
        let color = |color: &Color| color.resolve(palette, dark, accent).map(hex);
        let tabs = &self.tabs;
        let (active, inactive) = (color(&self.active_border)?, color(&self.inactive_border)?);
        Ok(format!(
            r#"hl.config({{
  general = {{ gaps_in = {inner}, gaps_out = {outer}, border_size = {border},
    col = {{ active_border = {active}, inactive_border = {inactive} }} }},
  decoration = {{ rounding = {rounding}, shadow = {{ enabled = {shadow} }} }},
  misc = {{ background_color = {background} }},
  group = {{ col = {{ border_active = {active}, border_inactive = {inactive} }},
    groupbar = {{ enabled = true, height = {height}, font_family = {font:?}, font_size = {size},
      rounding = {tab_rounding}, gradient_rounding = {tab_rounding}, gradients = true, indicator_height = 0,
      gaps_in = 4, gaps_out = 4, keep_upper_gap = false,
      text_color = {text}, text_color_inactive = {inactive_text},
      col = {{ active = {tab}, inactive = {inactive_tab} }} }} }},
}})"#,
            inner = self.gap / 2,
            outer = self.gap,
            border = self.border,
            rounding = self.rounding,
            shadow = self.shadow,
            background = color(&self.background)?,
            height = tabs.height,
            font = tabs.font,
            size = tabs.font_size,
            tab_rounding = tabs.rounding,
            text = color(&tabs.text)?,
            inactive_text = color(&tabs.inactive_text)?,
            tab = color(&tabs.active)?,
            inactive_tab = color(&tabs.inactive)?,
        ))
    }
}
