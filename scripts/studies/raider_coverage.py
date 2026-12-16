"""Additional coverage for the pinned Raider outfit. Dimensions are in metres."""

import json
import numpy as np
from scipy.spatial import cKDTree
from .continuity import connected_support, surface_votes
from . import raider


def additions(frame, label, color, r, r0):
    """Identify gaps using K's actual metal response and the source paint."""
    y, x, p, *_ = frame
    X, Y, Z = p.T
    R, G, B = color[y, x].astype("f").T
    A = r0[y, x, 3]
    M = r0[y, x, 2]
    S = (R - B) / np.maximum(R, 1)
    oldsteel = r[y, x, 2] >= 85
    front, rear = raider.plates(X, Y, Z)
    oldgrain = (
        (label == 3)
        & (A == 133)
        & (M == 0)
        & ~(front | rear)
        & (S > np.where(Y > 1.2, 0.43, np.where(Y > 0.32, 0.405, 0.26)))
    )
    chest = (Y > 1.153) & (Y < 1.606) & (abs(X) < 0.205)
    shoulder = (X < -0.14) & (X > -0.364) & (Y > 1.33) & (Y < 1.611)
    knees = (Y > 0.476) & (Y < 0.653) & (Z > 0.045) & (abs(abs(X) - 0.165) < 0.082)
    thigh = (X < -0.01) & (X > -0.225) & (Y > 0.707) & (Y < 0.87)
    area = (chest | shoulder | knees | thigh) & (label != 1)
    # Separate the plate family from adjacent straps using the paint plus nearby metal seeds.
    broad = chest & (
        ((Z > 0.049) & (X > -0.07) & (X < 0.198) & (Y > 1.283 - 0.38 * X) & (Y < 1.506 - 0.43 * X))
        | ((Z < -0.075) & (X > -0.13) & (X < 0.134) & (Y > 1.26 - 0.37 * X) & (Y < 1.48 - 0.18 * X))
    )
    armor_zone = (broad | shoulder | knees) & area
    sane = (R > G * 0.96) & (G > B * 0.92) & (R > 29)
    steel = oldsteel & sane
    cool = (S < 0.33) & sane & (R >= 51)
    warm = (S > 0.47) & (R > G * 1.18) & sane
    evidence = np.c_[steel[area], cool[area], warm[area], oldgrain[area], (label[area] == 3)]
    support = np.zeros((len(p), 5), "f")
    support[area] = surface_votes(p[area], evidence, spacing=0.0014, reach=0.0075)
    metal, gray, brown, grain, hide = support.T
    newplate = (
        armor_zone
        & sane
        & (
            (gray > 0.55)
            | ((metal > 0.08) & (gray > 0.23) & (brown < 0.45))
            | ((S < 0.39) & (gray > 0.28) & (brown < 0.45))
        )
    )
    newplate &= (label == 3) | (label == 5) | knees

    newplate[knees] = connected_support(
        p[knees], (newplate | steel)[knees], steel[knees], spacing=0.0018
    )
    # Let an interrupted line of rusty trim inherit the adjacent metal when
    # surrounding evidence agrees. The stitched shoulder lip remains leather.
    near = np.zeros(len(p), "f")
    near[area] = surface_votes(
        p[area], (newplate | steel)[area, None], spacing=0.0028, reach=0.016, neighbors=96
    )[:, 0]
    newplate |= (
        armor_zone
        & sane
        & (
            (near > 0.66)
            | ((near > 0.36) & (S < 0.355) & (R > 58))
            | ((near > 0.26) & (S < 0.41) & (metal > 0.025))
        )
        & ((label == 3) | (label == 5) | knees)
    )
    # The coppery seam across the plates can lack any metal signal. Require
    # metal on opposite sides before bridging in the transverse direction.

    anchors = area & (newplate | steel)
    tree = cKDTree(p[anchors])

    def bridge(where, axis):
        q = p[where]
        return np.logical_and.reduce(
            [tree.query(q + np.asarray(axis) * sign, workers=6)[0] < 0.007 for sign in (-1, 1)]
        )

    gap = armor_zone & ~newplate & ~steel & sane & (S < 0.54) & ((broad & (label == 3)) | knees)
    newplate[gap] |= bridge(gap, [0.013, 0, 0]) | bridge(gap, [0, 0.012, 0])
    newplate[knees] = connected_support(
        p[knees], (newplate | steel)[knees], steel[knees], spacing=0.0018
    )
    # Limit the fan of gray evidence at either side of each knee to the painted
    # shield footprint. The garment panels outside the sewn border are also gray.
    shield = (abs(abs(X) - 0.164) / 0.063) ** 4 + (abs(Y - 0.559) / 0.074) ** 4 <= 1
    newplate &= ~knees | shield
    # Small hardware is distinct from leather even when buckles sit on top of a strap.
    fittings = np.zeros(len(p), bool)
    for name, cx, cy, cz, rx, ry, rz, size, angle in json.loads(raider.ZONES.read_bytes()):
        fittings |= (
            (abs(X * 1000 - cx) <= rx + 2)
            & (abs(Y * 1000 - cy) <= ry + 2)
            & (abs(Z * 1000 - cz) <= rz + 2)
            & (S < 0.445)
            & (R > 52)
        )
    newstrap = (
        area
        & sane
        & ((chest & (Y > 1.17)) | thigh | shoulder)
        & (label == 3)
        & (A == 133)
        & ~(newplate | fittings | steel)
        & ((grain > 0.32) | ((brown > 0.64) & (S > 0.46) & (hide > 0.75)))
    )
    newstrap &= ~oldgrain
    newplate &= ~fittings & ~oldsteel

    return newstrap, newplate


def extend(engine, frame, label, rgb, n, r, n0, r0, sat, use, grain):
    """Apply only additions, preserving K's existing hardware and sleeve stitches."""
    y, x, *_ = frame
    strap, plate = additions(frame, label, rgb, r, r0)
    if (strap & plate).any() or ((strap | plate) & (label == 1)).any() or (strap & ~use).any():
        raise ValueError("Coverage crossed a protected Raider region")
    normals, roughness = grain
    n[y[strap], x[strap]] = normals[strap]
    r[y[strap], x[strap], 1] = roughness[strap]

    # Adjacent steel has the same fitted finish and scratch placement.
    yy, xx = y[plate], x[plate]
    delta = r0[yy, xx, 1].astype("f") - np.where(r0[yy, xx, 3] == 107, 220, 185)
    r[yy, xx, 1] = np.clip(np.rint(151 + delta * 0.6), 132, 171).astype("u1")
    r[yy, xx, 2] = 171
    n[yy, xx] = n0[yy, xx]
    raider.armor(engine, frame, n, r, rgb, label, sat, ~plate)
    return strap, plate
