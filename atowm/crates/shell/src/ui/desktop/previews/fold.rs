//! Shows as much of its child as it has space for, from the top.

use gtk::{glib, prelude::*, subclass::prelude::*};

mod imp {
    use super::*;
    use std::cell::Cell;

    #[derive(Default)]
    pub struct Fold {
        pub height: Cell<Option<i32>>,
    }

    #[glib::object_subclass]
    impl ObjectSubclass for Fold {
        const NAME: &'static str = "AtowmFold";
        type Type = super::Fold;
        type ParentType = gtk::LayoutManager;
    }

    impl ObjectImpl for Fold {}

    impl LayoutManagerImpl for Fold {
        fn request_mode(&self, _: &gtk::Widget) -> gtk::SizeRequestMode {
            gtk::SizeRequestMode::HeightForWidth
        }

        fn measure(
            &self,
            widget: &gtk::Widget,
            orientation: gtk::Orientation,
            size: i32,
        ) -> (i32, i32, i32, i32) {
            if let Some(height) = self.height.get().filter(|_| orientation == gtk::Orientation::Vertical) {
                return (height, height, -1, -1);
            }
            let (least, natural, _, _) =
                widget.first_child().map_or((0, 0, -1, -1), |child| child.measure(orientation, size));
            (least, natural, -1, -1)
        }

        fn allocate(&self, widget: &gtk::Widget, width: i32, height: i32, _: i32) {
            if let Some(child) = widget.first_child() {
                let least = child.measure(gtk::Orientation::Vertical, width).0;
                child.allocate(width, height.max(least), -1, None);
            }
        }
    }
}

glib::wrapper! {
    pub struct Fold(ObjectSubclass<imp::Fold>) @extends gtk::LayoutManager;
}

impl Fold {
    /// Take the place of the widget's own layout.
    pub fn of(widget: &gtk::Box) -> Self {
        let fold: Self = glib::Object::new();
        widget.set_overflow(gtk::Overflow::Hidden);
        widget.set_layout_manager(Some(fold.clone()));
        fold
    }

    /// Without a height, it is as high as its child.
    pub fn set_height(&self, height: Option<i32>) {
        if self.imp().height.replace(height) != height {
            self.layout_changed();
        }
    }
}
