//! A box with a background from the theme's painter.

use gtk::{glib, prelude::*, subclass::prelude::*};
use std::cell::RefCell;

type Paint = Box<dyn Fn(&Painted, &gtk::Snapshot)>;

mod imp {
    use super::*;

    #[derive(Default)]
    pub struct Painted {
        pub(super) paint: RefCell<Option<Paint>>,
    }

    #[glib::object_subclass]
    impl ObjectSubclass for Painted {
        const NAME: &'static str = "AtowmPainted";
        type Type = super::Painted;
        type ParentType = gtk::Box;

        fn class_init(class: &mut Self::Class) {
            class.set_css_name("box");
        }
    }

    impl ObjectImpl for Painted {}
    impl BoxImpl for Painted {}
    impl WidgetImpl for Painted {
        fn snapshot(&self, snapshot: &gtk::Snapshot) {
            if let Some(paint) = &*self.paint.borrow() {
                // Fill the padding too, like a CSS background.
                let (x, y) = self.obj().origin();
                snapshot.save();
                snapshot.translate(&gtk::graphene::Point::new(x, y));
                paint(&self.obj(), snapshot);
                snapshot.restore();
            }
            self.parent_snapshot(snapshot);
        }
    }
}

glib::wrapper! {
    pub struct Painted(ObjectSubclass<imp::Painted>)
        @extends gtk::Box, gtk::Widget,
        @implements gtk::Accessible, gtk::Buildable, gtk::ConstraintTarget, gtk::Orientable;
}

impl Painted {
    pub fn new(orientation: gtk::Orientation) -> Self {
        glib::Object::builder().property("orientation", orientation).build()
    }

    pub fn paint(&self, paint: impl Fn(&Self, &gtk::Snapshot) + 'static) {
        *self.imp().paint.borrow_mut() = Some(Box::new(paint));
        self.queue_draw();
    }

    fn bounds(&self) -> gtk::graphene::Rect {
        self.compute_bounds(self).unwrap_or_else(gtk::graphene::Rect::zero)
    }

    /// The painted area's corner, relative to the content.
    pub fn origin(&self) -> (f32, f32) {
        let bounds = self.bounds();
        (bounds.x(), bounds.y())
    }

    pub fn size(&self) -> (f32, f32) {
        let bounds = self.bounds();
        (bounds.width(), bounds.height())
    }
}
