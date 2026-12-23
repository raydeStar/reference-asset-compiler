"""rac match-artwork: fit a finished character to the drawing it was made from, and paint it with that drawing.

Generated characters come out near their concept, not on it: shoulders a little wide, a belt a little low, garments
repainted in colours and folds the drawing never had. A plan pairs points on the model with the same points on the
drawing. From those pairs the stage

1. moves the surface so its proportions meet the drawing's. Arms and other parts that hold a different pose from the
   drawing are named as regions that follow the body and keep their own pose, so a rig fitted to that pose stays valid;
2. lays the drawing's own paint on every surface it shows squarely, from as many views as the plan has;
3. brings the paint the drawing cannot show (the back, the sides, undersides) to the drawing's colours, keeping its
   detail, so there is no seam between the two;
4. draws the result beside the drawing and the model as it was, and checks it (see artwork_review.py).

Materials the plan does not list are never repainted, and face shapes, skins, animations and every other texture are
carried through. Nothing here needs a graphics card, Blender or an engine.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .flat_view import Model, Part, load_parts, plane_of, rasterize
from .paint_match import lab_to_srgb, srgb_to_lab
from .polish_glb import accessor, append_accessor, read_glb, write_glb
from .view_projection import VIEW_AXES, sample

PLAN_SCHEMA = "reference-asset-compiler.match-artwork-plan.v1"
REPORT_SCHEMA = "reference-asset-compiler.match-artwork.v1"
BODY = "body"
FITS = ("both", "height", "none")                 # what a point asks of the shape; every point still places paint


class ArtworkMatchError(ValueError):
    pass


def sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def smooth(x, low, high):
    t = np.clip((np.asarray(x, float) - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)


# ------------------------------------------------------------------------------------------------------------ the plan
def _known(entry, allowed, where):
    if not isinstance(entry, dict):
        raise ArtworkMatchError(f"{where} is an object")
    extra = sorted(set(entry) - set(allowed))
    if extra:
        raise ArtworkMatchError(f"{where}: unknown fields {extra}; known fields are {sorted(allowed)}")


def _number(value, low, high, where):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ArtworkMatchError(f"{where} is a number from {low} to {high}")
    return float(value)


def _pair(value, where):
    if not isinstance(value, list) or len(value) != 2 or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and np.isfinite(v) for v in value):
        raise ArtworkMatchError(f"{where} is two numbers")
    return [float(v) for v in value]


def _picture(entry, folder: Path, where):
    _known(entry, {"path", "sha256"}, where)
    if not isinstance(entry.get("path"), str):
        raise ArtworkMatchError(f"{where}.path names a picture")
    path = (folder / entry["path"]).resolve()
    if not path.is_file():
        raise ArtworkMatchError(f"{where}: no picture at {path}")
    digest = sha256(path)
    if entry.get("sha256") and entry["sha256"] != digest:
        raise ArtworkMatchError(f"{where}: {path.name} has changed since the plan was written ({digest})")
    return {"path": str(path), "sha256": digest}


def _view(name, entry, regions, folder):
    where = f"views.{name}"
    if name not in VIEW_AXES:
        raise ArtworkMatchError(f"{where}: views are {sorted(VIEW_AXES)}")
    _known(entry, {"about", "picture", "paint_from", "box", "points", "weight", "covered"}, where)
    view = {"picture": _picture(entry.get("picture"), folder, f"{where}.picture"),
            "weight": _number(entry.get("weight", 1.0), 0.01, 100, f"{where}.weight"), "points": [], "covered": []}
    for number, cover in enumerate(entry.get("covered") or []):
        at = f"{where}.covered[{number}]"
        _known(cover, {"by", "outline"}, at)
        if not isinstance(cover.get("by"), str):
            raise ArtworkMatchError(f"{at}.by names a region, or says in a word what hides the body there")
        outline = [_pair(p, f"{at}.outline") for p in cover.get("outline") or []]
        if len(outline) < 3:
            raise ArtworkMatchError(f"{at}.outline is at least three corners in the picture's pixels")
        view["covered"].append({"by": cover["by"], "outline": outline})
    view["paint_from"] = (_picture(entry["paint_from"], folder, f"{where}.paint_from")
                          if entry.get("paint_from") else view["picture"])
    if entry.get("box") is not None:
        box = entry["box"]
        if (not isinstance(box, list) or len(box) != 4 or not all(isinstance(v, int) and v >= 0 for v in box)
                or not (box[0] < box[2] and box[1] < box[3])):
            raise ArtworkMatchError(f"{where}.box is [x0, y0, x1, y1] in the picture's pixels")
        view["box"] = box
    seen = set()
    for number, point in enumerate(entry.get("points") or []):
        at = f"{where}.points[{number}]"
        _known(point, {"name", "model", "art", "region", "fit"}, at)
        region = point.get("region", BODY)
        if region != BODY and region not in regions:
            raise ArtworkMatchError(f"{at}: no region named {region!r}")
        if point.get("fit", "both") not in FITS:
            raise ArtworkMatchError(f"{at}.fit is one of {list(FITS)}: 'height' where only the pose differs sideways")
        label = str(point.get("name", number))
        if label in seen:
            raise ArtworkMatchError(f"{at}: {label!r} is used twice")
        seen.add(label)
        view["points"].append({"name": label, "region": region, "fit": point.get("fit", "both"),
                               "model": _pair(point.get("model"), f"{at}.model"),
                               "art": _pair(point.get("art"), f"{at}.art")})
    if sum(p["region"] == BODY for p in view["points"]) < 4:
        raise ArtworkMatchError(f"{where} needs at least four body points, spread out: shoulders, belt, hem, feet")
    return view


def load_plan(path) -> dict:
    path = Path(path)
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ArtworkMatchError(f"{path.name} is not valid JSON: {error}") from error
    _known(plan, {"schema", "about", "views", "regions", "shape", "paint", "review"}, "the plan")
    if plan.get("schema") != PLAN_SCHEMA:
        raise ArtworkMatchError(f"Expected schema {PLAN_SCHEMA}")
    regions = {}
    for name, entry in (plan.get("regions") or {}).items():
        where = f"regions.{name}"
        _known(entry, {"about", "outline", "feather_cm", "anchor", "keep_paint"}, where)
        if name == BODY:
            raise ArtworkMatchError(f"'{BODY}' is everything no region outlines; choose another name")
        outline = [_pair(p, f"{where}.outline") for p in entry.get("outline") or []]
        if len(outline) < 3:
            raise ArtworkMatchError(f"{where}.outline is at least three [across, height] corners from the front guide")
        regions[name] = {"outline": outline, "anchor": _pair(entry.get("anchor"), f"{where}.anchor"),
                         "keep_paint": entry.get("keep_paint") is True,
                         "feather_cm": _number(entry.get("feather_cm", 2.0), 0.1, 20, f"{where}.feather_cm")}
    views = {name: _view(name, entry, regions, path.parent) for name, entry in (plan.get("views") or {}).items()}
    if not views:
        raise ArtworkMatchError("views names at least one drawing, usually the front")
    shape = plan.get("shape")
    if shape is not None:
        _known(shape, {"max_move_cm", "stiffness"}, "shape")
        if "front" not in views:
            raise ArtworkMatchError("shape is fitted from the front view; add one or leave shape out")
        shape = {"max_move_cm": _number(shape.get("max_move_cm", 6.0), 0.1, 30, "shape.max_move_cm"),
                 "stiffness": _number(shape.get("stiffness", 2e-4), 0, 1, "shape.stiffness")}
    paint_ = plan.get("paint")
    if paint_ is not None:
        _known(paint_, {"materials", "facing", "guard", "edge_px", "blend_cm", "jpeg_quality"}, "paint")
        materials = paint_.get("materials")
        if not isinstance(materials, list) or not materials or not all(isinstance(m, str) for m in materials):
            raise ArtworkMatchError("paint.materials lists the material names the drawing may repaint")
        facing = _pair(paint_.get("facing", [0.35, 0.65]), "paint.facing")
        if not 0 <= facing[0] < facing[1] <= 1:
            raise ArtworkMatchError("paint.facing is [none, full]: 0 is edge-on and 1 is square to the view")
        guard = paint_.get("guard", 24)
        paint_ = {"materials": materials, "facing": facing,
                  "guard": None if guard is None else _number(guard, 1, 200, "paint.guard"),
                  "edge_px": int(_number(paint_.get("edge_px", 3), 0, 50, "paint.edge_px")),
                  "blend_cm": _number(paint_.get("blend_cm", 1.2), 0.1, 10, "paint.blend_cm"),
                  "jpeg_quality": int(_number(paint_.get("jpeg_quality", 93), 50, 100, "paint.jpeg_quality"))}
    if shape is None and paint_ is None:
        raise ArtworkMatchError("The plan asks for neither shape nor paint")
    review = plan.get("review") or {}
    _known(review, {"expressions", "close_box"}, "review")
    for name, shapes in (review.get("expressions") or {}).items():
        if not isinstance(shapes, dict):
            raise ArtworkMatchError(f"review.expressions.{name} maps face-shape names to amounts")
    return {"views": views, "regions": regions, "shape": shape, "paint": paint_, "review": review,
            "path": str(path.resolve()), "sha256": sha256(path)}


# ---------------------------------------------------------------------------------------------- fields over the picture
class ThinPlate:
    """A smooth map of the plane through given pairs; with fewer than six pairs, the best affine or similarity."""

    def __init__(self, source, target, stiffness=0.0):
        self.source = np.asarray(source, float)
        target = np.asarray(target, float)
        n = len(self.source)
        self.centre = self.source.mean(0)
        self.weights = None
        if n < 6:
            s, t = self.source - self.centre, target - target.mean(0)
            if n >= 4 and np.linalg.matrix_rank(s, tol=1e-3) == 2:
                linear = np.linalg.lstsq(s, t, rcond=None)[0]
            else:                              # two or three points: move, turn and scale only
                norm = max((s ** 2).sum(), 1e-12)
                a, b = (s * t).sum() / norm, (s[:, 0] * t[:, 1] - s[:, 1] * t[:, 0]).sum() / norm
                linear = np.array([[a, b], [-b, a]]) if n > 1 else np.eye(2)
            self.affine = np.r_[target.mean(0)[None], linear]
            return
        self.spread = np.sqrt((((self.source - self.centre) ** 2).sum(1)).mean())
        s = (self.source - self.centre) / self.spread
        system = np.zeros((n + 3, n + 3))
        system[:n, :n] = self._kernel(((s[:, None] - s[None]) ** 2).sum(-1)) + stiffness * np.eye(n)
        system[:n, n:] = np.c_[np.ones(n), s]
        system[n:, :n] = system[:n, n:].T
        solved = np.linalg.lstsq(system, np.r_[target, np.zeros((3, 2))], rcond=None)[0]
        self.weights, self.affine = solved[:n], solved[n:]

    @staticmethod
    def _kernel(r2):
        return np.where(r2 > 0, r2 * np.log(np.maximum(r2, 1e-20)), 0)

    def __call__(self, points):
        points = np.asarray(points, float)
        if self.weights is None:
            return self.affine[0] + (points - self.centre) @ self.affine[1:]
        out = np.empty((len(points), 2))
        known = (self.source - self.centre) / self.spread
        for start in range(0, len(points), 20000):
            p = (points[start:start + 20000] - self.centre) / self.spread
            out[start:start + 20000] = (self._kernel(((p[:, None] - known[None]) ** 2).sum(-1)) @ self.weights
                                        + np.c_[np.ones(len(p)), p] @ self.affine)
        return out


def region_weights(plan, points) -> dict[str, np.ndarray]:
    """How much each 3D point belongs to each region, by the outlines drawn on the front guide. They sum to one."""
    from PIL import Image, ImageDraw
    from scipy import ndimage

    plane = np.c_[points[:, 0], points[:, 2]]
    weights, left = {}, np.ones(len(points))
    for name, region in plan["regions"].items():
        outline, step = np.array(region["outline"]), 0.002
        feather = region["feather_cm"] / 100
        low = outline.min(0) - 2 * feather
        size = np.ceil((outline.max(0) + 2 * feather - low) / step).astype(int) + 2
        mask = Image.new("L", tuple(int(v) for v in size), 0)
        ImageDraw.Draw(mask).polygon([tuple(p) for p in (outline - low) / step], fill=1)
        mask = np.asarray(mask) > 0
        away = (ndimage.distance_transform_edt(mask) - ndimage.distance_transform_edt(~mask)) * step
        cell = np.floor((plane - low) / step).astype(int)
        inside = ((cell >= 0) & (cell < size)).all(1)
        w = np.zeros(len(points))
        w[inside] = smooth(away[cell[inside, 1], cell[inside, 0]], -feather / 2, feather / 2)
        weights[name] = np.minimum(w, left)
        left = left - weights[name]
    weights[BODY] = left
    return weights


def _of_region(points, region):
    chosen = [p for p in points if p["region"] == region]
    return np.array([p["model"] for p in chosen]).reshape(-1, 2), np.array([p["art"] for p in chosen]).reshape(-1, 2)


@dataclass
class Fit:
    """The move that brings the body's points onto the drawing; regions slide whole with the body at their anchor."""
    field: ThinPlate
    anchors: dict[str, np.ndarray]
    limit: float
    record: dict

    def move(self, points, weights):
        plane = np.c_[points[:, 0], points[:, 2]]
        out = (self.field(plane) - plane) * weights[BODY][:, None]
        for name, shift in self.anchors.items():
            out += weights[name][:, None] * shift
        length = np.linalg.norm(out, axis=1, keepdims=True)
        out *= np.minimum(1, self.limit / np.maximum(length, 1e-12))
        moved = points.copy()
        moved[:, 0] += out[:, 0]
        moved[:, 2] += out[:, 1]
        return moved


