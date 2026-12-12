"""Analytic surface treatments in local metres. The recipes describe stock and wear."""

import cv2
import numpy as np


def ramp(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def tint(old, pigment, weight):
    return old + (np.asarray(pigment, dtype="f") - old) * weight[:, None]


class Fields:
    """Continuous fields shared across UV cuts. Resolution is independent of chunk size."""

    def __init__(self, seed):
        self.tile = np.random.default_rng(seed).uniform(-1, 1, (1024, 1024)).astype("f")

    def __call__(self, x, y):
        # OpenCV limits each dimension to 32766, including a long list of points.
        pairs = np.stack((x, y), axis=1).astype("f", copy=False)
        # Some remap builds clamp coordinates beyond the neighboring wrap.
        # Fold large offsets first or rust at the cap turns into a single flat swatch.
        far = (pairs < -1020) | (pairs > 2044)
        if np.any(far):
            pairs[far] %= self.tile.shape[0]
        extra = -len(x) % 256
        if extra:
            pairs = np.pad(pairs, ((0, extra), (0, 0)))
        return cv2.remap(
            self.tile, pairs.reshape(-1, 256, 2), None, cv2.INTER_CUBIC, borderMode=cv2.BORDER_WRAP
        ).ravel()[: len(x)]


def handled_wood(noise, point, direction, source, s):
    """Along-stock, cross-stock, worn grip, sheltered crumbs and edge burnish."""
    x, y, z = point
    nx, ny, nz = direction
    half_x, half_y = s["half_span_m"]
    end = abs(x) > half_x - s["end_thickness_m"]
    side = (abs(y) > half_y - s["rail_thickness_m"]) & (z > s["bed_m"] - 0.002)
    bed = ~side & ~end
    # Each board has its own direction, including the return over a rounded rim.
    u = np.where(end, y, x) + np.where(end, np.sign(x) * 0.52, np.sign(y) * side * 0.18)
    v = np.where(end, z + 0.42 * x, np.where(side, z - 0.56 * y, y + 0.32 * z))
    broad = noise(u * 5, v * 15)
    waves = noise(u * 9 + 17, v * 26)
    dust = noise(u * 1700, v * 1650)
    grain = v + 0.0065 * broad + 0.0016 * waves
    knot = np.zeros_like(x)
    for cx, cy, width in s["knots_m"]:
        near = ((u - cx) * 0.41) ** 2 + (v - cy) ** 2
        influence = np.exp(-near / (width * 3.2) ** 2)
        grain += (v - cy) * influence * 0.66
        knot += np.exp(-near / width**2)
    thread = noise(19 * u, 1350 * grain)
    split = noise(6.8 * u, 287 * grain)
    rays = noise(195 * u, 2350 * grain)
    old_ring = np.sin(1075 * grain + 4.4 * split + 0.42 * thread)
    early = ramp(0.29, 1, old_ring) * (0.6 + 0.32 * waves)
    pores = ramp(0.53, 0.95, 0.58 * thread + 0.63 * rays)
    tone = (
        0.89
        + 0.26 * broad
        + 0.16 * waves
        + 0.22 * thread
        + 0.31 * split
        - 0.34 * early
        + 0.14 * rays
        - 0.43 * pores
        - 0.4 * knot
        + 0.089 * dust
    )
    oak = tone[:, None] * np.asarray(s["stain_rgb"], "f")
    color = tint(oak, source, np.where(bed, 0.29, 0.25).astype("f"))
    # Keep dark fastenings visible even when the surrounding finish is abraded.
    rivet = ramp(half_x - 0.0035, half_x - 0.0022, abs(x)) * ramp(0.70, 0.80, abs(y) / half_y)
    grip = end * ramp(
        0.032, 0.017, np.hypot(np.maximum(abs(y) - s["grip_half_m"], 0), z - s["grip_z_m"])
    )
    crest = np.where(end, s["end_height_m"], s["rail_height_m"])
    crown = ramp(0.006, 0.001, crest - z)
    wear = ramp(0.21, 1.02, (crown + 0.85 * grip) * (0.79 + 0.52 * split + 0.40 * rays))
    color = tint(color, [187, 117, 59], wear * 0.59)
    edge_gap = np.minimum(
        half_x - s["end_thickness_m"] - abs(x), half_y - s["rail_thickness_m"] - abs(y)
    )
    shelf = bed * ramp(0.61, 0.91, nz) * ramp(0.012, 0.002, abs(z - s["bed_m"]))
    # Flour gathers just inside the rails. A swept centre keeps the grain visible.
    grainy = noise(68 * x, 68 * y)
    drift = (
        0.12
        + 0.48 * np.exp(-abs(edge_gap) * 48)
        + 0.24 * waves
        + 0.24 * grainy
        + 0.12 * noise(340 * x, 340 * y)
    )
    flour = shelf * np.clip(0.21 * drift + ramp(0.73, 1.36, drift + 0.68 * dust), 0, 0.87)
    color = tint(color, [237, 222, 189], flour)
    color = tint(color, source * 0.38 + np.asarray([58, 48, 39], "f"), rivet)
    rough = 0.61 - 0.18 * wear + 0.08 * split + 0.07 * rays + 0.19 * flour - 0.18 * rivet
    height = (
        (
            0.048 * split
            - 0.058 * early
            + 0.018 * thread
            + 0.009 * rays
            - 0.052 * pores
            + 0.07 * flour
        )
        * (1 - rivet)
        * (1 - 0.6 * wear)
    )
    return color, rough, 0.82 * rivet, height


def dyed_canvas(noise, point, direction, source, s):
    """A woven roof with a dyed selvedge and a narrow register of shuttle motifs."""
    x, y, z = point
    nx, ny, nz = direction
    red, green, blue = source.T
    fall = 0.7071 * (abs(y) + s["ridge_m"] - z)
    cross = x + 0.006 * noise(6 * x, 4 * fall)
    along = fall + 0.002 * noise(8 * fall, 7 * x)
    cloud = noise(5 * x, 5 * fall)
    slub = noise(63 * x, 49 * fall)
    grit = noise(501 * cross, 491 * along)
    dye = 0.80 + 0.11 * cloud + 0.10 * slub + 0.105 * grit
    # The existing lighter repairs, eyelets and the end panels interrupt the print.
    fabric = ramp(s["eave_m"] - 0.045, s["eave_m"] + 0.015, z)
    plane = ramp(0.04, 0.36, np.abs(ny)) * ramp(0.89, 0.62, np.abs(nx))
    repair = ramp(137, 111, red - blue)
    print_mask = fabric * plane * (1 - repair) * ramp(0.985, 0.925, abs(x) / s["half_width_m"])
    repeat = s["pitch_m"]
    # Two interlaced yarns. Warp comes to the surface on alternate crossings.
    a = np.pi * cross / repeat
    b = np.pi * along / repeat
    warp = np.sin(a)
    weft = np.sin(b)
    twill = (warp**2 + weft**2 - 1) * 0.39 + warp * weft * 0.37
    yarn = 0.54 * noise(218 * cross, 12 * along) + 0.46 * noise(20 * cross, 207 * along)
    relief = twill + 0.26 * yarn + 0.12 * grit
    band = along - s["stripe_m"]
    edge = abs(band)
    # Lines are cut in metres, feathered over a few texels, then worn by fibres.
    stripe = ramp(0.092, 0.087, edge)
    trim = ramp(0.008, 0.005, abs(edge - 0.108)) + ramp(0.0045, 0.002, abs(edge - 0.127))
    hem = abs(abs(cross) - s["half_width_m"] + 0.112)
    pinstripe = ramp(0.021, 0.017, hem) + ramp(0.004, 0.002, abs(hem - 0.037))
    diamond = abs(((cross / 0.173 + 0.5) % 1) - 0.5) * 2 + edge / 0.071
    resist = np.maximum(ramp(0.124, 0.055, abs(diamond - 0.84)), ramp(0.31, 0.24, diamond))
    thread = ramp(0.0028, 0.0008, abs(edge - 0.077)) * ramp(0.35, 0.1, abs((cross * 60 % 1) - 0.5))
    pigment = np.maximum(stripe * (1 - resist), np.maximum(trim, pinstripe))
    pigment = print_mask * pigment * np.clip(dye, 0.32, 0.98)
    shade = 0.91 + 0.09 * cloud + 0.057 * slub + 0.11 * relief + 0.052 * grit
    cloth = source * shade[:, None]
    ink = np.asarray(s["ink_rgb"], "f") * (shade * np.clip(red / 170, 0.48, 1.3))[:, None]
    cloth = tint(cloth, ink, pigment)
    cloth = tint(cloth, [237, 204, 149], print_mask * thread * 0.83)
    # The small vertical posts are in the same atlas. Keep the old metal hardware.
    hardware = ramp(0.13, 0.045, z) + ramp(52, 21, red - blue) * ramp(0.31, 0.17, z)
    metal = np.maximum(np.minimum(hardware, 1), ramp(44, 12, red - blue) * ramp(121, 72, red))
    fibre = noise(320 * (x + y), 12 * z)
    aged = source * (0.79 + 0.105 * fibre + 0.08 * noise(x * 39 + y * 57, z * 4))[:, None]
    color = tint(tint(aged, cloth, fabric), source, metal)
    gloss = 0.60 + 0.19 * fabric + 0.055 * slub - 0.21 * metal
    height = (
        (0.24 * relief + 0.25 * thread * print_mask) * fabric + (0.095 * fibre) * (1 - fabric)
    ) * (1 - metal)
    return color, gloss, metal * 0.80, height


def cap_enamel(noise, point, direction, source, s):
    """Shipyard enamel with a faded compass stencil, buffed edges and iron oxide."""
    x, y, z = point
    nx, ny, nz = direction
    radius = np.hypot(x, y)
    angle = np.arctan2(y, x)
    cap = ramp(s["cap_z_m"] - 0.01, s["cap_z_m"], z)

    def volume(frequency):
        # A single projection stretches chips into diagonal streaks on the return.
        level = z * frequency
        layer = np.floor(level)
        blend = ramp(0, 1, level - layer)
        u = x * frequency + 37 * layer
        v = y * frequency - 59 * layer
        return 1.12 * ((1 - blend) * noise(u, v) + blend * noise(u + 37, v - 59))

    cloud = volume(15)
    cast = volume(529)
    cell = volume(72) + 0.55 * volume(182)
    pits = volume(1090)
    scuff = noise(27 * (x + y), 1430 * z)
    erosion = 0.52 * cloud + 0.66 * cell + 0.24 * cast + 0.19 * pits
    rim = cap * ramp(0.77, 0.985, radius / s["cap_radius_m"])
    lip = ramp(0.021, 0.001, abs(z - s["foot_z_m"])) * ramp(0.21, 0.265, np.maximum(abs(x), abs(y)))
    neck = ramp(0.018, 0.001, abs(z - s["contact_z_m"]))
    wear = np.maximum(np.maximum(rim, lip), neck)
    old_chip = ramp(73, 141, source.mean(axis=1))
    chip = np.maximum(old_chip, ramp(0.91, 1.1, erosion + 0.59 * wear))
    flank = noise((x + y) * 150, z * 12)
    foot = ramp(s["foot_z_m"] + 0.077, s["foot_z_m"], z)
    rust = ramp(0.69, 1.13, 0.72 * erosion + 0.26 * flank + 0.37 * foot + 0.11 * wear)
    enamel = (
        np.asarray(s["enamel_rgb"], "f")
        * (0.87 + 0.16 * cloud + 0.09 * cell + 0.075 * cast)[:, None]
    )
    color = tint(enamel, source, np.full_like(x, 0.36))
    # Eight elongated points, split into two shades, like a worn two-pass stencil.
    r = radius / s["cap_radius_m"]
    phase = angle * 4
    segment = (angle + np.pi / 8) % (np.pi / 4) - np.pi / 8
    arm = np.where(np.cos(phase) > 0, 0.696, 0.46)
    edge = r * (np.cos(segment) / arm + abs(np.sin(segment)) * 11.2)
    rose = ramp(1.035, 0.97, edge) * np.where(segment > 0, 1.0, 0.54).astype("f")
    rose = np.maximum(rose * ramp(0.05, 0.075, r), ramp(0.017, 0.008, abs(r - 0.105)))
    circles = np.maximum(ramp(0.016, 0.009, abs(r - 0.74)), ramp(0.008, 0.003, abs(r - 0.795)))
    ticks = ramp(0.017, 0.010, abs(r - 0.664)) * ramp(0.33, 0.21, abs(np.sin(16 * angle)))
    mark = np.maximum(rose, np.maximum(circles, ticks)) * cap * ramp(0.25, 0.69, nz)
    band = abs(z - s["band_z_m"])
    pinstripe = np.maximum(ramp(0.011, 0.009, band), ramp(0.0025, 0.0012, abs(band - 0.019)))
    print_wear = np.clip(0.81 + 0.13 * cloud + 0.19 * cell + 0.21 * cast, 0, 1)
    stencil = np.maximum(mark, pinstripe) * print_wear * (1 - ramp(0.51, 0.99, erosion))
    color = tint(color, s["mark_rgb"], stencil)
    patina = np.asarray([106, 55, 27], "f") * (1 + 0.43 * cast + 0.16 * pits)[:, None]
    steel = np.asarray([147, 145, 135], "f") * (0.86 + 0.12 * cast + 0.1 * scuff)[:, None]
    color = tint(tint(color, steel, chip), patina, rust)
    metal = chip * (1 - rust) * 0.95
    rough = 0.52 + 0.066 * cell + 0.063 * cast - 0.13 * metal - 0.062 * wear + 0.23 * rust
    height = (
        0.014 * pits
        + 0.031 * cast
        + 0.035 * cell
        - 0.16 * chip
        + 0.094 * rust
        + 0.062 * stencil
        + 0.012 * wear * scuff
    )
    return color, rough, metal, height


PROFILES = {"handled-wood": handled_wood, "dyed-canvas": dyed_canvas, "cap-enamel": cap_enamel}
