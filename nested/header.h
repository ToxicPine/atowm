// Included by the nested build of libdecor's Cairo plugin. The plugin owns
// the subsurfaces, button hit testing and all native window operations.
static bool is_button(const struct border_component *part) {
	return part && (part->type == BUTTON_MIN || part->type == BUTTON_MAX ||
		part->type == BUTTON_CLOSE);
}

static void draw_header(struct libdecor_frame_cairo *frame, cairo_t *cr,
		int width, bool active) {
	struct libdecor_plugin_cairo *plugin = frame->plugin_cairo;
	cairo_set_rgba32(cr, active ? &COL_TITLE : &COL_TITLE_INACT);
	cairo_paint(cr);

	// Match Sway's enamel face, light upper padding and dark lower sill.
	cairo_set_source_rgba(cr, $rgb_enamelLight, active ? .18 : .06);
	cairo_rectangle(cr, 0, 1, width, 4);
	cairo_fill(cr);
	cairo_set_source_rgba(cr, $rgb_shadow, .18);
	cairo_rectangle(cr, 0, TITLE_HEIGHT - 5, width, 4);
	cairo_fill(cr);
	cairo_set_source_rgb(cr, $rgb_shadow);
	cairo_rectangle(cr, 0, TITLE_HEIGHT - 1, width, 1);
	cairo_fill(cr);
	cairo_set_source_rgba(cr, $rgb_enamelLight, active ? 1 : .4);
	cairo_rectangle(cr, 0, 0, width, 1);
	cairo_fill(cr);

	// Leave the native button strip clear even on very narrow windows.
	cairo_save(cr);
	cairo_rectangle(cr, 0, 1, width > 3 * BUTTON_WIDTH ? width - 3 * BUTTON_WIDTH : 0,
		TITLE_HEIGHT - 2);
	cairo_clip(cr);
	if (active) {
		cairo_set_source_rgb(cr, $rgb_glassLight);
		cairo_rectangle(cr, 0, 6, 3, TITLE_HEIGHT - 12);
		cairo_fill(cr);
	}

	// Reuse the wordmark layout while following changes to the host scale.
	if (!plugin->title) {
		plugin->title = pango_cairo_create_layout(cr);
		pango_layout_set_font_description(plugin->title, plugin->font);
		pango_layout_set_text(plugin->title, "ATOWM", -1);
	} else {
		pango_cairo_update_layout(cr, plugin->title);
	}
	PangoRectangle ink;
	pango_layout_get_pixel_extents(plugin->title, &ink, NULL);
	cairo_move_to(cr, 13 - ink.x, (TITLE_HEIGHT - ink.height) / 2 - ink.y);
	cairo_set_rgba32(cr, active ? &COL_SYM : &COL_SYM_INACT);
	pango_cairo_show_layout(cr, plugin->title);
	cairo_restore(cr);
}
