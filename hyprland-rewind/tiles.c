// Reduce moving texture in RGB while preserving text, controls and margins.
// No tracking across windows: each decision is local to the *current* pixels.
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stdlib.h>
#include <string.h>

enum { TILE = 8 };
enum { PROTECT = 0, TEXTURE = 1, UNCERTAIN = 2, REDUCE = 4 };

// Screen text tends to have flat runs and abrupt steps. In camera images many
// adjacent pixels differ by just a few levels. Count these "soft" transitions
// in the current image, independent of where last frame's windows were.
static int classify(const unsigned char *rgb, const unsigned char *other, int stride, int interior) {
    int changed = 0, soft = 0;
    unsigned columns = 0, textured = 0;
    for (int y = 0; y < TILE; y++) {
        const unsigned char *row = rgb + y * stride;
        unsigned changes = 0;
        int flat = 1;
        for (int x = 0; x < TILE; x++) {
            const unsigned char *p = row + 3 * x;
            if (memcmp(p, other + y * stride + 3 * x, 3)) changes |= 1u << x;
            if (y && memcmp(p, p - stride, 3)) textured |= 1u << x;
            int step = 0;
            for (int c = 0; c < 3; c++) {
                if (y && abs(p[c] - p[c - stride]) > 68) return PROTECT;
                int delta = x ? abs(p[c] - p[c - 3]) : 0;
                if (delta > step) step = delta;
            }
            if (step > 68) return PROTECT; // sharp stroke, even inside video
            if (step) flat = 0;
            soft += step > 0 && step <= 12;
        }
        // A flat or stable line can be a border or playback control,
        // including a separator that moved with a window.
        if (!changes) return PROTECT;
        if (flat && interior && !memcmp(row, row - TILE * 3, 3) && !memcmp(row, row + TILE * 3, 3))
            return PROTECT;
        columns |= changes;
        changed += __builtin_popcount(changes);
    }
    // Check across tiles so a video codec's flat 8-pixel runs aren't
    // mistaken for a continuous UI line.
    if (interior && textured != (1u << TILE) - 1) {
        for (int x = 0; x < TILE; ++x) {
            if (textured & (1u << x)) continue;
            const unsigned char *p = rgb + x * 3;
            if (!memcmp(p, p - TILE * stride, 3) && !memcmp(p, p + TILE * stride, 3))
                return PROTECT;
        }
    }
    if (columns != (1u << TILE) - 1 || changed < TILE * TILE / 2 || soft < 4) return PROTECT;
    // About 30% of the 56 horizontal pairs in an 8x8 tile.
    return soft >= 17 ? TEXTURE : UNCERTAIN;
}

// Keep a one-tile margin around desktop content and the edge of the output.
// A low-detail tile can join its neighbours, but can't vote for itself.
static int reduce_tile(const char *center, int cols) {
    int votes = 0;
    for (int y = -1; y <= 1; y++) {
        for (int x = -1; x <= 1; x++) {
            char kind = center[y * cols + x] & ~REDUCE;
            if (kind == PROTECT) return 0;
            votes += kind == TEXTURE;
        }
    }
    return votes >= 4;
}

static int geometry(int w, int h, Py_ssize_t size) {
    if (w <= 0 || h <= 0 || w > 65535 || h > 65535 || size != (Py_ssize_t)w * h * 3) {
        PyErr_SetString(PyExc_ValueError, "Invalid screen dimensions");
        return 0;
    }
    return 1;
}

