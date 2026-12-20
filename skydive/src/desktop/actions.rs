//! Window shortcuts and application actions, shared with the local CLI.
use super::*;
use local::{Mic, Request, Session};

#[derive(Debug, Clone, Copy, PartialEq)]
pub(super) enum Action {
    Toggle,
    Start,
    Disconnect,
    Mute,
    Command,
    SignIn,
    Settings,
    Dismiss,
    Stop,
    Quit,
    Details,
    Ink,
    Clear,
    Diagnose,
    RecheckAuth,
    SignOut,
}
const ACTIONS: &[(Action, &str, &str)] = &[
    (Action::Toggle, "toggle", "<Control><Shift>space"),
    (Action::Mute, "mute", "<Control>m"),
    (Action::Command, "command", "<Control>l"),
    (Action::Settings, "settings", "<Control>comma"),
    (Action::Dismiss, "dismiss", "<Control>w"),
    (Action::Quit, "quit", "<Control>q"),
    (Action::Stop, "stop", "<Control><Shift>Escape"),
    (Action::SignIn, "signin", ""),
    (Action::Start, "start", ""),
    (Action::Disconnect, "disconnect", ""),
    (Action::Details, "details", ""),
    (Action::Ink, "ink", ""),
    (Action::Clear, "clear", ""),
    (Action::Diagnose, "diagnose", ""),
    (Action::RecheckAuth, "recheck-auth", ""),
    (Action::SignOut, "signout", ""),
];

