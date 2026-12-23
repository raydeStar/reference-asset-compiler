"""The pictures and checks behind `rac match-artwork`: gridded guides to mark points on, and the likeness review."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .flat_view import Model, plane_of
from .polish_glb import read_glb

INK, PAPER = (32, 30, 34), (240, 235, 225)


def _font(size):
    from PIL import ImageFont
    return ImageFont.load_default(size=size)


def _image(array):
    from PIL import Image
    return Image.fromarray(np.clip(np.round(np.asarray(array)[..., :3] * 255), 0, 255).astype(np.uint8))


def _rulers(picture, steps, scale, origin, flip, line, text):
    """Grid lines over a picture. `origin` is the value at its top left corner; `flip` where heights grow upward."""
    from PIL import ImageDraw
    draw = ImageDraw.Draw(picture, "RGBA")
    step = next((s for s in steps if s * scale >= 34), steps[-1])
    for axis, span in enumerate(picture.size):
        ends = sorted((origin[axis], origin[axis] + (-1 if flip and axis else 1) * span / scale))
        for k in range(int(np.ceil(ends[0] / step)), int(ends[1] // step) + 1):
            at = abs(k * step - origin[axis]) * scale
            strong = k % 5 == 0
            draw.line([(at, 0), (at, picture.height)] if axis == 0 else [(0, at), (picture.width, at)],
                      fill=(*line, 180 if strong else 75), width=2 if strong else 1)
            if strong or step * scale > 60:
                draw.text((at + 3, 2) if axis == 0 else (3, at + 1), f"{k * step:.2f}" if flip else str(k * step),
                          fill=text, font=_font(20), stroke_width=2, stroke_fill=(255, 255, 255))
    return picture


def guide(source, drawing, view, out_dir) -> dict:
    """The model with rulers in metres and the drawing with rulers in its own pixels: each whole, then close up."""
    from PIL import Image

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    model = Model(*read_glb(Path(source).read_bytes()))
    written = {}

    def save(name, picture):
        path = out_dir / f"guide-{view}-{name}.png"
        picture.save(path)
        written[name] = str(path)

    def sheet(frame):
        corner = (frame.centre[0] - frame.size[0] / 2 / frame.scale, frame.centre[1] + frame.size[1] / 2 / frame.scale)
        return _rulers(_image(model.draw(view, frame)[0]), (0.01, 0.02, 0.05, 0.1, 0.2), frame.scale, corner, True,
                       (200, 30, 30), (150, 0, 0))

    save("model", sheet(model.frame(view, (1400, 2000))))
    drawn = Image.open(drawing).convert("RGB")
    grow = max(1.0, 2000 / max(drawn.size))
    save("drawing", _rulers(drawn.resize((round(drawn.width * grow), round(drawn.height * grow)), Image.LANCZOS),
                            (5, 10, 20, 50, 100, 200, 500), grow, (0, 0), False, (0, 200, 255), (0, 40, 90)))
    plane = np.concatenate([plane_of(p.points, view) for p in model.parts])
    lo, hi = plane.min(0), plane.max(0)
    for k in range(4):                         # overlapping quarters, feet last
        top = -lo[1] - (hi[1] - lo[1]) * k * 0.24
        save(f"model-{k + 1}", sheet(model.frame(view, (1600, 1300), 1.02,
                                                 (lo[0], top - (hi[1] - lo[1]) * 0.28, hi[0], top))))
    return {"model": str(source), "drawing": str(drawing), "view": view, "written": written,
            "next": "Read matching points: 'model' is [across, height] in metres from the red grid, 'art' is [x, y] in "
                    "the drawing's pixels from the blue grid"}


# ----------------------------------------------------------------------------------------------------- likeness review
EXPRESSIONS = {
    "eyes closed": {"eyeBlinkLeft": 1, "eyeBlinkRight": 1},
    "smile": {"mouthSmileLeft": 0.8, "mouthSmileRight": 0.8, "cheekSquintLeft": 0.4, "cheekSquintRight": 0.4},
    "angry": {"browDownLeft": 1, "browDownRight": 1, "noseSneerLeft": 0.4, "noseSneerRight": 0.4},
    "surprised": {"browInnerUp": 1, "browOuterUpLeft": 0.8, "browOuterUpRight": 0.8, "eyeWideLeft": 0.7,
                  "eyeWideRight": 0.7, "jawOpen": 0.3},
    "shout": {"jawOpen": 0.8, "mouthUpperUpLeft": 0.3, "mouthUpperUpRight": 0.3},
}
SIDES = ("front", "left", "right", "back")


def _sheet(rows, title, path, *, note=""):
    """Rows of (label, picture) cells under a title. Every picture in a row has one height."""
    from PIL import Image, ImageDraw
    gap, head, strip = 12, 62, 40
    width = max(sum(c[1].width + gap for c in row) for row in rows) + gap
    height = head + sum(max(c[1].height for c in row) + strip + gap for row in rows)
    page = Image.new("RGB", (width, height), PAPER)
    draw = ImageDraw.Draw(page)
    draw.text((gap, 10), title, fill=INK, font=_font(32))
    if note:
        draw.text((gap + draw.textlength(title, font=_font(32)) + 24, 20), note, fill=(105, 98, 92), font=_font(20))
    y = head
    for row in rows:
        x = gap
        for label, picture in row:
            draw.text((x + 2, y + 4), label, fill=INK, font=_font(24))
            page.paste(picture, (x, y + strip))
            x += picture.width + gap
        y += max(c[1].height for c in row) + strip + gap
    page.save(path)
    return str(path)


def _artwork(view, frame):
    """The drawing in the same frame as a render: the body's own scale and place, but none of the local warping."""
    from PIL import Image
    points = [p for p in view["points"] if p["region"] == "body"]
    model = frame.pixels(np.array([[p["at"][0], -p["at"][1]] for p in points]))
    art = np.array([p["art"] for p in points])
    m, a = model - model.mean(0), art - art.mean(0)
    scale = (m * a).sum() / (m ** 2).sum()
    move = art.mean(0) - scale * model.mean(0)
    with Image.open(view["paint_from"]["path"]) as picture, Image.open(view["picture"]["path"]) as small:
        grow = picture.width / small.width
        return picture.convert("RGB").transform(frame.size, Image.AFFINE, (scale * grow, 0, move[0] * grow, 0, scale * grow,
                                                                     move[1] * grow), Image.BICUBIC)


