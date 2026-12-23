//! Which copies to keep.

use atowm_core::settings::Clipboard as Policy;
use std::{
    rc::Rc,
    time::{Duration, Instant},
};

const LONGEST_TITLE: usize = 512;
/// Larger pictures could take gigabytes to decode.
const MOST_PIXELS: u64 = 32_000_000;
pub(super) const TEXT: &str = "text/plain;charset=utf-8";
pub(super) const PICTURES: [&str; 2] = ["image/png", "image/jpeg"];

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Link,
    Code,
    Text,
    Image,
}

#[derive(Clone, Debug)]
pub struct Clip {
    pub id: u64,
    pub kind: Kind,
    pub mime: &'static str,
    pub data: glib::Bytes,
    /// The first line of a text. Empty for a picture.
    pub title: String,
    /// The width and height of a picture.
    pub size: (u32, u32),
    pub pinned: bool,
    pub copied: Instant,
    /// Lowercase text to search.
    search: String,
}

/// An entry's content never changes.
impl PartialEq for Clip {
    fn eq(&self, other: &Self) -> bool {
        (self.id, self.pinned, self.copied) == (other.id, other.pinned, other.copied)
    }
}

impl Clip {
    pub(super) fn read(mime: &'static str, data: Vec<u8>, copied: Instant) -> Option<Self> {
        let clip = |kind, title: String, size, search, data: Vec<u8>| Self {
            id: 0,
            kind,
            mime,
            data: glib::Bytes::from_owned(data),
            title,
            size,
            pinned: false,
            copied,
            search,
        };
        if mime != TEXT {
            let (width, height) = dimensions(&data)?;
            let fits = (1..=MOST_PIXELS).contains(&(u64::from(width) * u64::from(height)));
            let search = format!("image {mime} {width}×{height}");
            return fits.then(|| clip(Kind::Image, String::new(), (width, height), search, data));
        }
        let text = std::str::from_utf8(&data).ok()?;
        if text.trim().is_empty() || text.contains('\0') {
            return None;
        }
        let link = ["https://", "http://"].iter().any(|start| text.starts_with(start));
        let kind = if link && text.split_whitespace().count() == 1 {
            Kind::Link
        } else if text.lines().skip(1).any(|line| line.starts_with([' ', '\t'])) {
            Kind::Code
        } else {
            Kind::Text
        };
        let title: String = text.lines().next().unwrap_or_default().chars().take(LONGEST_TITLE).collect();
        let title = if title.trim().is_empty() { "…".into() } else { title };
        let search = text.to_lowercase();
        Some(clip(kind, title, (0, 0), search, data))
    }

    pub fn text(&self) -> &str {
        if self.kind == Kind::Image { "" } else { std::str::from_utf8(&self.data).unwrap_or_default() }
    }

    /// `label` is the kind in the user's language.
    pub fn matches(&self, query: &str, label: &str) -> bool {
        let label = label.to_lowercase();
        query.to_lowercase().split_whitespace().all(|word| label.contains(word) || self.search.contains(word))
    }
}

/// Read the size from a PNG or JPEG header.
fn dimensions(data: &[u8]) -> Option<(u32, u32)> {
    let number = |at: usize, length: usize| {
        let bytes = data.get(at..at + length)?;
        Some(bytes.iter().fold(0u32, |sum, byte| sum << 8 | u32::from(*byte)))
    };
    if data.starts_with(b"\x89PNG\r\n\x1a\n") {
        return Some((number(16, 4)?, number(20, 4)?));
    }
    if !data.starts_with(b"\xff\xd8") {
        return None;
    }
    let mut at = 2;
    loop {
        let marker = number(at, 2)?;
        match marker {
            0xffff => at += 1,
            // The frame header. The three others in this range are tables.
            0xffc0..=0xffcf if !matches!(marker, 0xffc4 | 0xffc8 | 0xffcc) => {
                return Some((number(at + 7, 2)?, number(at + 5, 2)?));
            }
            0xff01 | 0xffd0..=0xffd7 => at += 2,
            0xff02..=0xfffe => at += 2 + number(at + 2, 2)? as usize,
            _ => return None,
        }
    }
}

pub(super) struct History {
    policy: Policy,
    /// Newest first.
    pub clips: Vec<Rc<Clip>>,
    pub paused: bool,
    /// Ignore copies that started before the history was cleared or paused.
    since: Option<Instant>,
    next: u64,
}

