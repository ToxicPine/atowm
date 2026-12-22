// Name the workspace a window came from at the end of its title, whenever it
// is shown in another one. The shell says once where a window belongs and what
// the tag should read. Sway lays out every title after a move, so it decides
// then whether to show the tag, and sizes it with the title.
#include <glib.h>
#include <stdlib.h>
#include <string.h>
#include <wlr/types/wlr_scene.h>
#include "sway/commands.h"
#include "sway/config.h"
#include "sway/origin.h"
#include "sway/sway_text_node.h"
#include "sway/tree/container.h"
#include "sway/tree/root.h"
#include "sway/tree/workspace.h"
#include "util.h"

// Logical pixels. The tag always keeps to MAX, and takes at most SHARE percent
// of the bar once it has to compete with KEEP pixels of the title.
enum { EDGE = 1, LEAD = 7, GAP = 5, TRAIL = 8, MAX_WIDTH = 240, SHARE = 40, KEEP = 72, LEGIBLE = 44 };

enum { UPPER, LOWER, BEFORE, BETWEEN, AFTER, FACES };

// The order of atowm_origin_colors in the config.
enum { OPEN_FOCUSED, OPEN, CLOSED_FOCUSED, CLOSED, TONES };
static const char *const names[TONES] = {"open_focused", "open", "closed_focused", "closed"};

struct atowm_origin {
	bool open;  // Its workspace still exists. An arrow then leads to it.
	bool focused;
	char *home, *label;
	int width, label_width;  // As shown now. Either can be 0.
	struct wlr_scene_tree *tree;  // Drawn only while the window is away.
	struct wlr_scene_rect *edge, *faces[FACES];
	struct sway_text_node *arrow, *text;
};

static void set_color(struct wlr_scene_rect *rect, const float color[4], float alpha) {
	alpha *= color[3];
	wlr_scene_rect_set_color(rect, (float[]){
		color[0] * alpha, color[1] * alpha, color[2] * alpha, alpha});
}

static void set_box(struct wlr_scene_rect *rect, int x, int y, int width, int height) {
	wlr_scene_node_set_position(&rect->node, x, y);
	wlr_scene_rect_set_size(rect, MAX(0, width), MAX(0, height));
}

static void set_text(struct sway_text_node *text, int x, int y, int width) {
	wlr_scene_node_set_enabled(text->node, width > 0);
	if (width > 0) {
		sway_text_node_set_max_width(text, width);
		wlr_scene_node_set_position(text->node, x, y);
	}
}

static bool away(struct sway_container *con) {
	struct sway_workspace *ws = con->pending.workspace;
	return !ws || strcmp(ws->name, con->atowm_origin->home);
}

static bool build(struct sway_container *con, struct atowm_origin *origin) {
	static const float clear[4] = {0};
	origin->tree = wlr_scene_tree_create(con->title_bar.tree);
	if (!origin->tree) {
		return false;
	}
	bool built = (origin->edge = wlr_scene_rect_create(origin->tree, 0, 0, clear));
	for (int i = 0; i < FACES; i++) {
		built &= !!(origin->faces[i] = wlr_scene_rect_create(origin->tree, 0, 0, clear));
	}
	origin->arrow = sway_text_node_create(origin->tree, "↳", (float *)clear, false);
	origin->text = sway_text_node_create(origin->tree, origin->label, (float *)clear, false);
	if (!built || !origin->arrow || !origin->text) {
		wlr_scene_node_destroy(&origin->tree->node);
		origin->tree = NULL;
		return false;
	}
	atowm_origin_paint(con, origin->focused);
	return true;
}

