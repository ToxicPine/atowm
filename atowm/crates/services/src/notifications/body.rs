//! The text of a notification, with the little formatting that its sender can ask for.

/// The most characters to keep.
const LONGEST: usize = 4000;
const LINKS: [&str; 2] = ["https://", "http://"];
const ENTITIES: [(&str, char); 5] =
    [("&amp;", '&'), ("&lt;", '<'), ("&gt;", '>'), ("&quot;", '"'), ("&apos;", '\'')];

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Style {
    Bold,
    Italic,
    Underline,
}

/// Text in one style.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Span {
    text: String,
    styles: Vec<Style>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Body(Vec<Span>);

impl Style {
    fn tag(self) -> &'static str {
        match self {
            Self::Bold => "b",
            Self::Italic => "i",
            Self::Underline => "u",
        }
    }
}

/// Text without any formatting.
impl<T: AsRef<str>> From<T> for Body {
    fn from(text: T) -> Self {
        let text: String = text.as_ref().trim().chars().take(LONGEST).collect();
        Self(if text.is_empty() { Vec::new() } else { vec![Span { text, styles: Vec::new() }] })
    }
}

enum Token {
    Open(Style),
    Close(Style),
    /// A tag that asks for something else, such as a picture.
    Nothing,
    Character(char),
}

/// What the text starts with, and how long that is.
fn token(text: &str) -> Option<(Token, usize)> {
    let first = text.chars().next()?;
    let literal = Some((Token::Character(first), first.len_utf8()));
    match first {
        '&' => {
            let entity = ENTITIES.iter().find(|(name, _)| text.starts_with(name));
            entity.map(|(name, character)| (Token::Character(*character), name.len())).or(literal)
        }
        '<' => {
            for style in [Style::Bold, Style::Italic, Style::Underline] {
                let tag = style.tag();
                if text.starts_with(&format!("<{tag}>")) {
                    return Some((Token::Open(style), tag.len() + 2));
                }
                if text.starts_with(&format!("</{tag}>")) {
                    return Some((Token::Close(style), tag.len() + 3));
                }
            }
            // The rest of the specification's tags. Anything else is text that looks like one.
            let known = ["<a ", "<a>", "</a>", "<img "].iter().any(|tag| text.starts_with(tag));
            let end = text.find('>').filter(|_| known);
            end.map(|end| (Token::Nothing, end + 1)).or(literal)
        }
        _ => literal,
    }
}

impl Body {
    /// Text that can have markup. Many senders forget to escape theirs, so if the tags make no
    /// sense, they are part of the text.
    pub fn marked_up(text: &str) -> Self {
        Self::parse(text.trim()).unwrap_or_else(|| text.into())
    }

    fn parse(text: &str) -> Option<Self> {
        let (mut spans, mut styles) = (Vec::<Span>::new(), Vec::new());
        let (mut rest, mut count) = (text, 0);
        while let Some((token, length)) = token(rest) {
            rest = &rest[length..];
            match token {
                Token::Open(style) => styles.push(style),
                Token::Close(style) if styles.last() == Some(&style) => drop(styles.pop()),
                Token::Close(_) => return None,
                Token::Nothing => {}
                Token::Character(character) => {
                    match spans.last_mut() {
                        Some(last) if last.styles == styles => last.text.push(character),
                        _ => spans.push(Span { text: character.into(), styles: styles.clone() }),
                    }
                    count += 1;
                    if count == LONGEST {
                        return Some(Self(spans));
                    }
                }
            }
        }
        styles.is_empty().then_some(Self(spans))
    }

    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    pub fn text(&self) -> String {
        self.0.iter().map(|span| span.text.as_str()).collect()
    }

