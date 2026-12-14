"""A dry market counter. Geometry and flour-dusted stock share one acquired atlas."""

import cv2
import numpy as np

from hybrid_surfaces import ramp, tint


def volume(noise, p, frequency):
    """Sample a continuous field without a pole or a projection seam."""
    x, y, z = p * frequency
    low = np.floor(z)
    blend = ramp(0, 1, z - low)
    u = x + 37 * low
    v = y - 59 * low
    return (1 - blend) * noise(u, v) + blend * noise(u + 37, v - 59)


def wheat_mark(x, z, surface):
    """A single worn, two-leaf stencil repeated up the stem, with a pair of shop rules."""
    X, Z = abs(x), z - surface
    ring = abs(X / 0.122 + abs(Z) / 0.103 - 1)
    stamp = ramp(0.047, 0.023, ring)
    stem = ramp(0.0028, 0.0015, X) * ramp(0.070, 0.062, abs(Z + 0.009))
    ear = np.maximum(stem, ramp(1.13, 0.83, (X / 0.007) ** 2 + ((Z - 0.062) / 0.015) ** 2))
    for j in range(5):
        base = Z - (j * 0.018 - 0.037)
        a = X - 0.015 + 0.001 * j
        leaf = ((a * 0.75 + base * 0.66) / 0.018) ** 2 + ((a * 0.66 - base * 0.75) / 0.006) ** 2
        ear = np.maximum(ear, ramp(1.18, 0.8, leaf))
    lines = ramp(0.0027, 0.0012, abs(abs(Z) - 0.005))
    lines *= ramp(0.125, 0.141, X) * ramp(0.32, 0.272, X)
    lozenge = ramp(1.1, 0.9, abs(X - 0.332) / 0.016 + abs(Z) / 0.012)
    return np.maximum(np.maximum(ear, stamp), np.maximum(lines, lozenge))


def clean_staves(colors, across, up, width, height):
    """Find transverse paint streaks in stock space. Borrow only along the grain."""
    # Half-millimetre cells keep separate boards separate even across UV cuts.
    w, h = int(np.ceil(width * 2000)), int(np.ceil(height * 2000))
    if min(w, h) < 48 or w * h > 6000000:
        raise ValueError("Use at least 24 mm per side and at most 1.5 square metres per panel")
    row = np.clip((up * 2000).astype(int), 0, h - 1)
    col = np.clip((across * 2000).astype(int), 0, w - 1)
    field = np.zeros((h, w, 4), "f")
    np.add.at(field, (row, col), np.column_stack((colors, np.ones(len(row), "f"))))
    # Look for an abrupt change shared across 26 mm. A vertical joint has
    # no such change. Weight by coverage so gaps in an island don't read black.
    band = cv2.boxFilter(field, -1, (53, 1), normalize=False, borderType=cv2.BORDER_CONSTANT)
    trend = cv2.GaussianBlur(band, (1, 33), 1, sigmaY=5)

    def value(sums):
        return sums[:, :, :3].mean(axis=2) / np.maximum(sums[:, :, 3], 1e-6)

    signal = abs(value(band) - value(trend))
    stripe = ramp(1.8, 5.0, signal) * (band[:, :, 3] >= 8)
    stripe = cv2.dilate(stripe, np.ones((7, 5), "u1"))
    stripe = cv2.GaussianBlur(stripe, (7, 5), 1)
    # The original pixels are still available here. Reject the line and
    # its bright rim as donors. Never average colour across board joints.
    donor = field * (1 - stripe[:, :, None]) ** 2
    along = cv2.GaussianBlur(donor, (1, 65), 1, sigmaY=11, borderType=cv2.BORDER_CONSTANT)
    sample = along[row, col]
    confidence = ramp(0.008, 0.060, sample[:, 3])
    guide = sample[:, :3] / np.maximum(sample[:, 3:], 1e-6)
    # Closely spaced streaks can leave no clean neighbour in the window.
    # In that case use the low-frequency colour of the same fibre.
    low = cv2.GaussianBlur(field, (1, 65), 1, sigmaY=11, borderType=cv2.BORDER_CONSTANT)[row, col]
    average = low[:, :3] / np.maximum(low[:, 3:], 1e-6)
    return tint(colors, tint(average, guide, confidence), stripe[row, col])


