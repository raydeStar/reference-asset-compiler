"""Reviewed mixed-atlas layout for the acquired Raider, in model-space metres.

Only this layout knows where the straps and plates sit. One rasterization per
slot supplies all response layers. The accepted comparison is never an input.
"""

import json
from pathlib import Path
import numpy as np
from scipy.ndimage import gaussian_filter, distance_transform_edt
from surface_atlas import unit, read_image
from . import assignment_path, fade, scaled, projected, rms

SOURCE = "490a543d835c5e6cca9f8fc131abf1b339f291fb0f289a038ebf6da0f6b8fd28"
ZONES = Path(__file__).with_name("hardware.json")
MASKS = {
    "FACE_skin": "815fe509905f72814809113258aad9a76484f40112d63b0786354b8cbf38f62a",
    "Material.001": "e3028b897631ce65df1c9177c7a85f8b2e3d29d622ee994864aff8cb3f3f9a00",
    "Raider continuous outfit": "d38d581910c3b28550fbe2bb7623ca9201f63839337fa3875defe138d236fdd4",
    "Raider pouch leather": None,
}


def plates(x, y, z):
    front = (
        (z > 0.049)
        & (x > -0.036 - 0.28 * (y - 1.31))
        & (x < 0.19)
        & (y > 1.327 - 0.38 * x)
        & (y < 1.486 - 0.45 * x)
    )
    rear = (
        (z < -0.045) & (x > -0.104) & (x < 0.117) & (y > 1.337 - 0.44 * x) & (y < 1.459 - 0.19 * x)
    )
    return front, rear


def leather(engine, slot, frame, nm, r, label, prop):
    y, x, p, t, b, fp = frame
    alpha = r[y, x, 3]
    metal = r[y, x, 2]
    pitch = prop["pitch_mm"]
    if slot == "Raider pouch leather":
        use = (metal == 0) & (alpha >= 131) & (alpha <= 141) & (r[y, x, 1] < 206)
    else:
        use = np.isin(label, [3, 4]) & np.isin(alpha, [128, 133]) & (metal == 0)
    gy, gx = y[use], x[use]
    fp = fp[use] * 1000
    ss = 2 if slot == "Raider continuous outfit" else 1
    slope, fields = engine.grain(p[use] * 1000, t[use], b[use], fp, pitch, ss)
    slope *= np.clip((pitch / np.maximum(fp, 0.001) - 1.6) / 0.8, 0, 1)[:, None]
    slope = scaled(slope, prop["slope"], 0.35)
    # Keep the broad folds, seams and engraved details of the fitted outfit.
    v = unit(nm[gy, gx].astype("f") / 127.5 - 1)
    old = v[:, :2] / np.maximum(0.1, v[:, 2, None])
    filtered = (
        np.stack([gaussian_filter(nm[:, :, j].astype("f"), 1.0)[gy, gx] for j in (0, 1)], axis=1)
        / 127.5
        - 1
    )
    high = old - filtered
    retain = np.clip(np.linalg.norm(high, axis=1, keepdims=True) / 0.20, 0, 1)
    inherited = filtered + high * retain if slot != "Raider pouch leather" else old
    nm[gy, gx] = np.rint(
        127.5 * (unit(np.c_[inherited + slope, np.ones(len(gy), "f")]) + 1)
    ).astype("u1")
    valley, wrinkle, lod = fields.T
    rough = r[gy, gx, 1] / 255.0
    change = 0.105 * valley + 0.033 * wrinkle + 0.24 * lod
    # Keep local wear differences. Use the selected glove finish as the mean.
    new = np.clip(
        rough - rough.mean() + prop["mean_roughness"] + change - change.mean(), *prop["roughness"]
    )
    r[gy, gx, 1] = np.rint(new * 255).astype("u1")
    return use


def protect_trim(frame, n, r, n0, r0, use, sat):
    y, x, p, *_ = frame
    X, Y, Z = p.T
    front, rear = plates(X, Y, Z)
    limit = np.where(Y > 1.2, 0.43, np.where(Y > 0.32, 0.405, 0.26))
    mix = fade((sat - limit) / 0.069)
    mix[front | rear | ~use] = 0
    for new, old in ((n, n0), (r[:, :, 1:2], r0[:, :, 1:2])):
        new[y, x] = np.rint(old[y, x] * (1 - mix[:, None]) + new[y, x] * mix[:, None]).astype("u1")
    r[y, x, 1] = strap_roughness(frame, r0, use, r[y, x, 1])
    return mix > 0


