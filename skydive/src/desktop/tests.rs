use super::*;
use crate::auth::{AccountSummary, AuthSource};
use account::Watching;

fn account_summary() -> AccountSummary {
    AccountSummary {
        source: AuthSource::CodexAppServer,
        email: None,
        plan: None,
        account_id: Some("original".into()),
        can_sign_out: false,
        needs_refresh: false,
        expired: false,
    }
}

fn unavailable() -> AuthStatus {
    AuthStatus::Unavailable(anyhow::anyhow!("provider timeout"))
}

#[test]
fn polling_only_repeats_desktop_setup_when_access_changes() {
    let mut accounts = auth::Accounts::default();
    let mut summary = account_summary();
    accounts.bind(&summary);
    let same = AuthStatus::SignedIn(summary.clone());
    summary.expired = true;
    let expired = AuthStatus::SignedIn(summary.clone());
    summary.expired = false;
    summary.account_id = Some("other".into());
    let other = AuthStatus::SignedIn(summary);
    for watching in [
        Watching::Initial,
        Watching::SignedIn,
        Watching::SignedOut,
        Watching::Unavailable,
    ] {
        assert!(!watching.unchanged(&accounts, &other));
        assert_eq!(
            watching.unchanged(&accounts, &same),
            watching == Watching::SignedIn
        );
        assert_eq!(
            watching.unchanged(&accounts, &unavailable()),
            watching == Watching::Unavailable
        );
        for status in [&AuthStatus::SignedOut, &expired] {
            assert_eq!(
                watching.unchanged(&accounts, status),
                watching == Watching::SignedOut
            );
        }
    }
}

#[test]
fn manual_recheck_only_wakes_an_existing_monitor() {
    let mut state = AppState::Checking;
    assert!(!state.allows(Action::RecheckAuth));
    for status in [
        AuthStatus::SignedOut,
        unavailable(),
        AuthStatus::SignedIn(account_summary()),
    ] {
        assert!(state.account_changed(&status));
        assert!(state.allows(Action::RecheckAuth));
    }
    assert!(state.lose_access());
    assert!(!state.allows(Action::RecheckAuth));
    assert!(state.begin_sign_in());
    assert!(!state.allows(Action::RecheckAuth));
}

#[test]
fn controls_require_a_usable_sign_in() {
    let mut state = AppState::Checking;
    assert!(!state.signed_in());
    state.account_changed(&AuthStatus::SignedOut);
    assert!(state.shows_login());
    assert!(!state.allows(Action::Toggle));
    let mut summary = account_summary();
    summary.expired = true;
    state.account_changed(&AuthStatus::SignedIn(summary.clone()));
    assert!(!state.signed_in());
    summary.expired = false;
    state.account_changed(&AuthStatus::SignedIn(summary));
    assert!(state.signed_in());
    assert!(!state.allows(Action::Command));
    assert!(!state.allows(Action::SignOut));
}

#[test]
fn blocked_desktop_requires_explicit_retry_and_still_handles_account_loss() {
    let mut state = AppState::Blocked(state::Access::Local);
    assert!(state.signed_in());
    assert!(state.allows(Action::Start));
    assert!(state.allows(Action::Settings));
    assert!(state.allows(Action::SignOut));
    assert!(!state.allows(Action::Command));
    assert!(state.allows(Action::Toggle));
    assert!(state.start(|| panic!("blocked start")).is_err());
    assert!(state.lose_access());
    assert!(state.shows_login());
    assert!(!state.allows(Action::Start));
}

#[test]
fn direct_sign_in_is_unavailable_during_oauth_and_after_login() {
    for mut state in [
        AppState::SignedOut,
        AppState::RequiresSignIn,
        AppState::Unavailable,
    ] {
        assert!(state.allows(Action::SignIn));
        assert!(state.begin_sign_in());
        assert!(!state.allows(Action::SignIn));
    }
    assert!(!AppState::Checking.allows(Action::SignIn));
    assert!(!AppState::Ready(state::Access::External).allows(Action::SignIn));
}