def repair_panels(rgb, hit, bary, pos, selected, panels):
    """Limit source-paint repair to measured upright wood before adding relief."""
    changed = []
    for axis, depth, start, stop, low, high in panels:
        if axis not in ("x", "y") or not np.isfinite([depth, start, stop, low, high]).all():
            raise ValueError("Supply x or y and finite panel bounds in metres")
        a = 0 if axis == "x" else 1
        lower = np.array([depth - 0.003, start, low])
        upper = np.array([depth + 0.003, stop, high])
        ordered = pos[:, :, [a, 1 - a, 2]]
        candidate = ((ordered.min(1) <= upper) & (ordered.max(1) >= lower)).all(1)
        if selected is not None:
            candidate &= ~selected
        yy, xx = np.nonzero(np.r_[candidate, False][hit])
        b = bary[yy, xx]
        xyz = np.einsum("ij,ijk->ik", np.c_[1 - b.sum(1), b], ordered[hit[yy, xx]])
        valid = ((xyz >= lower) & (xyz < upper)).all(1)
        yy, xx, xyz = yy[valid], xx[valid], xyz[valid]
        color = rgb[yy, xx].astype("f")
        wood = color[:, 0] - color[:, 2] > 0.73 * color[:, 0]
        if not wood.any():
            raise ValueError("No upright wood sampled within panel bounds")
        result = clean_staves(
            color[wood], xyz[wood, 1] - start, xyz[wood, 2] - low, stop - start, high - low
        )
        result = np.rint(result).clip(0, 255).astype("u1")
        changed.append(int(np.count_nonzero((result != color[wood]).any(1))))
        rgb[yy[wood], xx[wood]] = result
    return changed


def end_joinery(point, source, iron, u, v, s):
    """Follow the panel, raised rail and cut end of the lip in stock space."""
    x, y, z = point
    j = s["end_joinery"]
    # The shelf takes the loaves, not the measure of the joiner's saw.
    side = (abs(x) > s["half_width_m"]) & (z > s["lintel_m"]) & (iron < 0.5)
    d = y - j["bend_m"]
    drop = j["pitch"] * 0.5 * (d + np.hypot(d, j["round_m"]))
    underside = j["heel_m"] - drop
    inset = (
        side
        & (abs(x) >= j["inner_m"])
        & (abs(x) < j["outer_m"])
        & (y > -s["back_m"])
        & (y < j["toe_m"])
        & (z < underside + 0.010)
    )
    u[inset] = z[inset]
    v[inset] = y[inset] + 0.34 * x[inset]

    # Carry the front board around its bevel. The ring arcs on a cut end
    # meet the long grain tangentially, without a face-normal switch.
    cap = side & (y >= j["toe_m"]) & (z <= s["lip_m"] + 0.009) & (z > s["lip_m"] - 0.078)
    along = np.minimum(y[cap] - j["front_m"], 0)
    u[cap] = x[cap] + np.sign(x[cap]) * along
    v[cap] = (
        s["lintel_m"]
        + np.hypot(along, z[cap] - s["lintel_m"])
        + 0.27 * np.maximum(y[cap], j["front_m"])
    )
    rail = side & ~inset & ~cap & (y > -s["back_m"]) & (y < j["front_m"]) & (z >= underside - 0.015)
    u[rail] = y[rail]
    v[rail] = z[rail] + drop[rail] + 0.34 * x[rail]
    # Subdue the first paint's transverse lines on the curved moulding only.
    stock = source.copy()
    stock[rail] = 0.26 * source[rail] + 0.74 * np.asarray(j["rail_rgb"], "f")
    # The rear upright spans the nominal boundary between end and back.
    # Stop the vertical grain at the projecting cap, not midway up the post.
    post = (
        (abs(x) >= j["post_m"]) & (y < -s["back_m"]) & (z > 0.756) & (z < j["cap_m"]) & (iron < 0.5)
    )
    u[post] = z[post]
    v[post] = x[post] + 0.27 * y[post]
    stock[post] = 0.45 * source[post] + 0.55 * np.asarray(j["rail_rgb"], "f")
    return u, v, stock


