//! One sign-in action until a usable account is present. Epochs isolate late OAuth callbacks.
use super::*;
use auth::{Accounts, AuthStatus, Inspection, SignInMethod, SignInProgress};

pub(super) fn label(summary: &auth::AccountSummary) -> String {
    let source = match summary.source {
        auth::AuthSource::LocalAuth(_) => tr("Waterfall sign-in"),
        auth::AuthSource::Env => tr("Environment token"),
        auth::AuthSource::AuthFile(_) | auth::AuthSource::CodexAppServer => tr("Managed by Codex"),
    };
    if summary.email.is_none() && summary.plan.is_none() {
        source.to_owned()
    } else {
        format!("{} · {source}", summary.display_label())
    }
}

pub(super) struct Account {
    accounts: Accounts,
    epoch: u64,
    watch: Option<Monitor>,
    phase: LoginPhase,
    chooser: Option<adw::AlertDialog>,
}

enum LoginPhase {
    Checking,
    Idle,
    Finishing,
    Expired,
    SignInFailed,
    Pending {
        cancel: CancellationToken,
        browser: Option<String>,
        code: Option<String>,
    },
}

impl LoginPhase {
    fn prompt(&self) -> &str {
        match self {
            Self::Checking => tr("Checking Account…"),
            Self::Idle => tr("Sign In with ChatGPT"),
            Self::Expired => tr("Sign In Again"),
            Self::Finishing => tr("Stopping…"),
            Self::SignInFailed => tr("Try Signing In Again"),
            Self::Pending {
                code: Some(code), ..
            } => code,
            Self::Pending {
                browser: Some(_), ..
            } => tr("Open Browser"),
            Self::Pending { .. } => tr("Signing In…"),
        }
    }
    fn tooltip(&self) -> &str {
        match self {
            Self::Pending { code: Some(_), .. } => {
                tr("Enter this code at auth.openai.com/codex/device. Press Esc to cancel.")
            }
            Self::Pending { .. } => tr("Continue in your browser. Press Esc to cancel."),
            _ => self.prompt(),
        }
    }
    fn actionable(&self) -> bool {
        matches!(
            self,
            Self::Idle
                | Self::Expired
                | Self::SignInFailed
                | Self::Pending {
                    browser: Some(_),
                    ..
                }
        )
    }
}

/// Only changes that affect access go back through desktop setup. Expired
/// and absent credentials share the same access but have different prompts.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Watching {
    Initial,
    SignedOut,
    SignedIn,
    Unavailable,
}

impl Watching {
    // Keep watching auth.json at the normal cadence without launching a
    // Codex subprocess on every tick of a logged-out desktop.
    fn poll(self, since_full: Duration) -> Inspection {
        if self == Self::SignedOut && since_full < Duration::from_secs(60) {
            Inspection::Local
        } else {
            Inspection::Full
        }
    }

    pub(super) fn unchanged(self, accounts: &Accounts, status: &AuthStatus) -> bool {
        match self {
            Self::Initial => false,
            Self::SignedOut => {
                !matches!(status, AuthStatus::Unavailable(_)) && status.usable().is_none()
            }
            Self::SignedIn => status
                .usable()
                .is_some_and(|s| accounts.matches_identity(s)),
            Self::Unavailable => matches!(status, AuthStatus::Unavailable(_)),
        }
    }
}

/// A single reader serializes timer and manual inspections. One pending wake
/// covers any number of clicks during an in-flight lookup. Dropping the sender
/// retires this profile's reader, including a wake already in the queue.
struct Monitor {
    watching: Watching,
    wake: tokio::sync::mpsc::Sender<()>,
}

impl Monitor {
    fn recheck(&self) {
        let _ = self.wake.try_send(());
    }

