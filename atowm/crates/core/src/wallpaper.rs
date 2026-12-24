//! What is behind the windows of each output.
//!
//! The defaults come from the session settings. A personal file goes on top. Each of its lines
//! reads `output NAME bg IMAGE MODE [COLOUR]` or `output NAME bg COLOUR solid_color`.

use crate::expand_path;
use serde::Deserialize;
use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Mode {
    /// Cover the output and crop what does not fit.
    #[default]
    Fill,
    /// Show the whole image.
    Fit,
    Stretch,
    Center,
    Tile,
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(default, deny_unknown_fields)]
pub struct Background {
    pub image: Option<String>,
    pub mode: Mode,
    /// Behind the image, as `#rrggbb`. Otherwise the theme's own colour shows.
    pub color: Option<String>,
}

/// Without a background, an output shows what the theme has for it.
#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(default, deny_unknown_fields)]
pub struct Wallpaper {
    pub default: Option<Background>,
    pub outputs: BTreeMap<String, Option<Background>>,
}

/// One line of the personal file: the output it is for, and its background.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Rule(String, Background);

impl Wallpaper {
    pub fn colors(&self) -> impl Iterator<Item = &str> {
        let all = std::iter::once(&self.default).chain(self.outputs.values()).flatten();
        all.filter_map(|background| background.color.as_deref())
    }

    /// Later rules win. An output goes by its connector or its description.
    pub fn of(&self, rules: &[Rule], connector: &str, description: &str) -> Option<Background> {
        let named = |name: &str| name == connector || (!name.is_empty() && description.starts_with(name));
        if let Some(Rule(_, own)) = rules.iter().rev().find(|Rule(name, _)| name == "*" || named(name)) {
            return Some(own.clone());
        }
        let output = self.outputs.iter().find(|(name, _)| named(name));
        output.map_or_else(|| self.default.clone(), |(_, own)| own.clone())
    }
}

/// Split a line into words. Quotes and backslashes keep spaces in one.
fn words(line: &str) -> Vec<String> {
    let mut words = Vec::new();
    let (mut word, mut quote) = (None::<String>, None);
    let mut letters = line.chars();
    while let Some(letter) = letters.next() {
        match (letter, quote) {
            ('\\', None | Some('"')) => word.get_or_insert_default().extend(letters.next()),
            (_, Some(end)) if letter == end => quote = None,
            ('"' | '\'', None) => {
                quote = Some(letter);
                word.get_or_insert_default();
            }
            (_, None) if letter.is_whitespace() => words.extend(word.take()),
            _ => word.get_or_insert_default().push(letter),
        }
    }
    words.extend(word);
    words
}

fn background(arguments: &[String]) -> Option<Background> {
    let mode = |word: &str| {
        Some(match word {
            "fill" => Mode::Fill,
            "fit" => Mode::Fit,
            "stretch" => Mode::Stretch,
            "center" => Mode::Center,
            "tile" => Mode::Tile,
            _ => return None,
        })
    };
    if let [color, kind] = arguments
        && kind == "solid_color"
    {
        return Some(Background { color: Some(color.clone()), ..Background::default() });
    }
    // A path with spaces needs no quotes, because the mode ends it.
    let end = arguments.iter().position(|word| mode(word).is_some())?;
    let path = arguments[..end].join(" ");
    let path = path.strip_prefix("$HOME/").map_or_else(|| path.clone(), |rest| format!("~/{rest}"));
    (!path.is_empty()).then(|| Background {
        image: Some(expand_path(&path).to_string_lossy().into_owned()),
        mode: mode(&arguments[end]).unwrap_or_default(),
        color: arguments.get(end + 1).cloned(),
    })
}

/// Read the personal file. A block in braces can hold an output's lines too. Anything but
/// backgrounds is ignored.
pub fn rules(text: &str) -> Vec<Rule> {
    let mut rules = Vec::new();
    let mut block = None::<String>;
    for line in text.lines().map(str::trim).filter(|line| !line.starts_with('#')) {
        let words = words(line);
        let mut arguments = words.as_slice();
        let output = if let [command, output, rest @ ..] = arguments
            && command == "output"
        {
            arguments = rest;
            if arguments.last().is_some_and(|word| word == "{") {
                block = Some(output.clone());
                continue;
            }
            Some(output.clone())
        } else {
            block.clone()
        };
        if line == "}" {
            block = None;
        }
        // Other settings, such as the scale, can come before it on the same line.
        let start = arguments.iter().position(|word| word == "bg" || word == "background");
        if let (Some(output), Some(start)) = (output, start) {
            rules.extend(background(&arguments[start + 1..]).map(|background| Rule(output, background)));
        }
    }
    rules
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_personal_file_overrides_the_session() {
        let image = |path: &str, mode| Background { image: Some(path.into()), mode, color: None };
        let session = Wallpaper {
            default: None,
            outputs: [("DP-2".to_owned(), Some(image("/a.png", Mode::Fit)))].into(),
        };
        assert_eq!(session.of(&[], "eDP-1", "Dell"), None);
        assert_eq!(session.of(&[], "DP-2", "Dell"), Some(image("/a.png", Mode::Fit)));

        let rules = rules(
            "# mine\noutput * bg /my pictures/b.jpg fill #101010\n\
             output \"Dell U27 1\" {\n  scale 2\n  bg '/c d.png' tile\n}\n\
             output HDMI-A-1 scale 1.5 bg #ff0000 solid_color\nset $x bg /no fill\n",
        );
        let all = session.of(&rules, "eDP-1", "Other").unwrap();
        assert_eq!(
            (all.image.as_deref(), all.color.as_deref()),
            (Some("/my pictures/b.jpg"), Some("#101010"))
        );
        assert_eq!(session.of(&rules, "DP-2", "Dell U27 1"), Some(image("/c d.png", Mode::Tile)));
        assert_eq!(session.of(&rules, "HDMI-A-1", "").unwrap().color.as_deref(), Some("#ff0000"));
    }
}