#[test]
fn submit_respects_modifiers_and_keypad() {
    use gdk::{Key, ModifierType as Mods};
    assert!(submits(Key::Return, Mods::empty()));
    assert!(submits(Key::KP_Enter, Mods::empty()));
    assert!(!submits(Key::Return, Mods::SHIFT_MASK));
    assert!(!submits(Key::KP_Enter, Mods::SHIFT_MASK));
    assert!(!submits(Key::Return, Mods::CONTROL_MASK));
    assert!(!submits(Key::Escape, Mods::empty()));
}

#[test]
fn emergency_stop_requires_two_timely_presses() {
    let now = Instant::now();
    assert!(!double_escape(None, now));
    assert!(double_escape(Some(now), now + Duration::from_millis(800)));
    assert!(!double_escape(Some(now), now + Duration::from_millis(801)));
}

#[test]
fn command_settings_round_trip_and_default_to_bottom_right() -> Result<()> {
    let path = std::path::Path::new("config.toml");
    let cfg = ConfigFile::parse_str("", path)?;
    assert_eq!(
        cfg.command_corner.unwrap_or_default(),
        CommandCorner::BottomRight
    );
    assert_eq!(
        cfg.command_shortcut.unwrap_or_default().accelerator(),
        "<Super><Shift>k"
    );
    assert_eq!(
        crate::config::CommandShortcut::ALL.map(|key| key.accelerator()),
        [
            "<Super><Shift>k",
            "<Super><Shift>Return",
            "<Control><Alt>k",
            ""
        ]
    );
    for shortcut in crate::config::CommandShortcut::ALL {
        let cfg = ConfigFile {
            command_corner: Some(CommandCorner::TopLeft),
            command_shortcut: Some(shortcut),
            ..Default::default()
        };
        let text = cfg.to_toml()?;
        assert_eq!(ConfigFile::parse_str(&text, path)?, cfg);
    }
    Ok(())
}

#[test]
fn message_diagnostics_do_not_expose_request_text() {
    let input = Submission::text("private text");
    assert!(!format!("{input:?}").contains("private text"));
    let msg = Msg::Submit(1, input);
    assert!(!format!("{msg:?}").contains("private text"));
}

#[test]
fn late_lookups_cannot_override_a_profile_edit_or_exit() {
    for mut state in [
        AppState::EditingProfile {
            access: state::Access::Local,
            blocked: false,
        },
        AppState::Exiting,
    ] {
        assert!(!state.account_changed(&AuthStatus::SignedOut));
        assert!(!state.shows_login());
        assert!(!state.allows(Action::Command));
        assert!(state.allows(Action::Settings));
        assert!(state.start(|| unreachable!()).is_err());
    }
}

fn run(id: u64) -> ActiveSession {
    ActiveSession {
        id,
        phase: SessionPhase::Connecting,
        mic: Some(true),
        ink: None,
        cancel: CancellationToken::new(),
        control: tokio::sync::mpsc::channel(1).0,
        abort: tokio::spawn(async {}).abort_handle(),
    }
}

#[tokio::test]
async fn a_session_owns_its_cleanup_and_ignores_stale_results() -> Result<()> {
    use state::Access;
    let mut state = AppState::Ready(Access::Local);
    assert!(state.allows(Action::SignOut));
    state.start(|| run(1))?;
    assert!(state.allows(Action::Stop));
    assert!(!state.allows(Action::SignOut));
    assert!(!state.account_changed(&AuthStatus::SignedOut));
    assert!(state.start(|| unreachable!()).is_err());
    assert!(state.finish(1));
    assert!(state.allows(Action::SignOut));
    state.start(|| run(2))?;
    assert!(!state.finish(1));
    assert!(state.owns(2));
    state.request_quit();
    assert!(state.owns(2));
    assert!(state.finish(2));
    assert!(matches!(state, AppState::Exiting));
    assert!(!state.finish(2));
    Ok(())
}

#[test]
fn relm_messages_redact_oauth_progress_and_restored_drafts() {
    let progress = account::Response::Progress(
        1,
        auth::SignInProgress::BrowserPending {
            auth_url: "private authorization code".into(),
        },
    );
    assert!(!format!("{progress:?}").contains("private"));
    let event = SettingsEvent::Context("private instructions".into());
    assert!(!format!("{event:?}").contains("private"));
    let failed = AccountEvent::SignInFailed(anyhow::anyhow!("private error"));
    assert!(!format!("{failed:?}").contains("private"));
    let edit = Edit::Copy("private key".into());
    assert!(!format!("{edit:?}").contains("private"));
}