def strap_roughness(frame, r0, use, rough):
    y, x, p, *_ = frame
    X, Y, _ = p.T
    diff = r0[y, x, 1].astype("f") - rough.astype("f")
    harness = fade((Y - 1.178) / 0.012) * fade((0.202 - np.abs(X)) / 0.018)
    thigh = (
        fade((Y - 0.717) / 0.018)
        * fade((0.863 - Y) / 0.022)
        * fade((-X - 0.012) / 0.014)
        * fade((X + 0.172) / 0.013)
    )
    weight = use * (r0[y, x, 3] == 133) * np.maximum(harness, thigh) * fade(diff / 32)
    rough += np.minimum(np.rint(16 * weight), diff.clip(0)).astype("u1")
    return rough


def shirt_wrap(engine, p, foot, sleeve, pitch):
    # Wrap repeating courses around the garment in rest space, independent of atlas islands.
    x, y, z = p.T
    if sleeve:
        sign = np.sign(x)
        axis = np.stack([-0.47 * sign, np.full_like(y, 0.88267), np.zeros_like(z)], 1)
        across = np.stack([np.full_like(y, 0.88267), 0.47 * sign, np.zeros_like(z)], 1)
        rel = p - np.stack([0.279 * sign, np.full_like(y, 1.358), np.full_like(z, -0.018)], 1)
        rad = (rel * across).sum(1)
        depth = rel[:, 2]
        v = (rel * axis).sum(1)
        count = 312
    else:
        axis = np.zeros_like(p)
        axis[:, 1] = 1.0
        across = np.zeros_like(p)
        across[:, 0] = 1.0
        rad = x
        depth = z * 1.18
        v = y - 1.24
        count = 684
    angle = np.arctan2(rad, depth)
    radius = np.hypot(rad, depth)
    u = angle * (count / (2 * np.pi))
    # The diagonal should rise toward the shoulder, following the painted cloth.
    uv = np.c_[u + 420.0, 512.0 - v * 1000 / pitch]
    du = across * np.cos(angle[:, None])
    du[:, 2] = -np.sin(angle) * (1 if sleeve else 1.18)
    ratio = (count * pitch / (2000 * np.pi)) / np.maximum(radius, 0.015)
    g = engine.weave(uv, foot * np.maximum(1, np.minimum(ratio, 1.6)), pitch)
    g *= fade((pitch / np.maximum(foot, 0.001) - 1.55) / 1.0)[:, None]
    g *= fade((2.0 - ratio) / 0.7)[:, None]
    return g[:, 0, None] * du * np.minimum(1.25, ratio[:, None]) - g[:, 1, None] * axis


def leg_wrap(engine, pos, foot, hips, pitch):
    # Follow each leg in rest space. A complete turn contains whole repeats of the twill.
    xx, yy, zz = pos.T
    if hips:
        rad = xx
        depth = (zz + 0.008) * 1.32
        count = 756
        dr = np.zeros_like(yy)
        dz = 0.0
        scale = 1.32
    else:
        side = np.sign(xx)
        dr = side * 0.193
        dz = -0.095
        rad = xx - side * (0.161 - 0.193 * (yy - 0.55))
        depth = zz + 0.015 - 0.095 * (yy - 0.55)
        count = 380
        scale = 1.0
    angle = np.arctan2(rad, depth)
    ratio = (count * pitch / (2000 * np.pi)) / np.maximum(np.hypot(rad, depth), 0.015)
    uv = np.c_[angle * (count / (2 * np.pi)) + 512.0, 832.0 - yy * 1000 / pitch]
    du = np.c_[np.cos(angle), np.cos(angle) * dr - np.sin(angle) * dz, -np.sin(angle) * scale]
    g = engine.weave(uv, foot * np.clip(ratio, 1, 1.55), pitch)
    g *= fade((pitch / np.maximum(foot, 0.001) - 1.55) / 1.0)[:, None]
    g *= fade((2.0 - ratio) / 0.7)[:, None]
    grad = g[:, 0, None] * du * np.minimum(1.25, ratio[:, None])
    grad[:, 1] -= g[:, 1]
    return grad


