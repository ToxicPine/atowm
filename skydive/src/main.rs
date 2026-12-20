//! One provider owns the session. Local controls use its exported GActions.
use anyhow::{Context, Result, ensure};
use clap::{Parser, Subcommand};
use gtk::{gio, glib, prelude::*};
use std::{collections::HashMap, path::PathBuf};
use waterfall::{APP_ID, auth, options::Options};

#[derive(Parser)]
#[command(
    version,
    about = "Skydive screen sharing",
    args_conflicts_with_subcommands = true
)]
struct Cli {
    #[command(subcommand)]
    tool: Option<Tool>,
    /// Validate preferences without connecting.
    #[arg(long, exclusive = true)]
    check_config: Option<PathBuf>,
    /// Check desktop services, tools and account access.
    #[arg(long, exclusive = true)]
    probe: bool,
    /// Sign in with ChatGPT.
    #[arg(long, exclusive = true)]
    login: bool,
}

#[derive(Subcommand)]
enum Tool {
    /// Run the background session provider (the default).
    Serve,
    /// Print the current session state.
    Status,
    /// Start sharing the screen with control, or retry blocked access.
    Start,
    /// Cancel a connection or end sharing.
    Stop,
    /// Start or stop sharing.
    Toggle,
    /// Immediately cancel and revoke RPC control.
    ForceStop,
    /// Open the prompt while sharing.
    Command,
    /// Toggle the microphone.
    Mute,
    /// Check local sign-in credentials without refreshing tokens or starting a session.
    RecheckAuth,
    /// Show Waterfall preferences.
    Preferences,
    /// Bridge JSON-RPC over standard input and output.
    Rpc,
}

fn local(action: &str) -> Result<()> {
    let bus = gio::bus_get_sync(gio::BusType::Session, gio::Cancellable::NONE)?;
    let call = |method: &str, params: glib::Variant| {
        bus.call_sync(
            Some(APP_ID),
            "/io/github/ToxicPine/Waterfall",
            "org.gtk.Actions",
            method,
            Some(&params),
            None,
            gio::DBusCallFlags::NO_AUTO_START,
            3000,
            gio::Cancellable::NONE,
        )
        .context("Cannot reach Waterfall. Run waterfall serve in this session")
    };
    let description = call("Describe", (action,).to_variant())?.child_value(0);
    if action == "status" {
        let state = description.child_value(2).child_get::<glib::Variant>(0);
        let (phase, _) = state
            .get::<(String, bool)>()
            .context("Unexpected Waterfall status")?;
        println!("{phase}");
    } else {
        ensure!(
            description.child_get::<bool>(0),
            "{action} unavailable in the current state. Check waterfall status or waterfall-preferences"
        );
        let args = Vec::<glib::Variant>::new();
        let platform = HashMap::<String, glib::Variant>::new();
        call("Activate", (action, args, platform).to_variant())?;
    }
    Ok(())
}

fn main() -> Result<()> {
    let cli = Cli::parse();
    waterfall::environment::initialize()?;
    if let Some(path) = cli.check_config {
        return waterfall::config::ConfigFile::load_from_path(&path).map(drop);
    }
    if cli.login || cli.probe {
        return tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()?
            .block_on(async {
                let accounts = auth::Accounts::load(None, cli.login)?;
                if cli.login {
                    auth::login_for(&accounts).await
                } else {
                    waterfall::diagnostics::print_report(&accounts).await
                }
            });
    }
    match cli.tool.unwrap_or(Tool::Serve) {
        Tool::Serve => waterfall::desktop::run(Options::default(), Ok(())),
        Tool::Rpc => waterfall::control::bridge(),
        Tool::Status => local("status"),
        Tool::Start => local("start"),
        Tool::Stop => local("disconnect"),
        Tool::Toggle => local("toggle"),
        Tool::ForceStop => local("stop"),
        Tool::Command => local("command"),
        Tool::Mute => local("mute"),
        Tool::RecheckAuth => local("recheck-auth"),
        Tool::Preferences => local("settings"),
    }
}
