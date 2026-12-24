//! List entries that open in place. The selected one shows its content and what to do with it.

use super::{Headline, paragraph};
use crate::{app::Msg, shell::Shell};
use adw::prelude::*;
use atowm_core::keys::tip;
use atowm_i18n::tr;
use atowm_theme::Icon;
use gtk::{gdk, gio, glib, pango};
use std::{
    any::Any,
    cell::{Cell, OnceCell},
    rc::Rc,
};

/// How long an entry takes to open, in milliseconds.
pub const TIME: u32 = 155;
/// The height of a line of text. The style sheet has it too.
pub const LINE: i32 = 22;
const LINES: i32 = 4;
const PICTURE: i32 = 160;
/// Enough to recognise a text, without laying out a whole log.
const LONGEST_TEXT: usize = 4096;
/// What a title has beside it in the widest theme.
const MARGINS: i32 = 40;

type Run = Rc<dyn Fn()>;

pub struct Entry {
    /// What it shows. An entry with the same data stays as it is.
    pub data: Rc<dyn Any>,
    /// The name of a small icon for the source.
    pub icon: Option<String>,
    pub source: String,
    pub time: String,
    pub title: String,
    /// The title names the entry. Otherwise it is the start of its text.
    pub heading: bool,
    /// The text goes on after the title.
    pub more: bool,
    pub classes: Vec<&'static str>,
    /// What to show below the title. It hears whether the title is cut off.
    pub content: Box<dyn Fn(bool) -> Option<gtk::Widget>>,
    /// What Enter does, if it does anything.
    pub main: Option<String>,
    pub actions: Vec<(String, Run)>,
    pub opened: Option<Run>,
}

/// An entry on screen.
pub struct Row {
    pub root: gtk::Box,
    entry: Rc<Entry>,
    title: gtk::Label,
    revealer: gtk::Revealer,
    icon: String,
    choose: Run,
    remove: Option<Run>,
    detail: OnceCell<Detail>,
    open: Cell<bool>,
}

struct Detail {
    text: Option<gtk::ScrolledWindow>,
    actions: gtk::Box,
}

impl Row {
    pub fn new(shell: &Shell, entry: Rc<Entry>, choose: Run, remove: Option<Run>) -> Self {
        let headline = Headline::new(entry.icon.as_deref(), &entry.source, &entry.time, "");
        headline.root.add_css_class("headline");
        if !entry.heading {
            headline.title.remove_css_class("heading");
        }
        let revealer =
            gtk::Revealer::builder().transition_type(gtk::RevealerTransitionType::SlideDown).build();
        let root =
            gtk::Box::builder().orientation(gtk::Orientation::Vertical).css_classes(["unfolding"]).build();
        for class in &entry.classes {
            root.add_css_class(class);
        }
        root.append(&headline.root);
        root.append(&revealer);
        let icon = shell.theme.icon(Icon::Close).to_owned();
        // Pointing at an entry opens it, so a click finds it open. A tap on a closed one only opens it.
        let click = gtk::GestureClick::new();
        let (was_open, run) = (Rc::new(Cell::new(false)), Rc::clone(&choose));
        let before = Rc::clone(&was_open);
        click.connect_pressed(move |click, _, _, _| {
            before.set(click.widget().is_some_and(|row| row.has_css_class("open")));
        });
        click.connect_released(move |_, _, _, _| {
            if was_open.take() {
                run();
            }
        });
        root.add_controller(click);
        let row = Self {
            root,
            entry,
            title: headline.title,
            revealer,
            icon,
            choose,
            remove,
            detail: OnceCell::new(),
            open: Cell::new(false),
        };
        row.write_title();
        row
    }

    /// The dots stand for the lines that an open entry shows.
    fn write_title(&self) {
        let dots = self.entry.more && !self.open.get();
        self.title.set_text(&if dots {
            format!("{} …", self.entry.title)
        } else {
            self.entry.title.clone()
        });
    }

    /// Open or close it. `width` is the width of the list.
    pub fn open(&self, open: bool, animate: bool, width: i32) {
        if self.open.replace(open) == open {
            return;
        }
        self.write_title();
        if open {
            self.detail.get_or_init(|| self.detail(width));
            self.root.remove_css_class("unread");
            if let Some(opened) = &self.entry.opened {
                opened();
            }
        }
        super::set_class(&self.root, "open", open);
        // A button that is on its way out must not act.
        self.revealer.set_sensitive(open);
        self.revealer.set_transition_duration(if animate { TIME } else { 0 });
        self.revealer.set_reveal_child(open);
    }