def ironbound_counter(noise, point, direction, source, s):
    """Age wood by board direction. Derive the iron boundary from the original paint."""
    x, y, z = point
    nx, ny, nz = direction
    red, green, blue = source.T
    delta = red - blue
    iron = ramp(0.73, 0.47, delta / np.maximum(red, 12))
    shelf = z + s["slope"] * y - s["deck_m"]
    top = ramp(0.039, 0.012, abs(shelf)) * ramp(0.55, 0.94, nz)
    top *= ramp(s["half_width_m"], s["half_width_m"] - 0.032, abs(x))
    # The shelf contains no metal except at the fastened lip. Reflected colour
    # in the contact crease must never produce a silver saucer under a loaf.
    bed = ramp(0.055, 0.024, abs(shelf)) * ramp(0.381, 0.364, y)
    bed *= ramp(s["half_width_m"], s["half_width_m"] - 0.025, abs(x))
    iron *= 1 - bed
    # Use both the height and the proud face of the strap. Reflected warmth
    # at a joint can otherwise leave a short wooden strip in the iron.
    if "strap_m" in s:
        centre, front, back = s["strap_m"]
        raised = np.maximum(ramp(front, front + 0.006, y), ramp(back, back + 0.006, -y))
        belt = ramp(0.042, 0.034, abs(z - centre)) * raised
        iron = np.maximum(iron, belt)
    # Horizontal members return around the sides. Front staves run vertically.
    end = abs(x) > s["half_width_m"]
    across = np.where(end, y, x)
    upright = ((z > s["bottom_rail_m"]) & (z < s["lintel_m"])) | (
        (y < -s["back_m"]) & (z > 0.756) & (z < 0.945)
    )
    upright |= end & (z > s["lintel_m"]) & (shelf < -0.009)
    u = np.where(upright, z, across)
    v = np.where(upright, across, np.where(top > 0.3, y * 1.034, z))
    v = v + np.where(end, x * 0.34, y * 0.27)
    stock = source
    if "end_joinery" in s:
        u, v, stock = end_joinery(point, source, iron, u, v, s)
    wash = noise(5 * u, 14 * v)
    grain = v + 0.005 * wash + 0.0011 * noise(16 * u, 23 * v)
    curl = noise(5 * u, 121 * grain)
    fibre = noise(24 * u, 696 * grain)
    pits = noise(187 * u, 927 * grain)
    ring = ramp(0.14, 0.92, np.sin(772 * grain + 2.04 * curl + 0.4 * fibre))
    vessel = ramp(0.56, 0.96, pits * 0.67 + fibre * 0.5)
    tone = (
        0.79
        + 0.135 * wash
        + 0.158 * curl
        + 0.13 * fibre
        + 0.084 * pits
        - 0.102 * ring
        - 0.31 * vessel
    )
    wood = stock * np.asarray([0.97, 0.94, 1.1], "f") * tone[:, None]
    wood += np.asarray([6, 4, 3], "f")
    grain_height = 0.056 * curl + 0.064 * fibre - 0.062 * ring - 0.085 * vessel + 0.021 * pits
    # Flour settles on the horizontal shelf. A clear patch is swept out toward the customer.
    oxide = volume(noise, point, 51)
    speck = volume(noise, point, 533)
    mottling = volume(noise, point, 161)
    scatter = (
        0.27
        + 0.28 * noise(x * 12, y * 20)
        + 0.19 * oxide
        + 0.14 * mottling
        + 0.12 * ramp(0.35, 0.65, abs(x))
    )
    sweep = ramp(0.095, 0.165, abs(x - 0.32 * y))
    haze = ramp(0.21, 0.98, scatter + 0.10 * speck)
    flecks = ramp(0.56, 1.08, scatter + 0.57 * speck)
    dust = top * (0.27 * haze + 0.48 * flecks)
    dust *= (0.28 + 0.72 * sweep) * ramp(0.39, 0.368, y)
    rim = ramp(0.358, 0.39, y) * ramp(0.019, 0.002, abs(z - s["lip_m"]))
    wear = np.maximum(rim, ramp(0.011, 0.002, abs(z - s["back_height_m"])))
    wear *= np.clip(0.64 + 0.46 * fibre + 0.37 * mottling + 0.22 * oxide, 0, 1)
    wood = tint(wood, [181, 111, 58], wear * 0.72)
    stamp = np.zeros_like(x)
    if s.get("mark_m") is not None:
        group = (abs(x) < 0.36) & (y > 0.3) & (abs(z - s["mark_m"]) < 0.12)
        stamp[group] = wheat_mark(x[group], z[group], s["mark_m"])
        stamp *= ramp(0.32, 0.88, ny) * ramp(40, 86, red)
        stamp *= np.clip(0.65 + 0.29 * fibre + 0.36 * speck + 0.28 * oxide, 0, 1)
    wood = tint(wood, [209, 163, 88], stamp)
    wood = tint(wood, [235, 216, 183], dust)
    # Follow the existing brackets, returns and rivets through every UV cut.
    scale = 0.81 + 0.13 * oxide + 0.092 * speck + 0.092 * mottling
    cool = tint(source, red[:, None] * np.asarray([1, 0.84, 0.7], "f"), iron * 0.77)
    steel = (cool * 0.58 + np.asarray([37, 48, 57], "f")) * scale[:, None]
    rust = ramp(0.55, 1.04, 0.58 * oxide + 0.52 * mottling + 0.38 * speck + 0.24 * (z < 0.14))
    steel = tint(steel, [121, 59, 26], rust)
    polish = ramp(87, 141, red) * (1 - rust)
    steel = tint(steel, [170, 148, 113], polish * 0.73)
    color = tint(wood, steel, iron)
    rough = 0.61 - 0.155 * wear + 0.078 * pits + 0.041 * curl + 0.22 * dust + 0.095 * bed
    rough += iron * (0.43 - 0.15 * polish + 0.066 * speck + 0.28 * rust - rough)
    height = (grain_height + 0.074 * stamp + 0.16 * dust) * (1 - iron)
    height += iron * (0.037 * speck + 0.05 * mottling + 0.125 * rust)
    return color, rough, 0.91 * iron * (1 - rust), height