    /// The text on one line, as Pango markup.
    pub fn line(&self) -> String {
        let (mut line, mut gap) = (String::new(), false);
        for Span { text, styles } in &self.0 {
            let mut words = String::new();
            for character in text.chars() {
                if character.is_whitespace() {
                    gap = true;
                    continue;
                }
                if std::mem::take(&mut gap) && !(line.is_empty() && words.is_empty()) {
                    words.push(' ');
                }
                words.push(character);
            }
            wrap(&mut line, styles, &glib::markup_escape_text(&words));
        }
        line
    }

    /// The whole text as Pango markup, where an address leads to its page.
    pub fn markup(&self) -> String {
        let mut markup = String::new();
        for Span { text, styles } in &self.0 {
            wrap(&mut markup, styles, &with_links(text));
        }
        markup
    }
}

fn wrap(out: &mut String, styles: &[Style], text: &str) {
    if text.is_empty() {
        return;
    }
    for style in styles {
        out.push_str(&format!("<{}>", style.tag()));
    }
    out.push_str(text);
    for style in styles.iter().rev() {
        out.push_str(&format!("</{}>", style.tag()));
    }
}

fn with_links(text: &str) -> String {
    let (mut out, mut rest) = (String::new(), text);
    while let Some(start) = LINKS.iter().filter_map(|scheme| rest.find(scheme)).min() {
        let (before, link) = rest.split_at(start);
        out.push_str(&glib::markup_escape_text(before));
        let end = link.find(|end: char| end.is_whitespace() || "<>\"".contains(end)).unwrap_or(link.len());
        // The end of a sentence is not part of the address, nor is a bracket around it.
        let address = link[..end].trim_end_matches(['.', ',', ';', ':', '!', '?', '\'']);
        let address = if address.contains('(') { address } else { address.trim_end_matches(')') };
        let escaped = glib::markup_escape_text(address);
        if LINKS.contains(&address) || address.is_empty() {
            out.push_str(&escaped);
        } else {
            out.push_str(&format!("<a href=\"{escaped}\">{escaped}</a>"));
        }
        // Even without its end, something is left of the scheme.
        rest = &link[address.len()..];
    }
    out + &glib::markup_escape_text(rest)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keeps_simple_formatting_and_shows_the_rest_as_written() {
        for (sent, markup) in [
            ("<b>Mira</b> &amp; you", "<b>Mira</b> &amp; you"),
            ("<i>a <u>b</u></i>", "<i>a </i><i><u>b</u></i>"),
            // Not escaped, or not balanced.
            ("AT&T <3", "AT&amp;T &lt;3"),
            ("Vec<b> &amp; more", "Vec&lt;b&gt; &amp;amp; more"),
            ("<b><i>x</b></i>", "&lt;b&gt;&lt;i&gt;x&lt;/b&gt;&lt;/i&gt;"),
            ("<span size='99999'>x</span>", "&lt;span size=&apos;99999&apos;&gt;x&lt;/span&gt;"),
            // A link can only lead to what it says.
            ("<a href=\"https://a.example\">Bank</a><img src=\"x\"/>", "Bank"),
            (
                "See (https://a.example/?x=1&amp;y=2).",
                "See (<a href=\"https://a.example/?x=1&amp;y=2\">https://a.example/?x=1&amp;y=2</a>).",
            ),
            ("https://", "https://"),
        ] {
            assert_eq!(Body::marked_up(sent).markup(), markup, "{sent}");
        }
    }

    #[test]
    fn one_line_has_every_word() {
        let body = Body::marked_up("  one\n\n<b>two </b>three &amp;\t<i>four</i>\n");
        assert_eq!(body.line(), "one<b> two</b> three &amp;<i> four</i>");
        assert_eq!(body.text(), "one\n\ntwo three &\tfour");
    }

    #[test]
    fn a_long_text_ends_without_breaking_its_markup() {
        let body = Body::marked_up(&format!("<b>{}</b>", "é".repeat(LONGEST + 1)));
        assert_eq!(body.text().chars().count(), LONGEST);
        assert!(body.markup().ends_with("é</b>"));
    }
}