def fit_shape(plan) -> Fit:
    points = [p for p in plan["views"]["front"]["points"] if p["fit"] != "none" and p["region"] == BODY]
    if sum(p["fit"] == "both" for p in points) < 6:
        raise ArtworkMatchError("shape needs at least six body points on the front view that fit both ways")
    model, art = _of_region(points, BODY)
    up = art * [1, -1]
    wide = np.array([p["fit"] == "both" for p in points])
    # One scale and place for the drawing, from every height and every width that may be trusted.
    n = len(points)
    known = np.r_[np.c_[model[wide, 0], np.ones(wide.sum()), np.zeros(wide.sum())],
                  np.c_[model[:, 1], np.zeros(n), np.ones(n)]]
    scale, across, height = np.linalg.lstsq(known, np.r_[up[wide, 0], up[:, 1]], rcond=None)[0]
    if scale <= 0:
        raise ArtworkMatchError("The front points do not line up: is the drawing upside down or mirrored?")
    target = (up - [across, height]) / scale
    target[~wide, 0] = model[~wide, 0]
    # The feet stay on the floor: the two lowest points keep the height they had.
    floor = np.argsort(model[:, 1])[:2]
    target[:, 1] += (model[floor, 1] - target[floor, 1]).mean()
    field = ThinPlate(model, target, plan["shape"]["stiffness"])
    anchors = {}
    for name, region in plan["regions"].items():
        here = np.array([region["anchor"]])
        anchors[name] = (field(here) - here)[0]
    move = np.linalg.norm(target - model, axis=1) * 100
    left = np.linalg.norm(field(model) - target, axis=1) * 100
    names = [p["name"] for p in points]
    limit = plan["shape"]["max_move_cm"]
    record = {"pixels_per_metre": round(float(scale), 2),
              "asked_cm": {n: round(float(v), 2) for n, v in zip(names, move)},
              "left_over_cm": round(float(left.max()), 3),
              "held_back": [n for n, v in zip(names, move) if v > limit],
              "regions_moved_cm": {n: [round(float(v) * 100, 2) for v in s] for n, s in anchors.items()}}
    return Fit(field, anchors, limit / 100, record)


