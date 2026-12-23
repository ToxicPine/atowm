//! `atowm-shell`: the sidebar, top bar, dialogs and notifications for a Hyprland session.

mod action;
mod app;
mod apps;
mod branch;
mod control;
mod git;
mod options;
mod server;
mod session;
mod shell;
mod spawn;
mod ui;

use anyhow::{Context, Result, ensure};
use atowm_core::{model::Catalogue, settings::Settings};
use atowm_hypr::Hyprland;
use atowm_theme::Theme;
use options::Options;
use serde_json::json;
use std::{fs::File, process::ExitCode};

const ID: &str = "io.github.ToxicPine.Atowm";

fn report(error: &str) {
    eprintln!("{}", json!({ "error": error }));
}

fn run(options: &Options) -> Result<()> {
    let settings = Settings::load(options.config.as_deref())?;
    let hyprland = Hyprland::from_env()?;
    // Two shells would adopt each other's workspaces and overwrite the catalogue.
    let runtime = gtk::glib::user_runtime_dir();
    let lock = File::create(runtime.join("atowm.lock")).context("Cannot create the session lock")?;
    ensure!(lock.try_lock().is_ok(), "atowm is already running");
    let catalogue = Catalogue::open(&gtk::glib::user_state_dir().join("atowm"))?;
    gtk::init().context("Cannot open the display")?;
    // A broken theme must not cost the user their session.
    let (theme, problem) = match Theme::load(&settings.appearance.theme) {
        Ok(theme) => (theme, None),
        Err(error) => (Theme::fallback(), Some(format!("{error:#}"))),
    };
    let application =
        adw::Application::builder().application_id(ID).flags(gtk::gio::ApplicationFlags::NON_UNIQUE).build();
    let app = relm4::RelmApp::from_app(application).visible_on_activate(false).with_args(Vec::new());
    app.run::<app::App>(app::Init { settings, hyprland, theme, catalogue, problem });
    drop(lock);
    Ok(())
}

fn main() -> ExitCode {
    let options = match Options::parse(std::env::args_os().skip(1)) {
        Ok(options) => options,
        Err(error) => {
            report(&error.to_string());
            return ExitCode::from(2);
        }
    };
    if let Some(text) = options.answer {
        println!("{text}");
        return ExitCode::SUCCESS;
    }
    tracing_subscriber::fmt()
        .json()
        .flatten_event(true)
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_env("ATOWM_LOG").unwrap_or_else(|_| "warn".into()),
        )
        .with_writer(std::io::stderr)
        .init();
    match run(&options) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            report(&format!("{error:#}"));
            ExitCode::FAILURE
        }
    }
}
