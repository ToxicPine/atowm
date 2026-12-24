//! Lines from the event socket: `name>>data`.

use crate::state::hexadecimal;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Event {
    /// The stream is live. Read the state again.
    Connected,
    Disconnected,
    /// A shortcut from the session configuration.
    Shortcut(String),
    /// The first window of a launch that the layout plugin was told to expect.
    Launched {
        launch: u64,
        window: u64,
    },
    /// A window asked for attention.
    Urgent(u64),
    Screencast(bool),
    ConfigReloaded,
    /// Something that a snapshot shows is different.
    Changed,
}

impl Event {
    pub(crate) fn parse(line: &str) -> Option<Self> {
        let (name, data) = line.split_once(">>")?;
        Some(match name {
            "custom" => match data.strip_prefix("atowm-opened ") {
                Some(ids) => {
                    let (launch, window) = ids.split_once(' ')?;
                    Self::Launched { launch: launch.parse().ok()?, window: window.parse().ok()? }
                }
                None => Self::Shortcut(data.strip_prefix("atowm ")?.to_owned()),
            },
            "urgent" => Self::Urgent(hexadecimal(data).ok()?),
            "screencast" => Self::Screencast(data.starts_with('1')),
            "configreloaded" => Self::ConfigReloaded,
            // The names without v2 say the same.
            "openwindow" | "closewindow" | "activelayout" | "monitoraddedv2" | "monitorremovedv2"
            | "workspacev2" | "focusedmonv2" | "activewindowv2" | "movewindowv2" | "moveworkspacev2"
            | "createworkspacev2" | "destroyworkspacev2" | "renameworkspace" | "changefloatingmode"
            | "fullscreen" => Self::Changed,
            _ => return None,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_events_and_ignores_other_programs() {
        assert_eq!(Event::parse("custom>>atowm new Dev"), Some(Event::Shortcut("new Dev".into())));
        assert_eq!(
            Event::parse("custom>>atowm-opened 7 42"),
            Some(Event::Launched { launch: 7, window: 42 })
        );
        assert_eq!(Event::parse("custom>>other thing"), None);
        assert_eq!(Event::parse("urgent>>c810a8107cf0"), Some(Event::Urgent(0xc810_a810_7cf0)));
        assert_eq!(Event::parse("openwindow>>c810a8107cf0,1,kitty,a,b>>c"), Some(Event::Changed));
        assert_eq!(Event::parse("workspace>>1"), None);
        assert_eq!(Event::parse("noise"), None);
    }
}
