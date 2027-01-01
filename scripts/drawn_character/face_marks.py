"""Eyes, mouth and tusks found in the front close-up, for a face that no detector was taught.

The character file's `face_points` say about where each eye and the mouth are; here their outlines are traced. Used by
face.py, which bends a talking face (Google's GNM Head) onto them. Writes scratch/face-marks.jpg to look at.
"""
import cv2
import numpy as np

from scipy import ndimage
from scipy.optimize import lsq_linear

SIZE = 1024


def eye_opening(im, at, reach):
    """The opening of one eye: the white and what it encloses. Returns its outline, 40 points from the outer right, clockwise,
    its mask and, where they were found apart from the iris, its whites."""
    lab = cv2.cvtColor(im.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)
    y, x = np.mgrid[:SIZE, :SIZE]
    near = np.hypot(x - at[0], y - at[1]) < reach
    white = near & (lab[..., 0] > 62) & (np.hypot(lab[..., 1], lab[..., 2]) < 20)
    n, cc, st, mid = cv2.connectedComponentsWithStats(cv2.morphologyEx(white.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3))))
    keep = [i for i in range(1, n) if st[i, 4] > .004 * reach ** 2 and np.hypot(*(mid[i] - at)) < .8 * reach]
    if not keep:
        raise SystemExit(f'FACE: no white of the eye near {np.round(at).astype(int).tolist()} in head/front.png. Is `face_points` on the eyes?')
    white = np.isin(cc, keep)
    # white and iris: all that is not skin there, less the thin drawn lid and anything joined on by a line
    ring = near & (np.hypot(x - at[0], y - at[1]) > .85 * reach) & (y > at[1])
    skin = np.median(lab[ring], 0)
    m = (near & (np.linalg.norm((lab - skin) * [.4, 1, 1], axis=2) > 16)).astype(np.uint8)
    m = ndimage.binary_fill_holes(m).astype(np.uint8)
    size = max(5, int(.17 * reach)) | 1
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size * 2 + 1, size * 2 + 1)))
    _, cc = cv2.connectedComponents(m)
    m = (cc == np.bincount(cc[white & (cc > 0)]).argmax()).astype(np.uint8)
    cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    c = max(cs, key=cv2.contourArea)[:, 0].astype(float)
    mid = c.mean(0)
    a = np.arctan2(c[:, 1] - mid[1], c[:, 0] - mid[0])
    r = np.hypot(*(c - mid).T)
    o = np.argsort(a)
    t = np.arange(40) / 40 * 2 * np.pi - np.pi
    r = ndimage.gaussian_filter1d(np.interp(t, a[o], r[o], period=2 * np.pi), 1, mode='wrap')
    return mid + r[:, None] * np.c_[np.cos(t), np.sin(t)], m, None


def arched(t, v, at):
    """The arch of an upper lid (`v` counts downwards) through edges found at `t`, some of which lie too low: it bends one way only."""
    knots = np.linspace(.08, .92, 13)
    basis = lambda q: np.column_stack([np.ones_like(q), q, *(np.maximum(q - k, 0) for k in knots)])  # noqa: E731
    w, A = np.ones(len(t)), basis(t)
    low = np.r_[-np.inf, -np.inf, np.zeros(len(knots))]
    n = len(knots)
    calm = .05 * np.sqrt(len(t)) * np.hstack([np.zeros((n - 1, 2)), np.diff(np.eye(n), axis=0)])     # where no edge is known it bends on evenly
    for _ in range(12):
        x = lsq_linear(np.vstack([A * w[:, None], calm]), np.r_[v * w, np.zeros(len(calm))], (low, np.inf)).x
        w = np.where(v - A @ x > 1.2, .05, 1.)
    return ndimage.gaussian_filter1d(basis(at) @ x, 6, mode="nearest")