static PyObject *reduce(PyObject *self, PyObject *args) {
    int w, h, quality;
    const unsigned char *src, *ref;
    Py_ssize_t size, ref_size;
    if (!PyArg_ParseTuple(args, "iiy#y#i", &w, &h, &src, &size, &ref, &ref_size, &quality) ||
        !geometry(w, h, size) || !geometry(w, h, ref_size))
        return NULL;

    int stride = w * 3, cols = w / TILE, rows = h / TILE;
    PyObject *mask = PyBytes_FromStringAndSize(NULL, cols * rows);
    if (!mask) return NULL;
    char *flags = PyBytes_AS_STRING(mask);
    int count = 0;
    for (int y = 0; y < rows; ++y) {
        for (int x = 0; x < cols; ++x) {
            size_t i = ((size_t)y * w + x) * TILE * 3;
            int interior = x && y && x + 1 < cols && y + 1 < rows;
            flags[y * cols + x] = classify(src + i, ref + i, stride, interior);
        }
    }
    for (int y = 1; y < rows - 1; ++y) {
        for (int x = 1; x < cols - 1; ++x) {
            char *tile = &flags[y * cols + x];
            if (*tile && reduce_tile(tile, cols)) {
                *tile |= REDUCE;
                count++;
            }
        }
    }
    // Small animated icons should retain their original detail.
    if (count < 128) {
        Py_DECREF(mask);
        Py_RETURN_NONE;
    }

    // Coarsen only the moving interior. Feed repeated colours straight to
    // the lossless screen encoder, keeping each track independently playable.
    PyObject *output = PyBytes_FromStringAndSize((const char *)src, size);
    if (!output) {
        Py_DECREF(mask);
        return NULL;
    }
    unsigned char *dest = (unsigned char *)PyBytes_AS_STRING(output);
    int scale = quality < 16 ? 4 : TILE;
    int shift = quality < 1 ? 0 : quality > 51 ? 6 : quality / 8;
    for (int y = 0; y < rows * TILE; y += scale) {
        for (int x = 0; x < cols * TILE; x += scale) {
            if (!(flags[y / TILE * cols + x / TILE] & REDUCE)) continue;
            size_t start = ((size_t)y * w + x) * 3;
            unsigned sum[3] = {0};
            for (int dy = 0; dy < scale; dy++) {
                const unsigned char *row = src + start + dy * stride;
                for (int dx = 0; dx < scale; dx++)
                    for (int c = 0; c < 3; c++) sum[c] += row[dx * 3 + c];
            }
            unsigned char *first = dest + start;
            for (int c = 0; c < 3; c++) {
                unsigned mean = sum[c] / (scale * scale);
                first[c] = (mean >> shift << shift) + ((1u << shift) / 2);
            }
            for (int dx = 1; dx < scale; dx++) memcpy(first + dx * 3, first, 3);
            for (int dy = 1; dy < scale; dy++) memcpy(first + dy * stride, first, scale * 3);
        }
    }
    Py_DECREF(mask);
    return output;
}

// Coalesce consecutive changed scanlines. A blinking caret or simultaneous
// updates at opposite edges need not feed the intervening image to Zstd.
static PyObject *bands(PyObject *self, PyObject *args) {
    int w, h;
    const unsigned char *src, *ref;
    Py_ssize_t size, ref_size;
    if (!PyArg_ParseTuple(args, "iiy#y#", &w, &h, &src, &size, &ref, &ref_size) ||
        !geometry(w, h, size) || !geometry(w, h, ref_size))
        return NULL;

    PyObject *runs = PyList_New(0);
    if (!runs) return NULL;
    size_t stride = w * 3;
    int start = -1;
    for (int y = 0; y <= h; ++y) {
        if (y < h && memcmp(src + y * stride, ref + y * stride, stride)) {
            if (start < 0) start = y;
        } else if (start >= 0) {
            PyObject *run = Py_BuildValue("ii", start, y - start);
            if (!run || PyList_Append(runs, run)) {
                Py_XDECREF(run);
                Py_DECREF(runs);
                return NULL;
            }
            Py_DECREF(run);
            start = -1;
        }
    }
    return runs;
}

// Sparse sampling is enough to decide whether to try prediction. A poor
// choice here can only affect the compressed size, never the decoded RGB.
static PyObject *photographic(PyObject *self, PyObject *args) {
    const unsigned char *rgb;
    Py_ssize_t size;
    if (!PyArg_ParseTuple(args, "y#", &rgb, &size)) return NULL;
    Py_ssize_t soft = 0, sampled = 0;
    for (Py_ssize_t i = 3; i < size; i += 251) {
        int step = abs(rgb[i] - rgb[i - 3]);
        soft += step > 0 && step <= 32;
        sampled++;
    }
    return PyBool_FromLong(soft * 5 > sampled);
}

// PNG's Up filter on one contiguous run of RGB rows. Subtracting the
// preceding row makes smooth colours and reduced video blocks cheap for Zstd.
static PyObject *up_filter(PyObject *self, PyObject *args) {
    Py_buffer src;
    int stride;
    if (!PyArg_ParseTuple(args, "iy*", &stride, &src)) return NULL;
    if (stride <= 0 || src.len < stride || src.len % stride) {
        PyBuffer_Release(&src);
        return PyErr_Format(PyExc_ValueError, "Invalid RGB row stride");
    }
    PyObject *filtered = PyBytes_FromStringAndSize(NULL, src.len);
    if (filtered) {
        const unsigned char *in = src.buf;
        unsigned char *out = (unsigned char *)PyBytes_AS_STRING(filtered);
        memcpy(out, in, stride);
        for (Py_ssize_t i = stride; i < src.len; ++i) out[i] = in[i] - in[i - stride];
    }
    PyBuffer_Release(&src);
    return filtered;
}

static PyMethodDef methods[] = {
    {"reduce", reduce, METH_VARARGS, NULL}, {"bands", bands, METH_VARARGS, NULL},
    {"photographic", photographic, METH_VARARGS, NULL},
    {"up_filter", up_filter, METH_VARARGS, NULL}, {NULL}
};
static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, .m_name = "tiles", .m_size = -1,
                                    .m_methods = methods};
PyMODINIT_FUNC PyInit_tiles(void) { return PyModule_Create(&module); }