#[tokio::test]
async fn unavailable_credentials_stop_sharing_but_allow_reinspection() -> Result<()> {
    let mut state = AppState::Ready(state::Access::External);
    state.start(|| run(7))?;
    state.run_mut().unwrap().phase = SessionPhase::Live;
    assert_eq!(state.watching(), Some(Watching::SignedIn));
    assert!(state.account_changed(&unavailable()));
    assert!(!state.signed_in());
    assert!(!state.allows(Action::Toggle));
    assert!(state.run().is_some());
    assert_eq!(state.watching(), None);
    assert!(!state.account_changed(&AuthStatus::SignedIn(account_summary())));
    assert!(state.finish(7));
    assert!(state.shows_login());
    assert!(matches!(state, AppState::Unavailable));
    assert_eq!(state.watching(), Some(Watching::Unavailable));
    assert!(state.account_changed(&AuthStatus::SignedIn(account_summary())));
    assert_eq!(state.watching(), Some(Watching::SignedIn));
    assert!(state.allows(Action::Toggle));
    assert!(state.run().is_none());
    Ok(())
}

#[tokio::test]
async fn losing_access_revokes_controls_before_cleanup_and_cannot_resurrect_a_session() -> Result<()>
{
    let mut state = AppState::Ready(state::Access::External);
    state.start(|| run(7))?;
    state.run_mut().unwrap().phase = SessionPhase::Live;
    assert!(state.lose_access());
    assert!(state.shows_login());
    for action in [
        Action::Toggle,
        Action::Command,
        Action::Mute,
        Action::Details,
    ] {
        assert!(!state.allows(action));
    }
    assert!(state.allows(Action::Stop));
    assert!(!state.lose_access());
    assert!(!state.finish(6));
    assert!(state.finish(7));
    assert!(matches!(state, AppState::RequiresSignIn));
    assert!(!state.account_changed(&AuthStatus::SignedOut));
    assert!(state.start(|| unreachable!()).is_err());
    Ok(())
}

#[tokio::test]
async fn quitting_during_revocation_still_waits_for_cleanup() -> Result<()> {
    let mut state = AppState::Ready(state::Access::Local);
    state.start(|| run(9))?;
    state.lose_access();
    state.request_quit();
    assert!(!state.lose_access());
    assert!(state.finish(9));
    assert!(matches!(state, AppState::Exiting));
    Ok(())
}

#[test]
fn cancelling_reauthentication_does_not_reenable_rejected_credentials() {
    let mut state = AppState::RequiresSignIn;
    assert!(state.begin_sign_in());
    assert!(state.abort_sign_in());
    assert!(matches!(state, AppState::RequiresSignIn));
    assert!(!state.account_changed(&unavailable()));
    assert!(!state.account_changed(&AuthStatus::SignedIn(account_summary())));
    assert_eq!(state.watching(), None);
    assert!(!state.allows(Action::Toggle));
}

#[test]
fn aborting_sign_in_resumes_the_previous_watch() {
    let mut state = AppState::Checking;
    assert!(state.account_changed(&unavailable()));
    assert!(state.shows_login());
    assert!(state.begin_sign_in());
    assert_eq!(state.watching(), None);
    assert!(state.abort_sign_in());
    assert_eq!(state.watching(), Some(Watching::Unavailable));
    assert!(state.account_changed(&AuthStatus::SignedOut));
    assert!(state.begin_sign_in());
    assert!(state.abort_sign_in());
    assert_eq!(state.watching(), Some(Watching::SignedOut));
}

#[tokio::test]
async fn external_logout_resumes_inspection_only_after_cleanup() -> Result<()> {
    let mut state = AppState::Ready(state::Access::External);
    state.start(|| run(3))?;
    state.stop_for_account_change();
    assert!(!state.signed_in());
    assert_eq!(state.watching(), None);
    assert!(state.finish(3));
    assert_eq!(state.watching(), Some(Watching::SignedOut));
    assert!(state.account_changed(&AuthStatus::SignedIn(account_summary())));
    assert_eq!(state.status(false), "idle");
    Ok(())
}

