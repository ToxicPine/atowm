//! Programs that end with the work that needs them.

use futures_util::future::join3;
use gio::prelude::*;
use std::{ffi::OsStr, fmt, time::Duration};

const PIECE: usize = 64 << 10;
/// The most output that anything here asks for. A server decides how much it really sends.
const LONGEST: usize = 32 << 20;
/// The reason for a failure comes last.
const LAST_WORDS: usize = 4096;
/// How long a program can take to clean up, such as Git with its lock files.
const FAREWELL: Duration = Duration::from_secs(3);

/// Abandoning the work also ends its program.
pub(crate) struct Child(pub gio::Subprocess);

impl Drop for Child {
    fn drop(&mut self) {
        // Neither call does anything to a program that has ended.
        self.0.send_signal(15);
        let process = self.0.clone();
        glib::timeout_add_local_once(FAREWELL, move || process.force_exit());
    }
}

pub struct Output {
    /// -1 if a signal ended it.
    pub code: i32,
    pub text: String,
    /// The end of what it said on standard error.
    pub errors: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Failure {
    /// The program could not start.
    NotStarted(String),
    TimedOut,
    TooLong,
    Broken(String),
}

impl fmt::Display for Failure {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        out.write_str(match self {
            Self::NotStarted(reason) | Self::Broken(reason) => reason,
            Self::TimedOut => "timed out",
            Self::TooLong => "sent too much",
        })
    }
}

impl std::error::Error for Failure {}

/// A controller's token never leaves the session, not even through an overbroad `SendEnv`.
pub(crate) fn launcher(flags: gio::SubprocessFlags) -> gio::SubprocessLauncher {
    let launcher = gio::SubprocessLauncher::new(flags);
    for name in glib::listenv() {
        if name.to_string_lossy().starts_with("ATOWM_") {
            launcher.unsetenv(name);
        }
    }
    launcher
}

pub(crate) fn spawn(
    launcher: &gio::SubprocessLauncher,
    command: &[impl AsRef<OsStr>],
) -> Result<Child, Failure> {
    let command: Vec<&OsStr> = command.iter().map(AsRef::as_ref).collect();
    launcher.spawn(&command).map(Child).map_err(|error| Failure::NotStarted(error.message().into()))
}

/// Run a program to its end.
pub async fn run(
    command: &[impl AsRef<OsStr>],
    environment: &[(&str, &str)],
    input: &str,
    patience: Option<Duration>,
) -> Result<Output, Failure> {
    let launcher = launcher(
        gio::SubprocessFlags::STDIN_PIPE
            | gio::SubprocessFlags::STDOUT_PIPE
            | gio::SubprocessFlags::STDERR_PIPE,
    );
    for (name, value) in environment {
        launcher.setenv(name, value, true);
    }
    let child = spawn(&launcher, command)?;
    let work = talk(&child.0, input);
    match patience {
        Some(patience) => glib::future_with_timeout(patience, work).await.unwrap_or(Err(Failure::TimedOut)),
        None => work.await,
    }
}

async fn talk(process: &gio::Subprocess, input: &str) -> Result<Output, Failure> {
    let broken = |error: glib::Error| Failure::Broken(error.message().into());
    let (stdin, stdout, stderr) = (process.stdin_pipe(), process.stdout_pipe(), process.stderr_pipe());
    let (stdin, stdout, stderr) =
        (stdin.expect("it is a pipe"), stdout.expect("it is a pipe"), stderr.expect("it is a pipe"));
    let write = async {
        // A program can end before it has read everything. Its exit code says whether that is wrong.
        let _ = stdin.write_all_future(input.as_bytes().to_vec(), glib::Priority::DEFAULT).await;
        let _ = stdin.close_future(glib::Priority::DEFAULT).await;
    };
    let read = async {
        let mut all = Vec::new();
        loop {
            let piece = stdout.read_bytes_future(PIECE, glib::Priority::DEFAULT).await.map_err(broken)?;
            if piece.is_empty() {
                return Ok(all);
            }
            all.extend_from_slice(&piece);
            if all.len() > LONGEST {
                process.send_signal(15);
                return Err(Failure::TooLong);
            }
        }
    };
    let ((), text, errors) = join3(write, read, last_words(&stderr)).await;
    let text = text?;
    process.wait_future().await.map_err(broken)?;
    let code = if process.has_exited() { process.exit_status() } else { -1 };
    Ok(Output { code, text: String::from_utf8_lossy(&text).into_owned(), errors })
}

/// Read until the end, so that the program never blocks, and keep the last part.
pub(crate) async fn last_words(stream: &gio::InputStream) -> String {
    let mut kept = Vec::new();
    while let Ok(piece) = stream.read_bytes_future(PIECE, glib::Priority::DEFAULT).await {
        if piece.is_empty() {
            break;
        }
        kept.extend_from_slice(&piece);
        kept.drain(..kept.len().saturating_sub(LAST_WORDS));
    }
    String::from_utf8_lossy(&kept).trim().to_owned()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_talkative_program_neither_blocks_nor_fills_the_memory() {
        let context = glib::MainContext::new();
        let shell = |script: &str| {
            let command = ["sh", "-c", script];
            context
                .with_thread_default(|| {
                    context.block_on(run(&command, &[], "hello", Some(Duration::from_secs(20))))
                })
                .unwrap()
        };
        let output = shell("cat; yes noise | head -c 200000 >&2; echo the reason >&2; exit 3").unwrap();
        assert_eq!((output.code, output.text.as_str()), (3, "hello"));
        assert!(output.errors.len() <= LAST_WORDS && output.errors.ends_with("the reason"));
        assert_eq!(shell("yes").err(), Some(Failure::TooLong));
    }
}
