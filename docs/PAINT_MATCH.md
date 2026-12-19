# Paint match

*Type: stage reference*

`rac paint-match` brings a finished character's garment colours to the authority artwork's without repainting them.
Generated and re-painted textures drift: Ennix's coat came out a saturated navy where the turnaround paints a slate,
and his coat, trousers and boots were 20-30% darker in linear light than the artwork's.

```powershell
python -m reference_asset_compiler.cli paint-match <finished.glb> <plan.json> <out.glb>
```

The report is written beside the output (`<out>.paint-match.json`). Only base-colour textures change; geometry, rig,
morphs and every other texture are carried over. The stage runs on the CPU in about a minute.

## The plan

```json
{
  "schema": "reference-asset-compiler.paint-match-plan.v1",
  "authority": {"path": "<artwork, relative to the plan>", "sha256": "<refused if the file differs>"},
  "materials": {
    "Coat repaired cloth": {"swatches": [[1650, 215, 1690, 290], [335, 325, 370, 410]]},
    "Ennix_hand_l skin": {"like": "Portrait skin | umber brows"}
  },
  "strength": 1.0,
  "detail_ab": 14,
  "trim": [10, 90]
}
```

| Field | Meaning |
|---|---|
| `swatches` | Boxes `[x0, y0, x1, y1]` in the authority's pixels where the material is seen plainly. Keep them off patches, edging, seams, buttons and strong shadow. |
| `like` | Instead of swatches: another material of the model, as seen (base colour x factor x vertex colour, sampled over its surface by area). It must not be graded in the same plan. |
| `strength` | 0 changes nothing; 1 meets the target. |
| `detail_ab` | How far (in a\*b\*) from the material's own colour the colour shift reaches. Detail painted in other colours keeps its hue. |
| `trim` | Lightness percentiles kept when taking a median, on both sides: drops seams, glints and stray pixels. |

## What it does

For each material it measures the trimmed median CIELAB colour of the texels its UVs cover and of its target, then
grades the texture:

- **Lightness** by a power curve on L\*, which moves the median to the target and keeps the order of every value, so
  brush strokes, folds and painted light keep their contrast.
- **Colour** by a shift in a\*b\* that is full near the material's own colour and fades with distance from it.

It refuses a material that shares its image with another, transforms its UVs, or is tinted by vertex colour or a
base-colour factor (grading the texture alone would miss what it shows). The report gives each material's colour
before, target and after in L\*a\*b\* and linear luminance, and the distance left (`delta_e_after`).

## Not covered

Detail the authority does not have, such as Ennix's cyan stitching across the back of the coat, is kept as it is:
it is the same teal as the artwork's patches, so a colour rule cannot tell them apart. Skin is left alone unless a
plan names it; a painted face's colour was set by the artist's look review.
