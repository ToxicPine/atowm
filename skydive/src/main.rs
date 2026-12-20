//! One provider owns the session. Local requests wait for its reply.
use anyhow::Result;
use clap::{Parser, Subcommand};
use std::{
    io::{self, Write},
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
        Err(error) => return fail(2, error.to_string().trim()),
    };
    match run(cli) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => fail(1, &format!("{error:#}")),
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
                if cli.login {
                    auth::login_for(&accounts).await
                } else {
                    waterfall::diagnostics::print_report(&accounts).await
                }
            });
    }
    let request = match cli.tool.unwrap_or(Tool::Serve) {
        Tool::Serve => return waterfall::desktop::run(Options::default(), Ok(())),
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