int atowm_origin_fit(struct sway_container *con) {
	struct atowm_origin *origin = con->atowm_origin;
	if (!origin) {
		return 0;
	}
	origin->width = origin->label_width = 0;
	if (!away(con)) {
		atowm_origin_erase(con);
		return 0;
	}
	if (!origin->tree && !build(con, origin)) {
		return 0;
	}
	int title = con->title_bar.title_text ? con->title_bar.title_text->width : 0;
	if (con->title_bar.marks_text) {
		title += con->title_bar.marks_text->width;
	}
	int arrow = origin->open ? origin->arrow->width : 0;
	int frame = EDGE + LEAD + TRAIL + (origin->open ? arrow + GAP : 0);
	int room = con->title_width - 2 * config->titlebar_h_padding - config->titlebar_border_thickness;
	int spare = room - title - frame;
	int share = MIN(con->title_width * SHARE / 100, room - MIN(title, KEEP)) - frame;
	int natural = origin->text->width;
	int label = MIN(MIN(natural, MAX_WIDTH - frame), MAX(spare, share));
	origin->label_width = label >= natural || label >= LEGIBLE ? label : 0;
	if (origin->label_width) {
		origin->width = frame + label;
	} else {
		// A lone arrow still says that the window is a visitor.
		origin->width = origin->open ? EDGE + LEAD + arrow + LEAD : 0;
	}
	if (origin->width > room) {
		origin->width = 0;
	}
	wlr_scene_node_set_enabled(&origin->tree->node, origin->width > 0);
	return origin->width;
}

void atowm_origin_place(struct sway_container *con, int x, int top, int bottom) {
	struct atowm_origin *origin = con->atowm_origin;
	wlr_scene_node_set_position(&origin->tree->node, x, 0);
	set_box(origin->edge, 0, top, EDGE, bottom - top);
	// The same three bands as the title. The rectangles go around the text
	// rather than under it, which keeps a translucent window even.
	int row = (container_titlebar_height() - config->font_height) / 2;
	int end = row + config->font_height, face = origin->width - EDGE;
	set_box(origin->faces[UPPER], EDGE, top, face, row - top);
	set_box(origin->faces[LOWER], EDGE, end, face, bottom - end);
	int arrow = origin->open ? origin->arrow->width : 0, cursor = EDGE + LEAD;
	set_box(origin->faces[BEFORE], EDGE, row, LEAD, config->font_height);
	set_text(origin->arrow, cursor, row, arrow);
	cursor += arrow;
	int gap = arrow && origin->label_width ? GAP : 0;
	set_box(origin->faces[BETWEEN], cursor, row, gap, config->font_height);
	set_text(origin->text, cursor + gap, row, origin->label_width);
	cursor += gap + origin->label_width;
	set_box(origin->faces[AFTER], cursor, row, origin->width - cursor, config->font_height);
}

void atowm_origin_paint(struct sway_container *con, bool focused) {
	struct atowm_origin *origin = con->atowm_origin;
	if (!origin) {
		return;
	}
	origin->focused = focused;
	if (!origin->tree) {
		return;
	}
	struct border_colors *tone = &config->atowm_origin_colors[
		origin->open ? (focused ? OPEN_FOCUSED : OPEN) : (focused ? CLOSED_FOCUSED : CLOSED)];
	set_color(origin->edge, tone->border, con->alpha);
	for (int i = 0; i < FACES; i++) {
		float face[4];
		memcpy(face, tone->background, sizeof(face));
		for (int c = 0; c < 3; c++) {
			if (i == UPPER) {
				face[c] += (tone->border[c] - face[c]) * 0.18f;
			} else if (i == LOWER) {
				face[c] *= 0.85f;
			}
		}
		set_color(origin->faces[i], face, con->alpha);
	}
	struct sway_text_node *texts[] = {origin->arrow, origin->text};
	for (int i = 0; i < 2; i++) {
		sway_text_node_set_color(texts[i], tone->text);
		sway_text_node_set_background(texts[i], tone->background);
	}
}

void atowm_origin_erase(struct sway_container *con) {
	struct atowm_origin *origin = con->atowm_origin;
	if (origin && origin->tree) {
		wlr_scene_node_destroy(&origin->tree->node);
		origin->tree = NULL;
	}
}