def _shares(shown, count):
    return np.bincount(shown[shown >= 0].ravel(), minlength=count) / max((shown >= 0).sum(), 1)


def _head_box(model):
    """Round everything that carries a face shape, seen from the front."""
    faces = [plane_of(p.points[_moving(model, p)], "front") for p in model.parts if p.morphs]
    faces = [f for f in faces if len(f)]
    if not faces:
        return None
    p = np.concatenate(faces)
    lo, hi = p.min(0), p.max(0)
    grow = 0.12 * (hi - lo).max()
    return [lo[0] - grow, -hi[1] - grow, hi[0] + grow, -lo[1] + grow]


def _largest(model, count):
    """The face shapes that move the surface furthest: what to look at when the names are not the usual ones."""
    from .polish_glb import accessor
    reach = {}
    for part in model.parts:
        for name, k in part.morphs.items():
            target = part.primitive["targets"][k]
            if "POSITION" in target:
                far = float(np.abs(accessor(model.doc, model.binary, target["POSITION"])).max())
                reach[name] = max(reach.get(name, 0), far)
    return sorted(reach, key=reach.get, reverse=True)[:count]


def _moving(model, part):
    from .polish_glb import accessor
    moving = np.zeros(len(part.points), bool)
    for target in part.primitive.get("targets", []):
        if "POSITION" in target:
            moving |= np.abs(accessor(model.doc, model.binary, target["POSITION"])).max(1) > 1e-4
    return moving


def carried(before: Model, after: Model, painted) -> dict:
    """What had to survive, counted on both files."""
    def summary(model):
        doc = model.doc
        return {"parts": [(p.mesh, p.material, len(p.points), len(p.triangles)) for p in model.parts],
                "face_shapes": {f"{p.mesh}/{p.material}": list(p.morphs) for p in model.parts},
                "nodes": [n.get("name") for n in doc["nodes"]], "materials": [m.get("name") for m in doc.get("materials", [])],
                "skeletons": [len(s["joints"]) for s in doc.get("skins", [])],
                "animations": [(a.get("name"), len(a["channels"])) for a in doc.get("animations", [])]}

    old, new = summary(before), summary(after)
    paint = {}
    for a, b in zip(before.parts, after.parts):
        if a.material not in painted and before.picture(a) is not None:
            paint[a.material] = bool(np.array_equal(before.picture(a), after.picture(b)))
    return {"unchanged": {k: old[k] == new[k] for k in old}, "other_paint_unchanged": paint,
            "face_shapes": max((len(v) for v in new["face_shapes"].values()), default=0),
            "skeletons": new["skeletons"], "animations": len(new["animations"])}


