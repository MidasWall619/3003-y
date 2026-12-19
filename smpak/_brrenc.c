/* Fast BRR encoder core for smpak. Bit-exact twin of smpak.brr.encode (Python).
 *
 * encode(pcm: bytes[int16 LE], loop_block: int (-1 = none), first_f0: bool,
 *        stable_loop: bool, filter_mask: int, min_range: int, max_range: int,
 *        allow_overflow: bool) -> bytes
 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <math.h>
#include <stdint.h>
#include <string.h>

#define PENALTY ((int64_t)1 << 40)

static inline int64_t asr(int64_t v, int s) { return v >> s; }   /* arithmetic on all targets we build */

static int64_t filter_term(int f, int64_t p1, int64_t p2_raw)
{
    int64_t p2 = asr(p2_raw, 1);
    switch (f) {
    case 0: return 0;
    case 1: return asr(p1, 1) + asr(-p1, 5);
    case 2: return p1 - p2 + asr(p2, 4) + asr(p1 * -3, 6);
    default: return p1 - p2 + asr(p1 * -13, 7) + asr(p2 * 3, 4);
    }
}

static inline int64_t nib_value(int64_t n, int r) { return asr(n * ((int64_t)1 << r), 1); }

static PyObject *encode(PyObject *self, PyObject *args)
{
    Py_buffer pcm;
    int loop_block, first_f0, stable_loop, filter_mask, min_range, max_range, allow_overflow;
    if (!PyArg_ParseTuple(args, "y*iiiiiip", &pcm, &loop_block, &first_f0, &stable_loop,
                          &filter_mask, &min_range, &max_range, &allow_overflow))
        return NULL;
    Py_ssize_t n = pcm.len / 2;
    if (n <= 0 || n % 16) {
        PyBuffer_Release(&pcm);
        PyErr_SetString(PyExc_ValueError, "PCM length must be a non-zero multiple of 16 samples");
        return NULL;
    }
    const unsigned char *raw = (const unsigned char *)pcm.buf;
    Py_ssize_t nblocks = n / 16;
    PyObject *result = PyBytes_FromStringAndSize(NULL, nblocks * 9);
    if (!result) { PyBuffer_Release(&pcm); return NULL; }
    unsigned char *out = (unsigned char *)PyBytes_AS_STRING(result);

    int64_t p1 = 0, p2 = 0;
    Py_BEGIN_ALLOW_THREADS
    for (Py_ssize_t b = 0; b < nblocks; b++) {
        int64_t x[16];
        for (int i = 0; i < 16; i++) {
            Py_ssize_t k = (b * 16 + i) * 2;
            x[i] = (int16_t)(raw[k] | (raw[k + 1] << 8));
        }
        int mask = filter_mask;
        if ((b == 0 && first_f0) || (b == loop_block && stable_loop)) mask = 1;
        int best_f = -1, best_r = 0;
        int64_t best_err = 0;
        int best_nibs[16];
        int64_t best_hist1 = 0, best_hist2 = 0;
        for (int f = 0; f < 4; f++) {
            if (!(mask & (1 << f))) continue;
            for (int r = min_range; r <= max_range; r++) {
                int64_t P1 = p1, P2 = p2, err = 0;
                int bad = 0, nibs[16];
                double step = ldexp(1.0, r - 1);
                for (int i = 0; i < 16; i++) {
                    int64_t target = x[i];
                    int64_t pred = filter_term(f, P1, P2);
                    int64_t want = asr(target, 1) - pred;
                    double q = nearbyint((double)want / step);          /* round half to even, like numpy */
                    int64_t n0 = q < -8 ? -8 : q > 7 ? 7 : (int64_t)q;
                    int64_t be = 0, bo = 0, bn = 0;
                    for (int dn = -1; dn <= 1; dn++) {
                        int64_t nn = n0 + dn;
                        nn = nn < -8 ? -8 : nn > 7 ? 7 : nn;
                        int64_t s = nib_value(nn, r) + pred;
                        s = s < -32768 ? -32768 : s > 32767 ? 32767 : s;
                        int ovf = s > 16383 || s < -16384;
                        int64_t o;
                        if (allow_overflow) { o = ((s * 2 + 32768) & 0xFFFF) - 32768; ovf = 0; }
                        else o = s * 2;
                        int64_t e = (o - target) * (o - target) + (ovf ? PENALTY : 0);
                        if (dn == -1 || e < be) { be = e; bo = o; bn = nn; }
                    }
                    if (be >= PENALTY) bad = 1;
                    err += be;
                    nibs[i] = (int)bn;
                    P2 = P1; P1 = bo;
                }
                if (bad) err = INT64_MAX;
                if (best_f < 0 || err < best_err) {
                    best_f = f; best_r = r; best_err = err;
                    memcpy(best_nibs, nibs, sizeof nibs);
                    best_hist1 = P1; best_hist2 = P2;
                }
            }
        }
        if (best_f < 0) { best_f = 0; best_r = 12; memset(best_nibs, 0, sizeof best_nibs); best_hist1 = best_hist2 = 0; }
        unsigned char flags = 0;
        if (b == nblocks - 1) { flags |= 1; if (loop_block >= 0) flags |= 2; }
        unsigned char *blk = out + b * 9;
        blk[0] = (unsigned char)((best_r << 4) | (best_f << 2) | flags);
        for (int i = 0; i < 16; i += 2)
            blk[1 + i / 2] = (unsigned char)(((best_nibs[i] & 0xF) << 4) | (best_nibs[i + 1] & 0xF));
        /* History must be what the S-DSP actually decodes (incl. 15-bit wrap), not the
           simulation: they differ when every candidate overflowed. */
        (void)best_hist1; (void)best_hist2;
        for (int i = 0; i < 16; i++) {
            int64_t sv = nib_value(best_nibs[i], best_r) + filter_term(best_f, p1, p2);
            sv = sv < -32768 ? -32768 : sv > 32767 ? 32767 : sv;
            int64_t o = (int16_t)(uint16_t)(sv * 2);
            p2 = p1; p1 = o;
        }
    }
    Py_END_ALLOW_THREADS
    PyBuffer_Release(&pcm);
    return result;
}

static PyMethodDef methods[] = {
    {"encode", encode, METH_VARARGS, "Encode int16 PCM to BRR (fast path)."},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef module = { PyModuleDef_HEAD_INIT, "_brrenc", NULL, -1, methods };

PyMODINIT_FUNC PyInit__brrenc(void) { return PyModule_Create(&module); }