    async fn next(
        requests: &mut tokio::sync::mpsc::Receiver<()>,
        watching: Watching,
        last_full: Instant,
    ) -> Option<Inspection> {
        let interval = Duration::from_secs(15);
        // Exercise automatic login discovery on the offline desktop without
        // waiting for a production polling interval on every run.
        #[cfg(test)]
        let interval = if watching == Watching::SignedOut && offline::MOCK.get().is_some() {
            Duration::from_millis(500)
        } else {
            interval
        };
        let inspection = tokio::select! {
            _ = requests.recv() => Inspection::Full,
            _ = tokio::time::sleep(interval) => watching.poll(last_full.elapsed()),
        };
        (!requests.is_closed()).then_some(inspection)
    }
}

pub(super) enum Login {
    Unavailable(anyhow::Error),
    Chosen(u64, Option<SignInMethod>),
    Click,
    Cancel,
    SignOut,
    Stopping,
    Expired,
    Watch(Watching, Accounts),
    StopWatching,
    Recheck,
}

pub(super) enum Response {
    Status(u64, AuthStatus),
    Progress(u64, SignInProgress),
    Done(u64, Result<auth::AccountSummary>),
}

pub(super) enum AccountEvent {
    Status(AuthStatus),
    SigningIn,
    Cancelled,
    SignInFailed(anyhow::Error),
    DeviceInstructions,
    SignedOut,
    Failed(&'static str, anyhow::Error),
}

private_messages!(Login, Response, AccountEvent);

#[relm4::component(pub(super))]
impl Component for Account {
    type CommandOutput = Response;
    type Init = Accounts;
    type Input = Login;
    type Output = AccountEvent;
    view! {
        gtk::Box {
            gtk::Button {
                set_margin_top: 8,
                set_margin_bottom: 8,
                set_hexpand: true,
                #[watch]
                set_sensitive: model.phase.actionable(),
                #[watch]
                set_tooltip_text: Some(model.phase.tooltip()),
                connect_clicked => Login::Click,
                gtk::Label {
                    set_hexpand: true,
                    set_max_width_chars: 1,
                    set_ellipsize: gtk::pango::EllipsizeMode::End,
                    #[watch]
                    set_label: model.phase.prompt(),
                }
            },
        }
    }
    fn init(
        accounts: Accounts,
        root: Self::Root,
        sender: ComponentSender<Self>,
    ) -> ComponentParts<Self> {
        let model = Account {
            accounts: accounts.clone(),
            epoch: 0,
            watch: None,
            phase: LoginPhase::Checking,
            chooser: None,
        };
        let widgets = view_output!();
        sender.input(Login::Watch(Watching::Initial, accounts));
        ComponentParts { model, widgets }
    }
    fn shutdown(&mut self, _: &mut Self::Widgets, _: relm4::Sender<AccountEvent>) {
        self.cancel();
    }
    fn update(&mut self, msg: Login, sender: ComponentSender<Self>, root: &Self::Root) {
        match msg {
            Login::Unavailable(error) => self.apply_status(AuthStatus::Unavailable(error), &sender),
            Login::Stopping => {
                self.cancel();
                self.phase = LoginPhase::Finishing;
            }
            Login::Expired => {
                self.cancel();
                self.phase = LoginPhase::Expired;
            }
            Login::Watch(watching, accounts)
                if !matches!(self.phase, LoginPhase::Pending { .. }) =>
            {
                self.accounts = accounts;
                if watching == Watching::Initial {
                    self.cancel();
                } else if matches!(self.phase, LoginPhase::Finishing)
                    || watching == Watching::SignedIn
                {
                    self.phase = LoginPhase::Idle;
                }
                self.monitor(&sender, watching);
            }
            Login::Recheck => {
                if let Some(monitor) = &self.watch {
                    monitor.recheck();
                }
            }
            Login::StopWatching if self.watch.is_some() => self.cancel(),
            Login::Click => match &self.phase {
                LoginPhase::Pending {
                    browser: Some(url), ..
                } => {
                    if let Err(error) = auth::open_browser_url(url) {
                        let _ = sender.output(AccountEvent::Failed(
                            tr("Could not open the browser"),
                            error,
                        ));
                    }
                }
                LoginPhase::Idle | LoginPhase::Expired | LoginPhase::SignInFailed => {
                    self.choose_method(&sender)
                }
                _ => {}
            },
            Login::Chosen(epoch, method) if epoch == self.epoch => {
                self.chooser = None;
                // A session may have started while the chooser was open.
                let Some(method) = method.filter(|_| root.is_sensitive()) else {
                    return;
                };
                self.cancel();
                let epoch = self.epoch;
                let token = CancellationToken::new();
                self.phase = LoginPhase::Pending {
                    cancel: token.clone(),
                    browser: None,
                    code: None,
                };
                let accounts = self.accounts.clone();
                let _ = sender.output(AccountEvent::SigningIn);
                sender.command(move |tx, shutdown| {
                    shutdown
                        .register(async move {
                            let result = auth::sign_in_for(&accounts, method, token, |p| {
                                let _ = tx.send(Response::Progress(epoch, p));
                            })
                            .await;
                            let _ = tx.send(Response::Done(epoch, result));
                        })
                        .drop_on_shutdown()
                });
            }
            Login::SignOut if matches!(self.phase, LoginPhase::Idle) => {
                match auth::sign_out_for(&self.accounts) {
                    Ok(_) => {
                        self.cancel();
                        self.phase = LoginPhase::Idle;
                        let _ = sender.output(AccountEvent::SignedOut);
                    }
                    Err(e) => {
                        let _ = sender.output(AccountEvent::Failed(tr("Sign-out failed"), e));
                    }
                }
            }
            Login::Cancel if matches!(self.phase, LoginPhase::Pending { .. }) => {
                self.cancel();
                self.phase = LoginPhase::Idle;
                let _ = sender.output(AccountEvent::Cancelled);
            }
            _ => {}
        }
    }
    fn update_cmd(&mut self, msg: Response, sender: ComponentSender<Self>, _: &Self::Root) {
        match msg {
            Response::Status(epoch, status) if epoch == self.epoch => {
                let Some(monitor) = &self.watch else { return };
                if !monitor.watching.unchanged(&self.accounts, &status) {
                    self.apply_status(status, &sender);
                } else if monitor.watching == Watching::SignedOut
                    && matches!(self.phase, LoginPhase::Idle | LoginPhase::Expired)
                {
                    // A logout after expiry must clear “Sign In Again” without
                    // interrupting an open chooser or repeating notifications.
                    self.phase = if status.summary().is_some() {
                        LoginPhase::Expired
                    } else {
                        LoginPhase::Idle
                    };
                }
            }
            Response::Progress(epoch, progress) if epoch == self.epoch => {
                let LoginPhase::Pending { browser, code, .. } = &mut self.phase else {
                    return;
                };
                // The one-time code belongs only in the focused sign-in action.
                // Never put it in a notification, where it could reach a lock screen.
                (*browser, *code) = match progress {
                    SignInProgress::Starting | SignInProgress::Exchanging => (None, None),
                    SignInProgress::BrowserPending { auth_url } => (Some(auth_url), None),
                    SignInProgress::DeviceCode {
                        user_code,
                        verification_url,
                        browser_opened,
                    } => {
                        if !browser_opened {
                            let _ = sender.output(AccountEvent::DeviceInstructions);
                        }
                        (
                            Some(verification_url),
                            Some(tr("Code {user_code}").replace("{user_code}", &user_code)),
                        )
                    }
                };
            }
            Response::Done(epoch, result) if epoch == self.epoch => match result {
                Ok(summary) => self.apply_status(AuthStatus::SignedIn(summary), &sender),
                Err(error) => {
                    self.cancel();
                    self.phase = LoginPhase::SignInFailed;
                    let _ = sender.output(AccountEvent::SignInFailed(error));
                }
            },
            _ => {}
        }
    }
}

impl Account {
    fn apply_status(&mut self, status: AuthStatus, sender: &ComponentSender<Self>) {
        self.cancel();
        self.phase = if status.summary().is_some_and(|s| s.expired) {
            LoginPhase::Expired
        } else {
            LoginPhase::Idle
        };
        let _ = sender.output(AccountEvent::Status(status));
    }