def _write_vectors(doc, buffer, index, values):
    """Overwrite a float VEC3 accessor in its own storage."""
    a = doc["accessors"][index]
    if a["componentType"] != 5126 or a["type"] != "VEC3" or "sparse" in a or "bufferView" not in a:
        raise ArtworkMatchError("Shape fitting needs plain float vectors; export the model uncompressed")
    view = doc["bufferViews"][a["bufferView"]]
    start = view.get("byteOffset", 0) + a.get("byteOffset", 0)
    out = np.ndarray((a["count"], 3), "<f4", buffer, start, (view.get("byteStride", 12), 4))
    out[:] = values
    a["min"], a["max"] = out.min(0).tolist(), out.max(0).tolist()


def reshape(doc, buffer, parts: list[Part], weights, fit: Fit) -> dict:
    """Move every part, its normals and its face shapes through the fit, and refuse a move that folds the surface."""
    if doc.get("skins"):
        raise ArtworkMatchError("This model is already rigged. Fit its shape before rigging, or leave shape out "
                                "and only paint it: moving the surface would leave the bones behind")
    raw = bytes(buffer)
    folded, most, done, step = [], 0.0, set(), 1e-3
    for part, share in zip(parts, weights):
        a = part.primitive["attributes"]
        if a["POSITION"] in done:
            raise ArtworkMatchError(f"{part.mesh}: two parts share one set of points; export them separately")
        done.add(a["POSITION"])
        moved = fit.move(part.points, share)
        most = max(most, float(np.linalg.norm(moved - part.points, axis=1).max()))
        jacobian = np.stack([(fit.move(part.points + step * e, share) - fit.move(part.points - step * e, share))
                             / (2 * step) for e in np.eye(3)], 2)
        area = np.linalg.det(jacobian)
        if (area < 0.25).any():
            at = part.points[int(np.argmin(area))]
            folded.append(f"{part.mesh}: the points squeeze the surface to {area.min():.2f} of its size near across "
                          f"{at[0]:.2f}, height {at[2]:.2f}. Two pairs there disagree; correct or remove one")
        turn = part.to_world[:3, :3]
        back = np.linalg.inv(part.to_world)
        _write_vectors(doc, buffer, a["POSITION"], moved @ back[:3, :3].T + back[:3, 3])
        if "NORMAL" in a:
            n = np.linalg.solve(np.transpose(jacobian, (0, 2, 1)), part.normals[..., None])[..., 0] @ turn
            _write_vectors(doc, buffer, a["NORMAL"], n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20))
        for target in part.primitive.get("targets", []):
            if "POSITION" not in target:
                continue
            delta = accessor(doc, raw, target["POSITION"]).astype(float)
            if not np.abs(delta).max() > 0:
                continue
            shaped = (fit.move(part.points + delta @ turn.T, share) - moved) @ back[:3, :3].T
            if "sparse" in doc["accessors"][target["POSITION"]] or "bufferView" not in doc["accessors"][target["POSITION"]]:
                target["POSITION"] = append_accessor(doc, buffer, shaped, "VEC3")
            else:
                _write_vectors(doc, buffer, target["POSITION"], shaped)
    if folded:
        raise ArtworkMatchError("The shape would fold. " + "; ".join(folded))
    return {**fit.record, "moved_most_cm": round(most * 100, 2)}