impl History {
    pub fn new(policy: Policy) -> Self {
        Self { policy, clips: Vec::new(), paused: false, since: None, next: 1 }
    }

    pub fn pause(&mut self) {
        self.paused = !self.paused;
        self.since = Some(Instant::now());
    }

    pub fn clear(&mut self) {
        self.clips.clear();
        self.since = Some(Instant::now());
    }

    fn lifetime(&self) -> Duration {
        Duration::from_secs(self.policy.minutes * 60)
    }

    pub fn prune(&mut self, now: Instant) {
        let lifetime = self.lifetime();
        self.clips.retain(|clip| clip.pinned || now.saturating_duration_since(clip.copied) < lifetime);
    }

    pub fn next_expiry(&self) -> Option<Instant> {
        self.clips.iter().filter(|clip| !clip.pinned).map(|clip| clip.copied + self.lifetime()).min()
    }

    /// Keep a copy, in the place of the oldest ones if there is no room.
    pub fn add(&mut self, mut clip: Clip) {
        if self.paused || self.since.is_some_and(|since| clip.copied < since) {
            return;
        }
        let mut clips = self.clips.clone();
        if let Some(index) = clips.iter().position(|old| old.data == clip.data) {
            let old = clips.remove(index);
            if old.copied > clip.copied {
                return;
            }
            clip.pinned = old.pinned;
        }
        let fits = |clips: &[Rc<Clip>]| {
            let size: usize = clips.iter().map(|clip| clip.data.len()).sum();
            clips.len() < self.policy.limit && size + clip.data.len() <= self.policy.max_bytes
        };
        while !fits(&clips) {
            let Some(oldest) = clips.iter().rposition(|clip| !clip.pinned) else { return };
            clips.remove(oldest);
        }
        clip.id = self.next;
        self.next += 1;
        clips.push(Rc::new(clip));
        self.replace(clips);
    }

    fn replace(&mut self, mut clips: Vec<Rc<Clip>>) {
        clips.sort_by_key(|clip| std::cmp::Reverse(clip.copied));
        self.clips = clips;
    }

    fn edit(&mut self, id: u64, change: impl FnOnce(&mut Clip)) {
        let mut clips = self.clips.clone();
        if let Some(clip) = clips.iter_mut().find(|clip| clip.id == id) {
            change(Rc::make_mut(clip));
            self.replace(clips);
        }
    }

    pub fn pin(&mut self, id: u64) {
        self.edit(id, |clip| clip.pinned = !clip.pinned);
    }

    /// Count an entry as copied now.
    pub fn touch(&mut self, id: u64) {
        self.edit(id, |clip| clip.copied = Instant::now());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn clip(text: &str, at: Instant) -> Clip {
        Clip::read(TEXT, text.into(), at).unwrap()
    }

    #[test]
    fn makes_room_without_touching_pinned_entries() {
        let start = Instant::now();
        let at = |seconds: u64| start + Duration::from_secs(seconds);
        let mut history = History::new(Policy { limit: 2, max_bytes: 10, minutes: 1, ..Policy::default() });
        let titles = |history: &History| history.clips.iter().map(|it| it.title.clone()).collect::<Vec<_>>();
        history.add(clip("one", at(0)));
        let first = history.clips[0].id;
        history.pin(first);
        history.add(clip("two", at(1)));
        history.add(clip("three", at(2)));
        assert_eq!(titles(&history), ["three", "one"]);
        // It cannot fit beside the pinned entry.
        history.add(clip("much too long", at(3)));
        assert_eq!(titles(&history), ["three", "one"]);
        history.add(clip("one", at(4)));
        assert!(history.clips[0].pinned && history.clips.len() == 2);
        history.pin(history.clips[0].id);
        assert_eq!(history.next_expiry(), Some(at(62)));
        history.prune(at(64));
        assert!(history.clips.is_empty());
    }

    #[test]
    fn tells_what_was_copied() {
        let now = Instant::now();
        assert_eq!(clip("https://example.org/a", now).kind, Kind::Link);
        assert_eq!(clip("https://example.org is down", now).kind, Kind::Text);
        assert_eq!(clip("if x:\n    y()", now).kind, Kind::Code);
        assert!(Clip::read(TEXT, b" \n".to_vec(), now).is_none());
        let jpeg = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08\x00\x20\x00\x40".to_vec();
        assert_eq!(Clip::read("image/jpeg", jpeg, now).unwrap().size, (64, 32));
        assert!(Clip::read("image/png", b"GIF89a".to_vec(), now).is_none());
    }
}