    // Inspection never refreshes tokens or opens a browser. The epoch prevents
    // an old profile's in-flight lookup from invalidating its replacement.
    fn monitor(&mut self, sender: &ComponentSender<Self>, watching: Watching) {
        let (wake, mut requests) = tokio::sync::mpsc::channel(1);
        let monitor = Monitor { watching, wake };
        if watching == Watching::Initial {
            monitor.recheck();
        }
        if self.watch.replace(monitor).is_some() {
            self.epoch += 1;
        }
        let epoch = self.epoch;
        let accounts = self.accounts.clone();
        sender.command(move |tx, shutdown| {
            shutdown
                .register(async move {
                    let mut last_full = Instant::now();
                    while let Some(inspection) =
                        Monitor::next(&mut requests, watching, last_full).await
                    {
                        let status = auth::inspect_status_for(&accounts, inspection).await;
                        if inspection == Inspection::Full {
                            last_full = Instant::now();
                        }
                        if tx.send(Response::Status(epoch, status)).is_err() {
                            break;
                        }
                    }
                })
                .drop_on_shutdown()
        });
    }

    fn choose_method(&mut self, sender: &ComponentSender<Self>) {
        if self.chooser.is_some() {
            return;
        }
        let dialog = adw::AlertDialog::new(
            Some(tr("Sign In with ChatGPT")),
            Some(tr(
                "Sign in on this computer or use a code to sign in via another device.",
            )),
        );
        dialog.set_prefer_wide_layout(true);
        dialog.add_response("cancel", tr("Cancel"));
        dialog.add_response("device", tr("Use a Device Code"));
        dialog.add_response("browser", tr("Open Browser"));
        dialog.set_default_response(Some("browser"));
        dialog.set_close_response("cancel");
        dialog.set_response_appearance("browser", adw::ResponseAppearance::Suggested);
        let sender = sender.clone();
        let epoch = self.epoch;
        dialog.connect_response(None, move |_, response| {
            let method = match response {
                "browser" => Some(SignInMethod::Auto),
                "device" => Some(SignInMethod::DeviceCode),
                _ => None,
            };
            sender.input(Login::Chosen(epoch, method));
        });
        let parent = relm4::main_application()
            .active_window()
            .filter(|window| window.is_visible());
        dialog.present(parent.as_ref());
        self.chooser = Some(dialog);
    }