def carried_points(plan, fit: Fit, parts) -> dict[str, dict]:
    """Every view's model points after the shape moved: they ride along with the surface they mark."""
    middle = float(np.median(np.concatenate([q.points for q in parts])[:, 0]))
    moved = {}
    for name, view in plan["views"].items():
        marked = np.array([p["model"] for p in view["points"]])
        across = marked[:, 0] if name == "front" else -marked[:, 0] if name == "back" else np.full(len(marked), middle)
        where = np.c_[across, np.zeros(len(marked)), marked[:, 1]]
        share = {r: np.array([float(p["region"] == r) for p in view["points"]]) for r in [*plan["regions"], BODY]}
        after = fit.move(where, share)
        shown = after[:, 0] if name == "front" else -after[:, 0] if name == "back" else marked[:, 0]
        moved[name] = {p["name"]: [float(x), float(z)] for p, x, z in zip(view["points"], shown, after[:, 2])}
    return moved


# ------------------------------------------------------------------------------------------------------------- painting
class Projection:
    """Where each surface point falls on one drawing, region by region."""

    def __init__(self, plan, name, moved: dict[str, list] | None = None):
        self.name, self.look = name, VIEW_AXES[name][2]
        self.fields = {}
        for region in [BODY, *plan["regions"]]:
            chosen = [p for p in plan["views"][name]["points"] if p["region"] == region]
            if len(chosen) >= (4 if region == BODY else 3):
                model = np.array([moved[p["name"]] if moved else p["model"] for p in chosen])
                self.fields[region] = ThinPlate(model * [1, -1], [p["art"] for p in chosen], 1e-4)

    def pixels(self, points, weights):
        """Pixels, and how far to trust them: a region this drawing has no points for takes no paint from it."""
        plane = plane_of(points, self.name)
        out, sure = np.zeros((len(points), 2)), np.zeros(len(points))
        for region, field in self.fields.items():
            use = weights[region] > 1e-3
            out[use] += field(plane[use]) * weights[region][use, None]
            sure[use] += weights[region][use]
        # Points of no known region still need a place to stand in front of others: the body's own map will do.
        lost = sure < 1e-3
        out[lost], total = self.fields[BODY](plane[lost]), np.where(lost, 1, sure)
        return out / total[:, None], smooth(sure, 0.7, 0.98)


def foreground(picture, box=None):
    """Where the drawing is the character: its alpha if it has one, else what differs from the backdrop at its border."""
    from scipy import ndimage
    if picture.shape[2] == 4 and (picture[..., 3] < 0.5).any():
        mask = picture[..., 3] > 0.8
    else:
        lab = srgb_to_lab(picture[..., :3])
        h, w = lab.shape[:2]
        # A painted backdrop is a gradient: fit a smooth one to the border rather than taking one colour.
        y, x = np.mgrid[0:h, 0:w]
        rim = np.zeros((h, w), bool)
        rim[:12], rim[-12:], rim[:, :12], rim[:, -12:] = True, True, True, True
        basis = np.stack([np.ones((h, w)), x / w, y / h, (x / w) ** 2, (y / h) ** 2], -1)
        flat, keep = basis[rim], np.ones(int(rim.sum()), bool)
        for _ in range(4):
            fit = np.linalg.lstsq(flat[keep], lab[rim][keep], rcond=None)[0]
            off = np.linalg.norm(lab[rim] - flat @ fit, axis=1)
            keep = off < max(3.0, 2.5 * np.median(off[keep]))
        mask = ndimage.binary_opening(np.linalg.norm(lab - basis @ fit, axis=2) > 9)
        labels, n = ndimage.label(mask)
        if n > 1:
            size = ndimage.sum(mask, labels, np.arange(1, n + 1))
            mask = np.isin(labels, 1 + np.flatnonzero(size > 0.02 * size.max()))
    if box:
        inside = np.zeros_like(mask)
        inside[box[1]:box[3], box[0]:box[2]] = True
        mask = mask & inside
    if not mask.any():
        raise ArtworkMatchError("Nothing in the drawing stands out from its backdrop inside the box")
    return mask


def _load(path):
    from PIL import Image
    with Image.open(path) as picture:
        return np.asarray(picture.convert("RGBA" if "A" in picture.getbands() else "RGB"), np.float32) / 255


def _blur(values, mask, sigma):
    from scipy import ndimage
    m = mask.astype(np.float32)
    blur = lambda a: ndimage.gaussian_filter(a, sigma, truncate=3, output=np.float32)   # noqa: E731
    under = np.maximum(blur(m), 1e-4)
    return np.stack([blur(values[..., k].astype(np.float32) * m) / under for k in range(values.shape[-1])], -1)


