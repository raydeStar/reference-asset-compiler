"""Eyes, mouth and tusks found in the front close-up, for a face that no detector was taught.

The character file's `face_points` say about where each eye and the mouth are; here their outlines are traced. Used by
face.py, which bends a talking face (Google's GNM Head) onto them. Writes scratch/face-marks.jpg to look at.
"""
import cv2
import numpy as np

from scipy import ndimage

SIZE = 1024


def eye_opening(im, at, reach):
    """The opening of one eye: the white and what it encloses. Returns its outline, 40 points from the outer right, clockwise."""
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
    return mid + r[:, None] * np.c_[np.cos(t), np.sin(t)], m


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
    eyes, masks = zip(*(eye_opening(im, e, reach) for e in (r, l)))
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
    return {'eyes': eyes, 'eye_masks': masks, 'mouth': line, 'tusks': teeth, 'unit': unit, 'chin': f[8]}