def _flags(before, after, plan, report, shown, faces):
    """Plain sentences: what looks wrong, where, and which line of the plan to change."""
    flags = []
    shape = report.get("shape", {})
    for name in shape.get("held_back", []):
        flags.append(f"Shape: point {name!r} asks for {shape['asked_cm'][name]} cm, more than max_move_cm. Check the point "
                     "first; if the pose differs there, give it \"fit\": \"height\"")
    if shape.get("left_over_cm", 0) > 1:
        flags.append(f"Shape: the surface misses a point by {shape['left_over_cm']} cm; two nearby points may disagree")
    for a, b in zip(before.parts, after.parts):
        t = a.triangles
        old = np.cross(a.points[t[:, 1]] - a.points[t[:, 0]], a.points[t[:, 2]] - a.points[t[:, 0]])
        new = np.cross(b.points[t[:, 1]] - b.points[t[:, 0]], b.points[t[:, 2]] - b.points[t[:, 0]])
        area = np.linalg.norm(old, axis=1) * 5e3                       # square centimetres; slivers flip harmlessly
        turned = (old * new).sum(1) < 0
        if area[turned].sum() > 1:
            at = b.points[t[turned]][np.argmax(area[turned])].mean(0)
            flags.append(f"Shape: {area[turned].sum():.1f} square cm of {a.mesh}/{a.material} turned inside out, most of it "
                         f"near across {at[0]:.2f}, height {at[2]:.2f}; the points there disagree")
    paint = report.get("paint", {})
    for name, view in paint.get("views", {}).items():
        if view["lands_on_character"] < 0.93:
            flags.append(f"Paint: {1 - view['lands_on_character']:.0%} of the body lands outside the character in the {name} "
                         "drawing; add points along the outline that misses, or a region for a part posed differently")
    for name, material in paint.get("materials", {}).items():
        if material["refused_by_guard"] > 0.12:
            flags.append(f"Paint: the guard refused {material['refused_by_guard']:.0%} of the drawing on {name}: its colours "
                         "belong to something else. Move the points there, or outline what hides the body under \"covered\"")
        for view, share in material["smeared"].items():
            if share > 0.03:
                flags.append(f"Paint: {share:.0%} of what the {view} drawing paints on {name} is stretched thin; raise "
                             "paint.facing or correct the points there")
    for where, (old, new) in {**shown, **faces}.items():
        for part, a, b in zip(before.parts, old, new):
            if b - a > max(0.004, 1.0 * a) and a < 0.1:
                flags.append(f"Poke-through: from {where}, {part.mesh}/{part.material} shows {b:.1%} of the picture, {a:.1%} "
                             "before. Something that hid it moved aside")
    return flags


def review(before: Model, after: Model, plan, report, moved, out_dir) -> dict:
    out_dir = Path(out_dir)
    pictures, shown, faces = {}, {}, {}
    tall = 1300
    count = len(before.parts)
    sides = {}
    for view in SIDES:
        frame = before.frame(view, (int(tall * 0.62), tall))
        old, old_ids = before.draw(view, frame)
        new, new_ids = after.draw(view, frame)
        sides[view] = (frame, _image(old), _image(new))
        shown[f"the {view}"] = (_shares(old_ids, count), _shares(new_ids, count))
    for name, view in plan["views"].items():
        frame, old, new = sides[name]
        marked = {**view, "points": [{**p, "at": moved.get(name, {}).get(p["name"], p["model"])} for p in view["points"]]}
        pictures[f"likeness-{name}"] = _sheet(
            [[("Artwork", _artwork(marked, frame)), ("Before", old), ("After", new)]],
            f"Likeness, {name}", out_dir / f"likeness-{name}.png", note="same scale, no lighting")
        box = plan["review"].get("close_box") if name == "front" else None
        if box:
            close = before.frame(name, (1000, 1000), 1.0, box)
            pictures["likeness-close"] = _sheet(
                [[("Artwork", _artwork(marked, close)), ("Before", _image(before.draw(name, close)[0])),
                  ("After", _image(after.draw(name, close)[0]))]], "Likeness, close", out_dir / "likeness-close.png")
    half = {k: [p.resize((p.width * 3 // 4, p.height * 3 // 4)) for p in v[1:]] for k, v in sides.items()}
    pictures["all-sides"] = _sheet([[(f"{word}: {k}", half[k][n]) for k in SIDES] for n, word in enumerate(("Before", "After"))],
                                   "Every side", out_dir / "all-sides.png",
                                   note="the drawing shows only " + " and ".join(plan["views"]))
    box = _head_box(before)
    if box:
        has = {n for p in before.parts for n in p.morphs}
        asked = (plan["review"].get("expressions")
                 or {k: v for k, v in EXPRESSIONS.items() if next(iter(v)) in has}
                 or {name: {name: 1} for name in _largest(before, 5)})
        rows = [[], []]
        moved_box = _head_box(after)
        for label, shapes in {"neutral": {}, **asked}.items():
            ids = []
            for row, model, where in zip(rows, (before, after), (box, moved_box)):
                picture, seen = model.draw("front", model.frame("front", (460, 560), 1.0, where), shapes)
                row.append((f"{'Before' if model is before else 'After'}: {label}", _image(picture)))
                ids.append(_shares(seen, count))
            faces[f"the face, {label}"] = tuple(ids)
        pictures["expressions"] = _sheet(rows, "Expressions", out_dir / "expressions.png",
                                         note="the face shapes in the file, before and after")
    kept = carried(before, after, (plan["paint"] or {}).get("materials", []))
    flags = _flags(before, after, plan, report, shown, faces)
    flags += [f"Carried through: {k} differs from the source file" for k, same in kept["unchanged"].items() if not same]
    flags += [f"Carried through: the paint of {k} changed though the plan does not list it"
              for k, same in kept["other_paint_unchanged"].items() if not same]
    return {"pictures": pictures, "carried_through": kept, "flags": flags,
            "look_at": ["Does the after picture sit closer to the artwork than the before, in outline and in colour?",
                        "On every side: smears, one garment's colour on another, a visible line where the drawing's paint ends?",
                        "In every expression: do the lids close, and does nothing show through?"]}
