// One Wayland connection per recorder. Keep one reusable SHM buffer and at
// most one outstanding copy per visible toplevel. Idle sources can leave a
// request pending indefinitely without delaying another window's next sample.
// wlroots completes a request with damage from before or after it. Hyprland
// completes one with the monitor's next repaint, and forces that repaint if
// nothing was captured for half a second. There, leave a request waiting
// after each image ("watch"). Only once it completes, open a new session
// for a forced and therefore current image.
#define _GNU_SOURCE
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <errno.h>
#include <time.h>
#include <poll.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <wayland-client.h>
#include "ext-foreign-toplevel-list.h"
#include "ext-image-capture-source.h"
#include "ext-image-copy-capture.h"

typedef struct ext_foreign_toplevel_handle_v1 Handle;
typedef struct ext_image_copy_capture_session_v1 Session;
typedef struct ext_image_copy_capture_frame_v1 Frame;
static struct wl_display *display;
static struct wl_shm *shm;
static struct ext_image_copy_capture_manager_v1 *manager;
static struct ext_foreign_toplevel_image_capture_source_manager_v1 *sources;

struct window {
    struct window *next;
    Handle *handle;
    char *id;
    Session *session;
    Frame *frame;
    struct wl_buffer *buffer;
    unsigned char *data;
    int w, h, format, new_w, new_h, new_format;
    int logical_w, logical_h;
    bool ready, stopped, resize, delivered, requested;
    bool renewed;  // A new session for the same buffer.
    int64_t asked;
    int64_t resume_at;  // Hold the last delivered image until the replacement is ready.
};
static struct window *windows;

static void release_buffer(struct window *win) {
    if (win->frame) ext_image_copy_capture_frame_v1_destroy(win->frame);
    if (win->buffer) wl_buffer_destroy(win->buffer);
    if (win->data) munmap(win->data, win->w * win->h * 4);
    win->frame = NULL;
    win->buffer = NULL;
    win->data = NULL;
    win->delivered = win->ready = false;
}

static void deactivate(struct window *win) {
    release_buffer(win);
    if (win->session) ext_image_copy_capture_session_v1_destroy(win->session);
    win->session = NULL;
    win->resize = win->stopped = win->renewed = false;
    win->resume_at = 0;
    win->new_format = -1;
}

static void closed(void *data, Handle *handle) {
    struct window *win = data;
    struct window **link = &windows;
    while (*link != win) link = &(*link)->next;
    *link = win->next;
    deactivate(win);
    ext_foreign_toplevel_handle_v1_destroy(handle);
    free(win->id);
    free(win);
}

static void identifier(void *data, Handle *handle, const char *id) {
    struct window *win = data;
    win->id = strdup(id);
}
static void ignored(void *data, Handle *handle, const char *str) {}
static void done(void *data, Handle *handle) {}
static const struct ext_foreign_toplevel_handle_v1_listener handles = {
    .closed = closed, .identifier = identifier, .title = ignored, .app_id = ignored, .done = done,
};

static void toplevel(void *data, struct ext_foreign_toplevel_list_v1 *list, Handle *handle) {
    struct window *win = calloc(1, sizeof(*win));
    if (!win) {
        ext_foreign_toplevel_handle_v1_destroy(handle);
        return;
    }
    win->handle = handle;
    win->new_format = -1;
    win->next = windows;
    windows = win;
    ext_foreign_toplevel_handle_v1_add_listener(handle, &handles, win);
}
static void finished(void *data, struct ext_foreign_toplevel_list_v1 *list) {}
static const struct ext_foreign_toplevel_list_v1_listener toplevels = {
    .toplevel = toplevel, .finished = finished,
};

