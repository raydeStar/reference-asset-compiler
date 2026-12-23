# Match the artwork

*Type: stage reference and how-to*

`rac match-artwork` takes a finished character and the drawing it was made from, and closes the gap between them. It
moves the surface so the proportions meet the drawing's, lays the drawing's own paint wherever the drawing shows the
surface, recolours the rest to agree, and then draws artwork, before and after side by side and checks them.

It works on the GLB itself: no Blender, no engine and no graphics card. A 4096 outfit takes some minutes on the CPU.
Only positions, normals, face-shape offsets and the listed base-colour pictures change. Face shapes, skeletons, skin
weights, animations and every other texture are carried through, and the report proves it by comparing both files.

## The routine

1. **Gather the drawings.** Best is front, side and back of one design, drawn straight on, in even light, with the same
   costume in each, plus a sharp face close-up. Two drawings that disagree cannot both be matched. Where a passed
   feature differs from the drawing (an eye colour, a scar, a bare hand), the passed feature wins: keep it out of the plan.
2. **Make the guides**, one per drawing:

   ```powershell
   python -m reference_asset_compiler.cli match-artwork <model.glb> <drawing.png> <guide-folder> --guide front
   ```

   The model gets a red grid in metres, the drawing a blue grid in its own pixels.
3. **Write the plan.** Pair points a person would call the same place: strap ends, buckle corners, hem corners, knots,
   pocket corners, cuff edges, soles. Thirty to sixty for a whole front is normal. Spread them; the surface between two
   points follows both.
4. **Run it**, into a new folder each time:

   ```powershell
   python -m reference_asset_compiler.cli match-artwork <model.glb> <plan.json> <attempt-folder>
   ```

5. **Read `flags` in `match-artwork.json`**, then open every picture: `likeness-*.png`, `all-sides.png`,
   `expressions.png`. Change the plan, run again. No flags means the known faults were looked for and not found. It says
   nothing about taste, and it is never the artist's approval.

## The plan

```json
{
  "schema": "reference-asset-compiler.match-artwork-plan.v1",
  "regions": {
    "head": {"outline": [[-0.3, 1.8], [0.3, 1.8], [0.3, 1.47], [-0.3, 1.47]], "anchor": [0, 1.45], "keep_paint": true}
  },
  "views": {
    "front": {
      "picture": {"path": "turnaround.png", "sha256": "<optional; refused if the file differs>"},
      "paint_from": {"path": "turnaround-x4.png"},
      "box": [320, 15, 680, 945],
      "points": [
        {"name": "buckle left", "model": [-0.036, 1.123], "art": [480, 336]},
        {"name": "cuff outside", "model": [-0.149, 0.435], "art": [412, 697], "fit": "height"}
      ],
      "covered": [{"by": "hair", "outline": [[508, 150], [526, 150], [524, 196], [510, 190]]}]
    }
  },
  "shape": {"max_move_cm": 6},
  "paint": {"materials": ["Outfit"]},
  "review": {"close_box": [-0.22, 0.86, 0.22, 1.30], "expressions": {"shout": {"jawOpen": 1}}}
}
```

| Field | Meaning |
|---|---|
| `views` | `front`, `left`, `right`, `back`. `model` is `[across, height]` in metres off the red grid, `art` is `[x, y]` off the blue one. |
| `box` | The part of the picture holding this figure, when a sheet shows several. |
| `paint_from` | The same picture enlarged and sharpened. Points stay in the original's pixels. |
| `fit` | What a front point asks of the shape. `both`; `height` where only the pose differs sideways (legs apart in the drawing); `none` to leave the surface and only place paint. Every point places paint. |
| `regions` | Outlines drawn on the **front** guide. A region keeps its own shape and slides with the body at its `anchor`. Use one for the head, and one for each arm that hangs in the drawing and stands out on the model. |
| `keep_paint` | This region is never repainted or recoloured: bare skin, a passed face, an accessory the drawing lacks. |
| a point's `region` | Three or more points on a region let the drawing paint it in its own pose, such as a bracer on a lowered arm. |
| `covered` | Outlines on the **drawing** where something hides the body: loose hair, a hanging arm. `by` names the region it belongs to, which may still use it, or anything else, which nothing may. |
| `shape` | Leave out to paint only. `max_move_cm` caps every move. Front points only; side views place paint. |
| `paint.materials` | The only materials that change. |
| `paint.facing` | `[none, full]`, default `[0.35, 0.65]`. Raise it when paint looks stretched at the sides. |
| `paint.guard` | Default 24. How different the drawing's colour may be from the cloth already there. Lower refuses more; `null` turns it off, for a garment that really changes colour. |
| `paint.edge_px` | Default 3. How much of the drawing's outline to leave out, in the original's pixels. |

## What it does

- **Shape.** One scale and place for the whole drawing, then a smooth field through the points. The feet stay on the
  floor. Normals and face shapes go through the same field. It refuses points that would fold the surface and names where.
- **A rig.** A rigged model is refused with `shape`, because the bones would stay behind: fit first, rig after. Painting
  a rigged model is fine.
- **Paint.** A surface takes the drawing only where it faces the view, nothing hides it, and the colour belongs to that
  garment. Near the drawing's outline it also drops rim light and backdrop, which belong to the picture's lamp.
- **Everything else** takes the change its cloth made where the drawing could see it, and keeps its own detail. A colour
  held by a kept region, such as skin, counts as unchanged everywhere.

## Reading the flags

| Flag starts with | Do |
|---|---|
| `Shape: point ... asks for` | The pair is wrong, or the pose differs there: `fit: height` or `none`. |
| `Shape: ... turned inside out` | Two neighbours disagree, or a region edge cuts through a small loose part. Let the part follow the body with `fit: none`. |
| `Paint: ... lands outside the character` | Add points along the outline that misses, or a region for a part in another pose. |
| `Paint: the guard refused` | Points out of place, or something covers the body in the drawing: outline it under `covered`. |
| `Paint: ... stretched thin` | Raise `paint.facing`, or correct the points there. |
| `Poke-through` | A layer that hid another moved aside. Give both the same points. |
| `Carried through` | Stop. Something changed that the plan does not list. |

## Not covered

It cannot add what the model does not have: a missing collar, a longer tail or another hairstyle needs new geometry
first. It does not find the points by itself. A side no drawing shows is recoloured, not drawn.
