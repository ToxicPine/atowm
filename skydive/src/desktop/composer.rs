//! Focused command editor with bounded, wrapping content.
use super::*;
use crate::backend::{
    display::{Compositor, current_compositor},
    x11::editor::Anchor,
};
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};

const WIDTH: i32 = 380;
const MAX_HEIGHT: i32 = 240;

fn edges(corner: CommandCorner) -> [Edge; 2] {
    use CommandCorner::*;
    match corner {
        BottomRight => [Edge::Bottom, Edge::Right],
        BottomLeft => [Edge::Bottom, Edge::Left],
        TopRight => [Edge::Top, Edge::Right],
        TopLeft => [Edge::Top, Edge::Left],
    }
}

fn place(window: &gtk::ApplicationWindow, corner: CommandCorner) {
    // With no explicit output Sway maps each new surface on the focused
    // workspace. Zone zero respects the rail and bar without reserving space.
    let anchors = edges(corner);
    for edge in [Edge::Left, Edge::Right, Edge::Top, Edge::Bottom] {
        window.set_anchor(edge, anchors.contains(&edge));
    }
}

pub(super) struct Composer {
    anchor: Option<Anchor>,
    session: Option<u64>,
    unsent: Option<(String, String)>,
}
pub(super) enum Edit {
    Show(u64, CommandCorner),
    Submit,
    Sent(u64),
    Ended(u64),
    Copy(String),
    CopyMissed(String),
    Hide,
    Reset,
}

private_messages!(Edit);

impl Component for Composer {
    type CommandOutput = ();
    type Init = ();
    type Input = Edit;
    type Output = (u64, Result<Submission>);
    type Root = gtk::ApplicationWindow;
    type Widgets = gtk::TextView;
    fn init_root() -> Self::Root {
        let window = window(tr("Waterfall Command"));
        let sway = current_compositor() == Compositor::Sway;
        if sway && gtk4_layer_shell::is_supported() {
            window.init_layer_shell();
            window.set_namespace(Some("waterfall-command"));
            window.set_layer(Layer::Overlay);
            window.set_keyboard_mode(KeyboardMode::Exclusive);
            window.set_exclusive_zone(0);
            for edge in [Edge::Left, Edge::Right, Edge::Top, Edge::Bottom] {
                LayerShell::set_margin(&window, edge, 16);
            }
            place(&window, CommandCorner::default());
        } else if sway {
            tracing::warn!("Layer shell unavailable, using compositor placement for the editor");
        }
        window
    }
    fn init(_: (), window: Self::Root, sender: ComponentSender<Self>) -> ComponentParts<Self> {
        let field = text_view();
        field.set_size_request(WIDTH, -1);
        field.update_property(&[gtk::accessible::Property::Label(tr("Command for Skydive"))]);
        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture);
        keys.connect_key_pressed(move |_, key, _, mods| {
            if !submits(key, mods) {
                return glib::Propagation::Proceed;
            }
            sender.input(Edit::Submit);
            glib::Propagation::Stop
        });
        field.add_controller(keys);
        window.add_css_class("command");
        // The frame keeps its padding even when the text scrolls.
        let (top, bottom) = (field.top_margin(), field.bottom_margin());
        field.set_top_margin(0);
        field.set_bottom_margin(0);
        let maximum = MAX_HEIGHT - top - bottom;
        let minimum = field
            .create_pango_layout(Some("Ag"))
            .pixel_size()
            .1
            .min(maximum);
        let viewport = scroll(&field, minimum);
        viewport.set_margin_top(top);
        viewport.set_margin_bottom(bottom);
        viewport.set_max_content_height(maximum);
        viewport.set_vscrollbar_policy(gtk::PolicyType::External);
        // Use TextView's actual line breaks. A separate Pango layout can wrap
        // at different words and leave the first line scrolled out of view.
        let weak = field.downgrade();
        let scroller = viewport.downgrade();
        field.buffer().connect_changed(move |buffer| {
            let (Some(field), Some(view)) = (weak.upgrade(), scroller.upgrade()) else {
                return;
            };
            let last = field.iter_location(&buffer.end_iter());
            let height = last.y() + last.height();
            view.set_min_content_height(height.clamp(minimum, maximum));
            view.set_vscrollbar_policy(if height > maximum {
                gtk::PolicyType::Automatic
            } else {
                gtk::PolicyType::External
            });
        });
        window.set_child(Some(&viewport));
        ComponentParts {
            model: Self {
                anchor: None,
                session: None,
                unsent: None,
            },
            widgets: field,
        }
    }
    fn update_with_view(
        &mut self,
        field: &mut Self::Widgets,
        msg: Edit,
        sender: ComponentSender<Self>,
        window: &Self::Root,
    ) {
        match msg {
            Edit::Show(id, corner) => {
                self.session = Some(id);
                if window.is_layer_window() {
                    // Remap even an open draft if focus moved to another output.
                    window.set_visible(false);
                    place(window, corner);
                }
                window.present();
                field.grab_focus();
                self.anchor = window.surface().and_then(|surface| {
                    Anchor::attach(surface, corner).unwrap_or_else(|error| {
                        tracing::warn!(io_kind = ?crate::failure::io_kind(&error), causes = error.chain().count(), "Using window manager placement for the editor");
                        None
                    })
                });
            }
            Edit::Submit => {
                if let Some(id) = self.session {
                    let text = contents(field);
                    if !text.trim().is_empty() {
                        let _ = sender.output((id, Submission::text(&text)));
                    }
                }
            }
            Edit::CopyMissed(id) => {
                if self.unsent.as_ref().is_some_and(|(key, _)| *key == id) {
                    notifications::unsent_prompt(&id);
                }
            }
            Edit::Copy(id) => {
                if let Some((_, text)) = self.unsent.take_if(|(key, _)| *key == id) {
                    field.clipboard().set_text(&text);
                    relm4::main_application().withdraw_notification("unsent");
                }
            }
            Edit::Sent(id) | Edit::Ended(id) if self.session != Some(id) => {}
            Edit::Hide | Edit::Reset | Edit::Sent(_) | Edit::Ended(_) => {
                self.anchor = None;
                window.set_visible(false);
                if matches!(msg, Edit::Hide) {
                    return;
                }
                if matches!(msg, Edit::Reset) {
                    self.unsent = None;
                    relm4::main_application().withdraw_notification("unsent");
                } else if matches!(msg, Edit::Ended(_)) {
                    let text = contents(field);
                    if !text.trim().is_empty() {
                        let key = uuid::Uuid::new_v4().to_string();
                        notifications::unsent_prompt(&key);
                        self.unsent = Some((key, text));
                    }
                }
                self.session = None;
                field.buffer().set_text("");
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn prompt_anchors_follow_the_configured_corner() {
        use CommandCorner::*;
        assert_eq!(edges(CommandCorner::default()), [Edge::Bottom, Edge::Right]);
        assert_eq!(edges(BottomLeft), [Edge::Bottom, Edge::Left]);
        assert_eq!(edges(TopRight), [Edge::Top, Edge::Right]);
        assert_eq!(edges(TopLeft), [Edge::Top, Edge::Left]);
    }
}
