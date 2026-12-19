# Game weight

*Type: stage reference*

`rac game-weight` takes a finished, painted character made of many parts (a portrait-finished head, an outfit, hands,
card hair, teeth and tongue) down to a game budget, part by part, keeping what a reduction usually loses: the paint,
the UV seams, the face rig's morph targets and the ink outlines.

```powershell
python -m reference_asset_compiler.cli game-weight <finished.glb> <plan.json> <out.glb> `
    --python <interpreter with PyMeshLab> --blender <blender.exe>
```

The report is written beside the output (`<out>.game-weight.json`); a scratch folder of per-part files beside it
(`<out>-parts/`). Nothing is changed in the source. The stage runs on the CPU.

## The plan

```json
{
  "schema": "reference-asset-compiler.game-weight-plan.v1",
  "parts": {"Ennix | C portrait and throat": 14000, "Coat": 11000, "hair-crown-and-nape": 7000},
  "outline_mm": {"Ennix | C portrait and throat": 1.6, "Coat": 2.56},
  "free_seams": ["Coat"],
  "rebake": ["Coat"],
  "rebake_maps": {"colour_size": 4096, "data_size": 2048, "quality": 90},
  "decimator": {"hair-crown-and-nape": "blender"},
  "drop_outlines": []
}
```

| Field | Meaning |
|---|---|
| `parts` | Mesh name to its triangle goal. Parts left out are copied as they are. |
| `outline_mm` | The width of each part's ink outline shell, rebuilt from the reduced part. Read the source's own widths from its portrait-finish receipt; Ennix K's are portrait look I's table times 1.6. |
| `drop_outlines` | Parts whose shell is not rebuilt. |
| `free_seams` | Parts whose UV seams may collapse. Everything else keeps every seam. |
| `rebake` | Parts re-baked from the dense part onto a fresh atlas after reduction (`rebake_dense_maps.py --uv-layout fresh`, then `compress_textures.py`). Each must be planned and must not use the Blender decimator. |
| `decimator` | `meshlab` (default) or `blender` per part. |

## How a part is reduced

- **MeshLab, seams locked** (the default). The part's used vertices are welded by position, so the decimator sees one
  surface; every point on a UV seam is locked, and only a triangle whose three points are all free may collapse
  (`compute_selection_transfer_vertex_to_face(inclusive=True)`; the non-inclusive transfer selected nearly every face
  and let 123 of the head's 355 seam points move). The collapse keeps original vertex positions
  (`optimalplacement=False`), so each output vertex is a source vertex.
- **Mapping back.** Each output corner takes the source vertex it came from, choosing between the copies on either
  side of a seam by UV; a corner whose island differs from the rest of its triangle's moves to its point's copy on
  that island. UVs, normals, colours and every morph target are then read from the source exactly. The report counts
  `uv_exact_corners`, `seam_repicked_corners` and `island_crossing_triangles` (a triangle whose corners lie on
  different UV islands, which smears paint across the seam).
- **Blender** (`scripts/blender/decimate_part.py`) collapses with `delimit={'UV','MATERIAL','SEAM'}` and reaches the
  goal exactly; it moves vertices, so it refuses a part with morphs. Card hair needs it: locked MeshLab stopped at
  23,000 triangles on Ennix's crown, and free MeshLab put a third of the hair's paint more than 64 texels away. A
  collapse interpolates the merged vertex's UV, and on curved cards that can land just past the island (Ennix's
  crown reached u 1.0085, four UV loops outside 0-1 at the rig gate, sampling the far side of the atlas), so every
  UV is held to the range the part used before (`uv_clamped_loops` in the part's report; 125 on the crown).
- **Free seams and a re-bake.** A garment whose seams cannot hold the budget (Ennix's coat stopped at 45,408 with them
  locked) is reduced with free seams and its maps re-baked from the dense part onto a fresh atlas. The re-baked
  material keeps the source material's textureless extensions (sheen, specular).

## The report

Per part: triangles before and after, distance to the source (mean and max mm), the counters above, and `paint`:
seven barycentric samples per source triangle, matched to the nearest same-facing point on the result, compared for
UV (texels at 2048, when the layout is the same) and for colour on images blurred in 8-texel blocks
(`colour_p95`, `colour_share_over_32`, on a 0-255 scale). For a re-baked part, `rebaked` adds the ray coverage, the
map bytes and the worst map PSNR. Card hair scores noisily on colour, because neighbouring cards carry different
streaks; compare reductions of the same hair against each other rather than against a threshold.

## Ennix K, 2026-12-19

`work/ennix-game-weight-20261219/plan-v3.json` on `Ennix-K-face.glb` (rac4): 905,021 triangles to 73,840 solid (the
hero tier's 70,000, under its 80,000 ceiling) plus 63,172 of ink shells; 46.6 MB; 14 minutes.

- The head: 64,632 to 14,000, max 2.99 mm, every seam kept, no island crossings, all 69 morphs exact.
- Coat, trousers, boots and hands re-baked: ray coverage 99.2-99.99%, worst map 35.6-44.3 dB; the coat's maps 23 MB
  before compression, 3.95 MB after.
- Hair: Blender's collapse to 7,000 and 2,500, UV p95 5.3 texels on the directional hair.
- The sleeve insignia scores colour p95 76 at every reduction tried, the same as locked; to be looked at in fixed
  views before it is called a reduction fault.

## Not decided here

The ink shells mirror their parts one for one, so they double the triangle count. The hero budget counts everything
the skeletal mesh ships, so Ennix with shells is about 137,000 against 80,000. Whether shells count, are waived (with
an approver), are built coarser, or are replaced by an outline drawn by the game is the artist's call; see STATUS.md.
