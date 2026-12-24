//! What to tell the user about a server that did not do what it was asked.

use atowm_i18n::tr;
use atowm_services::remote::{Kind, Problem};

/// `program` is the helper that the server needs.
pub fn explain(problem: &Problem, program: &str) -> String {
    let summary = match problem.kind {
        Kind::Connection => tr!("The SSH connection failed."),
        Kind::Missing => tr!("Install {program} on the server.", program = program),
        Kind::TimedOut => tr!("The server took too long to answer."),
        Kind::Refused if !problem.detail.is_empty() => return problem.detail.clone(),
        Kind::Refused | Kind::Unclear => tr!("The server sent no usable answer."),
    };
    if problem.detail.is_empty() { summary } else { format!("{summary}\n{}", problem.detail) }
}
