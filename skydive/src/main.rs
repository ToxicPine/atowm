//! One provider owns the session. Local requests wait for its reply.
use anyhow::Result;
use clap::{Parser, Subcommand};
use gtk::glib;
use std::{
    io::{self, Write},
    os::fd::AsFd,
    path::PathBuf,
    process::ExitCode,
};
use waterfall::{
    auth,
    control::local::{Mic, Request},
    options::Options,
};

#[derive(Parser)]
#[command(
    version,
    color = clap::ColorChoice::Never,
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
    #[command(flatten)]
    Local(Request),
    /// Alias for mic toggle.
    Mute,
    /// Bridge JSON-RPC over standard input and output.
    Rpc,
}

fn main() -> ExitCode {
    let cli = match Cli::try_parse() {
        Ok(cli) => cli,
        Err(error) if !error.use_stderr() => error.exit(),
        Err(error) => {
            let text = error.to_string();
            let message = if error.kind()
                == clap::error::ErrorKind::DisplayHelpOnMissingArgumentOrSubcommand
            {
                "Missing subcommand"
            } else {
                text.split("\n\n")
                    .next()
                    .unwrap_or(&text)
                    .trim_start_matches("error: ")
                    .trim()
            };
            return fail(2, message);
        }
    };
    // GTK, GIO and child processes must not interleave diagnostics with replies.
    glib::log_set_writer_func(glib::log_writer_journald);
    match run(cli) {
        Ok(()) => ExitCode::SUCCESS,
        Err(mut error) => {
            // Preserve the field path but omit private TOML source excerpts.
            if let Some(parse) = error.downcast_mut::<toml::de::Error>() {
                parse.set_input(None);
            }
            fail(1, &format!("{error:#}"))
        }
    }
}

fn fail(code: u8, message: &str) -> ExitCode {
    let _ = writeln!(
        io::stderr().lock(),
        "{}",
        serde_json::json!({"error": message})
    );
    ExitCode::from(code)
}

fn run(cli: Cli) -> Result<()> {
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
                let result = if cli.login {
                    auth::login_for(&accounts).await?
                } else {
                    serde_json::to_value(waterfall::diagnostics::collect(&accounts).await)?
                };
                writeln!(io::stdout().lock(), "{result}")?;
                Ok(())
            });
    }
    let request = match cli.tool.unwrap_or(Tool::Serve) {
        Tool::Serve => return serve(),
        Tool::Rpc => return waterfall::control::bridge(),
        Tool::Local(request) => request,
        Tool::Mute => Request::Mic(Mic::Toggle),
    };
    let result = request.call()?;
    if !result.is_empty() {
        writeln!(io::stdout().lock(), "{result}")?;
    }
    Ok(())
}

// The provider has no result stream. Native libraries (including Fontconfig)
// can write directly to the process descriptors even before GTK starts.
fn serve() -> Result<()> {
    let stderr = io::stderr().as_fd().try_clone_to_owned()?;
    let null = std::fs::File::options().write(true).open("/dev/null")?;
    std::panic::set_hook(Box::new(|info| {
        tracing::error!("Provider panicked: {info}")
    }));
    rustix::stdio::dup2_stdout(&null)?;
    rustix::stdio::dup2_stderr(&null)?;
    let result = waterfall::desktop::run(Options::default(), Ok(()));
    rustix::stdio::dup2_stderr(&stderr)?;
    result
}