def oat_flakes(noise, u, v):
    """Two jittered scatters of toasted split grains with a pale rim and a recessed crease."""
    body = np.zeros_like(u)
    groove = np.zeros_like(u)
    for phase in (0.0, 0.57):
        pitch = 0.022
        i = np.floor(u / pitch + phase)
        j = np.floor(v / pitch + phase)
        a = u - pitch * (i + 0.5 - phase + 0.20 * noise(i + phase * 72, j))
        b = v - pitch * (j + 0.5 - phase + 0.20 * noise(i, j + phase * 96))
        angle = np.pi * noise(i + 43, j + 8 + phase * 90)
        length = 0.0068 + 0.0013 * noise(i + 213, j + 65)
        across = (a * np.cos(angle) - b * np.sin(angle)) / 0.00365
        along = (a * np.sin(angle) + b * np.cos(angle)) / length
        shape = np.sqrt(across**2 + along**2)
        active = noise(i - 16, j - 43 + phase * 83) > 0.33
        kernel = ramp(1, 0.69, shape) * active
        body = np.maximum(body, kernel * (1 - 0.29 * shape))
        groove = np.maximum(groove, kernel * ramp(0.25, 0.04, abs(across + 0.12 * along)))
    return body, groove


def bread_returns(centres, normals, s):
    """Recover missed undersides inside a measured, otherwise empty display pocket."""
    x, y, z = centres.T
    half, rear, lip, clearance = s["display_bounds_m"]
    if not (half > 0 and rear < lip and clearance > 0):
        raise ValueError("Measure the display footprint and positive shelf clearance")
    interior = (abs(x) < half) & (y > rear) & (y < lip)
    rise = z + s["slope"] * y - s["deck_m"]
    # Roll under the crust near its foot, but stay off the upward-facing shelf.
    under = (normals[:, 2] < 0.32) & (rise > 0.52 * clearance)
    return interior & ((rise > clearance) | under)


