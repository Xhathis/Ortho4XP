"""Google's watermark in GO2 imagery (#182).

GO2 pieces carry "(c) <year> Google" in white, blended at ~8% over the
photo at a random place in each 256 px piece (rows on a grid of 8 px, the
text cut off at the piece's border), visible on flat ground: water, bog,
snow, sand. The blend is I = B (1 - a) + 255 a, so the ground under it is
B = (I - 255 a) / (1 - a): with the mark's opacity a known (TEMPLATE, the
average of 2,007 marks in lab +66+013/+66+014, 2026-12-12) it is removed
exactly instead of the piece being taken from another provider (whose
colour and date differ).
"""
import numpy
from PIL import Image

# opacity of the mark (17 x 105, max 1; ALPHA_MAX at full strength)
_HEX = (
    "000000000000000000000000000000000000000000000000000000000000000000000000"
    "000000000000000000000000000000000000000000000000000000000000000002030303"
    "020203030000000200000000000000000000000000000000000000010100010100060000"
    "000000000000000000010b02040000010508000000080e000000000b0000000f0f030008"
    "000004180a0702010b1407000000170d0000050900000000000000000002000000000000"
    "000000000000000000000000000012030000000000000000000000000004000000000000"
    "000000000000000000000000000000000000000000000003130000000000000000000000"
    "0000000000000000000000000000000000000000000000000000070d050900000f100000"
    "030400000d0e0000020200150b00414100000200060d04020503000000001b2d312e3a3a"
    "2602000000000000001a2b221c210400000000283f49391900000005252c281b00000000"
    "0000214b4e411b0200000000000007212d291f2419000000050000000014130100000000"
    "000f100000000000000019b5ba1f000000000000000000000000113d5465636970613403"
    "00000000002067908b96ab6c0000004c93847d998d360000538b8c99a86c060000005892"
    "ac9872381800020000002a708d8f94868c76170000000000000000000000000000000000"
    "000000000000000ceffb16000000000000000000000005283534483d374b544a16000000"
    "0000236276618de3be20000091c66f4c9dcd6d0000436b5585e7c82300002a8e80411300"
    "0000000000000179c8a5705f51665e03000019181724000000001b161929000000001b0c"
    "1022010000eff1000000060d193217000000004c673b2d53361425486341080000000000"
    "0d000013c0cd210000abb40f0051cb7d000000000004c9da24000081ce6d1e0e00000000"
    "00000025bbdd4f0000000000000034936d67944a0000389066699d5400003e8b636bab8f"
    "0000d8cb00002d695571ad7f1500001c99a93d30622a0000216965200000000000000000"
    "00bcc7040000aca300001fd498000000000000c7d0060000bee5594a9189290000000000"
    "40e4d3000000000000000099be3d2da898000099af2923ab9d000096ab3226aec80d00bf"
    "b20000878b1f47cec34100002eb9b31a083000000000425b1f00000000000000003bf5d9"
    "000000bbb5000033f3c1000000000047fada000000baab00079bc45d03000000004bf8d8"
    "000000000000002ad19c000072b3353dcc83000066ad292bb37700004da80400a8b00000"
    "b77300009dd153000031bdb71c0e3b00000000435c210000000000000077f6de48000013"
    "deb9000034c585000000006bfbef50000014d0c3000046edd00e000000003be7da3a0148"
    "aaeaac0326c589000064be5c5fcd7e00004cad5138a46f00006bb20000b5b80019dff9c5"
    "cdf9d46618001e9aad3f35652c00001f676620000000000000328ea656000000009cb100"
    "006dc3630000001185a35b0000000084b71d007dedb2040000000025b9c04e000554b07c"
    "0003b2a500008aa6292cb19a00007da62e27a584000076ae0000bdb400009b8a06000006"
    "000000004c693e3351310f1f46634207000000001771d1fcd779310000008ac95f49abb4"
    "43000045c5ffcf75270000005bbc8262aec77400000000000c89c1a76e5d89cd93040097"
    "b8544c9c72000075a1494097730000687100008fb80000c3ba000089873c203639120200"
    "000329393a48363446554c180000000004288ce8f8daa692741300569e8b819d6f160004"
    "75e2fbd5a18b7b1700257c81788a732a000000000000337a9c9a909baf6f000040856660"
    "77320000326f64636e1a0000154c2f3eb7c61500867d0000537992b3c6a24e150000000e"
    "405b6b61686f6339050000000000001b3c3a2c1d23190000002345404115000000113030"
    "2a1b2021000000001a23210d00000005030000000012190f09100000000015221a1d0000"
    "000014222a140000000a536973b6a60100210f00000000031224190300000000001c3035"
    "323c3b2b070000000001000000000000000000000000000a000000000000000000000000"
    "000000000000000000000003080000000000000000000000000000000000000000000000"
    "00000000000029637b70795b000000000000000000000000000000000000000000000000"
    "00000000040005030700000000000000070f01000000000000000a070000000508010d13"
    "14060000000000021000000b1302000b080000000c140d00000000000000000000000000"
    "000007122e3d291c190000040700060d000f0c070b090c00090000000000000000000000"
    "060a00000000000000000000000011020000000000000000050300000000000000010000"
    "090800000814000000130200000000000000000000000609000001000000100200000400"
    "000000000000000007000000000000020200000000"
)
TEMPLATE = (numpy.frombuffer(bytes.fromhex(_HEX), numpy.uint8)
            .reshape(17, 105).astype(numpy.float32) / 255)