    fn cancel(&mut self) {
        if let Some(dialog) = self.chooser.take() {
            dialog.close();
        }
        self.watch = None;
        self.epoch += 1;
        if let LoginPhase::Pending { cancel, .. } = &self.phase {
            cancel.cancel();
        }
        self.phase = LoginPhase::Checking;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_signed_out_timer_checks_defer_the_app_server() {
        for seconds in [15, 30, 45] {
            assert_eq!(
                Watching::SignedOut.poll(Duration::from_secs(seconds)),
                Inspection::Local
            );
        }
        assert_eq!(
            Watching::SignedOut.poll(Duration::from_secs(60)),
            Inspection::Full
        );
        for watching in [Watching::Initial, Watching::SignedIn, Watching::Unavailable] {
            assert_eq!(watching.poll(Duration::ZERO), Inspection::Full);
        }
    }

    #[tokio::test]
    async fn rechecks_coalesce_and_retiring_a_profile_discards_pending_work() {
        let (wake, mut requests) = tokio::sync::mpsc::channel(1);
        let monitor = Monitor {
            watching: Watching::SignedOut,
            wake,
        };
        monitor.recheck();
        monitor.recheck();
        assert_eq!(
            Monitor::next(&mut requests, Watching::SignedOut, Instant::now()).await,
            Some(Inspection::Full)
        );
        assert!(requests.is_empty());
        monitor.recheck();
        drop(monitor);
        assert_eq!(
            Monitor::next(&mut requests, Watching::SignedOut, Instant::now()).await,
            None
        );
    }
}
