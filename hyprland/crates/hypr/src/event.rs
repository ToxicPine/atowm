//! Lines from the event socket: `name>>data`.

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
    WindowOpened(u64),
    WindowClosed(u64),
    /// A window asked for attention.
    Urgent(u64),
    KeyboardLayout,
    Screencast(bool),
    MonitorsChanged,
    ConfigReloaded,
    /// Focus, workspaces or window placement changed.
    Changed,
}

fn address(text: &str) -> Option<u64> {
    u64::from_str_radix(text.trim_start_matches("0x"), 16).ok()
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
            "openwindow" => Self::WindowOpened(address(data.split(',').next()?)?),
            "closewindow" => Self::WindowClosed(address(data)?),
            "urgent" => Self::Urgent(address(data)?),
            "activelayout" => Self::KeyboardLayout,
            "screencast" => Self::Screencast(data.starts_with('1')),
            "monitoraddedv2" | "monitorremovedv2" => Self::MonitorsChanged,
            "configreloaded" => Self::ConfigReloaded,
            // The v2 names repeat these with more detail. A snapshot replaces both.
            "workspacev2" | "focusedmonv2" | "activewindowv2" | "movewindowv2" | "moveworkspacev2"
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
        assert_eq!(
            Event::parse("openwindow>>c810a8107cf0,1,kitty,a,b>>c"),
            Some(Event::WindowOpened(0xc810_a810_7cf0))
        );
        assert_eq!(Event::parse("workspace>>1"), None);
        assert_eq!(Event::parse("noise"), None);
    }
}
