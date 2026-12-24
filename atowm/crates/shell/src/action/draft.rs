//! What a draft says by itself: its commands, its skills and the word under the cursor.

use atowm_i18n::tr;
use std::ops::Range;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Command {
    Worktree,
    Here,
    Review,
    Plan,
}

impl Command {
    pub const ALL: [Self; 4] = [Self::Worktree, Self::Here, Self::Review, Self::Plan];

    pub fn word(self) -> &'static str {
        match self {
            Self::Worktree => "/worktree",
            Self::Here => "/here",
            Self::Review => "/review",
            Self::Plan => "/plan",
        }
    }

    pub fn hint(self) -> String {
        match self {
            Self::Worktree => tr!("Start in a new worktree"),
            Self::Here => tr!("Use this folder as it is"),
            Self::Review => tr!("Review uncommitted changes"),
            Self::Plan => tr!("Make a plan without changing files"),
        }
    }

    fn find(word: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|command| command.word() == word)
    }

    /// A new worktree has no uncommitted changes, and it is never the current folder.
    fn conflicts(self, other: Self) -> bool {
        let apart = |one, two| one == Self::Worktree && matches!(two, Self::Here | Self::Review);
        self == other || apart(self, other) || apart(other, self)
    }
}

/// The commands that can still follow these.
pub fn choices(used: &[Command]) -> impl Iterator<Item = Command> {
    Command::ALL.into_iter().filter(|command| used.iter().all(|other| !command.conflicts(*other)))
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Mistake {
    /// This may be a folder instead of a command. Only the file system knows.
    Unknown(String),
    Conflict(String),
    Empty,
}

impl std::fmt::Display for Mistake {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        out.write_str(&match self {
            Self::Unknown(word) => tr!("There is no command {word}.", word = word),
            Self::Conflict(word) => tr!("{word} does not go with the commands before it.", word = word),
            Self::Empty => tr!("Describe what Codex should do."),
        })
    }
}

/// A slash word at the start of `text`. A path with more parts is not one.
fn slash_word(text: &str) -> Option<&str> {
    let rest = text.strip_prefix('/')?;
    let end = rest.find(|it: char| !(it.is_alphanumeric() || matches!(it, '-' | '_'))).unwrap_or(rest.len());
    rest[end..].chars().next().is_none_or(char::is_whitespace).then(|| &text[..=end])
}

/// Split a draft into its commands and the request for Codex. `folder` is a word that names a
/// folder, although it looks like a command.
pub fn parse(text: &str, folder: Option<&str>) -> Result<(Vec<Command>, String), Mistake> {
    let mut rest = text.trim();
    let mut used = Vec::new();
    while let Some(word) = slash_word(rest) {
        let Some(command) = Command::find(word) else {
            if folder == Some(word) {
                break;
            }
            return Err(Mistake::Unknown(word.into()));
        };
        if !choices(&used).any(|choice| choice == command) {
            return Err(Mistake::Conflict(word.into()));
        }
        used.push(command);
        rest = rest[word.len()..].trim_start();
    }
    let review = used.contains(&Command::Review);
    if (rest.is_empty() || rest == "$") && !review {
        return Err(Mistake::Empty);
    }
    // These are for the model, so they stay in one language.
    let mut prompt = String::new();
    if used.contains(&Command::Plan) {
        prompt.push_str("Make a plan without changing files. ");
    }
    if review {
        prompt.push_str("Review the uncommitted changes. Report findings without editing files. ");
    }
    prompt.push_str(rest);
    Ok((used, prompt.trim_end().into()))
}

fn part_of_word(it: char) -> bool {
    it.is_alphanumeric() || it == '_'
}

/// Where `$skill` names are. A plugin's name can have a prefix. Punctuation after it is not part.
pub fn skills(text: &str) -> impl Iterator<Item = (Range<usize>, &str)> {
    text.match_indices('$').filter_map(|(start, _)| {
        if text[..start].ends_with(|it: char| part_of_word(it) || it == '$') {
            return None;
        }
        let rest = &text[start + 1..];
        let end = rest.find(|it: char| !(part_of_word(it) || matches!(it, '-' | '.' | ':')));
        let name = rest[..end.unwrap_or(rest.len())].trim_end_matches(['.', ':']);
        let name =
            name.split("..").next().filter(|name| !name.is_empty() && !name.starts_with(['.', ':']))?;
        Some((start..start + 1 + name.len(), name))
    })
}

/// Where commands are at the start of the text, including one that is still being typed.
pub fn commands(text: &str) -> Vec<Range<usize>> {
    let mut found = Vec::new();
    let mut at = 0;
    for word in text.split_inclusive(char::is_whitespace) {
        let plain = word.trim_end();
        if !plain.is_empty() {
            if !Command::ALL.iter().any(|command| command.word().starts_with(plain)) {
                break;
            }
            found.push(at..at + plain.len());
        }
        at += word.len();
    }
    found
}

/// The skill or command that the user is typing, if the text ends with one.
pub fn token(text: &str) -> Option<&str> {
    let start = text.rfind(|it: char| !(part_of_word(it) || matches!(it, '-' | '.' | ':')))?;
    let (before, word) = text.split_at(start);
    let typed = match word.chars().next()? {
        '$' => !before.ends_with(|it: char| part_of_word(it) || it == '$'),
        '/' => {
            !before.ends_with(|it: char| !it.is_whitespace())
                && word[1..].bytes().all(|byte| byte.is_ascii_lowercase())
        }
        _ => false,
    };
    typed.then_some(word)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn separates_commands_from_the_request() {
        assert_eq!(parse(" /worktree fix it", None), Ok((vec![Command::Worktree], "fix it".into())));
        let review = parse("/here\n/review", None).unwrap();
        assert_eq!(review.0, [Command::Here, Command::Review]);
        assert!(review.1.ends_with("without editing files."));
        assert_eq!(parse("/worktree /here x", None), Err(Mistake::Conflict("/here".into())));
        assert_eq!(parse("/plan /plan x", None), Err(Mistake::Conflict("/plan".into())));
        assert_eq!(parse("/etc look", None), Err(Mistake::Unknown("/etc".into())));
        assert_eq!(parse("/etc look", Some("/etc")), Ok((vec![], "/etc look".into())));
        assert_eq!(parse("/etc/nixos look", None), Ok((vec![], "/etc/nixos look".into())));
        for empty in ["", " ", "/plan", "/here $"] {
            assert_eq!(parse(empty, None), Err(Mistake::Empty), "{empty}");
        }
    }

    #[test]
    fn finds_skills_and_the_word_being_typed() {
        let text = "use $git:review. Then $a-b, not $5x$y or x$z";
        let names: Vec<&str> = skills(text)
            .map(|(range, name)| {
                assert_eq!(&text[range.start + 1..range.end], name);
                name
            })
            .collect();
        assert_eq!(names, ["git:review", "a-b", "5x"]);
        for (text, expected) in [
            ("run $gi", Some("$gi")),
            ("$", Some("$")),
            ("cost$", None),
            ("/wor", Some("/wor")),
            ("/here /", Some("/")),
            ("a/b", None),
            ("/etc/x", None),
            ("done", None),
        ] {
            assert_eq!(token(text), expected, "{text}");
        }
        assert_eq!(commands("/here  /wor"), [0..5, 7..11]);
        assert!(commands("fix /here").is_empty());
    }
}
