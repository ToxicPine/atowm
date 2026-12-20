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

	// Keep the same horizon at every window width and fade out before the controls.
	int edge = width - 3 * BUTTON_WIDTH;
	if (cairo_surface_status(plugin->art) == CAIRO_STATUS_SUCCESS) {
		double scale = 388.0 / cairo_image_surface_get_width(plugin->art);
		cairo_save(cr);
		cairo_translate(cr, edge - 388, (TITLE_HEIGHT -
			scale * cairo_image_surface_get_height(plugin->art)) * .58);
		cairo_scale(cr, scale, scale);
		cairo_set_source_surface(cr, plugin->art, 0, 0);
		cairo_pattern_t *mask = cairo_pattern_create_linear(0, 0,
			cairo_image_surface_get_width(plugin->art), 0);
		cairo_pattern_add_color_stop_rgba(mask, .25, 0, 0, 0, 0);
		cairo_pattern_add_color_stop_rgba(mask, .75, 0, 0, 0, active ? .85 : .28);
		cairo_pattern_add_color_stop_rgba(mask, 1, 0, 0, 0, 0);
		cairo_mask(cr, mask);
		cairo_pattern_destroy(mask);
		cairo_restore(cr);
	}

	cairo_pattern_t *shade = cairo_pattern_create_linear(0, 0, 0, TITLE_HEIGHT);
	cairo_pattern_add_color_stop_rgba(shade, 0, $rgb_primaryBright, active ? .18 : .05);
	cairo_pattern_add_color_stop_rgba(shade, .48, $rgb_primaryShadow, .08);
	cairo_pattern_add_color_stop_rgba(shade, .5, $rgb_primaryShadow, .24);
	cairo_pattern_add_color_stop_rgba(shade, 1, $rgb_shadow, .47);
	cairo_set_source(cr, shade);
	cairo_paint(cr);
	cairo_pattern_destroy(shade);
	cairo_set_source_rgba(cr, $rgb_shadow, .18);
	for (int y = 2; y < TITLE_HEIGHT; y += 3) {
		cairo_rectangle(cr, 0, y, width, 1);
	}
	cairo_fill(cr);
	cairo_set_source_rgba(cr, $rgb_primaryHighlight, active ? .62 : .25);
	cairo_rectangle(cr, 0, 0, width, 1);
	cairo_fill(cr);
	cairo_set_source_rgba(cr, $rgb_shadow, .85);
	cairo_rectangle(cr, 0, TITLE_HEIGHT - 1, width, 1);
	cairo_fill(cr);

	cairo_set_source_rgba(cr, $rgb_accentHighlight, active ? 1 : .6);
	cairo_set_line_width(cr, 1.6);
	for (int x = 13; x <= 17; x += 4) {
		cairo_move_to(cr, x, TITLE_HEIGHT / 2 - 4);
		cairo_rel_line_to(cr, 4, 4);
		cairo_rel_line_to(cr, -4, 4);
	}
	cairo_stroke(cr);

	PangoLayout *title = pango_cairo_create_layout(cr);
	pango_layout_set_font_description(title, plugin->font);
	pango_layout_set_text(title, "ATOWM", -1);
	PangoRectangle ink;
	pango_layout_get_pixel_extents(title, &ink, NULL);
	cairo_move_to(cr, 30 - ink.x, (TITLE_HEIGHT - ink.height) / 2 - ink.y);
	cairo_set_rgba32(cr, active ? &COL_SYM : &COL_SYM_INACT);
	pango_cairo_show_layout(cr, title);
	g_object_unref(title);
}