void atowm_origin_destroy(struct sway_container *con) {
	struct atowm_origin *origin = con->atowm_origin;
	if (origin) {
		atowm_origin_erase(con);
		g_free(origin->home);
		g_free(origin->label);
		g_free(origin);
		con->atowm_origin = NULL;
	}
}

// Another window, panel or notification can cover part of a title.
static bool uncovered(struct atowm_origin *origin, double x, double y) {
	struct wlr_scene_node *node =
		wlr_scene_node_at(&root->layer_tree->node, x, y, &(double){0}, &(double){0});
	while (node && node != &origin->tree->node) {
		node = node->parent ? &node->parent->node : NULL;
	}
	return node;
}

json_object *atowm_origin_describe(struct sway_container *con) {
	struct atowm_origin *origin = con->atowm_origin;
	if (!origin || !away(con)) {
		return NULL;
	}
	int x = 0, y = 0, height = container_titlebar_height();
	bool visible = origin->tree && wlr_scene_node_coords(&origin->tree->node, &x, &y) && origin->width &&
		uncovered(origin, x + 1, y + height / 2.0) &&
		uncovered(origin, x + origin->width - 1, y + height / 2.0);
	json_object *rect = json_object_new_object();
	json_object_object_add(rect, "x", json_object_new_int(x));
	json_object_object_add(rect, "y", json_object_new_int(y));
	json_object_object_add(rect, "width", json_object_new_int(origin->width));
	json_object_object_add(rect, "height", json_object_new_int(height));
	json_object *result = json_object_new_object();
	json_object_object_add(result, "open", json_object_new_boolean(origin->open));
	json_object_object_add(result, "label", json_object_new_string(origin->label));
	json_object_object_add(result, "named", json_object_new_boolean(origin->label_width > 0));
	json_object_object_add(result, "visible", json_object_new_boolean(visible));
	json_object_object_add(result, "rect", rect);
	return result;
}

static struct cmd_results *set_colors(char **argv) {
	for (int i = 0; i < TONES; i++) {
		if (strcmp(argv[0], names[i])) {
			continue;
		}
		struct border_colors *tone = &config->atowm_origin_colors[i];
		float *parts[] = {tone->border, tone->background, tone->text};
		for (int c = 0; c < 3; c++) {
			uint32_t color;
			if (!parse_color(argv[c + 1], &color)) {
				return cmd_results_new(CMD_INVALID, "Invalid color %s", argv[c + 1]);
			}
			color_to_rgba(parts[c], color);
		}
		return cmd_results_new(CMD_SUCCESS, NULL);
	}
	return cmd_results_new(CMD_INVALID, "Unknown tag color %s", argv[0]);
}

struct cmd_results *cmd_atowm_origin(int argc, char **argv) {
	if (argc == 5 && !strcmp(argv[0], "color")) {
		return set_colors(argv + 1);
	}
	bool open = argc == 3 && !strcmp(argv[0], "open");
	if (!open && (argc != 3 || strcmp(argv[0], "closed"))) {
		return cmd_results_new(CMD_INVALID,
			"Expected atowm_origin open|closed WORKSPACE LABEL|color ROLE EDGE FACE TEXT");
	}
	struct sway_container *con = config->handler_context.container;
	if (!config->handler_context.node_overridden || !con || !con->view) {
		return cmd_results_new(CMD_FAILURE, "Need a mapped window");
	}
	// Percent-encoding keeps a title out of Sway's own syntax.
	char *label = g_uri_unescape_string(argv[2], NULL);
	if (!label || !*label || !g_utf8_validate(label, -1, NULL)) {
		g_free(label);
		return cmd_results_new(CMD_INVALID, "Expected a percent-encoded label");
	}
	atowm_origin_destroy(con);
	con->atowm_origin = g_new0(struct atowm_origin, 1);
	con->atowm_origin->open = open;
	con->atowm_origin->home = g_strdup(argv[1]);
	con->atowm_origin->label = label;
	container_update(con);
	container_arrange_title_bar(con);
	return cmd_results_new(CMD_SUCCESS, NULL);
}
