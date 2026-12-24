//! What to tell the user when something that the shell depends on did not do what it was asked.

use atowm_i18n::tr;
use atowm_services::{codex, remote};
use remote::Kind;

/// `program` is the helper that the server needs.
pub fn server(problem: &remote::Problem, program: &str) -> String {
    let summary = match problem.kind {
        Kind::Connection => tr!("The SSH connection failed."),
        Kind::Missing => tr!("Install {program} on the server.", program = program),
        Kind::TimedOut => tr!("The server took too long to answer."),
        Kind::Refused if !problem.detail.is_empty() => return problem.detail.clone(),
        Kind::Refused | Kind::Unclear => tr!("The server sent no usable answer."),
    };
    if problem.detail.is_empty() { summary } else { format!("{summary}\n{}", problem.detail) }
}

pub fn codex(problem: &codex::Problem) -> String {
    match problem {
        codex::Problem::SignedOut { .. } | codex::Problem::Skill(_) => tr!("Codex needs a new sign-in."),
        codex::Problem::Missing => tr!("Install the Codex CLI."),
        codex::Problem::TimedOut => tr!("Codex took too long to answer. Try again."),
        codex::Problem::Stopped => tr!("Codex stopped. Check its installation and your sign-in."),
        codex::Problem::Unexpected => tr!("Codex gave no usable answer. Try again."),
        codex::Problem::Question => tr!("Codex asked something. Run it in a terminal to answer."),
        codex::Problem::Taken => tr!("Another app is using this chat."),
        codex::Problem::Failed(reason) => reason.clone(),
    }
}
