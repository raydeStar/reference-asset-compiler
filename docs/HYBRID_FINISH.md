# Hybrid finishes for acquired props

Use `hybrid-finish` to try a material variation on an existing, reference-conditioned
GLB. It reuses the source paint, dense normal and occlusion. It maps the finish in
local metres, adds fine slopes to the existing tangent normal and updates color,
metalness and roughness together. It runs on CPU with the project's `tools`
extra. No external editor, model service or new weights are required.

These are **specialized examples**. They depend on the dimensions and
orientation of the actual stock. They cannot identify parts or correct the
wrong silhouette. Use material-sweep for class assignments and reference-patch
where an existing mark or exact donor should be reproduced.

## Run

Work from the source checkout. Use one acquired, unskinned prop mesh in metres
with distinct, non-overlapping UV0 charts per material, baked AO, opaque base
color with a white factor, and an equal-size tangent normal (square, up to
8192 px). The mapping is in local vertex space, before any node transform.
Measure the stock there. Never scale the model to fit a recipe.

Example `finish.json` for a pitched roof:

```json
{
  "schema": "rac.hybrid-recipe.v1",
  "source_sha256": "replace with the lowercase SHA-256 of the original GLB",
  "profile": "dyed-canvas",
  "materials": {"0": "Material.001"},
  "axes": [1, 2, -3],
  "origin_m": [0, 0, 0],
  "seed": 7816,
  "jpeg_quality": 91,
  "settings": {
    "ridge_m": 3.274, "eave_m": 2.2, "pitch_m": 0.0031,
    "stripe_m": 1.274, "half_width_m": 1.0, "ink_rgb": [15, 45, 55]
  }
}
```

```powershell
(Get-FileHash .\source.glb -Algorithm SHA256).Hash.ToLowerInvariant()
rac run-stage hybrid-finish --source source.glb --output variant\model.glb --textures finish.json --report variant\finish.json > variant-stage.log
```

Bind each target by material index and exact name. Leave other slots out to
retain their maps. The signed, one-based axes select the stock's length,
width and up after subtracting the local origin. Here local negative Z is up.
The seed anchors continuous variation across UV cuts. RGB settings use
8-bit display values. The stored base map is sRGB and the two data maps
are linear. Quality 88–98 controls JPEG encoding with full chroma resolution.
Check `embedded_image_bytes` against the destination before import. Keep the
original and use fresh output paths for every attempt.

## Fitting other single finishes

Substitute the profile and settings into the same recipe and rebind the
source, target materials, seed and axes. These examples have a different
topology and origin from the canopy.

* `handled-wood` expects a rectangular tray with through-grips at both ends.
  Place the origin at the bottom center. Measure the returns at the inner
  faces. The 3.5 mm proud band assumes the outermost points are fastenings.
  The knot list contains along-grain position, cross-grain position and
  radius in the projected board frame. Inspect both grips and all four
  inside corners. A high rail on a narrow piece can easily fool the eye.

```json
{"half_span_m":[0.325,0.2],"end_thickness_m":0.0269,"rail_thickness_m":0.028,"bed_m":0.018,"grip_half_m":0.07,"grip_z_m":0.056,"end_height_m":0.099,"rail_height_m":0.067,"stain_rgb":[106,62,34],"knots_m":[[-0.106,0.053,0.01],[0.174,-0.095,0.006],[0.278,0.116,0.01],[-0.466,-0.117,0.0045],[0.46,0.176,0.0055]]}
```

* `cap-enamel` expects a round cap centered on the local vertical, a neck
  and a bolted foot. All heights are relative to the chosen origin. The
  example has a separate brushed steel material. Omit it from the targets
  to protect it. Inspect the marking from above and at grazing incidence.

```json
{"cap_radius_m":0.19,"cap_z_m":0.19,"contact_z_m":0.121,"foot_z_m":-0.219,"band_z_m":0.056,"enamel_rgb":[20,62,75],"mark_rgb":[201,144,62]}
```

For `dyed-canvas`, align X with the ridge. The stripe position is measured
down a roughly 45-degree slope. A red-to-blue difference separates ochre canvas
from pale patches. Check repairs and end returns on both sides. Review for
aliasing in the actual target renderer before using a fine weave in VR.

## Two finishes in one painted material

Use the optional `part` object for a single mesh with one opaque primitive,
one material and an existing label-parts archive. The primary finish covers
the unselected faces. The other finish follows exactly one named region.
Inspect the labels where the two surfaces meet before using this route.

For a market counter, place the origin at ground centre, X along the front,
Y toward the customer, Z up. Fit the shelf to `z + slope * y = deck_m`.
Use `ironbound-counter` for the warm boards and cooler iron, with the following
settings. Omit `mark_m` to leave the centre staves undecorated. The optional
`strap_m` lists the height of the cross strap and the front and rear offsets
where it rises from the wood. Measure both offsets as positive distances.