    fn detail(&self, width: i32) -> Detail {
        let lines =
            gtk::Box::builder().orientation(gtk::Orientation::Vertical).css_classes(["unfolded"]).build();
        let (_, title, _, _) = self.title.measure(gtk::Orientation::Horizontal, -1);
        let content = (self.entry.content)(title + MARGINS > width);
        super::set_class(&self.root, "has-content", content.is_some());
        if let Some(content) = &content {
            lines.append(content);
        }
        let main = self.entry.main.as_ref().map(|main| (main.as_str(), &self.choose));
        let strip = actions(main, &self.entry.actions);
        if let Some(remove) = &self.remove {
            let button = gtk::Button::builder()
                .icon_name(&self.icon)
                .css_classes(["dismiss", "flat"])
                .valign(gtk::Align::Center)
                .tooltip_text(tip(&tr!("Remove"), "Delete"))
                .build();
            let remove = Rc::clone(remove);
            button.connect_clicked(move |_| remove());
            strip.append(&button);
        }
        lines.append(&strip);
        self.revealer.set_child(Some(&lines));
        let text = content.and_then(|content| {
            let text =
                if content.has_css_class("illustrated") { content.last_child() } else { Some(content) };
            text?.first_child().and_downcast()
        });
        Detail { text, actions: strip }
    }

    /// Move the focus from the search field to the first button.
    pub fn focus(&self) -> bool {
        self.detail.get().is_some_and(|detail| detail.actions.child_focus(gtk::DirectionType::TabForward))
    }

    fn buttons(&self) -> Vec<gtk::Widget> {
        let strip = self.detail.get().map(|detail| &detail.actions);
        let mut buttons: Vec<_> = strip.into_iter().flat_map(super::children).collect();
        if !buttons.is_empty() {
            let choices = super::children(&buttons.remove(0));
            buttons.splice(0..0, choices);
        }
        buttons
    }

    /// Which button has the focus.
    pub fn focused(&self) -> Option<usize> {
        self.buttons().iter().position(WidgetExt::has_focus)
    }

    /// Returns whether the button is there already.
    pub fn focus_button(&self, index: usize) -> bool {
        self.buttons().get(index).is_some_and(|button| button.is_mapped() && button.grab_focus())
    }

    /// The position in a text that is too long to show at once.
    pub fn overflow(&self) -> Option<gtk::Adjustment> {
        let text = self.detail.get()?.text.as_ref()?.vadjustment();
        (text.upper() > text.page_size()).then_some(text)
    }
}

mod lines {
    use super::{LINE, LINES};
    use gtk::{glib, prelude::*, subclass::prelude::*};

    #[derive(Default)]
    pub struct Lines;

    #[glib::object_subclass]
    impl ObjectSubclass for Lines {
        const NAME: &'static str = "AtowmLines";
        type Type = super::Lines;
        type ParentType = gtk::LayoutManager;
    }

    impl ObjectImpl for Lines {}

    impl LayoutManagerImpl for Lines {
        fn request_mode(&self, _: &gtk::Widget) -> gtk::SizeRequestMode {
            gtk::SizeRequestMode::HeightForWidth
        }

        fn measure(
            &self,
            widget: &gtk::Widget,
            orientation: gtk::Orientation,
            size: i32,
        ) -> (i32, i32, i32, i32) {
            let Some(scroll) = widget.first_child().and_downcast::<gtk::ScrolledWindow>() else {
                return (0, 0, -1, -1);
            };
            if orientation == gtk::Orientation::Horizontal {
                return scroll.measure(orientation, size);
            }
            let height = scroll.child().map_or(0, |content| content.measure(orientation, size).1);
            // Without a width, a parent asks for the least that any width can need.
            let lines = if size < 0 { 1 } else { LINES };
            let height = height.min(lines * LINE);
            (height, height, -1, -1)
        }

        fn allocate(&self, widget: &gtk::Widget, width: i32, height: i32, baseline: i32) {
            if let Some(scroll) = widget.first_child() {
                scroll.allocate(width, height, baseline, None);
            }
        }
    }
}

