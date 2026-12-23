/* Input event names from libevdev's generated tables. */
#include <linux/input.h>
#include <stddef.h>
#include <string.h>
#include "event-names.h"
#include "libevdev/libevdev.h"

#define COUNT(array) (sizeof(array) / sizeof(*(array)))

const char *libevdev_event_type_get_name(unsigned int type) {
	return type < COUNT(ev_map) ? ev_map[type] : NULL;
}

const char *libevdev_event_code_get_name(unsigned int type, unsigned int code) {
	if (type >= COUNT(ev_max) || ev_max[type] < 0 || code > (unsigned)ev_max[type]) return NULL;
	return event_type_map[type][code];
}

int libevdev_event_code_from_name(unsigned int type, const char *name) {
	/* BTN_ and KEY_ names share the EV_KEY table. */
	if (type >= COUNT(ev_max)) return -1;
	for (int code = 0; code <= ev_max[type]; code++) {
		const char *known = event_type_map[type] ? event_type_map[type][code] : NULL;
		if (known && !strcmp(known, name)) return code;
	}
	for (size_t i = 0; i < COUNT(code_names); i++)
		if (!strcmp(code_names[i].name, name)) return code_names[i].value;
	return -1;
}