```json
{"slope":0.235,"deck_m":0.846,"half_width_m":0.892,"back_m":0.32,"bottom_rail_m":0.204,"lintel_m":0.634,"lip_m":0.784,"back_height_m":1.082,"mark_m":0.501,"strap_m":[0.341,0.352,0.369]}
```

For an inset end panel with a sloped rail, put this optional member under
`settings`. Omit it to replay a previous shelf-based finish.

```json
{"end_joinery":{"inner_m":0.926,"outer_m":0.951,"toe_m":0.277,"front_m":0.388,"bend_m":-0.064,"heel_m":0.923,"pitch":0.36,"round_m":0.026,"rail_rgb":[151,89,34],"post_m":0.857,"cap_m":1.026}}
```

Measure the absolute X interval enclosing the recessed staves (`inner_m`
to `outer_m`) on both ends. At `bend_m` along Y the rail underside turns
from its flat height `heel_m` to a fall of `pitch` metres per metre. Fit
`round_m` to the transition. Measure `toe_m` and `front_m` at the back
and front of the projecting lip. `post_m` is the absolute X at the inner
edge of a rear upright. `cap_m` is where that upright meets the cap in Z.
Sample dry trim for `rail_rgb` (0–255).
Check both ends straight on and the lip obliquely. Look for a single
direction in colour, roughness and relief through the bend, vertical fibres
up to the shadow under the rail, and curved growth rings on the cut lip.

If a horizontal line crosses several upright staves, compare the base colour,
normal, occlusion and mesh at that height. For a mark in the original paint
only, an `ironbound-counter` recipe can restrict the repair to measured
panels using this optional setting.

```json
{"stave_panels_m":[["x",-0.94,-0.307,0.277,0.226,0.438]]}
```

Each row gives the depth axis, signed depth, horizontal limits on the other
axis and Z limits in local metres. The depth tolerance is 3 mm. Keep the
rectangles separate and clear of lettering, trim and real horizontal joints.
Use flat panels at least 24 mm in both directions with area up to 1.5 m².
The stage detects narrow changes shared across 26 mm of wood. It borrows
colour along each vertical fibre before applying fresh grain and relief.
If closely spaced lines cover the available neighbours, it uses the local
average along the same fibre.
It excludes the labelled second material and cool hardware. Check
`repaired_stave_texels` in recipe order and compare the same close views
for remaining lines, lost vertical joints and new blur. Omit this setting
for unstreaked stock or when a mark first appears in another channel.

Add this example as the top-level `part` member in that recipe. The two
paths are relative to the recipe. Use the actual source GLB from labelling
and its archive. Enter the SHA-256 of the reference picture used then.

```json
{
  "name": "display bread",
  "source": "../painted.glb",
  "source_sha256": "<labelling input digest>",
  "labels": "../labels.npz",
  "labels_sha256": "<archive digest>",
  "reference_sha256": "<reference picture digest>",
  "profile": "baked-goods",
  "settings": {
    "slope": 0.235, "deck_m": 0.846,
    "dividers_m": [-0.459, 0.017, 0.489],
    "boule_m": [-0.677, 0.095], "seeded_m": [0.27, 0.106],
    "display_bounds_m": [0.890, -0.170, 0.333, 0.018]
  }
}
```

The three X dividers fall in gaps between the loaves. The XY pairs centre
the basket rings and oat scatter. Check both sides for misplaced seeds,
flour on metal and abrupt changes of grain. The archive must declare the
expected mesh and picture hashes. Target vertices can split during finishing,
so the stage compares every ordered triangle corner with the labelling input.
UVs must match exactly and each position coordinate within one micrometre.
A remesh, reordering or new unwrap requires fresh labels. No segmentation
model runs when reusing existing labels.

Only use the optional `display_bounds_m` when the loaves are the sole
objects over that area of the shelf. The values are the clear half-width,
rear Y, front Y and minimum clearance above the measured inclined plane.
The stage extends the region at triangle centres inside these limits. Low
undersides can qualify at 52% clearance if their average normal has a local
Z component below 0.32. The receipt keeps `part.faces` for the original
labels and records `extra_part_faces` on the material. Inspect from shelf
height at both ends. The source archive is never changed.

## Review

Start each variation from the acquired source. Keep the same cameras, lighting
and sample count for comparisons with `polish-review`. Include the closest
reachable surface and test it under a moving light. Open the packed copy and
check AO, gloss at edges, seam crossings and the original reference.
The UV area check is a gross overlap check only. Prefer clean unique charts
and inspect padding and mip behavior at distance. Save the JSON recipe with
the GLB and the stage log. A successful pass still requires visual acceptance.

Report time for this stage separately from Blender review and from the original
acquisition and paint. A finish on an existing model is a much smaller job
than making a new one. No default painting or acquisition settings change.
