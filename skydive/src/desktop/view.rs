//! Publish a small read-only GAction state for all bars and the CLI.
// Credentials, commands and task data stay behind the permissioned RPC API.
use super::*;

pub(super) struct DesktopWidgets {
    pub local: Option<(gio::DBusConnection, gio::RegistrationId)>,
    mic: gio::SimpleAction,
    actions: Vec<(Action, gio::SimpleAction)>,
    status: gio::SimpleAction,
    shortcut: gio::SimpleAction,
    last: Option<Presentation>,
}

#[derive(Clone, Copy, PartialEq)]
struct Presentation {
    phase: &'static str,
    attached: bool,
    mic: &'static str,
    busy: bool,
    ink: Option<bool>,
    shortcut: &'static str,
}

impl DesktopWidgets {
    pub fn new(model: &Desktop, sender: &ComponentSender<Desktop>) -> Self {
        let input = sender.input_sender().clone();
        let local = model.app.dbus_connection().and_then(|conn| {
            match local::register(&conn, move |request, answer| {
                let _ = input.send(Msg::Local(request, answer));
            }) {
                Ok(id) => Some((conn, id)),
                Err(error) => {
                    sender.input(Msg::Failed(tr("Local commands unavailable"), error));
                    None
                }
            }
        });
        let mic = gio::SimpleAction::new_stateful("mic", None, &"inactive".to_variant());
        mic.connect_change_state(|_, _| {});
        model.app.add_action(&mic);
        let status =
            gio::SimpleAction::new_stateful("status", None, &("checking", false).to_variant());
        status.connect_change_state(|_, _| {});
        model.app.add_action(&status);
        let shortcut = gio::SimpleAction::new_stateful("command-shortcut", None, &"".to_variant());
        shortcut.connect_change_state(|_, _| {});
        model.app.add_action(&shortcut);
        Self {
            shortcut,
            status,
            mic,
            local,
            actions: model.bind(sender),
            last: None,
        }
    }

    pub fn sync(&mut self, model: &Desktop) {
        model.account.widget().set_sensitive(!matches!(
            model.state,
            AppState::Active { .. } | AppState::EditingProfile { .. }
        ));
        let next = Presentation {
            phase: model.state.status(model.listening),
            mic: model
                .state
                .live()
                .map_or("inactive", ActiveSession::mic_status),
            attached: model.remote.attached(),
            busy: model.state.idle_access().is_none(),
            ink: model.state.live_ink(),
            shortcut: model
                .opts
                .loaded_config
                .command_shortcut
                .unwrap_or_default()
                .accelerator(),
        };
        let previous = self.last.replace(next);
        if previous.is_none_or(|old| old.phase != next.phase || old.attached != next.attached) {
            self.status
                .set_state(&(next.phase, next.attached).to_variant());
        }
        if previous.is_none_or(|old| old.shortcut != next.shortcut) {
            self.shortcut.set_state(&next.shortcut.to_variant());
        }
        if previous.is_none_or(|old| old.busy != next.busy) {
            model.settings.emit(Settings::Busy(next.busy));
        }
        if previous.is_none_or(|old| old.ink != next.ink) {
            model.settings.emit(Settings::Ink(next.ink.unwrap_or(true)));
        }
        if previous.is_none_or(|old| old.mic != next.mic) {
            self.mic.set_state(&next.mic.to_variant());
        }
        for (action, handle) in &self.actions {
            handle.set_enabled(model.state.allows(*action));
        }
    }
}

pub(super) fn load_styles(display: gdk::Display) {
    relm4::set_global_css(include_str!("style.css"));
    // Follow the same XDG precedence as Waterfall's system configuration.
    let Some(path) = crate::environment::get()
        .config_dirs
        .iter()
        .map(|dir| dir.join("waterfall/style.css"))
        .find(|path| path.is_file())
    else {
        return;
    };
    let theme = gtk::CssProvider::new();
    theme.load_from_path(path);
    // Adwaita can request high contrast independently of GTK's CSS media
    // queries. Restore the native appearance without reopening the editor.
    let manager = adw::StyleManager::for_display(&display);
    let sync = move |style: &adw::StyleManager| {
        let Some(display) = style.display() else {
            return;
        };
        if style.is_high_contrast() {
            gtk::style_context_remove_provider_for_display(&display, &theme);
        } else {
            gtk::style_context_add_provider_for_display(
                &display,
                &theme,
                gtk::STYLE_PROVIDER_PRIORITY_APPLICATION,
            );
        }
    };
    sync(&manager);
    manager.connect_high_contrast_notify(sync);
}

pub(super) fn apply_appearance(opts: &Options) {
    use crate::options::BarTheme;
    let scheme = match opts.loaded_config.bar_theme {
        None => adw::ColorScheme::Default,
        Some(BarTheme::Light) => adw::ColorScheme::ForceLight,
        Some(BarTheme::Dark) => adw::ColorScheme::ForceDark,
    };
    adw::StyleManager::default().set_color_scheme(scheme);
}
pub(super) fn text_view() -> gtk::TextView {
    gtk::TextView::builder()
        .wrap_mode(gtk::WrapMode::WordChar)
        .accepts_tab(false)
        .top_margin(10)
        .bottom_margin(10)
        .left_margin(12)
        .right_margin(12)
        .build()
}
pub(super) fn contents(view: &gtk::TextView) -> String {
    let b = view.buffer();
    b.text(&b.start_iter(), &b.end_iter(), false).to_string()
}
pub(super) fn scroll(view: &gtk::TextView, height: i32) -> gtk::ScrolledWindow {
    gtk::ScrolledWindow::builder()
        .min_content_height(height)
        .max_content_height(240)
        .propagate_natural_height(true)
        .hscrollbar_policy(gtk::PolicyType::Never)
        .child(view)
        .build()
}
pub(super) fn window(title: &str) -> gtk::ApplicationWindow {
    gtk::ApplicationWindow::builder()
        .application(&relm4::main_application())
        .default_width(1)
        .default_height(1)
        .title(title)
        .hide_on_close(true)
        .resizable(false)
        .decorated(false)
        .build()
}
pub(super) fn padded(spacing: i32, pad: i32) -> gtk::Box {
    gtk::Box::builder()
        .orientation(gtk::Orientation::Vertical)
        .spacing(spacing)
        .margin_top(pad)
        .margin_bottom(pad)
        .margin_start(pad)
        .margin_end(pad)
        .build()
}

pub(super) fn output_label() -> gtk::Label {
    gtk::Label::builder()
        .wrap(true)
        .wrap_mode(gtk::pango::WrapMode::WordChar)
        .selectable(true)
        .xalign(0.)
        .build()
}