def twill(engine, frame, n, strength, shirt, prop):
    y, x, p, t, bt, fp = frame
    use = strength > 0
    gy, gx = y[use], x[use]
    pos = p[use]
    foot = fp[use] * 1000
    if shirt:
        edge = 0.208 - np.clip((pos[:, 1] - 1.37) * 0.24, -0.008, 0.045)
        blend = fade((np.abs(pos[:, 0]) - edge + 0.010) / 0.020)
    else:
        blend = fade((pos[:, 1] - 0.803) / 0.057)
    wrap = shirt_wrap if shirt else leg_wrap
    grad = np.zeros_like(pos)
    for part, w in ((False, 1 - blend), (True, blend)):
        ids = w > 0
        grad[ids] += wrap(engine, pos[ids], foot[ids], part, prop["pitch_mm"]) * w[ids, None]
    slope = projected(grad, t[use], bt[use])

    slope *= prop["slope"] / max(rms(slope), 1e-8)
    slope *= strength[use, None]
    slope /= np.maximum(1, np.linalg.norm(slope, axis=1, keepdims=True) / 0.32)
    old = unit(n[gy, gx].astype("f") / 127.5 - 1)
    before = old[:, :2] / np.maximum(old[:, 2, None], 0.1)
    combined = unit(np.c_[before + slope, np.ones(len(gx), "f")])
    n[gy, gx] = np.rint(127.5 * (combined + 1)).astype("u1")
    return use


def burnish(engine, frame, n, r, ids, basis, uv, foot, pressure, angle, j, w, small):
    y, x, _, t, bt, _ = frame
    gy, gx = y[ids], x[ids]
    effects = engine.wear(uv, foot, pressure, angle, j, small)
    extra = (
        projected(effects[:, :2] @ basis, t[ids], bt[ids]) * (2.7 if small else 1.95) * w[:, None]
    )
    extra /= np.maximum(1, np.linalg.norm(extra, axis=1, keepdims=True) / 0.46)
    old = unit(n[gy, gx].astype("f") / 127.5 - 1)
    before = old[:, :2] / np.maximum(old[:, 2, None], 0.1)
    combined = unit(np.c_[before + extra, np.ones(len(gx), "f")])
    apply = np.linalg.norm(extra, axis=1) > 0.003
    n[gy[apply], gx[apply]] = np.rint(127.5 * (combined[apply] + 1)).astype("u1")
    cut = np.clip(effects[:, 2] * (1.85 if small else 1.22), 0, 1)
    wear = w * (1 - (1 - (0.54 if small else 0.48) * effects[:, 3]) * (1 - cut))
    for ch, target in [(1, 78 if small else 83), (2, 196 if small else 204)]:
        blend = wear if ch == 1 else wear * (0.27 if small else 0.235)
        r[gy, gx, ch] = np.rint((1 - blend) * r[gy, gx, ch] + blend * target).astype("u1")


def armor(engine, frame, n, r, rgb, label, sat, protected):
    y, x, p, _, _, fp = frame
    red, green, blue = rgb[y, x].astype("f").T
    X, Y, Z = p.T
    front, rear = plates(X, Y, Z)
    shoulder = (X < -0.155) & (X > -0.367) & (Y > 1.367) & (Y < 1.59)
    knee = (Y > 0.47) & (Y < 0.667) & (Z > 0.022)
    weight = fade((0.397 - sat) / 0.083) * fade((red * 1.04 - np.maximum(blue, green)) / 5)
    weight[(label == 1) | protected] = 0
    front &= (Y < 1.47 - 0.30 * X) & (Z > 0.071)
    rear &= Z < -0.14
    shoulder &= Y > 1.39 + 0.39 * (X + 0.34)
    knee &= (Y > 0.493) & (Y < 0.632) & (abs(abs(X) - 0.165) < 0.055) & (Z > 0.068)
    parts = [front, rear, shoulder, knee & (X < 0), knee & (X > 0)]
    weight[~np.logical_or.reduce(parts)] = 0
    use = weight > 0
    luma = rgb[:, :, 1].astype("f")
    local = gaussian_filter(luma, 1.15) - gaussian_filter(luma, 10.0)
    for j, (_name, mask, center, U, V, size, angle) in enumerate(
        zip(
            ["front", "back", "pauldron", "left_image_knee", "right_image_knee"],
            parts,
            [
                [0.047, 1.373, 0.125],
                [0.016, 1.38, -0.181],
                [-0.258, 1.5, -0.016],
                [-0.171, 0.543, 0.10],
                [0.154, 0.585, 0.10],
            ],
            [[1, 0, 0], [-1, 0, 0], [0.49, 0, 0.872], [1, 0, 0], [1, 0, 0]],
            [[0, 1, 0], [0, 1, 0], [0.59, 0.736, -0.331], [0, 1, 0], [0, 1, 0]],
            [0.14, 0.112, 0.165, 0.075, 0.063],
            [0.024, -0.6, 0.81, 1.49, -0.33],
        )
    ):
        ids = mask & use
        gy, gx = y[ids], x[ids]
        basis = np.array([U, V], "f")
        uv = (p[ids] - np.asarray(center, "f")) @ basis.T / size
        # Offset the tracks per plate so no two kneecaps share an anecdote.
        pressure = (
            0.245 + 0.39 * fade((local[gy, gx] + 1) / 14) + 0.12 * fade((luma[gy, gx] - 89) / 54)
        )
        burnish(
            engine,
            frame,
            n,
            r,
            ids,
            basis,
            uv,
            fp[ids] / size,
            pressure,
            angle,
            j,
            weight[ids],
            False,
        )
    return use


