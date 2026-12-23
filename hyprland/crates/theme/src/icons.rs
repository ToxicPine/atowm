//! What each icon means. A theme can choose a different picture for any of them.

use serde::Deserialize;

pub(crate) const RESOURCES: &str = "/io/github/ToxicPine/Atowm/icons";

macro_rules! icons {
    ($($(#[$meta:meta])* $name:ident = $adwaita:literal),+ $(,)?) => {
        #[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq, Hash)]
        #[serde(rename_all = "kebab-case")]
        pub enum Icon { $($(#[$meta])* $name),+ }

        impl Icon {
            /// The icon from the Adwaita icon theme, which GTK applications already share.
            pub(crate) fn adwaita(self) -> &'static str {
                match self { $(Self::$name => $adwaita),+ }
            }
        }
    };
}

icons! {
    // Workspace status. Adwaita's own symbol for work in progress is a spinner. This one is a
    // still ring on the same 16px grid, so a running task never schedules a frame.
    Running = "atowm-running-symbolic",
    Attention = "dialog-warning-symbolic",
    Complete = "object-select-symbolic",
    Stopped = "media-playback-stop-symbolic",
    Failed = "dialog-error-symbolic",
    // Adwaita has no branch symbol, so the default theme shows the name alone.
    Branch = "",
    Server = "network-server-symbolic",
    // Actions.
    Pin = "view-pin-symbolic",
    Snooze = "alarm-symbolic",
    Wake = "weather-clear-symbolic",
    Acknowledge = "object-select-symbolic",
    Close = "window-close-symbolic",
    Menu = "view-more-symbolic",
    Collapse = "sidebar-show-symbolic",
    Fold = "pan-end-symbolic",
    Unfold = "pan-down-symbolic",
    Search = "system-search-symbolic",
    Pause = "media-playback-pause-symbolic",
    Next = "go-next-symbolic",
    Up = "go-up-symbolic",
    Refresh = "view-refresh-symbolic",
    // Top bar and controls.
    Notifications = "preferences-system-notifications-symbolic",
    NotificationsQuiet = "notifications-disabled-symbolic",
    Controls = "applications-system-symbolic",
    Screencast = "screen-shared-symbolic",
    Microphone = "microphone-sensitivity-high-symbolic",
    MicrophoneMuted = "microphone-sensitivity-muted-symbolic",
    Camera = "camera-web-symbolic",
    CameraOff = "camera-disabled-symbolic",
    Keyboard = "input-keyboard-symbolic",
    Offline = "network-offline-symbolic",
    Connecting = "network-wireless-acquiring-symbolic",
    Wired = "network-wired-symbolic",
    Vpn = "network-vpn-symbolic",
    #[serde(rename = "signal-0")]
    SignalNone = "network-wireless-signal-none-symbolic",
    #[serde(rename = "signal-1")]
    SignalWeak = "network-wireless-signal-weak-symbolic",
    #[serde(rename = "signal-2")]
    SignalOk = "network-wireless-signal-ok-symbolic",
    #[serde(rename = "signal-3")]
    SignalGood = "network-wireless-signal-good-symbolic",
    #[serde(rename = "signal-4")]
    SignalExcellent = "network-wireless-signal-excellent-symbolic",
    Wifi = "network-wireless-symbolic",
    Mobile = "network-cellular-symbolic",
    Bluetooth = "bluetooth-active-symbolic",
    Brightness = "display-brightness-symbolic",
    VolumeHigh = "audio-volume-high-symbolic",
    VolumeLow = "audio-volume-low-symbolic",
    VolumeMuted = "audio-volume-muted-symbolic",
    // Session menu.
    Suspend = "weather-clear-night-symbolic",
    LogOut = "system-log-out-symbolic",
    Restart = "system-reboot-symbolic",
    PowerOff = "system-shutdown-symbolic",
    // Places to open.
    Home = "user-home-symbolic",
    Folder = "folder-symbolic",
    Terminal = "utilities-terminal-symbolic",
    Application = "application-x-executable-symbolic",
    Display = "computer-symbolic",
    // What was copied.
    Link = "insert-link-symbolic",
    Text = "text-x-generic-symbolic",
    Image = "image-x-generic-symbolic",
}
