# Illustrated portrait fitting and static finishes

18 December 2026 · Release candidate on main

RAC now fits a face from one drawing, measures changes in matched front
views and can replay three edits on an assembled character. Each command
leaves the source alone. Keep the drawing, fitted heads and custom paint
in the private project.

## Start with the portrait

Use the [GNM setup and examples](../CHARACTER_FRONT_END.md#optional-portrait-study-with-google-gnm)
to run `rac gnm-fit` in a separate prediction environment. The default
produces an overlay and 729 landmarks. Stock and regularized fitting
also export a neutral and an expressive OBJ with one shared identity.
The regularized experiment limits the initial identity estimate, changes
the prior and checks proposed lip corrections in both poses. The first
run may download several GB. GNM and its weights are separate from RAC.

For an independent measurement, [compare two front views](../CHARACTER_FRONT_END.md#optional-front-view-likeness-check)
with the same MediaPipe or DWPose layout. The checkout script reports
signed changes in the eyes, mouth, cheeks and jaw. Those layouts differ
from GNM's landmark graph. Keep the camera, crop and expression matched.

## Replay a static edit

Start from an acquired, assembled, textured GLB in metres, Y up and Z
forward. Pick **one** operation and use a new output directory. For
example, to outline two solid parts on your own model in PowerShell,
replace the node names with the exact names in the GLB.

```powershell
$source = 'hero.glb'
$recipe = @{
    operation = 'outline'
    source_sha256 = (Get-FileHash -Algorithm SHA256 -LiteralPath $source).Hash.ToLowerInvariant()
    nodes = @{ Coat = 1.6; Boots = 1.2 }
}
$recipe | ConvertTo-Json -Depth 6 | Set-Content -Encoding UTF8 hero-ink.json
rac portrait-finish $source hero-ink.json work/hero-ink-01
```

Open `candidate.glb` and inspect front, profile, both three-quarter views,
back and full body. Keep `recipe.json` and `review.json` together. The
receipt records hashes, changed parts, whether private paint was used
and pending visual review. Existing destinations are refused.

| Operation | Input and effect |
| --- | --- |
| [Proportions](../../examples/portrait/ennix-proportions.json) | Select all affected nodes with `true`. A shared local deformation widens the eye and smile region, lifts the chin and adjusts the nose. `origin_m` and `scale` locate the original illustrated head profile. |
| [Jaw](../../examples/portrait/ennix-jaw.json) | Select the skin with `true`. Supply an XZ neck axis in metres, ascending angles in radians from +Z toward +X, matching Y heights in metres and a protected lower cutoff. The profile tucks up to 9 mm beneath the trace, easing toward 3.5 mm near the angles. |
| [Outline](../../examples/portrait/ennix-outline.json) | Map solid node names to width in millimetres. RAC welds UV seams for smoothing, varies line weight and appends reversed, unlit hulls. Skip cards, flyaways and eye interiors. |

The face and jaw profiles were tuned on one drawing. They require
single-primitive root meshes in model coordinates, with normals and
without tangents. Marking the wrong region can distort another face.
The outline operation supports translated nodes. Use embedded textures
and static, uninstanced meshes without rotation or scale transforms.
Skins, animation and selected morph targets need a separate workflow.

## Private surface layers

By default the command does only the geometry edit. Add
`--layers path/to/private-directory` to replay the optional `surface`
entry in the same recipe. Name each file by the lowercase SHA-256 of
its contents, without an extension. RAC checks the file against the
digest in the recipe.

* `images` maps unique embedded image names to the replacement JPEG or
  PNG digest. Keep the dimensions, pixel mode and encoding unchanged.
* `colors` maps single-primitive node names to the digest of packed
  little-endian float32 linear RGB triples in vertex order, each in [0, 1].
* `materials` maps unique material names to base color, roughness or
  existing KHR specular factors. See the proportions recipe for examples.

These inputs carry artist-specific skin shading, hatching and hair paint.
They must be authored for the corresponding source. The recipes contain
no portrait pixels. The three examples start from separate private E,
F and G inputs respectively. Repacked GLBs have different hashes, so
a newly exported candidate cannot silently stand in for a saved source.

## What the Ennix trial established

The first body fit reduced relative head width by 8.6%. Changing camera
distance moved the projected eye-span to chin-height ratio by less than
1%. A separate jaw study gave the chin an underside. The artist selected
that jaw and rejected a later fixed front light after inspecting the side.

| Local replay | Comparison with the retained study |
| --- | --- |
| E to F | Identical exported positions and indices on all five facial meshes |
| F to G | Same skin indices, largest positional difference under 0.00014 mm |
| G to I | Identical positions and indices on 17 outline meshes |

All three replays matched the 55 embedded images and material settings
of their corresponding targets. Vertex colors differed by at most one
float32 step near white. The original comic export understated the GLB
buffer size. RAC includes the ink geometry in the declared length.

We compared local Framewright previews against 12 saved views, four
per candidate. In each 958 × 798 view, at most four pixels differed by
more than two levels in any 8-bit RGB channel. This checks replay
fidelity. It cannot decide whether the portrait resembles the drawing.

On the isolated source snapshot, Python 3.12 passed 1,554 tests with
62 skipped. All 34 portrait tests also passed on Python 3.11. Re-exporting
the retained GNM arrays reproduced both original OBJ hashes. Routine
tests use fixtures and run without a model download.

These are static review exports. The workflow does not automatically
join a GNM head to a body, generate a new hairstyle, transfer a rig,
approve a likeness or replace a game asset. The line width is in model
space, so ink thins with distance. Inspect the shading through a turn
before selecting a treatment.