def hardware(engine, frame, n, r, rgb, sat, protected):
    y, x, p, _, _, fp = frame
    X, Y, Z = p.T * 1000
    red, green, blue = rgb[y, x].astype("f").T
    zones = json.loads(ZONES.read_bytes())
    use = np.zeros(len(y), bool)
    keep = (~protected) & (red > 58) & (green > 45) & (red > blue) & (sat < 0.445)
    for j, (name, cx, cy, cz, rx, ry, rz, size, angle) in enumerate(zones):
        ids = keep & (abs(X - cx) <= rx) & (abs(Y - cy) <= ry) & (abs(Z - cz) <= rz) & ~use
        if j < 6:
            ids &= (sat < 0.397) & (Z > 133) & (red > 64)
        if j == 7:
            ids &= (Z > 132) & (X < -51)
        if j == 8:
            ids &= (red > 82) & (Y > 1512) & (sat < 0.385)
        if j >= 13:
            ids &= red > 84
        if not ids.any():
            raise ValueError(f"Missing hardware region {name}")
        use[ids] = True
        basis = np.array([[1.0, 0, 0], [0, 1.0, 0]], "f")
        if j == 8:
            basis = np.array([[-0.87, 0, -0.493], [0.25, 0.86, -0.44]], "f")
        elif j in (6, 7):
            basis = np.array([[0.98, 0.18, 0.08], [-0.16, 0.91, -0.38]], "f")
        uv = (p[ids] * 1000 - np.array([cx, cy, cz], "f")) @ basis.T / size
        w = fade((0.445 - sat[ids]) / 0.097) * fade((red[ids] - 58) / 34)
        if j < 6:
            w = fade((0.397 - sat[ids]) / 0.11) * fade((red[ids] - 60) / 34)
        # Highlight the lips of each rail, let older dark spots interrupt the polish.
        pressure = (
            0.265 + 0.39 * fade((red[ids] - 88) / 70) + 0.11 * np.minimum(1, abs(uv[:, 1]) * 5)
        )
        burnish(
            engine, frame, n, r, ids, basis, uv, fp[ids] * 1000 / size, pressure, angle, j, w, True
        )
    return use


def skin_masks(slot, position, rgb, response, labels):
    """Return disjoint weights in rest-space millimetres for the fitted skin slots."""

    def ramp(a, b, q):
        return fade((q - a) / (b - a))

    X, Y, Z = position.T
    U = np.abs(X)
    r, g, blue = rgb.astype("f").T
    alpha = response[:, 3]
    exposed = (
        ramp(122, 165, r) * ramp(15, 34, r - g) * ramp(4, 14, g - blue) * (response[:, 2] == 0)
    )
    if slot == "Material.001":
        return {"forearms": exposed * (labels == 7) * (alpha == 115) * (Y >= 1059)}
    if slot == "Raider repaired ear":
        return {"repaired_ear": exposed * ramp(97, 110, alpha.astype("f"))}
    if slot != "FACE_skin":
        raise ValueError("Unknown fitted skin slot")

    # Guard eyelids, brows, beard and nostrils even where the skin atlas is shared.
    front = ramp(74, 95, Z) * ramp(69, 57, U) * ramp(1639, 1653, Y) * ramp(1756, 1742, Y)
    skin = ramp(165, 191, r) * ramp(21, 39, r - g) * ramp(5, 16, g - blue)
    eyes = ramp(10, 17, U) * ramp(65, 56, U) * ramp(1673, 1681, Y) * ramp(1721, 1715, Y)
    muzzle = ramp(1659, 1652, Y) * ramp(32, 17, U)
    face = front * skin * (1 - eyes) * (1 - muzzle)
    band = ramp(1440, 1468, Y) * ramp(110, 84, U)
    jaw = ramp(1634, 1612, Y)
    nape = ramp(73, 55, Z) * ramp(1660, 1630, Y)
    ear = ramp(51, 65, U) * ramp(1620, 1650, Y) * ramp(1723, 1707, Y) * ramp(59, 40, Z)
    neck = exposed * band * np.maximum.reduce([jaw, nape, ear]) * (labels == 7) * (alpha >= 105)
    if np.any((face > 0) & (neck > 0)):
        raise ValueError("Fitted skin masks overlap")
    return {"face": face, "neck_and_ear": neck}