impl Desktop {
    pub(super) fn bind(&self, sender: &ComponentSender<Self>) -> Vec<(Action, gio::SimpleAction)> {
        let shortcuts = gtk::ShortcutController::new();
        shortcuts.set_scope(gtk::ShortcutScope::Managed);
        let mut actions = Vec::with_capacity(ACTIONS.len());
        for &(action, name, key) in ACTIONS {
            let a = gio::SimpleAction::new(name, None);
            let input = sender.input_sender().clone();
            a.connect_activate(move |_, _| {
                let _ = input.send(Msg::Action(action));
            });
            self.app.add_action(&a);
            actions.push((action, a));
            if !key.is_empty() {
                let action_name = format!("app.{name}");
                self.app.set_accels_for_action(&action_name, &[key]);
                // Standalone AdwDialogs use a GtkWindow, which doesn't
                // install GtkApplicationWindow's accelerator controller.
                shortcuts.add_shortcut(gtk::Shortcut::new(
                    gtk::ShortcutTrigger::parse_string(key),
                    Some(gtk::NamedAction::new(&action_name)),
                ));
            }
        }
        // Only an opaque identifier crosses the notification bus.
        let copy = gio::SimpleAction::new("copy-prompt", Some(glib::VariantTy::STRING));
        let composer = self.composer.sender().clone();
        let controls = self.composer.widget().downgrade();
        copy.connect_activate(move |_, value| {
            let (Some(controls), Some(id)) =
                (controls.upgrade(), value.and_then(glib::Variant::str))
            else {
                return;
            };
            // Wayland requires keyboard focus to claim the clipboard. A shell
            // notification can be activated while another app has focus.
            if controls.is_active() || !crate::backend::display::current_compositor().is_wayland() {
                let _ = composer.send(Edit::Copy(id.into()));
                return;
            }
            let pending = Rc::new(Cell::new(Some(id.to_owned())));
            let focus = pending.clone();
            let sender = composer.clone();
            let signal = controls.connect_is_active_notify(move |window| {
                if window.is_active()
                    && let Some(id) = focus.take()
                {
                    let _ = sender.send(Edit::Copy(id));
                }
            });
            controls.present();
            let sender = composer.clone();
            glib::timeout_add_local_once(Duration::from_secs(2), move || {
                controls.disconnect(signal);
                if let Some(id) = pending.take() {
                    let _ = sender.send(Edit::CopyMissed(id));
                }
            });
        });
        self.app.add_action(&copy);
        self.settings.widget().add_controller(shortcuts);
        for window in [
            self.composer.widget().upcast_ref::<gtk::Widget>(),
            self.settings.widget().upcast_ref(),
        ] {
            let keys = gtk::EventControllerKey::new();
            keys.set_propagation_phase(gtk::PropagationPhase::Capture);
            let down = Rc::new(Cell::new(false));
            let released = down.clone();
            keys.connect_key_released(move |_, k, _, _| {
                if k == gdk::Key::Escape {
                    released.set(false)
                }
            });
            let input = sender.input_sender().clone();
            keys.connect_key_pressed(move |_, key, _, _| {
                if key != gdk::Key::Escape {
                    return glib::Propagation::Proceed;
                }
                if !down.replace(true) {
                    let _ = input.send(Msg::Escape(Instant::now()));
                }
                glib::Propagation::Stop
            });
            window.add_controller(keys);
        }
        actions
    }
    pub(super) fn local(
        &mut self,
        request: Request,
        sender: &ComponentSender<Self>,
    ) -> Result<&'static str> {
        let action = match request {
            Request::Mic(op) => return self.microphone(op),
            Request::Session(command) => match command {
                Session::Status => return Ok(self.state.status(self.listening)),
                Session::Start => Action::Start,
                Session::Stop => Action::Disconnect,
                Session::Toggle => Action::Toggle,
                Session::ForceStop => Action::Stop,
                Session::Command => Action::Command,
                Session::RecheckAuth => Action::RecheckAuth,
                Session::Preferences => Action::Settings,
            },
        };
        ensure!(
            self.state.allows(action),
            "Command unavailable while Skydive is {}",
            self.state.status(self.listening)
        );
        if action == Action::Command && self.remote.controlled() {
            anyhow::bail!("End external control before opening the prompt");
        }
        self.handle(Msg::Action(action), sender)?;
        Ok("")
    }

    fn microphone(&mut self, op: Mic) -> Result<&'static str> {
        let run = self.state.live().context("No active Skydive session")?;
        let target = match (op, run.mic) {
            (Mic::Status, _) => return Ok(run.mic_status()),
            (_, None) => anyhow::bail!(
                "Microphone disabled for this session. Enable it in preferences and reconnect."
            ),
            (Mic::Mute, Some(_)) => false,
            (Mic::Unmute, Some(_)) => true,
            (Mic::Toggle, Some(enabled)) => !enabled,
        };
        // A controller may undo only its own mute. An explicit local mute
        // claims that choice even when no audio command needs to be sent.
        self.remote.local_mic();
        self.set_mic(target)
    }

    pub(super) fn set_mic(&mut self, enabled: bool) -> Result<&'static str> {
        let run = self.state.run_mut().context("No active Skydive session")?;
        if run.mic == Some(enabled) {
            return Ok(run.mic_status());
        }
        if let Err(error) = run.send(ControlCommand::Mic(enabled)) {
            // If mute cannot reach the worker, stop sending media altogether.
            if !enabled {
                self.stop(true);
            }
            return Err(error);
        }
        // Report the session owner's accepted state. Delivery failures in the
        // media task end the session and withdraw its microphone state.
        run.mic = Some(enabled);
        tracing::info!(
            session = self.serial,
            muted = !enabled,
            "microphone changed"
        );
        Ok(run.mic_status())
    }

    pub(super) fn action(&mut self, action: Action, sender: &ComponentSender<Self>) -> Result<()> {
        use Action::*;
        match action {
            Start | Toggle if self.state.blocked() => {
                if let AppState::Blocked(access) = self.state {
                    self.state = AppState::Ready(access);
                    self.start(sender)?;
                    self.restart_wake(sender);
                }
            }
            Disconnect | Toggle if self.state.run().is_some() => self.stop(false),
            Start | Toggle => self.start(sender)?,
            Disconnect => {}
            Stop => self.interrupt(Reason::ForceStop)?,
            Mute => {
                self.microphone(Mic::Toggle)?;
            }
            Command => self.composer.emit(Edit::Show(
                self.serial,
                self.opts.loaded_config.command_corner.unwrap_or_default(),
            )),
            SignIn => self.account.emit(Login::Click),
            Settings => self.settings.emit(preferences::Settings::Show),
            Details => self
                .settings
                .emit(preferences::Settings::ShowPage("activity")),
            Dismiss => self.dismiss_auxiliary(),
            Quit => {
                self.state.request_quit();
                if self.state.run().is_some() {
                    self.stop(true);
                } else {
                    self.app.quit();
                }
            }
            Clear => self.send(ControlCommand::ClearOverlay)?,
            Ink => {
                if let Some(visible) = self.state.live_ink() {
                    self.send(ControlCommand::SetOverlayVisible(!visible))?;
                }
            }
            RecheckAuth => self.account.emit(Login::Recheck),
            SignOut => self.account.emit(Login::SignOut),
            Diagnose => {
                self.settings.emit(preferences::Settings::Checking);
                let epoch = self.account_epoch;
                let accounts = self.opts.accounts.clone();
                sender.oneshot_command(async move {
                    let job = relm4::spawn(async move {
                        Box::new(crate::diagnostics::collect(&accounts).await)
                    });
                    Msg::Diagnostics(epoch, job.await.context(tr("Diagnostic task terminated")))
                });
            }
        }
        Ok(())
    }
}