def _fade_out(sure, texel, reach):
    """Let the drawing's paint fade over the last few millimetres it covers instead of stopping at a line.

    Measured over the cloth only: the empty gaps between texture islands are not the drawing stopping.
    """
    return np.minimum(sure, smooth(_blur(sure[..., None], texel, reach)[..., 0], 0.3, 0.75))


def _colour_pairs(old, art, old_soft, art_soft, usable, around, count=8000):
    """Old colours and what the drawing makes of them.

    A trim never lands on exactly the same texels twice, so each stroke is looked for a little way round: the place
    where the drawing stands out from its cloth the way the old paint stood out from its own.
    """
    spots = np.flatnonzero(usable)
    if not len(spots):
        return np.zeros((0, 3)), np.zeros((0, 3))
    old, old_soft, art, art_soft = (a.reshape(-1, 3) for a in (old, old_soft, art, art_soft))
    stands_out = np.linalg.norm(old[spots] - old_soft[spots], axis=1) > 10
    take = lambda some, n: some[np.linspace(0, len(some) - 1, min(n, len(some))).astype(int)] if len(some) else some  # noqa: E731
    spots = np.r_[take(spots[~stands_out], count // 2), take(spots[stands_out], count // 2)]
    h, w = usable.shape
    y, x = np.divmod(spots, w)
    best, found = np.full(len(spots), np.inf), art[spots] - old[spots]
    want = old[spots] - old_soft[spots]
    steps = np.unique(np.round(np.linspace(-around, around, 9)).astype(int))
    for dy in steps:
        for dx in steps:
            yy, xx = y + dy, x + dx
            inside = (yy >= 0) & (yy < h) & (xx >= 0) & (xx < w)
            at = np.where(inside, yy * w + xx, spots)
            off = np.linalg.norm(art[at] - art_soft[at] - want, axis=1) + 4 * np.hypot(dx, dy) / max(around, 1)
            better = inside & usable.reshape(-1)[at] & (off < best)
            best[better], found[better] = off[better], (art[at] - old[spots])[better]
    known = best < 25                                                 # a stroke the drawing simply does not have
    return old[spots][known], found[known]


def _by_colour(old, near, change, reach=6.0):
    """What each old colour usually becomes, from pairs of old colour and change seen where the drawing paints.

    Judged stroke by stroke, so trim takes trim's change and the cloth beside it takes its own.
    """
    out = np.zeros_like(old)
    if not len(near):
        return out
    cells, back = np.unique(np.round(old / 2.5).astype(np.int32), axis=0, return_inverse=True)
    known = np.empty((len(cells), 3))
    for start in range(0, len(cells), 2000):
        far = ((cells[start:start + 2000, None] * 2.5 - near[None]) ** 2).sum(-1)
        # Never further than the closest colour there is: a cloth no drawing shows takes its nearest relative's change.
        w = np.exp(-(far - far.min(1, keepdims=True)) / reach ** 2)
        middle = (w @ change) / w.sum(1, keepdims=True)
        for _ in range(4):                                # strokes that landed on something else stop counting
            off = ((change[None] - middle[:, None]) ** 2).sum(-1)
            v = w / (1 + off / 25)
            middle = (v @ change) / v.sum(1, keepdims=True)
        known[start:start + 2000] = middle
    return known[back.ravel()]


def _spread(points, triangles, values, known, like, reach_cm=6.0):
    """Ease what is left of the difference beside the drawing's paint into the surface no drawing shows."""
    from scipy import sparse
    from scipy.sparse.linalg import spsolve
    if known.max(initial=0) < 0.2:
        return np.zeros_like(values)
    _, first, weld = np.unique(np.round(points, 5), axis=0, return_index=True, return_inverse=True)
    weld = weld.ravel()
    n = len(first)
    count = np.bincount(weld, minlength=n)
    total = np.maximum(np.bincount(weld, known, n), 1e-9)
    extra = values * known[:, None]
    value = np.stack([np.bincount(weld, extra[:, k], n) / total for k in range(3)], 1)
    sure = np.clip(np.bincount(weld, known, n) / count, 0, 1)
    colour = np.stack([np.bincount(weld, like[:, k], n) / count for k in range(3)], 1)
    t = weld[triangles]
    e = np.unique(np.sort(np.r_[t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]], 1), axis=0)
    e = e[e[:, 0] != e[:, 1]]
    place = points[first]
    length = np.maximum(np.linalg.norm(place[e[:, 0]] - place[e[:, 1]], axis=1), 1e-4)
    across = np.linalg.norm(colour[e[:, 0]] - colour[e[:, 1]], axis=1)
    w = np.maximum(np.exp(-(across / 12) ** 2) / length, 1e-4 * np.median(1 / length))
    graph = sparse.coo_matrix((np.r_[w, w], (np.r_[e[:, 0], e[:, 1]], np.r_[e[:, 1], e[:, 0]])), shape=(n, n)).tocsr()
    degree = np.asarray(graph.sum(1)).ravel()
    # Screened: a difference beside the drawing's paint fades out within a few centimetres instead of crossing the back.
    fade = degree * min((np.median(length) / (reach_cm / 100)) ** 2, 1)
    pull = sure * 30 * np.median(w)
    system = (sparse.diags(degree + pull + fade + 1e-9) - graph).tocsc()
    return np.stack([spsolve(system, pull * value[:, k]) for k in range(3)], 1)[weld]


class Drawing:
    """One view's picture ready to paint from: its character, its soft edge, and what of the model hides what."""

    def __init__(self, plan, name, moved, model, weights, edge_px):
        from scipy import ndimage
        view = plan["views"][name]
        art, small = _load(view["paint_from"]["path"]), _load(view["picture"]["path"])
        self.grow = art.shape[1] / small.shape[1]
        if abs(art.shape[0] / small.shape[0] - self.grow) > 1e-2 or self.grow < 1:
            raise ArtworkMatchError(f"views.{name}.paint_from is the same picture enlarged; its shape differs")
        mask = foreground(art, [int(round(v * self.grow)) for v in view["box"]] if "box" in view else None)
        self.art, self.weight, self.project = art[..., :3], view["weight"], Projection(plan, name, moved)
        h, w = mask.shape
        self.cover, self.covers = np.zeros((h, w), np.uint8), [c["by"] for c in view["covered"]]
        if view["covered"]:
            from PIL import Image, ImageDraw
            layer = Image.new("L", (w, h), 0)
            for number, cover in enumerate(view["covered"]):
                ImageDraw.Draw(layer).polygon([(x * self.grow, y * self.grow) for x, y in cover["outline"]], fill=number + 1)
            self.cover = np.asarray(layer)
        near, sure = np.full((h, w), np.inf), np.zeros((h, w))
        for part, share in zip(model.parts, weights):
            if model.material(part).get("alphaMode") == "BLEND":
                continue
            px, trust = self.project.pixels(part.points, share)
            ids, bary, depth = rasterize(px * self.grow, part.points @ self.project.look, part.triangles, (h, w))
            hit = depth < near
            near[hit], sure[hit] = depth[hit], (trust[part.triangles[ids[hit]]] * bary[hit]).sum(1)
        shown = np.isfinite(near)
        edge = max(1, int(round(edge_px * self.grow)))
        # Just outside something nearer (an arm in front of the hip) the drawing still shows its ink, not what is behind.
        self.near = ndimage.minimum_filter(np.where(shown, near, 1e6), size=2 * edge + 1)
        inward = ndimage.distance_transform_edt(mask)
        self.soft = smooth(inward, edge, 2 * edge + 1)
        # The light a painter runs along an outline belongs to the picture's lamp, not to the cloth.
        self.rim = 1 - smooth(inward, 2.5 * edge, 4 * edge)
        self.record = {"lands_on_character": round(float((mask & (sure > 0.5)).sum() / max((sure > 0.5).sum(), 1)), 4),
                       "art_pixels": [int(w), int(h)], "character_pixels": int(mask.sum())}

    def smeared(self, points, triangles, weights, trust) -> float:
        """How much of what this view paints comes from a sliver of drawing pulled more than three times too wide."""
        px, _ = self.project.pixels(points, weights)
        a, b = points[triangles[:, 1]] - points[triangles[:, 0]], points[triangles[:, 2]] - points[triangles[:, 0]]
        size = np.linalg.norm(a, axis=1)
        x = a / np.maximum(size, 1e-12)[:, None]
        along = (b * x).sum(1)
        tall = np.linalg.norm(b - along[:, None] * x, axis=1)
        good = (size > 1e-6) & (tall > 1e-6) & (trust[triangles].min(1) > 0.5)
        if not good.any():
            return 0.0
        p, q = px[triangles[:, 1]] - px[triangles[:, 0]], px[triangles[:, 2]] - px[triangles[:, 0]]
        first = p[good] / size[good, None]
        second = (q[good] - along[good, None] * first) / tall[good, None]
        least = np.linalg.svd(np.stack([first, second], 2), compute_uv=False)[:, 1]
        area = size[good] * tall[good]
        usual = np.median(np.linalg.svd(np.stack([first, second], 2), compute_uv=False)[:, 0])
        return float(area[least < usual / 3].sum() / area.sum())

    def seen(self, points, normals, weights, facing):
        """Pixel, trust 0..1, squareness and nearness to the drawing's outline, for surface points."""
        px, sure = self.project.pixels(points, weights)
        px = px * self.grow
        h, w = self.near.shape
        inside = (px >= 0).all(1) & (px[:, 0] < w) & (px[:, 1] < h)
        x, y = np.clip(px[:, 0], 0, w - 1).astype(int), np.clip(px[:, 1], 0, h - 1).astype(int)
        front = points @ self.project.look <= self.near[y, x] + 0.012
        square = -(normals @ self.project.look)
        for number, by in enumerate(self.covers):
            hidden = self.cover[y, x] == number + 1
            sure = np.where(hidden, sure * (weights[by] > 0.5) if by in weights else 0, sure)
        return (px, sure * inside * front * self.soft[y, x] * smooth(square, *facing), np.clip(square, 0, 1),
                self.rim[y, x])


def _texel_surface(points, triangles, uv, shape):
    """Which triangle owns each texel. Where layers share texels, the surface furthest out from the body wins."""
    h, w = shape
    corner = uv[triangles]
    corner = corner - np.floor(corner.min(1, keepdims=True) + 1e-6)
    flat = corner * [w, h]
    out = np.repeat(np.linalg.norm((points[triangles].mean(1) - np.median(points, 0))[:, :2], axis=1), 3)
    ids, bary, _ = rasterize(flat.reshape(-1, 2), -out, np.arange(flat.shape[0] * 3).reshape(-1, 3), (h, w))
    a, b = flat[:, 1] - flat[:, 0], flat[:, 2] - flat[:, 0]
    texels = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])
    metres = np.linalg.norm(np.cross(points[triangles[:, 1]] - points[triangles[:, 0]],
                                     points[triangles[:, 2]] - points[triangles[:, 0]]), axis=1)
    return ids, bary, float(np.sqrt(np.median(texels / np.maximum(metres, 1e-12))))


