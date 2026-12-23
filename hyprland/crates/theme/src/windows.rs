//! Window frames, gaps and titles. The compositor draws these, from the same colour roles.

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
        if name == "transparent" {
            return Ok(gdk::RGBA::TRANSPARENT);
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
#[serde(deny_unknown_fields)]
pub(crate) struct Paint {
    /// A line along the top, inside the frame.
    edge: Color,
    frame: Color,
    face: Color,
    text: Color,
}

/// Tabs, the rows of a stack and, with `single`, the title of every other window.
#[derive(Clone, Debug, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "kebab-case")]
pub(crate) struct Titles {
    single: bool,
    height: u32,
    /// Between a title and its window. -1 lets them share a border.
    gap: i32,
    /// Between two titles.
    spacing: u32,
    padding: u32,
    border: u32,
    rounding: u32,
    /// Light from above, shadow below.
    shade: bool,
    center: bool,
    font: String,
    font_size: u32,
    font_weight: u32,
    /// Around a container that a shortcut selected.
    outline: Color,
    focused: Paint,
    /// The tab in front of a group without focus.
    selected: Paint,
    other: Paint,
    urgent: Paint,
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
    titles: Titles,
}

fn pair(light: &str, dark: &str) -> Color {
    Color::Pair { light: light.into(), dark: dark.into() }
}

impl Default for Titles {
    fn default() -> Self {
        let clear = || Color::both("transparent");
        let paint = |face, text| Paint { edge: clear(), frame: clear(), face, text };
        let ink = || pair("rgba(0,0,6,0.8)", "#ffffff");
        let quiet = pair("rgba(0,0,6,0.55)", "rgba(255,255,255,0.55)");
        Self {
            single: false,
            height: 28,
            gap: 4,
            spacing: 4,
            padding: 9,
            border: 0,
            rounding: 9,
            shade: false,
            center: true,
            font: "Adwaita Sans".into(),
            font_size: 14,
            font_weight: 500,
            outline: Color::both("accent"),
            focused: paint(pair("#ffffff", "#434347"), ink()),
            selected: paint(pair("#f5f5f7", "#3a3a3e"), ink()),
            other: paint(pair("#e4e4e8", "#2e2e32"), quiet),
            urgent: paint(pair("#ffe1b3", "#5a3d12"), ink()),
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
            titles: Titles::default(),
        }
    }
}

fn hex(color: gdk::RGBA) -> String {
    let byte = |value: f32| (value.clamp(0.0, 1.0) * 255.0).round() as u8;
    let [r, g, b, a] = [color.red(), color.green(), color.blue(), color.alpha()].map(byte);
    format!("\"rgba({r:02x}{g:02x}{b:02x}{a:02x})\"")
}

/// The number that the layout plugin reads.
fn argb(color: gdk::RGBA) -> String {
    let byte = |value: f32| (value.clamp(0.0, 1.0) * 255.0).round() as u8;
    let [a, r, g, b] = [color.alpha(), color.red(), color.green(), color.blue()].map(byte);
    format!("{a:02x}{r:02x}{g:02x}{b:02x}")
}

impl Titles {
    /// One setting on each line, for `hl.plugin.atowm.style`.
    fn render(&self, gap: u32, resolve: &impl Fn(&Color) -> Result<gdk::RGBA>) -> Result<String> {
        let mut lines = vec![
            format!("gap {gap}"),
            format!("single {}", self.single),
            format!("height {}", self.height),
            format!("title-gap {}", self.gap),
            format!("tab-gap {}", self.spacing),
            format!("padding {}", self.padding),
            format!("border {}", self.border),
            format!("rounding {}", self.rounding),
            format!("shade {}", self.shade),
            format!("center {}", self.center),
            format!("font {}", self.font),
            format!("size {}", self.font_size),
            format!("weight {}", self.font_weight),
            format!("outline {}", argb(resolve(&self.outline)?)),
        ];
        let states = [
            ("focused", &self.focused),
            ("selected", &self.selected),
            ("other", &self.other),
            ("urgent", &self.urgent),
        ];
        for (name, paint) in states {
            let colors = [&paint.edge, &paint.frame, &paint.face, &paint.text]
                .into_iter()
                .map(|color| resolve(color).map(argb))
                .collect::<Result<Vec<_>>>()?;
            lines.push(format!("{name} {}", colors.join(" ")));
        }
        Ok(lines.join("\n"))
    }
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
        let resolve = |color: &Color| color.resolve(palette, dark, accent);
        let color = |color: &Color| resolve(color).map(hex);
        Ok(format!(
            r#"hl.config({{
  general = {{ gaps_in = 0, gaps_out = {gap}, border_size = {border},
    col = {{ active_border = {active}, inactive_border = {inactive} }} }},
  decoration = {{ rounding = {rounding}, shadow = {{ enabled = {shadow} }} }},
  misc = {{ background_color = {background} }},
}})
hl.plugin.atowm.style({titles})"#,
            gap = self.gap,
            border = self.border,
            active = color(&self.active_border)?,
            inactive = color(&self.inactive_border)?,
            rounding = self.rounding,
            shadow = self.shadow,
            background = color(&self.background)?,
            titles = atowm_hypr::quote(&self.titles.render(self.gap, &resolve)?),
        ))
    }
}