#[test]
fn only_confirmed_auth_failures_require_sign_in() {
    use crate::protocol::OfferRejected;
    use reqwest::StatusCode;
    let rejected = |code| anyhow::Error::new(OfferRejected(code)).context("transport");
    assert!(session::requires_sign_in(&rejected(
        StatusCode::UNAUTHORIZED
    )));
    assert!(session::requires_sign_in(
        &anyhow::Error::new(auth::SignInRequired).context("refresh")
    ));
    for code in [
        StatusCode::FORBIDDEN,
        StatusCode::TOO_MANY_REQUESTS,
        StatusCode::BAD_GATEWAY,
    ] {
        assert!(!session::requires_sign_in(&rejected(code)));
    }
    assert!(!session::requires_sign_in(&anyhow::anyhow!(
        "network timeout"
    )));
}

#[tokio::test]
async fn remote_commands_distinguish_backpressure_from_worker_loss() -> Result<()> {
    use crate::control::Failure;
    let mut run = run(1);
    run.phase = SessionPhase::Live;
    let (tx, rx) = tokio::sync::mpsc::channel(1);
    run.control = tx;
    run.send(ControlCommand::ClearOverlay)?;
    let submit = || {
        run.send(ControlCommand::Submit(
            Submission::text("private request").unwrap(),
        ))
        .unwrap_err()
    };
    let full = submit();
    assert!(!format!("{full:?}").contains("private request"));
    assert_eq!(remote::command_failure(full), Failure::Busy);
    drop(rx);
    assert_eq!(remote::command_failure(submit()), Failure::Unavailable);
    Ok(())
}

#[test]
fn installed_desktop_identity_matches_the_application() -> Result<()> {
    let share = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("packaging/share");
    let entry = glib::KeyFile::new();
    entry.load_from_file(
        share.join(format!("applications/{APP_ID}.desktop")),
        glib::KeyFileFlags::NONE,
    )?;
    assert_eq!(
        entry.string("Desktop Entry", "Exec")?,
        "waterfall-preferences"
    );
    assert_eq!(entry.string("Desktop Entry", "Icon")?, APP_ID);
    for (size, extension) in [("scalable", "svg"), ("256x256", "png")] {
        assert!(
            share
                .join(format!("icons/hicolor/{size}/apps/{APP_ID}.{extension}"))
                .is_file()
        );
    }
    Ok(())
}

#[tokio::test]
async fn local_commands_are_directional_and_status_follows_the_session() -> Result<()> {
    let mut state = AppState::Ready(state::Access::Local);
    assert_eq!(state.status(false), "idle");
    assert!(state.allows(Action::Start));
    assert!(!state.allows(Action::Disconnect));
    state.start(|| run(1))?;
    assert_eq!(state.status(false), "connecting");
    assert!(!state.allows(Action::Start));
    assert!(state.allows(Action::Disconnect));
    state.run_mut().unwrap().phase = SessionPhase::Live;
    assert_eq!(state.status(false), "sharing");
    state.run_mut().unwrap().phase = SessionPhase::Stopping;
    assert_eq!(state.status(false), "stopping");
    assert!(!state.allows(Action::Toggle));
    assert!(state.finish(1));
    assert_eq!(state.status(false), "idle");
    Ok(())
}

#[tokio::test]
async fn live_actions_require_the_corresponding_session_capability() -> Result<()> {
    let mut state = AppState::Ready(state::Access::Local);
    state.start(|| run(1))?;
    assert!(!state.allows(Action::Mute));
    assert!(!state.allows(Action::Command));
    let session = state.run_mut().unwrap();
    session.phase = SessionPhase::Live;
    session.mic = None;
    assert!(state.allows(Action::Command));
    for action in [Action::Mute, Action::Clear, Action::Ink] {
        assert!(!state.allows(action));
    }
    for visible in [true, false] {
        state.run_mut().unwrap().ink = Some(visible);
        assert!(state.allows(Action::Ink));
        assert!(state.allows(Action::Clear));
    }
    state.run_mut().unwrap().phase = SessionPhase::Stopping;
    for action in [
        Action::Mute,
        Action::Clear,
        Action::Ink,
        Action::Command,
        Action::Toggle,
    ] {
        assert!(!state.allows(action));
    }
    Ok(())
}