def narrow_opening(im, at, wide):
    """The opening of a person's eye, which a lash line and a brow crowd: found by its whites, left and right of the iris. Their upper and
    lower edges are the lids' edges, and a smooth curve carries these on across the iris. `at` may be off by a third of the eye's width
    `wide`. None when there are no two such patches."""
    lab = cv2.cvtColor(im.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)
    y, x = np.mgrid[:SIZE, :SIZE]
    near = (np.abs(x - at[0]) < .75 * wide) & (np.abs(y - at[1]) < .55 * wide)
    chroma = np.hypot(lab[..., 1], lab[..., 2])
    ring = near & (lab[..., 0] >= np.percentile(lab[near][:, 0], 40))
    skin = np.median(np.stack([lab[..., 0], chroma], -1)[ring], 0)
    white = near & (chroma < .7 * skin[1]) & (lab[..., 0] > .72 * skin[0])
    n, cc, st, mid = cv2.connectedComponentsWithStats(cv2.morphologyEx(white.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3))), connectivity=4)
    keep = [i for i in range(1, n) if st[i, 4] > .003 * wide ** 2]
    if not keep:
        return None
    big = max(keep, key=lambda i: st[i, 4])                  # and what lies beside it at its height, not a glint in the iris above both
    keep = [i for i in keep if i == big or abs(mid[i, 1] - mid[big, 1]) < .16 * wide and abs(mid[i, 0] - mid[big, 0]) < wide]
    m = np.isin(cc, keep)
    cols = np.flatnonzero(m.any(0))
    x0, x1 = cols[0], cols[-1]
    if not .45 * wide < x1 - x0 < 1.3 * wide:
        return None
    t = (cols - x0) / (x1 - x0)
    s = np.linspace(-.2, 1.2, 281)
    turn = np.hypot(cv2.Sobel(cv2.GaussianBlur(lab[..., 0], (0, 0), .8), cv2.CV_32F, 0, 1), cv2.Sobel(cv2.GaussianBlur(chroma, (0, 0), .8), cv2.CV_32F, 0, 1))

    def edge(v, way):                                        # the colours' own edge, just outside the patch
        rows = v[:, None] + way * np.arange(-1, 5)
        return rows[np.arange(len(v)), turn[rows, cols[:, None]].argmax(1)].astype(float)
    up = arched(t, edge(m.argmax(0)[cols], -1), s)
    down = -arched(t, -edge(SIZE - 1 - m[::-1].argmax(0)[cols], 1), s)
    gap = down - up
    a = b = 140 - 100 + int(gap[40:241].argmax())
    while a > 24 and gap[a - 1] > .8:                         # on to where the lids meet, a little past the last of the white
        a -= 1
    while b < 256 and gap[b + 1] > .8:
        b += 1
    k = np.linspace(s[a], s[b], 60)
    up, down, s = np.interp(k, s, up), np.interp(k, s, down), k
    u, d = up, np.maximum(down, up)
    ends = np.minimum(1, np.minimum(np.arange(60), np.arange(60)[::-1]) / 12.) ** .8       # closed at both corners, and pointed
    half, middle = (d - u) / 2 * ends, (d + u) / 2
    c = np.concatenate([np.c_[s, middle - half], np.c_[s, middle + half][::-1]])
    c[:, 0] = x0 + c[:, 0] * (x1 - x0)
    out = np.zeros((SIZE, SIZE), np.uint8)
    cv2.fillPoly(out, [np.round(c * 16).astype(np.int32)], 1, shift=4)
    way = np.r_[0, np.cumsum(np.linalg.norm(np.diff(np.vstack([c, c[:1]]), axis=0), axis=1))]
    c = np.vstack([c, c[:1]])
    k = np.linspace(0, way[-1], 41)[:-1]
    return np.stack([np.interp(k, way, c[:, i]) for i in (0, 1)], 1), out, m


def iris(opening, whites):
    """The circle of a person's iris, from where it meets the whites: (x, y, r). A lid covers its top, and often its foot."""
    whites = np.asarray(whites) > 0
    near = cv2.dilate(whites.astype(np.uint8), np.ones((3, 3))) > 0
    inside = np.flatnonzero(whites.any(0))
    y, x = np.nonzero((opening > 0) & ~whites & near)
    p = np.c_[x, y].astype(float)
    mid = np.array([inside.mean(), np.nonzero(opening)[0].mean()])
    dark = (opening > 0) & ~whites
    for _ in range(3):                                       # the dark patch between the two whites
        g = np.argwhere(dark & (np.hypot(*(np.indices(dark.shape)[::-1] - mid[:, None, None])) < .3 * np.ptp(inside)))[:, ::-1]
        mid = np.array([g[:, 0].mean(), mid[1]])
    half = .5 * dark[:, int(mid[0]) - 60:int(mid[0]) + 60].sum(1).max()
    best = None
    for r in np.arange(.5 * half, 1.5 * half, .5):           # the circle most of that edge lies on
        for cy in np.arange(mid[1] - 1.2 * half, mid[1] + .5 * half, .5):
            for cx in np.arange(mid[0] - 6, mid[0] + 6.1, 1.):
                off = np.abs(np.hypot(p[:, 0] - cx, p[:, 1] - cy) - r)
                fit = np.exp(-off ** 2 / 2).sum() / np.sqrt(r)
                if best is None or fit > best[0]:
                    best = fit, cx, cy, r
    return best[1:]


