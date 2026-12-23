//! Every shortcut, in libadwaita's own dialog for them.

use super::skydive;
use crate::shell::Shell;
use adw::prelude::*;
use atowm_i18n::tr;

/// Turn a label such as `Super+Shift+Q` into GTK's accelerator syntax.
fn accelerator(label: &str) -> String {
    let (modifiers, key) = match label.rsplit_once('+') {
        Some((modifiers, key)) => (modifiers, key),
        None => ("", label),
    };
    let mut out = String::new();
    for modifier in modifiers.split('+').filter(|text| !text.is_empty()) {
        out.push_str(match modifier {
            "Ctrl" => "<Control>",
            "Alt" => "<Alt>",
            "Shift" => "<Shift>",
            _ => "<Super>",
        });
    }
    out.push_str(match key {
        "Super" => "Super_L",
        "Enter" => "Return",
        "Esc" => "Escape",
        "Space" => "space",
        "Backtick" => "grave",
        "PageUp" => "Page_Up",
        "PageDown" => "Page_Down",
        "Backspace" => "BackSpace",
        "/" => "slash",
        "\\" => "backslash",
        "[" => "bracketleft",
        "]" => "bracketright",
        "-" => "minus",
        "=" => "equal",
        "," => "comma",
        "." => "period",
        ";" => "semicolon",
        "'" => "apostrophe",
        key if key.len() == 1 => return out + &key.to_lowercase(),
        key => key,
    });
    out
}

pub fn dialog(shell: &Shell) -> adw::Dialog {
    let dialog = adw::ShortcutsDialog::new();
    let section = |title: &str, rows: &[(&str, String)]| {
        let section = adw::ShortcutsSection::new(Some(title));
        let mut empty = true;
        for (action, text) in rows {
            let keys = shell.keys.all(action);
            if !keys.is_empty() {
                empty = false;
                let keys: Vec<String> = keys.iter().map(|key| accelerator(key)).collect();
                section.add(adw::ShortcutsItem::new(text, &keys.join(" ")));
            }
        }
        if !empty {
            dialog.add(section);
        }
    };
    section(
        &tr!("Workspaces"),
        &[
            ("new", tr!("New workspace")),
            ("home", tr!("New Home workspace")),
            ("switch", tr!("Search workspaces")),
            ("back", tr!("Previous workspace")),
            ("previousWorkspace", tr!("Browse upwards")),
            ("nextWorkspace", tr!("Browse downwards")),
            ("guideHold", tr!("Hold to show workspace numbers")),
            ("workspace1", tr!("Select workspace 1, and so on up to 9")),
            ("nextPage", tr!("Next nine workspaces")),
            ("history", tr!("Workspace history")),
            ("recover", tr!("Recover remote windows")),
            ("closeWorkspace", tr!("Close workspace")),
        ],
    );
    section(
        &tr!("Launch"),
        &[
            ("terminal", tr!("Terminal")),
            ("horizontal", tr!("Terminal beside")),
            ("vertical", tr!("Terminal below")),
            ("tab", tr!("Terminal in a tab")),
            ("launcher", tr!("Applications")),
            ("takeAction", tr!("Give Codex a task")),
        ],
    );
    section(
        &tr!("Windows"),
        &[
            ("focusLeft", tr!("Focus left")),
            ("focusRight", tr!("Focus right")),
            ("focusUp", tr!("Focus above")),
            ("focusDown", tr!("Focus below")),
            ("moveLeft", tr!("Move left")),
            ("moveRight", tr!("Move right")),
            ("moveUp", tr!("Move up")),
            ("moveDown", tr!("Move down")),
            ("resizeLeft", tr!("Make narrower")),
            ("resizeRight", tr!("Make wider")),
            ("resizeUp", tr!("Make shorter")),
            ("resizeDown", tr!("Make taller")),
            ("focusParent", tr!("Select the group around")),
            ("focusChild", tr!("Select the window inside")),
            ("panes", tr!("Number the windows")),
            ("tabs", tr!("Number the tabs")),
            ("tabbed", tr!("Arrange as tabs")),
            ("stacking", tr!("Arrange as a stack")),
            ("previousTab", tr!("Previous tab")),
            ("nextTab", tr!("Next tab")),
            ("split", tr!("Split side by side or above each other")),
            ("floating", tr!("Float or tile")),
            ("fullscreen", tr!("Fullscreen")),
            ("closeWindow", tr!("Close window")),
        ],
    );
    section(
        &tr!("Desktop"),
        &[
            ("sidebar", tr!("Show or hide the sidebar")),
            ("inbox", tr!("Notifications")),
            ("hideNotifications", tr!("Hide notification previews")),
            ("controls", tr!("System controls")),
            ("clipboard", tr!("Clipboard history")),
            ("tray", tr!("Icons of running applications")),
            ("microphone", tr!("Mute or unmute the microphone")),
            ("camera", tr!("Allow or block cameras")),
            ("keyboard", tr!("Keyboard layout")),
            ("power", tr!("Power mode")),
            ("nestedFullscreen", tr!("Fill the screen with this desktop")),
            (
                "session",
                if shell.settings.nested { tr!("Close this desktop") } else { tr!("Power and session") },
            ),
            ("help", tr!("Keyboard shortcuts")),
        ],
    );
    if skydive::enabled(shell) {
        let section = adw::ShortcutsSection::new(Some("Skydive"));
        for (key, text) in skydive::shortcuts(shell) {
            section.add(adw::ShortcutsItem::new(&text, &accelerator(key)));
        }
        dialog.add(section);
    }
    dialog.upcast()
}

#[cfg(test)]
mod tests {
    use super::accelerator;

    #[test]
    fn every_bundled_shortcut_has_an_accelerator() {
        assert_eq!(accelerator("Super+Shift+Q"), "<Super><Shift>q");
        assert_eq!(accelerator("Super+-"), "<Super>minus");
        let keys = atowm_core::settings::Settings::default().keys();
        for key in keys.0.values().flatten() {
            let text = accelerator(key);
            assert!(text.ends_with(|end: char| end.is_ascii_alphanumeric()), "{key} became {text}");
        }
    }
}