def paint(model: Model, buffer: bytearray, plan, moved, weights) -> dict:
    from scipy import ndimage

    options, doc, parts = plan["paint"], model.doc, model.parts
    names = {p.material for p in parts}
    missing = [m for m in options["materials"] if m not in names]
    if missing:
        raise ArtworkMatchError(f"The model shows no material named {missing}; it has {sorted(names)}")
    drawings = {name: Drawing(plan, name, moved.get(name), model, weights, options["edge_px"]) for name in plan["views"]}
    report, jobs = {"views": {k: d.record for k, d in drawings.items()}, "materials": {}}, []
    for name in options["materials"]:
        mine = [i for i, p in enumerate(parts) if p.material == name]
        info = model.material(parts[mine[0]]).get("pbrMetallicRoughness", {}).get("baseColorTexture")
        if info is None or any(parts[i].uv is None for i in mine):
            raise ArtworkMatchError(f"{name!r} has no base-colour texture to paint")
        index = doc["textures"][info["index"]]["source"]
        users = {m.get("name") for m in doc["materials"]
                 if (t := m.get("pbrMetallicRoughness", {}).get("baseColorTexture"))
                 and doc["textures"][t["index"]]["source"] == index}
        if users != {name}:
            raise ArtworkMatchError(f"{name!r} shares its picture with {sorted(users - {name})}; give it its own first")
        original = model.picture(parts[mine[0]])
        h, w = original.shape[:2]
        points, normals, uv = (np.concatenate([getattr(parts[i], k) for i in mine]) for k in ("points", "normals", "uv"))
        belongs = {k: np.concatenate([weights[i][k] for i in mine]) for k in weights[mine[0]]}
        start = np.cumsum([0] + [len(parts[i].points) for i in mine])
        triangles = np.concatenate([parts[i].triangles + s for i, s in zip(mine, start)])
        ids, bary, density = _texel_surface(points, triangles, uv, (h, w))
        texel = ids >= 0
        vertex, share = triangles[ids[texel]], bary[texel][..., None].astype(float)
        at, face = (points[vertex] * share).sum(1), (normals[vertex] * share).sum(1)
        face /= np.maximum(np.linalg.norm(face, axis=1, keepdims=True), 1e-12)
        part_of = {k: (v[vertex] * share[..., 0]).sum(1) for k, v in belongs.items()}
        total, colour, trust, rim = np.zeros(len(at)), np.zeros((len(at), 3)), np.zeros(len(at)), np.zeros(len(at))
        by_view, smeared = {}, {}
        for key, drawing in drawings.items():
            px, sure, square, edge = drawing.seen(at, face, part_of, options["facing"])
            strength = drawing.weight * sure * square ** 4
            colour += sample(drawing.art, px) * strength[:, None]
            total += strength
            rim += edge * strength
            trust = np.maximum(trust, sure)
            by_view[key] = round(float((sure > 0.5).mean()), 4)
            _, corner, *_ = drawing.seen(points, normals, belongs, options["facing"])
            smeared[key] = round(drawing.smeared(points, triangles, belongs, corner), 4)
        art, sure = np.zeros((h, w, 3)), np.zeros((h, w))
        art[texel] = colour / np.maximum(total, 1e-9)[:, None]
        sure[texel] = trust * (total > 1e-9)
        old = original[..., :3].astype(float)
        old_lab, art_lab = srgb_to_lab(old), srgb_to_lab(np.clip(art, 0, 1))
        sigma = float(np.clip(density * options["blend_cm"] / 100, 1, max(h, w) / 32))

        def difference(held):
            """How the drawing's cloth differs from the cloth already there, a centimetre or so at a time."""
            return (_blur(art_lab, held, sigma) - _blur(old_lab, held, sigma),
                    ndimage.gaussian_filter(held.astype(np.float32), sigma) > 0.15)

        kept = sum((part_of[k] for k, region in plan["regions"].items() if region["keep_paint"]), np.zeros(len(at)))
        sure[texel] *= 1 - smooth(kept, 0.2, 0.8)
        held, refused, old_soft = sure > 0.5, 0.0, _blur(old_lab, texel, sigma)
        change, reach = difference(held)
        if options["guard"] is not None and held.any():
            # A colour far from what is already there is the neighbouring garment, not this one, once the overall
            # difference between the drawing and the model is allowed for.
            usual = np.median(change[held & reach], 0)
            wrong = smooth(np.linalg.norm((change - usual) * [0.7, 1, 1], axis=2), options["guard"], options["guard"] * 1.6)
            refused = float(wrong[held].mean())
            # Near the outline the test is stroke by stroke, so rim light and backdrop go and the cloth stays.
            edge = np.zeros((h, w))
            edge[texel] = rim / np.maximum(total, 1e-9)
            stroke = np.linalg.norm((_blur(art_lab, sure > 0.02, 1.5) - old_soft - usual) * [0.7, 1, 1], axis=2)
            wrong = np.maximum(wrong, edge * smooth(stroke, options["guard"] * 0.4, options["guard"] * 0.8))
            sure = sure * (1 - wrong)
            held = sure > 0.5
            change, reach = difference(held)
        sure = _fade_out(sure, texel, max(sigma / 2, 1.5))
        fine_old, fine_art = _blur(old_lab, texel, 1.5), _blur(art_lab, sure > 0.02, 1.5)
        near, moved_to = _colour_pairs(fine_old, fine_art, old_soft, _blur(art_lab, sure > 0.5, sigma), sure > 0.7, sigma)
        # A colour the kept regions hold (bare skin) counts as seen and unchanged, so a stray strip of it keeps itself.
        stay = np.flatnonzero(kept > 0.9)
        stay = stay[np.linspace(0, len(stay) - 1, min(3000, len(stay))).astype(int)] if len(stay) else stay
        near = np.r_[near, fine_old[texel][stay]]
        moved_to = np.r_[moved_to, np.zeros((len(stay), 3))]
        u, v = (uv[:, 0] % 1 * w).astype(int).clip(0, w - 1), (uv[:, 1] % 1 * h).astype(int).clip(0, h - 1)
        jobs.append(dict(name=name, index=index, original=original, old=old, old_lab=old_lab, art=art, sure=sure,
                         texel=texel, vertex=vertex, share=share, kept=kept, points=points, triangles=triangles,
                         fine_old=fine_old, near=near, moved_to=moved_to, change=change, held=held, sigma=sigma,
                         at=(v, u), known=(held & reach)[v, u].astype(float), like=old_soft[v, u], by_view=by_view,
                         smeared=smeared, refused=refused))
    # Learned and eased over all the painted materials at once, so a seam between two of them stays shut.
    near, moved_to = (np.concatenate([j[k] for j in jobs]) for k in ("near", "moved_to"))
    for j in jobs:
        j["usual"] = np.zeros_like(j["old_lab"])
        j["usual"][j["texel"]] = _by_colour(j.pop("fine_old")[j["texel"]], near, moved_to)
        j["rest"] = (j.pop("change") - _blur(j["usual"], j.pop("held"), j["sigma"]))[j["at"]]
    start = np.cumsum([0] + [len(j["points"]) for j in jobs])
    rests = _spread(np.concatenate([j["points"] for j in jobs]),
                    np.concatenate([j["triangles"] + s for j, s in zip(jobs, start)]),
                    *(np.concatenate([j[k] for j in jobs]) for k in ("rest", "known", "like")))
    for job, begin, end in zip(jobs, start, start[1:]):
        _compose(doc, buffer, job, rests[begin:end], options, report)
    return report