def mouth_line(im, at, unit):
    """The dark line of a closed mouth, followed from the middle out to both corners: (n, 2) from left to right."""
    g = cv2.GaussianBlur(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), max(1., unit * .008))
    dark = ndimage.grey_closing(g, size=(int(unit * .09) | 1, 1)) - g            # how much darker than above and below
    x0, y0 = int(at[0]), int(at[1])
    w = int(unit * .16)
    col = dark[y0 - w:y0 + w, x0 - 6:x0 + 7].mean(1) - np.abs(np.arange(-w, w)) / w * 4
    start = y0 - w + int(col.argmax())
    need = max(4., .35 * dark[start, x0 - 6:x0 + 7].mean())
    side = {}
    for d in (-1, 1):
        y, slope, line, weak = float(start), 0., [], 0
        for i in range(0, int(unit * .9)):
            x = x0 + d * i
            guess = y + slope
            r = np.arange(int(guess) - 5, int(guess) + 6)
            v = dark[r, x] - np.abs(r - guess) * .8
            now = r[v.argmax()]
            weak = weak + 1 if dark[now, x] < need else 0
            if weak > unit * .20:                       # a tusk may stand on the line; it goes on behind
                break
            if not weak:
                slope = .85 * slope + .15 * (now - y)
            y = .5 * guess + .5 * now if not weak else guess
            line.append((x, y))
        line = line[:len(line) - weak]
        side[d] = np.array(line, float)
    out = np.concatenate([side[-1][::-1], side[1][1:]])
    out[:, 1] = ndimage.gaussian_filter1d(out[:, 1], 3)
    return without_ticks(out)


def without_ticks(line, turn=18, within=.12):
    """A smile is often drawn with a small tick across its end, for the dimple. That is cheek, not mouth: lips laid along it kink."""
    for _ in range(2):                                           # one end, then the other
        s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))]
        t = np.arange(0, 2 * within, .01)
        at = np.stack([np.interp(t, s / s[-1], line[:, k]) for k in (0, 1)], 1)
        way = np.gradient(at, axis=0)
        a = np.unwrap(np.arctan2(way[:, 1], way[:, 0]))
        k = t < within
        off = np.abs(a - np.median(a[(t > .4 * within) & k])) > np.radians(turn)
        cut = np.flatnonzero(off & k & (t < .6 * within))
        if len(cut):
            line = line[s / s[-1] > t[cut[-1]] + .005]
        line = line[::-1]
    return line


def tusks(im, line, unit):
    """White things standing on the mouth line: a mask for each."""
    lab = cv2.cvtColor(im.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)
    y, x = np.mgrid[:SIZE, :SIZE]
    ly = np.interp(x, line[:, 0], line[:, 1], left=-999, right=-999)
    band = np.abs(y - ly) < unit * .16
    white = band & (lab[..., 0] > 70) & (np.hypot(lab[..., 1], lab[..., 2]) < 24)
    n, cc, st, _ = cv2.connectedComponentsWithStats(white.astype(np.uint8))
    out = []
    for i in range(1, n):
        if st[i, 4] > .0012 * unit * unit:
            m = cv2.morphologyEx((cc == i).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((7, 7)))
            out.append(ndimage.binary_fill_holes(m))
    return out


def find(c):
    """Everything in close-up pixels (1024)."""
    im = cv2.resize(cv2.imread(c.f('head/front.png')), (SIZE, SIZE), interpolation=cv2.INTER_AREA)
    f = (c.face * 1. - c.head_box[:2]) * SIZE / c.head_box[2]
    r, l, mouth = f[36:42].mean(0), f[42:48].mean(0), f[48:68].mean(0)  # noqa: E741
    unit = f[8, 1] - (r + l)[1] / 2                                   # eyes to chin
    reach = .48 * np.linalg.norm(l - r)
    person = c.spec.get('face_points') is None                         # a person's eye is narrow, and the finder only says about where it is
    wide = [np.linalg.norm(f[a + 3] - f[a]) for a in (36, 42)]
    eyes, masks, whites = zip(*((person and narrow_opening(im, e, w)) or eye_opening(im, e, reach) for e, w in zip((r, l), wide)))
    line = mouth_line(im, mouth, unit)
    teeth = tusks(im, line, unit)
    see = im.copy()
    for e in eyes:
        cv2.polylines(see, [np.round(e).astype(np.int32)], True, (0, 0, 255), 2)
    cv2.polylines(see, [np.round(line).astype(np.int32)], False, (255, 0, 255), 2)
    for m in teeth:
        see[ndimage.binary_dilation(m) & ~ndimage.binary_erosion(m)] = (255, 255, 0)
    cv2.imwrite(c.f('scratch/face-marks.jpg'), see)
    print(f'FACE eyes {[np.ptp(e, 0).round().astype(int).tolist() for e in eyes]} px, mouth from {line[0].round()} to {line[-1].round()}, {len(teeth)} tusks; look at scratch/face-marks.jpg')
    return {'eyes': eyes, 'eye_masks': masks, 'whites': whites, 'mouth': line, 'tusks': teeth, 'unit': unit, 'chin': f[8]}