ALPHA_MAX = 0.084
PIECE = 256
MIN_NCC = 0.55     # a mark: its correlation with TEMPLATE on the piece (the
# highest of 4,096 Danish DF and Bing pieces was 0.49; GO2 marks 0.6-0.9)
MIN_OVERLAP = 0.35  # of TEMPLATE's opacity inside the piece (cut marks)
STRENGTH = (0.5, 3.0)  # fitted strength, in ALPHA_MAX, of a mark
LOCAL = 7          # the ground: a (2 LOCAL + 1) px box mean around
FOOT = 0.12        # the footprint: TEMPLATE above this share of its max
CLEAN_R = 6        # the ground around the footprint, in px
CLEAN_NOISE = 1.5  # deviation kept there, in the ground's own noise
NOISE = 0.5 / 255  # least ground noise (opacity units) a window has
ROW_PHASE = 7      # top-left y % 8 of the mark (TEMPLATE has 1 row
# of margin above the text, which GO2 draws on rows of 8 px: 359 of 688
# hits had it, the rest were spread evenly: noise)


def _box(a, r):
    """Mean over (2r+1)^2 pixels; edges repeat."""
    p = numpy.pad(a, r + 1, mode="edge")
    c = p.cumsum(0).cumsum(1)
    n = 2 * r + 1
    s = c[n:, n:] - c[:-n, n:] - c[n:, :-n] + c[:-n, :-n]
    return s[:a.shape[0], :a.shape[1]] / (n * n)


_SHAPE = (PIECE + TEMPLATE.shape[0] - 1, PIECE + TEMPLATE.shape[1] - 1)
# FFT size: _SHAPE (272 x 360) has the prime 17; 288 x 384 only 2s and 3s
_FFT = (288, 384)


def _spectrum(k):
    """FFT of a kernel flipped, for a full cross-correlation over _SHAPE."""
    return numpy.fft.rfft2(k[::-1, ::-1], s=_FFT)


def _corr(a, spec):
    """Full cross-correlation of a (..., PIECE, PIECE) with a kernel given
    by its _spectrum: out[..., y, x] = sum of a under the kernel placed
    with its top-left at (y - kh + 1, x - kw + 1)."""
    c = numpy.fft.irfft2(numpy.fft.rfft2(a, s=_FFT) * spec, s=_FFT)
    return c[..., :_SHAPE[0], :_SHAPE[1]]


def _window_sums(a, rows):
    """Sums of a (..., PIECE, PIECE) under a TEMPLATE-sized window, per
    placement as _corr (the outside counts 0), on the map's rows given:
    an integral image."""
    (th, tw) = TEMPLATE.shape
    pad = [(0, 0)] * (a.ndim - 2) + [(th, th - 1), (tw, tw - 1)]
    c = numpy.pad(a, pad).cumsum(-2)
    r = c[..., rows + th, :] - c[..., rows, :]
    r = numpy.concatenate([numpy.zeros_like(r[..., :1]), r.cumsum(-1)], -1)
    return r[..., tw + 1:] - r[..., 1:-tw]


def _fixed():
    """What does not depend on the piece: the template's spectrum and its
    sums over the part of it inside the piece, on the map's rows where the
    text's top is on GO2's 8 px row grid (top-left y = row - th + 1)."""
    t = TEMPLATE.astype(numpy.float64)
    rows = numpy.nonzero((numpy.arange(_SHAPE[0]) - t.shape[0] + 1) % 8
                         == ROW_PHASE)[0]
    ones = numpy.ones((PIECE, PIECE))
    sp_t = _spectrum(t)
    st = _corr(ones, sp_t)[rows]
    stt = _corr(ones, _spectrum(t * t))[rows]
    cnt = numpy.maximum(_window_sums(ones, rows), 1)
    vt = numpy.maximum(stt - st * st / cnt, 1e-9)
    ok = st >= MIN_OVERLAP * t.sum()
    return (rows, sp_t, st, cnt, vt, ok)


_FIXED = _fixed()