def _compose(doc, buffer, job, rest, options, report):
    """The drawing where it is trusted, the old paint in the drawing's colours elsewhere; store the picture."""
    from PIL import Image
    from scipy import ndimage

    texel, original, old, sure = job["texel"], job["original"], job["old"], job["sure"]
    h, w = texel.shape
    toned = job["old_lab"].copy()
    shift = job["usual"][texel] + (rest[job["vertex"]] * job["share"]).sum(1)
    toned[texel] += shift * (1 - smooth(job["kept"], 0.2, 0.8))[:, None]
    keep = (smooth(ndimage.gaussian_filter(sure, 1.0), 0.05, 0.95) * (sure > 0))[..., None]
    new = np.where(texel[..., None], job["art"] * keep + lab_to_srgb(toned) * (1 - keep), old)
    # The gutter round every island takes its neighbour's paint, so no old colour shows at a seam.
    away, near = ndimage.distance_transform_edt(~texel, return_indices=True)
    fill = ~texel & (away <= max(8, max(h, w) // 256))
    new[fill] = new[near[0][fill], near[1][fill]]
    picture = np.clip(np.round(new * 255), 0, 255).astype(np.uint8)
    out = io.BytesIO()
    clear = original.shape[2] == 4 and bool((original[..., 3] < 1).any())
    if clear:
        alpha = np.round(original[..., 3:] * 255).astype(np.uint8)
        Image.fromarray(np.concatenate([picture, alpha], 2)).save(out, "PNG")
    else:
        Image.fromarray(picture).save(out, "JPEG", quality=options["jpeg_quality"], subsampling=0)
    buffer.extend(b"\0" * (-len(buffer) % 8))
    doc["bufferViews"].append({"buffer": 0, "byteOffset": len(buffer), "byteLength": len(out.getvalue())})
    buffer.extend(out.getvalue())
    doc["images"][job["index"]] = {**doc["images"][job["index"]], "bufferView": len(doc["bufferViews"]) - 1,
                            "mimeType": "image/png" if clear else "image/jpeg"}
    report["materials"][job["name"]] = {
        "size": [w, h], "from_the_drawing": round(float((sure[texel] > 0.5).mean()), 4), "by_view": job["by_view"],
        "smeared": job["smeared"], "refused_by_guard": round(job["refused"], 4), "typical_change_lab": np.round(np.median(shift, 0), 1).tolist()}


# ----------------------------------------------------------------------------------------------------------------- run
def run(source, plan_path, out_dir) -> dict:
    from . import artwork_review
    from .game_weight import compact

    source, out_dir = Path(source), Path(out_dir)
    plan = load_plan(plan_path)
    doc, binary = read_glb(source.read_bytes())
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ArtworkMatchError(f"{out_dir} is not empty; give each attempt its own folder")
    if doc.get("extensionsRequired"):
        raise ArtworkMatchError(f"The GLB needs {doc['extensionsRequired']}; export it uncompressed first")
    before = Model(copy.deepcopy(doc), binary)
    buffer, parts = bytearray(binary), load_parts(doc, binary)
    # Belonging is decided once, on the model the outlines were drawn on.
    weights = [region_weights(plan, p.points) for p in parts]
    report = {"schema": REPORT_SCHEMA, "source": str(source.resolve()), "source_sha256": sha256(source),
              "plan": plan["path"], "plan_sha256": plan["sha256"],
              "views": {k: {"picture": v["picture"], "paint_from": v["paint_from"]} for k, v in plan["views"].items()}}
    moved: dict[str, dict] = {}
    if plan["shape"]:
        fit = fit_shape(plan)
        report["shape"] = reshape(doc, buffer, parts, weights, fit)
        moved = carried_points(plan, fit, parts)
        doc["buffers"] = [{"byteLength": len(buffer)}]
    if plan["paint"]:
        report["paint"] = paint(Model(doc, bytes(buffer)), buffer, plan, moved, weights)
        doc["buffers"] = [{"byteLength": len(buffer)}]
    doc, packed = compact(doc, bytes(buffer))
    out_dir.mkdir(parents=True, exist_ok=True)
    output = out_dir / f"{source.stem}-matched.glb"
    output.write_bytes(write_glb(doc, packed))
    report["output"], report["output_sha256"] = str(output.resolve()), sha256(output)
    after = Model(*read_glb(output.read_bytes()))
    report["review"] = artwork_review.review(before, after, plan, report, moved, out_dir)
    report["status"] = "pending_visual_review"
    (out_dir / "match-artwork.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def add_cli(subcommands) -> None:
    command = subcommands.add_parser(
        "match-artwork", help="Fit a character to its drawing and paint it from that drawing, then check the likeness")
    command.add_argument("source", type=Path, help="Finished character GLB")
    command.add_argument("plan", type=Path, help=f"{PLAN_SCHEMA} JSON; with --guide, the drawing to mark points on")
    command.add_argument("out_dir", type=Path, help="New folder for the GLB, the report and the comparison sheets")
    command.add_argument("--guide", choices=sorted(VIEW_AXES), metavar="VIEW",
                         help="Only write gridded pictures of the model and the drawing, to read a plan's points from")


def run_cli(args) -> dict:
    if args.guide:
        from .artwork_review import guide
        return guide(args.source, args.plan, args.guide, args.out_dir)
    return run(args.source, args.plan, args.out_dir)