static void global(void *data, struct wl_registry *reg, uint32_t name, const char *iface, uint32_t version) {
    if (!strcmp(iface, "wl_shm"))
        shm = wl_registry_bind(reg, name, &wl_shm_interface, 1);
    if (!strcmp(iface, "ext_image_copy_capture_manager_v1"))
        manager = wl_registry_bind(reg, name, &ext_image_copy_capture_manager_v1_interface, 1);
    if (!strcmp(iface, "ext_foreign_toplevel_image_capture_source_manager_v1"))
        sources = wl_registry_bind(reg, name, &ext_foreign_toplevel_image_capture_source_manager_v1_interface, 1);
    if (!strcmp(iface, "ext_foreign_toplevel_list_v1")) {
        struct ext_foreign_toplevel_list_v1 *list =
            wl_registry_bind(reg, name, &ext_foreign_toplevel_list_v1_interface, 1);
        ext_foreign_toplevel_list_v1_add_listener(list, &toplevels, NULL);
    }
}
static void removed(void *data, struct wl_registry *reg, uint32_t name) {}
static const struct wl_registry_listener registry = {.global = global, .global_remove = removed};

static void size(void *data, Session *session, uint32_t w, uint32_t h) {
    struct window *win = data;
    win->new_w = w;
    win->new_h = h;
}
static void format(void *data, Session *session, uint32_t fmt) {
    struct window *win = data;
    if (fmt == WL_SHM_FORMAT_XRGB8888 || fmt == WL_SHM_FORMAT_ARGB8888 ||
        fmt == WL_SHM_FORMAT_XBGR8888 || fmt == WL_SHM_FORMAT_ABGR8888 ||
        fmt == WL_SHM_FORMAT_XBGR2101010 || fmt == WL_SHM_FORMAT_ABGR2101010)
        win->new_format = fmt;
}
static void device(void *data, Session *session, struct wl_array *bytes) {}
static void modifiers(void *data, Session *session, uint32_t fmt, struct wl_array *bytes) {}
static int64_t milliseconds(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

// A repaint between an image and the request that follows it goes unnoticed.
// Bound how long its window can stay out of date.
enum { RESIZE_QUIET_MS = 350, WATCH_LIMIT_MS = 10000 };

static void hold(struct window *win) {
    // Python keeps the last RGB image. Drop the session: wlroots can keep
    // reporting the first size of a drag until another copy is attempted.
    // A new session gets the settled constraints without a stale allocation.
    deactivate(win);
    win->resume_at = milliseconds() + RESIZE_QUIET_MS;
}

static void constraints(void *data, Session *session) {
    struct window *win = data;
    bool renewed = win->renewed;
    win->renewed = false;
    if (renewed && win->new_w == win->w && win->new_h == win->h && win->new_format == win->format) return;
    if (win->buffer && (win->delivered || win->resume_at)) {
        hold(win);
        return;
    }
    win->resize = true;
}
static void stopped(void *data, Session *session) { ((struct window *)data)->stopped = true; }
static const struct ext_image_copy_capture_session_v1_listener sessions = {
    .buffer_size = size, .shm_format = format, .dmabuf_device = device,
    .dmabuf_format = modifiers, .done = constraints, .stopped = stopped,
};

static void transform(void *data, Frame *frame, uint32_t t) {}
static void damage(void *data, Frame *frame, int32_t x, int32_t y, int32_t w, int32_t h) {}
static void presented(void *data, Frame *frame, uint32_t hi, uint32_t lo, uint32_t ns) {}
static void ready(void *data, Frame *frame) {
    struct window *win = data;
    ext_image_copy_capture_frame_v1_destroy(frame);
    win->frame = NULL;
    win->ready = true;
}
static void failed(void *data, Frame *frame, uint32_t reason) {
    struct window *win = data;
    ext_image_copy_capture_frame_v1_destroy(frame);
    win->frame = NULL;
    if (reason != EXT_IMAGE_COPY_CAPTURE_FRAME_V1_FAILURE_REASON_BUFFER_CONSTRAINTS)
        win->stopped = true;
}
static const struct ext_image_copy_capture_frame_v1_listener frames = {
    .transform = transform, .damage = damage, .presentation_time = presented,
    .ready = ready, .failed = failed,
};

static int allocate(struct window *win) {
    release_buffer(win);
    win->resize = false;
    win->w = win->new_w;
    win->h = win->new_h;
    win->format = win->new_format;
    win->new_format = -1;
    // Leave unsupported windows without a stream until their next constraints
    // change. Enforce the decoder's RGB limit before allocating the SHM pool.
    if (win->format < 0 || win->w <= 0 || win->h <= 0 || win->w > 65535 || win->h > 65535 ||
            win->w > (256 << 20) / 3 / win->h) {
        win->resume_at = 0;
        return 0;
    }
    int bytes = win->w * win->h * 4;
    int fd = memfd_create("rewind", MFD_CLOEXEC);
    if (fd < 0) return -1;
    if (!ftruncate(fd, bytes)) {
        void *map = mmap(NULL, bytes, PROT_READ, MAP_SHARED, fd, 0);
        if (map != MAP_FAILED) {
            win->data = map;
            struct wl_shm_pool *pool = wl_shm_create_pool(shm, fd, bytes);
            win->buffer = wl_shm_pool_create_buffer(pool, 0, win->w, win->h, win->w * 4, win->format);
            wl_shm_pool_destroy(pool);
        }
    }
    close(fd);
    return win->buffer ? 0 : -1;
}

static PyObject *pixels(struct window *win) {
    int n = win->w * win->h;
    PyObject *rgb = PyBytes_FromStringAndSize(NULL, n * 3);
    if (!rgb) return NULL;
    unsigned char *dest = (unsigned char *)PyBytes_AS_STRING(rgb);
    bool deep = win->format == WL_SHM_FORMAT_ABGR2101010 || win->format == WL_SHM_FORMAT_XBGR2101010;
    int red = win->format == WL_SHM_FORMAT_ABGR8888 || win->format == WL_SHM_FORMAT_XBGR8888 ? 0 : 2;
    for (int i = 0; deep && i < n; ++i) {
        uint32_t pixel;
        memcpy(&pixel, win->data + 4*i, 4);
        for (int c = 0; c < 3; ++c) dest[3*i + c] = pixel >> (10*c + 2);
    }
    for (int i = 0; !deep && i < n; ++i) {
        dest[3*i] = win->data[4*i + red];
        dest[3*i + 1] = win->data[4*i + 1];
        dest[3*i + 2] = win->data[4*i + 2-red];
    }
    win->ready = false;
    win->delivered = true;
    win->resume_at = 0;
    return Py_BuildValue("iiN", win->w, win->h, rgb);
}

static int store(PyObject *result, struct window *win, bool valid) {
    PyObject *frame = valid ? pixels(win) : Py_NewRef(Py_None);
    if (!frame) return -1;
    int status = PyDict_SetItemString(result, win->id, frame);
    Py_DECREF(frame);
    return status;
}

static void request(struct window *win, bool fresh) {
    win->frame = ext_image_copy_capture_session_v1_create_frame(win->session);
    ext_image_copy_capture_frame_v1_add_listener(win->frame, &frames, win);
    ext_image_copy_capture_frame_v1_attach_buffer(win->frame, win->buffer);
    if (fresh) ext_image_copy_capture_frame_v1_damage_buffer(win->frame, 0, 0, win->w, win->h);
    ext_image_copy_capture_frame_v1_capture(win->frame);
    win->asked = milliseconds();
}

static void renew(struct window *win) {
    // The buffer keeps the image that completed the waiting request, in
    // case the current one takes too long.
    if (win->frame) ext_image_copy_capture_frame_v1_destroy(win->frame);
    ext_image_copy_capture_session_v1_destroy(win->session);
    win->frame = NULL;
    win->session = NULL;
    win->renewed = true;
}

// One shared presentation budget, even when unrelated events wake poll or
// some windows stay idle. Callbacks can remove windows, so rescan after dispatch.
static int collect(void) {
    int64_t deadline = milliseconds() + 40;
    for (;;) {
        struct window *win = windows;
        while (win && !(win->requested && win->frame)) win = win->next;
        if (!win) return 0;
        struct pollfd fd = {.fd = wl_display_get_fd(display), .events = POLLIN};
        if (wl_display_flush(display) < 0) {
            if (errno != EAGAIN) return -1;
            fd.events |= POLLOUT;
        }
        int remaining = deadline - milliseconds();
        if (remaining <= 0) return 0;
        int n = poll(&fd, 1, remaining);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return n;
        if (fd.revents & (POLLIN | POLLERR | POLLHUP)) {
            if (wl_display_dispatch(display) < 0) return -1;
        }
    }
}

static PyObject *grab(PyObject *self, PyObject *args) {
    PyObject *ids, *result = NULL, *held = NULL;
    int watch;
    if (!PyArg_ParseTuple(args, "O!p", &PyDict_Type, &ids, &watch)) return NULL;
    if (!display) {
        display = wl_display_connect(NULL);
        if (!display) goto error;
        wl_registry_add_listener(wl_display_get_registry(display), &registry, NULL);
        if (wl_display_roundtrip(display) < 0) goto error;
        if (!shm || !manager || !sources)
            return PyErr_Format(PyExc_OSError, "Compositor lacks ext-image-copy-capture or toplevel capture");
    }
    if (wl_display_roundtrip(display) < 0) goto error;
    bool started = false;
    for (struct window *win = windows; win; win = win->next) {
        PyObject *size = win->id ? PyDict_GetItemString(ids, win->id) : NULL;
        if (win->stopped || !size) {
            deactivate(win);
            continue;
        }
        // Follow the compositor's geometry even while the capture session is suspended.
        // A new window has no image to hold, so capture it immediately.
        int w, h;
        if (!PyArg_ParseTuple(size, "ii", &w, &h)) goto error;
        if ((win->delivered || win->resume_at) && (win->logical_w != w || win->logical_h != h))
            hold(win);
        win->logical_w = w;
        win->logical_h = h;
        if (watch && win->session && win->buffer &&
                (!win->frame || milliseconds() - win->asked >= WATCH_LIMIT_MS))
            renew(win);
        if (win->session || (win->resume_at && milliseconds() < win->resume_at)) continue;
        struct ext_image_capture_source_v1 *src =
            ext_foreign_toplevel_image_capture_source_manager_v1_create_source(sources, win->handle);
        win->session = ext_image_copy_capture_manager_v1_create_session(manager, src, 0);
        ext_image_capture_source_v1_destroy(src);
        ext_image_copy_capture_session_v1_add_listener(win->session, &sessions, win);
        started = true;
    }
    if (started && wl_display_roundtrip(display) < 0) goto error;
    result = PyDict_New();
    if (!result) return NULL;
    held = PySet_New(NULL);
    if (!held) goto error;
    for (struct window *win = windows; win; win = win->next) {
        win->requested = false;
        if (!win->session || win->stopped) continue;
        bool fresh = win->resize;
        if (fresh && allocate(win)) goto error;
        if (!win->buffer || win->frame) continue;
        // An idle request can have completed on the first repaint since our
        // last sample. Save it before reusing the buffer, then ask for any
        // further damage. A newer image replaces this fallback below.
        if (win->ready && store(result, win, true)) goto error;
        request(win, fresh);
        win->requested = true;
    }
    if (collect()) goto error;
    for (struct window *win = windows; win; win = win->next) {
        if (!win->id || !PyDict_GetItemString(ids, win->id)) continue;
        if (!win->stopped && win->resume_at && !win->ready) {
            PyObject *id = PyUnicode_FromString(win->id);
            if (!id) goto error;
            int status = PySet_Add(held, id);
            Py_DECREF(id);
            if (status < 0) goto error;
            continue;
        }
        bool valid = !win->resize && !win->stopped;
        if (valid && win->delivered && !win->ready) continue;
        if (store(result, win, valid && win->ready)) goto error;
        if (watch && valid && win->session && !win->frame) request(win, false);
    }
    if (watch) wl_display_flush(display);
    return Py_BuildValue("NN", result, held);
error:
    Py_XDECREF(held);
    Py_XDECREF(result);
    if (!PyErr_Occurred()) PyErr_SetFromErrno(PyExc_OSError);
    return NULL;
}

static void cleanup(void *unused) {
    while (windows) closed(windows, windows->handle);
    if (display) wl_display_disconnect(display);
}
static PyMethodDef methods[] = {{"grab", grab, METH_VARARGS, NULL}, {NULL}};
static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, .m_name = "capture", .m_size = -1,
                                    .m_methods = methods, .m_free = cleanup};
PyMODINIT_FUNC PyInit_capture(void) { return PyModule_Create(&module); }
