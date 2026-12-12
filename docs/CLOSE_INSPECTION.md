# Close surface inspection

Use these checks on an acquired prop when the player can lean close to it.
They run on the CPU. They do not edit the model under inspection or record
a human decision. All new controls are optional. Keep a new output directory
for each attempt.

## 1. Inspect the delivered maps

Choose up to six visible points from the clay guides. Use the GLB mesh's local
coordinates in metres. The axis points from the target towards the camera.
Choose the up vector to keep the feature upright. For comparison, use a
previous GLB with identical triangle positions, UVs, normals and tangents.

```powershell
$source = 'finish.glb'
$before = 'previous.glb'
@{
    schema = 'rac.close-inspection.v1'
    source_sha256 = (Get-FileHash $source).Hash.ToLowerInvariant()
    acquisition_provenance = 'Registered bench worktop on the same acquired mesh'
    before = $before
    before_sha256 = (Get-FileHash $before).Hash.ToLowerInvariant()
    resolution = 384
    anchors = @(
        @{name='worktop'; center=@(-.56,0,-.34); axis=@(0,0,-1); up=@(0,-1,0)
          grain_reason='Long fibres follow the boards'}
    )
} | ConvertTo-Json -Depth 8 | Set-Content -Encoding utf8NoBOM close.json
rac run-stage inspect-surface --source $source --textures close.json --output review/maps.json --report review/receipt.json
```

This PowerShell 7 example uses the repair bench's local frame. Relative paths
in a recipe resolve beside it. Omit both before fields for one revision.
Use a single opaque PBR primitive with embedded UV0 maps, unit physical scale,
no vertex tint and no active deformation. For the bandwidth check install
the repository's `tools` extra. Use the ordinary geometry-only inspection on
more complex assets and inspect each required view in the target viewer.

Open `review/maps.views/index.html`. Each row shows an orthographic window
matching the width of a 50° view at 15 cm, 35 cm, 1 m or 3 m. The renderer
samples the GLB directly in UV space without streaming, mip selection or
engine lighting. It examines the nearest surface along that axis. Verify
that the target is visible and the camera has not landed on another part.
The companion JSON records the input hashes, files, warnings and suggested
actions. Use `resolution` from 256 to 1024 and keep it fixed for comparisons.

| Optional control | When to use it |
|---|---|
| Top-level `mask` and `mask_sha256`, with `id` on an anchor | Inspect just one class in the same registered L or indexed PNG. The mask uses nearest IDs. A three-pixel inset keeps neighbouring finishes out of the metrics. |
| `protected: true` | Compare an unchanged part against a bound before file at the same scale. Pink marks changes above two 8-bit levels in colour or response, or the corresponding normal component difference. Recompression can also trigger this warning. |
| `compare_lines: true` | Compare consecutive paint stages on the same reference. Red marks directional additions. New plank joints and changed donors can also produce lines. The standalone section checker accepts `--axis both`. |
| `grain_reason` | Document inherently directional grain. This skips the stretch heuristic only. |
| `pair_with` | Name an earlier, aligned camera on a **different** face. Checks for repeated or horizontally mirrored fine detail. Avoid overlapping views of the same face. |

Treat flags as reasons to look. Suggested starting thresholds are a roughness
5th–95th percentile range below 0.01, 90th percentile tangent tilt below 1°,
fine luminance RMS below 1.2 on an 8-bit scale, near-white coverage of 0.5%,
line candidates above 1%, directional detail ratio over 1.5 or paired detail
correlation of at least 0.97. Fewer than 256 selected pixels means insufficient
area. A missing proportion or pair score gives no evidence for that check.
No score can establish how much of a stain is painted light.

## 2. Move the light and change distance

Use `player_views` in the existing `polish-review` recipe. Each entry takes
`name`, `center` and `axis` in **glTF world coordinates** like the existing
close-ups. Apply node transforms first. For example, the bench node rotates
its local axes. This second view looks obliquely across its surface.

```powershell
@{
    schema = 'reference-asset-compiler.polish-review-recipe.v1'
    source_sha256 = (Get-FileHash $source).Hash.ToLowerInvariant()
    player_views = @(@{name='worktop'; center=@(-.56,.338,0); axis=@(-.68,.52,.42)})
    resolution = 512
    samples = 4
    moving_light = $true
} | ConvertTo-Json -Depth 8 | Set-Content -Encoding utf8NoBOM lights.json
rac run-stage polish-review --source $source --textures lights.json --output lit/review.blend --report lit/receipt.json
```

Inspect `lit/Review.html`. Blender renders a real 50° perspective camera at
each distance. At 35 cm it turns off the fill and rim and moves one area
light around the selected point (65° left, centre and 65° right, relative
to the camera). The ordinary studio and quarter shots stay unchanged. Check
the work surface, a join and a return. Compare shadows that stay fixed
in the unlit colour against the clay and moving light. Inspect the packed
result in the target viewer. A headset still needs its own check.

## 3. Keep neighbouring finishes separate

Use `bake-detail --relief-tilt 3.8 --textures classes.json` on a single
material with a measured class atlas. Use the `rac.surface-assignments.v1`
format from [material sweep](MATERIAL_SWEEP.md), bound to this exact input
GLB. Supply a square 8-bit greyscale PNG, its SHA-256, size and named
integer labels. Every occupied mask texel must have a declared ID from 1 to
255. Zero is reserved for gutters. The optional top-level
`"relief_tilt_degrees": {"pale_dry_oak": 4.0}` overrides the shared target
for that class. Values must be in 0.5–30 degrees. Check the class counts,
gains and measured tilts in `relief_from_paint.measured.classes`. A flat
class retains zero gain. Never use a whole-sheet gain to compensate for a
single soft material. Use the original bake without this option for an
unlabelled sheet. An 8K class bake needs extra time and memory.

For a camera or timber patch, place this object on the **patch** alongside
its bounds. Replace the digest with the verified ID map hash.

```json
{
  "class_scope": {
    "mask": "surface-ids.png",
    "mask_sha256": "<sha256>",
    "include_ids": [1]
  }
}
```

The selection cuts the influence on colour, normal and response together
before the blend. The receipt counts blocked and retained texels including
feathering. Use exact ID labels on the same UVs. Combining a class scope with
nearest-donor gap filling is refused. This protection follows the supplied
mask. A mistaken label or a jagged triangle boundary still needs correction.
Repacking, changed texture sizes and filtering can affect neighbouring samples
even where no donor was applied. Compare the actual export.