def baked_goods(noise, point, direction, source, s):
    """Follow original scores and flour, with differently toasted and seeded crusts."""
    x, y, z = point
    nx, ny, nz = direction
    red, green, blue = source.T
    kinds = s["dividers_m"]
    which = np.searchsorted(kinds, x)
    rise = z + s["slope"] * y - s["deck_m"]
    crown = ramp(0.003, 0.080, rise)
    cell = volume(noise, point, 28)
    blisters = volume(noise, point, 201)
    meal = volume(noise, point, 682)
    cracks = volume(noise, point, 92)
    pores = ramp(0.48, 0.87, 0.73 * blisters + 0.58 * meal)
    # Retain the loaf's original pale cuts while tempering the glossy white paint.
    original_flour = ramp(0.21, 0.61, blue / np.maximum(red, 20)) * ramp(88, 140, red)
    toast = np.take(np.array([0.78, 0.85, 0.64, 0.90], "f"), which)
    toast *= 0.98 + 0.137 * cell + 0.12 * blisters + 0.105 * cracks + 0.072 * meal - 0.34 * pores
    toast *= 0.89 + 0.11 * crown
    base = source * np.asarray([1, 0.93, 0.89], "f") + np.asarray([4, 3, 6], "f")
    # The exposed crumb stays honey-colored in the creases of the braid.
    warm = np.asarray([176, 93, 27], "f")
    color = tint(base, warm, original_flour * 0.69 + 0.08) * toast[:, None]
    # A brushed egg wash takes more colour on the exposed tops of the braid.
    braid = which == 3
    amber = np.asarray([183, 84, 19], "f") * toast[braid, None]
    caramel = ramp(0.36, 0.9, nz[braid]) * crown[braid]
    amber *= (1 - 0.17 * caramel + 0.08 * cracks[braid])[:, None]
    color[braid] = tint(color[braid], amber, 0.36 + 0.26 * caramel)
    if "display_bounds_m" in s:
        # Some returns inherited dark cabinet paint. Let the original toasted
        # detail take over smoothly where the first paint resolved the crust.
        heel = ramp(0.112, 0.048, rise) * ramp(147, 85, red)
        color = tint(color, np.asarray([156, 76, 21], "f") * toast[:, None], 0.82 * heel)
    flour = original_flour * np.take(np.array([0.78, 0.64, 0.13, 0.085], "f"), which)
    proofed = which == 0
    dx = (x[proofed] - s["boule_m"][0]) * 1.04
    dy = y[proofed] - s["boule_m"][1]
    radius = np.hypot(dx, dy)
    # A coiled proving basket leaves arcs in the flour on the round loaf.
    rings = np.sin(585 * (radius - 0.47 * rise[proofed]) + 0.88 * cracks[proofed])
    flour[proofed] += 0.175 * rings * crown[proofed] * ramp(0.26, 0.77, nz[proofed])
    flour += crown * (0.09 + 0.15 * cracks + 0.18 * meal + 0.14 * blisters)
    flour[braid] *= 0.38
    flour = np.clip(flour, 0, 0.88)
    color = tint(color, [224, 185, 134], flour)
    height = 0.072 * blisters + 0.048 * meal + 0.14 * cracks - 0.19 * pores + 0.092 * flour
    rough = 0.685 + 0.096 * blisters + 0.14 * flour - 0.168 * braid
    # Unfold only the seeded crown, leaving its toasted sides bare at the foot.
    idx = which == 2
    if not idx.any():
        # An atlas strip can hold a whole bakery or just one bun. OpenCV needs a sample.
        return color, rough, np.zeros_like(red), height
    spread = 1.56 / (0.86 + 4.1 * np.maximum(0, rise[idx]))
    u = (x[idx] - s["seeded_m"][0]) * spread
    v = (y[idx] - s["seeded_m"][1]) * spread
    grain, crease = oat_flakes(noise, u, v)
    grain *= crown[idx] * ramp(-0.1, 0.5, nz[idx])
    detail = 0.94 + 0.08 * meal[idx] + 0.08 * cracks[idx] - 0.27 * crease
    color[idx] = tint(color[idx], np.asarray([222, 162, 88], "f") * detail[:, None], grain)
    height[idx] += grain * (0.86 - 0.46 * crease)
    rough[idx] -= 0.125 * grain
    return color, rough, np.zeros_like(red), height
