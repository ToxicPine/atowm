//! Translated text.
//!
//! English source text is the message key. `tr!` marks text for `po/update.sh` to collect and
//! fills in `{name}` placeholders, so translators can reorder them:
//!
//! ```
//! # use atowm_i18n::{tr, trn};
//! assert_eq!(tr!("Close {title}", title = "Docs"), "Close Docs");
//! assert_eq!(trn!("{n} unread", "{n} unread", 3), "3 unread");
//! ```

use gettext::Catalog;
use std::sync::LazyLock;

const CATALOGS: &[(&str, &[u8])] = include!(concat!(env!("OUT_DIR"), "/catalogs.rs"));

static CATALOG: LazyLock<Catalog> =
    LazyLock::new(|| select(glib::language_names().iter().map(|name| name.as_str())));

/// GLib already expands regional variants and respects the desktop's language order.
fn select<'a>(languages: impl IntoIterator<Item = &'a str>) -> Catalog {
    for language in languages {
        if matches!(language, "C" | "en") {
            break;
        }
        if let Some((_, bytes)) = CATALOGS.iter().find(|(id, _)| *id == language) {
            match Catalog::parse(*bytes) {
                Ok(catalog) => return catalog,
                Err(error) => tracing::error!(language, ?error, "cannot load a translation"),
            }
        }
    }
    Catalog::empty()
}

pub fn text(message: &str) -> &str {
    CATALOG.gettext(message)
}

pub fn plural<'a>(one: &'a str, many: &'a str, count: u64) -> &'a str {
    CATALOG.ngettext(one, many, count)
}

/// Replace each `{name}` once, without reading placeholders inside the values.
pub fn fill(template: &str, values: &[(&str, &dyn std::fmt::Display)]) -> String {
    let mut out = String::with_capacity(template.len() + 16);
    let mut rest = template;
    while let Some(start) = rest.find('{') {
        out.push_str(&rest[..start]);
        rest = &rest[start..];
        let known = rest.find('}').and_then(|end| {
            let value = values.iter().find(|(name, _)| *name == &rest[1..end])?;
            Some((end, value.1))
        });
        if let Some((end, value)) = known {
            out.push_str(&value.to_string());
            rest = &rest[end + 1..];
        } else {
            out.push('{');
            rest = &rest[1..];
        }
    }
    out.push_str(rest);
    out
}

#[macro_export]
macro_rules! tr {
    ($message:literal) => {
        $crate::text($message).to_owned()
    };
    ($message:literal, $($name:ident = $value:expr),+ $(,)?) => {
        $crate::fill($crate::text($message), &[$((stringify!($name), &$value)),+])
    };
}

/// Choose the plural form for `{n}`.
#[macro_export]
macro_rules! trn {
    ($one:literal, $many:literal, $count:expr) => {{
        let count = $count as u64;
        $crate::fill($crate::plural($one, $many, count), &[("n", &count)])
    }};
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn follows_the_language_order_and_falls_back_to_english() {
        assert_eq!(select(["de_AT", "de", "C"]).gettext("Close"), "Schließen");
        assert_eq!(select(["en", "de"]).gettext("Close"), "Close");
        assert_eq!(select(["de"]).gettext("Missing message"), "Missing message");
        assert_eq!(
            select(["de"]).ngettext("{n} unread notification", "", 2),
            "{n} ungelesene Benachrichtigungen"
        );
    }

    #[test]
    fn values_are_not_read_as_templates() {
        assert_eq!(fill("{b} {a} {c}", &[("a", &"{b}"), ("b", &1)]), "1 {b} {c}");
    }
}