def score_many(pieces_l):
    """[(ncc, y, x, strength)] of the best placement of the mark in each
    piece's lightness (n x PIECE x PIECE float, 0-255; y, x its top-left,
    may be negative or past the border: a cut mark), with the text's top
    on GO2's 8 px row grid (ROW_PHASE), no thresholds."""
    (rows, sp_t, st, cnt, vt, ok) = _FIXED
    (th, tw) = TEMPLATE.shape
    pieces_l = numpy.asarray(pieces_l, numpy.float64)
    bg = numpy.stack([_box(p, LOCAL) for p in pieces_l])
    d = (pieces_l - bg) / numpy.maximum(255 - bg, 1)
    sdt = _corr(d, sp_t)[:, rows]
    sd = _window_sums(d, rows)
    sdd = _window_sums(d * d, rows)
    cov = sdt - st * sd / cnt
    # a noise floor: on perfectly flat ground (an enlarged placeholder)
    # a window with no variance outscored the mark itself
    vd = numpy.maximum(sdd - sd * sd / cnt, cnt * NOISE ** 2)
    ncc = numpy.where(ok, cov / numpy.sqrt(vt * vd), 0)
    out = []
    for i in range(len(pieces_l)):
        (j, x) = numpy.unravel_index(int(ncc[i].argmax()), ncc[i].shape)
        k = cov[i, j, x] / vt[j, x] / ALPHA_MAX
        out.append((float(ncc[i, j, x]), int(rows[j]) - th + 1,
                    int(x) - tw + 1, float(k)))
    return out


def score(piece_l):
    """score_many for one piece."""
    return score_many([piece_l])[0]


def find(piece_l):
    """(y, x, strength) of the mark in a piece's lightness (see score), or
    None."""
    (ncc, y, x, k) = score(piece_l)
    if ncc < MIN_NCC or not STRENGTH[0] <= k <= STRENGTH[1]:
        return None
    return (y, x, k)


def _clean(p, foot, y0, y1, x0, x1):
    """The ghost the inversion leaves (the template is an average, a little
    softer than each mark, and JPEG rings around the letters): in the mark's
    footprint the deviation from the ground around (a mean over the pixels
    outside the footprint) is held to the noise the ground has there."""
    m = CLEAN_R + 2
    (Y0, Y1) = (max(y0 - m, 0), min(y1 + m, PIECE))
    (X0, X1) = (max(x0 - m, 0), min(x1 + m, PIECE))
    f = numpy.zeros((Y1 - Y0, X1 - X0), bool)
    f[:] = foot[Y0:Y1, X0:X1]
    # the footprint and one pixel around it (the JPEG rings)
    g = f.copy()
    g[1:] |= f[:-1]; g[:-1] |= f[1:]; g[:, 1:] |= g[:, :-1].copy()
    g[:, :-1] |= f[:, 1:]
    out_w = (~g).astype(numpy.float64)
    if out_w.sum() < 50:
        return
    wsum = numpy.maximum(_box(out_w, CLEAN_R), 1e-6)
    v = p[Y0:Y1, X0:X1].astype(numpy.float64)
    for ch in range(v.shape[2]):
        c = v[..., ch]
        est = _box(c * out_w, CLEAN_R) / wsum
        dev = c - est
        noise = max(float(numpy.std(dev[~g])), 0.5)
        lim = CLEAN_NOISE * noise
        c[g] = (est + numpy.clip(dev, -lim, lim))[g]
    p[Y0:Y1, X0:X1] = v


def remove(image):
    """(image without the marks, number removed): image an RGB PIL image
    of whole pieces."""
    a = numpy.asarray(image.convert("RGB"), dtype=numpy.float32)
    (H, W) = a.shape[:2]
    (th, tw) = TEMPLATE.shape
    L = a.mean(axis=2)
    spots = [(py, px) for py in range(0, H - PIECE + 1, PIECE)
             for px in range(0, W - PIECE + 1, PIECE)]
    out = None
    count = 0
    for j in range(0, len(spots), 32):   # 32 pieces per FFT batch: memory
        batch = spots[j:j + 32]
        scores = score_many([L[py:py + PIECE, px:px + PIECE]
                             for (py, px) in batch])
        for ((py, px), (ncc, y, x, k)) in zip(batch, scores):
            if ncc < MIN_NCC or not STRENGTH[0] <= k <= STRENGTH[1]:
                continue
            alpha = numpy.zeros((PIECE, PIECE), numpy.float32)
            (y0, x0) = (max(y, 0), max(x, 0))
            (y1, x1) = (min(y + th, PIECE), min(x + tw, PIECE))
            alpha[y0:y1, x0:x1] = TEMPLATE[y0 - y:y1 - y, x0 - x:x1 - x] \
                * ALPHA_MAX * k
            if out is None:
                out = a.copy()
            p = out[py:py + PIECE, px:px + PIECE]
            p[:] = (p - 255 * alpha[..., None]) / (1 - alpha[..., None])
            _clean(p, alpha > FOOT * ALPHA_MAX * k, y0, y1, x0, x1)
            count += 1
    if out is None:
        return (image, 0)
    return (Image.fromarray(out.clip(0, 255).round().astype(numpy.uint8)),
            count)