def apply_skin(engine, slot, frame, n, r, rgb, labels, prop):
    """Layer the selected relief on existing normals and roughness, preserving skin tone."""
    y, x, p, t, b, fp = frame
    mm = p * 1000
    masks = skin_masks(slot, mm, rgb[y, x], r[y, x], labels)
    counts = {}
    # Normalize each field separately to match the reviewed face and body trials.
    for name, weight in masks.items():
        use = weight > 0.001
        if not use.any():
            raise ValueError(f"Empty fitted skin region: {name}")
        yy, xx = y[use], x[use]
        slope, rough = engine.sample(prop, mm[use], t[use], b[use], fp[use] * 1000)
        normal = n[yy, xx].astype("f") / 127.5 - 1
        out = normal[:, :2] / normal[:, 2:3] + weight[use, None] * slope
        n[yy, xx] = np.rint(127.5 * (unit(np.c_[out, np.ones(len(out), "f")]) + 1)).astype("u1")
        before = r[yy, xx, 1].astype("f")
        r[yy, xx, 1] = np.rint(np.clip(before + 255 * weight[use] * rough, 0, 255)).astype("u1")
        counts[name] = int(use.sum())
    return counts


def finish(engine, doc, binary, index, frame, label, classes, layout):
    mat = doc["materials"][index]
    slot = mat["name"]
    pbr = mat["pbrMetallicRoughness"]
    n0 = np.asarray(read_image(doc, binary, mat["normalTexture"]).convert("RGB"))
    r0 = np.asarray(read_image(doc, binary, pbr["metallicRoughnessTexture"]).convert("RGBA"))
    n, r = n0.copy(), r0.copy()
    y, x, p, *_ = frame
    with_skin = layout in ("raider-v2", "raider-v3")
    if slot in ("FACE_skin", "Raider repaired ear"):
        rgb = np.asarray(read_image(doc, binary, pbr["baseColorTexture"]).convert("RGB"))
        stats = apply_skin(engine, slot, frame, n, r, rgb, label, classes["skin_relief"])
        stats["changed_occupied"] = int(
            (np.any(n[y, x] != n0[y, x], axis=1) | (r[y, x, 1] != r0[y, x, 1])).sum()
        )
        return n, r, stats
    occupied = np.zeros(n.shape[:2], bool)
    occupied[y, x] = True
    dist, near = distance_transform_edt(~occupied, return_indices=True)
    stats = {}

    def pad(name, use, radius, channels):
        stats[name] = int(use.sum())
        zone = np.zeros(occupied.shape, bool)
        zone[y[use], x[use]] = True
        mask = (~occupied) & zone[near[0], near[1]] & (dist <= radius)
        for arr in [n, *channels]:
            arr[mask] = arr[near[0][mask], near[1][mask]]

    def changed():
        return np.any(n[y, x] != n0[y, x], axis=1) | np.any(r[y, x] != r0[y, x], axis=1)

    use = leather(
        engine,
        slot,
        frame,
        n,
        r,
        label,
        classes["glove_leather" if slot == "Material.001" else "worn_leather"],
    )
    if slot == "Raider continuous outfit":
        rgb = np.asarray(read_image(doc, binary, pbr["baseColorTexture"]).convert("RGB"))
        red, green, blue = rgb[y, x].astype("f").T
        sat = (red - blue) / np.maximum(red, 1)
        X, Y, Z = p.T
        if layout == "raider-v3":
            # Save full-strength grain before the original trim protection fades it.
            grain = n[y, x], strap_roughness(frame, r0, use, r[y, x, 1])
        mix = protect_trim(frame, n, r, n0, r0, use, sat)
        # The original fitted maps already have their own border. Blend over it at leather edges.
        pad("leather", mix, np.inf, [r[:, :, 1]])
        strength = fade((np.minimum(blue, green) - red * 1.045) / 6.0) * fade((Y - 0.923) / 0.032)
        strength *= (label == 1) & (r[y, x, 3] == 107) & (r[y, x, 2] == 0) & (r[y, x, 1] >= 208)
        pad("shirt", twill(engine, frame, n, strength, True, classes["canvas"]), 16, [])
        pad("armor", armor(engine, frame, n, r, rgb, label, sat, changed()), 12, [r[:, :, 1:3]])
        protected = changed()
        knee = (Y > 0.463) & (Y < 0.662) & (Z > 0.022) & (abs(abs(X) - 0.163) < 0.092)
        dye = (
            fade((0.414 - sat) / 0.067)
            * fade((sat - 0.145) / 0.072)
            * fade((red - green - 1.0) / 5)
        )
        strength = dye * fade((Y - 0.268) / 0.02) * fade((0.949 - Y) / 0.036)
        strength *= (
            (label == 2)
            & (r[y, x, 3] == 107)
            & (r[y, x, 2] == 0)
            & (r[y, x, 1] >= 208)
            & ~knee
            & ~protected
        )
        pad("pants", twill(engine, frame, n, strength, False, classes["trouser_cloth"]), 8, [])
        pad("hardware", hardware(engine, frame, n, r, rgb, sat, changed()), 8, [r[:, :, 1:3]])
        if layout == "raider-v3":
            from .raider_coverage import extend

            strap, plate = extend(engine, frame, label, rgb, n, r, n0, r0, sat, use, grain)
            stats.update(added_strap=int(strap.sum()), added_plate=int(plate.sum()))
            pad("coverage", strap | plate, 8, [r[:, :, 1:3]])
    else:
        pad("leather", use, np.inf, [r[:, :, 1]])
    if with_skin and slot == "Material.001":
        rgb = np.asarray(read_image(doc, binary, pbr["baseColorTexture"]).convert("RGB"))
        stats.update(apply_skin(engine, slot, frame, n, r, rgb, label, classes["skin_relief"]))
    if not np.array_equal(r[:, :, [0, 3]], r0[:, :, [0, 3]]):
        raise ValueError("Protected occlusion or specular data changed")
    stats["changed_occupied"] = int(changed().sum())
    return n, r, stats