glib::wrapper! {
    /// Makes a scrolled window as high as its content, up to a few lines. GTK's own does not ask how
    /// high wrapped text is at its width.
    pub struct Lines(ObjectSubclass<lines::Lines>) @extends gtk::LayoutManager;
}

/// A line of buttons for what to do with something. `main` has the accent.
pub fn actions(main: Option<(&str, &Run)>, others: &[(String, Run)]) -> gtk::Box {
    let strip = gtk::Box::builder().css_classes(["unfolded-actions"]).build();
    let actions = gtk::Box::builder().css_classes(["choices"]).hexpand(true).build();
    let button = |text: &str, run: &Run| {
        // A line of long names shrinks in place.
        let name = gtk::Label::builder()
            .label(text)
            .ellipsize(pango::EllipsizeMode::End)
            .max_width_chars(32)
            .build();
        let button = gtk::Button::builder().child(&name).css_classes(["text-button", "flat"]).build();
        let run = Rc::clone(run);
        button.connect_clicked(move |_| run());
        actions.append(&button);
        button
    };
    if let Some((text, run)) = main {
        button(text, run).add_css_class("main");
    }
    for (text, run) in others {
        button(text, run);
    }
    strip.append(&actions);
    strip
}

/// Pango gives an empty line its own height.
fn even(text: &str) -> String {
    let lines: Vec<_> = text.lines().map(|line| if line.is_empty() { " " } else { line }).collect();
    lines.join("\n")
}

/// A few lines of text that scroll if there are more.
pub fn text(text: &str) -> gtk::Widget {
    let end = text.char_indices().nth(LONGEST_TEXT).map(|(at, _)| at);
    let shown = end.map_or_else(|| text.to_owned(), |end| format!("{}…", &text[..end]));
    few_lines(&paragraph(&even(&shown), &["message"]))
}

/// The same for Pango markup, in which a link opens in the browser.
pub fn marked_up(shell: &Shell, markup: &str) -> gtk::Widget {
    let body = paragraph("", &["message"]);
    body.set_markup(&even(markup));
    let shell = shell.clone();
    body.connect_activate_link(move |_, address| {
        shell.send(Msg::Browse(address.to_owned()));
        glib::Propagation::Stop
    });
    few_lines(&body)
}

/// A picture with what belongs to it on its right.
pub fn illustrated(picture: &gtk::Image, text: Option<gtk::Widget>) -> gtk::Widget {
    let row = gtk::Box::builder().css_classes(["content", "illustrated"]).build();
    row.append(picture);
    if let Some(text) = text {
        row.append(&text);
    }
    row.upcast()
}

fn few_lines(body: &gtk::Label) -> gtk::Widget {
    body.set_valign(gtk::Align::Start);
    let scroll = gtk::ScrolledWindow::builder()
        .hscrollbar_policy(gtk::PolicyType::Never)
        .focusable(false)
        .child(body)
        .build();
    let holder = gtk::Box::builder().css_classes(["content"]).hexpand(true).build();
    holder.append(&scroll);
    holder.set_layout_manager(Some(glib::Object::new::<Lines>()));
    holder.upcast()
}

/// A picture, no taller than a few lines. Decoding a large one takes a while, so its space is there first.
pub fn picture(data: &glib::Bytes, size: (u32, u32)) -> gtk::Widget {
    let picture =
        gtk::Picture::builder().content_fit(gtk::ContentFit::ScaleDown).halign(gtk::Align::Start).build();
    let height = PICTURE.min(size.1 as i32);
    let clamp = adw::Clamp::builder()
        .orientation(gtk::Orientation::Vertical)
        .maximum_size(height)
        .tightening_threshold(height)
        .height_request(height)
        .css_classes(["content", "picture"])
        .child(&picture)
        .build();
    let (data, picture) = (data.clone(), picture.downgrade());
    glib::spawn_future_local(async move {
        let texture = gio::spawn_blocking(move || gdk::Texture::from_bytes(&data)).await;
        if let (Ok(Ok(texture)), Some(picture)) = (texture, picture.upgrade()) {
            picture.set_paintable(Some(&texture));
        }
    });
    clamp.upcast()
}