def assignments(layout):
    slots = {
        "Material.001": dict(
            size=2048, labels={"3": "worn_leather", "4": "glove_leather", "7": "skin"}
        ),
        "Raider continuous outfit": dict(
            size=4096,
            labels={"1": "canvas", "2": "trouser_cloth", "3": "worn_leather", "5": "worn_steel"},
        ),
        "Raider pouch leather": {"size": 1536, "class": "worn_leather"},
    }
    if layout in ("raider-v2", "raider-v3"):
        slots["Material.001"]["labels"]["7"] = "skin_relief"
        slots["FACE_skin"] = dict(
            size=3072, labels={"7": "skin_relief", "8": "skin_relief", "9": "lips", "10": "hair"}
        )
        slots["Raider repaired ear"] = {"size": 1024, "class": "skin_relief"}
    return slots


def configure(cfg, masks, directory):
    import hashlib

    if cfg["source_sha256"] != SOURCE:
        raise ValueError("The fitted layout requires the exact Raider Candidate06 source")
    cfg["study_layout"] = "raider-v2"
    cfg["materials"].update(assignments(cfg["study_layout"]))
    for slot, name in [
        ("FACE_skin", "material-1.png"),
        ("Material.001", "material-4.png"),
        ("Raider continuous outfit", "material-8.png"),
    ]:
        path = masks / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != MASKS[slot]:
            raise ValueError(f"Different fitted mask for {slot}")
        cfg["materials"][slot].update(
            mask=assignment_path(path, directory), mask_sha256=MASKS[slot]
        )


def validate_layout(cfg, profile_hash, expected):
    if (
        cfg["study_layout"] not in ("raider-v1", "raider-v2", "raider-v3")
        or cfg["source_sha256"] != SOURCE
        or profile_hash != expected
        or "response_target" in cfg
    ):
        raise ValueError("Fitted layout requires Candidate06 and the pinned GLSL Studies profile")
    presets = assignments(cfg["study_layout"])
    for name, value in cfg["materials"].items():
        row = presets.get(name, {"keep": True})
        if name in presets and MASKS.get(name):
            row.update(mask=value.get("mask"), mask_sha256=MASKS[name])
        if value != row:
            raise ValueError(f"Different assignment for fitted layout: {name}")
