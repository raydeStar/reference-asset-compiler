# Registered reference repairs

*Type: reference*

For the complete operating sequence and review checklist, start with the
[canonical character surface workflow](CHARACTER_SURFACE_WORKFLOW.md).

On a mixed finish, use [class protection and close inspection](CLOSE_INSPECTION.md)
to keep the repair inside the selected material and review the light across the join.

`reference-patch` maps reviewed, image-conditioned repairs onto an acquired GLB.
`prune-payload` then removes abandoned embedded images and materials without
re-encoding the images still in use. Both are CPU stages in `rac run-stage`.
They produce candidates and evidence; neither approves an asset.

## Repeatable repair loop

1. Start with the approved acquired mesh. Diagnose the defect in albedo, neutral
   clay, material IDs and lit views. A material boundary is not necessarily a
   geometric boundary. Do not extrude every segmentation edge.
2. Capture registered orthographic guides from that exact mesh. Include enough
   front, side and reverse coverage to cover the entire repair, with margin
   beyond the visible area. Retain camera coordinates, hit/depth arrays and hashes.
3. Use the concept and those registered guides to acquire edited references.
   Retain prompts and image hashes. Keep silhouettes and registration fixed.
4. Check the UV footprint before baking. More atlas pixels do not help when the
   relevant island occupies a tiny corner. Repack and rebake an isolated region
   if needed, retaining per-triangle position and weight correspondence.
5. Project a bounded repair. Review every affected side, then use
   [material-sweep](MATERIAL_SWEEP.md) when semantic surface classes need their
   own response. Check under moving lights and in the actual consumer.
6. Preserve the candidate and rejection reasons. Recheck the packed native
   source, exported pose and deformation before advancing the next asset gate.

```powershell
rac run-stage reference-patch --source acquired.glb --output patched.glb `
  --report patch-receipt.json --textures patch-recipe.json
rac run-stage prune-payload --source patched.glb --output review.glb `
  --report payload-receipt.json
```

Use new output and report paths. The source, recipe and every donor/guide are
SHA-256 bound. A recipe cannot silently apply to a different source revision.
The implementation requires NumPy, SciPy, Pillow and OpenCV. Blender is used for
guide capture and visual review, not for these two CPU mapping commands.

## Recipe and guide contract

The recipe schema is `reference-asset-compiler.reference-patch-recipe.v1` with
`source_sha256`, a nonempty `acquisition_provenance` description, and `patches`.
Each patch identifies a unique material name and an atlas `size` (16–8192).
All patches on one material must use the same size. Optional controls:

| Field | Meaning |
|---|---|
| `bounds` | Two mesh-local XYZ corners restricting the repair. |
| `feather_m` | Distance over which the repair fades at those bounds. |
| `mirror_x` | `-1` or `1`: sample that side's donor for both sides. Review intentional asymmetry first. |
| `two_sided` | Allow a registered donor on inward-facing acquired triangles. |
| `retain_normal` | Fraction of the previous normal slope retained in the repair. |
| `response` | Optional `roughness`, `metallic`, `specular` values in 0–1. |

Every view supplies `image`, `image_sha256`, `guide`, `guide_sha256`, `center`,
`axis`, and `width`. Paths are relative to the recipe. `axis` points from the
subject toward the camera; `up` defaults to mesh-local Y. `width` is the square
orthographic camera span. Coordinates and distances are in the mesh's local
metre convention, not Blender world space. Bake or explicitly account for
transforms before capture; this stage does not infer node transforms.

A guide is an NPZ with same-shaped `hit` and `depth` arrays. `hit < 0` means no
surface. Valid depth is `(surface_position - center) dot normalized(axis)`.
Image rows run top to bottom. The view's optional `visibility_tolerance_m`
defaults to 0.006. It should accommodate raster precision, not unrelated layers.
`relief_m` defaults to 0.00004 and derives modest normal detail from the donor's
high-frequency luminance. This is an art-directed approximation, not measured
surface depth. Inspect printed markings and shadows before retaining that relief.

For skin-only guides against a neutral backdrop, optional per-view
`foreground_chroma_min` rejects pixels whose maximum-minus-minimum RGB channel
is below that threshold (0..255). `foreground_dark_max` can retain dark brows
and lashes below its maximum-channel threshold. Rejected donor pixels take
the nearest valid donor color; the camera and depth visibility remain fixed.
Both default to zero. Do not enable this on neutral-colored garments or metal.

A whole-material patch can specify `fill_unseen_m`: projection gaps take the
nearest confidently observed surface color only within that many metres.
The default zero preserves existing color in unseen regions. Scoped patches
with bounds cannot enable this fallback; it must not leak across a deliberate
repair boundary. Neither option fixes displaced facial landmarks: review the
registered images and four-view model after mapping.

Core, embedded textures, triangle geometry, normals and untransformed UV0 are
required. Use unique UV islands for independent detail. Mapped materials are
resampled to the requested size; untouched materials are retained. Normal maps
and roughness/metalness/specular response are linear data. Specular strength is
stored in response alpha through `KHR_materials_specular`. The stage retains
geometry, accessor data, skinning, facial morphs and clips unchanged, and checks
those structures before writing. Its receipt leaves visual acceptance pending.

`prune-payload` keeps accessor indices, sparse morph bytes and all retained
buffer views intact. It supports a conservative extension allowlist and rejects
unknown extensions, external buffers and non-core embedded image formats rather
than guessing their references. It is payload cleanup, not mesh reduction or
texture compression.

## A timber face with exposed ends

Use `timber_wrap` in place of `views` on a **bounded** board or slab. This
option maps two registered pictures onto the existing UVs. The first picture
contains the long grain and the material for both long edges. The second
shows the two crosscuts stacked vertically. The upper row belongs at the
start of the length and the lower row at the far end. Both have the same
left-to-right order in local space. Use an orthographic guide to measure
the worktop, its clearances and the hardware first.

```json
{
  "material": "Worktop",
  "size": 8192,
  "bounds": [[-0.005, -0.005, -0.005], [1.805, 0.785, 0.104]],
  "feather_m": 0.004,
  "retain_normal": 0.16,
  "timber_wrap": {
    "face": "length.png",
    "face_sha256": "<SHA-256 of length.png>",
    "ends": "crosscuts.png",
    "ends_sha256": "<SHA-256 of crosscuts.png>",
    "origin": [0, 0, 0],
    "along": [1, 0, 0],
    "across": [0, 1, 0],
    "size_m": [1.8, 0.78, 0.1],
    "margin_m": 0.115,
    "joints": [[0.244, 0.2], [0.411, 0.4], [0.587, 0.6], [0.756, 0.8]],
    "roughness": [0.565, 0.91],
    "specular": 0.37,
    "relief_m": 0.00114
  }
}
```

* Put the origin at the first corner of the working face. Choose orthogonal
  unit vectors along the grain and across the boards. Their cross product
  points **into** the slab. Give the length, width and thickness in metres.
* The face picture spans the full length horizontally and the width plus two
  margins vertically. Allow at least a board thickness for each margin. Put
  each joint in the central face. Enter its measured fractional row in the
  face image followed by its fractional column in the end image. Both lists
  increase together. A single board takes an empty list.
* Use the tightest bounds that include the timber and exclude the hardware.
  The frame registers the photographs. The bounds control which texels
  change, including any hidden surface in the box. Split the work into
  camera patches instead if other materials cross the box. This mapping
  assumes a straight slab. It does not register an independent underside.
* Check the overhang in a side and end view **with lighting off**. Look at
  the narrow strip just below the lower bevel. Shadow can hide spilled
  colour here. Compare that strip with the last clean source. If it carries
  wood onto metal, measure where the underside meets its support in the
  depth guide. End the feather inside the timber, restore the clean base and
  repeat the same-camera check. Shrinking a new patch alone will leave any
  spill already baked into the previous candidate.
* Check that the long grain folds around each long edge, that growth rings
  appear on the short cuts and that each joint meets its mate. Inspect the
  packed result at hand distance under a moving key. Light should break up
  at pores and cuts while broad stain stays flat. The amount of relief is
  an image-derived slope scale. It does not measure a groove depth or move
  geometry. The receipt counts scoped texels, end texels and joint pairs.
  A count alone cannot establish seam alignment or owner approval.

## Raider exercise, November 5–6, 2026

The current work is under `work/raider-polish-20261105/`. The original Field Pouch
authority is preserved. `tailoring-recipe.json` records the sleeve/cuff repair;
`cuff-recipe.json` supplies four views after the isolated cuff UV repack. The
repack increased occupied cuff texels from 21,389 to 1,383,168 while preserving
triangle positions and skin weights. These local work recipes include their
actual source and donor hashes; generated atlases are not repository fixtures.

The earlier `finish-assignments.json` and `finish-profile.json` describe the
upstream material sweep. They cannot be rebound blindly to the later cuff UVs.
Head, mouth, collar and skin-weight repairs remain recorded asset-specific steps;
the entire polish pass is not an unattended one-command character generator.

`ear-recipe.json` is a second regional exercise of the same mapping stage. The
damaged ear was replaced with the intact acquired opposite ear, its root fitted
and welded, and its UVs separated before painting. The built-in `image_gen` edit
uses registered color and clay guides. Its saved output is
`work/raider-polish-20261105/references/ear-right.png`; the complete prompt is
`references/ear-right.prompt.txt` under that work directory. `ear-patch03`,
`ear-uv01`, `ear-paint01`, and `ear-finish02` retain the geometry, UV, mapping and
local material-response receipts. Geometry cleanup remains necessary when a
painted seam is actually a folded surface.

Current checkpoint: `review-candidate04/Raider.glb` and packed
`review-candidate04/Raider_Native.blend`. See the
[quality-pass evidence](evidence/raider-quality-20261106.json) for exact hashes,
checks, retained failures and next gates. Studio renders and static diagnostic
poses are evidence for further review. Current Framewright lighting, natural
motion and cooked UE acceptance remain open. No AAA or production-ready status
has been assigned.


The [Raider replay guide](RAIDER_POLISH_REPLAY.md) records the demonstrated
byte-identical candidate05 collar repair and distinguishes reusable RAC mapping
from asset-specific surface restoration and weight correction.

## Sharpening a registered picture first

A registered picture that is a crop of the reference is a few hundred pixels
laid over metres, and no sheet size helps: the sheet ends up holding the crop
magnified. On CT-08.1-B the limestone of all four wall faces came from one
1440 pixel picture over 3.5 m (about 275 pixels a metre of real detail) on a
sheet with 843. Shrunk to 4096 and back, the 8K stone differed by 0.4 of 255
grey levels, and at arm's length the tool marks read as soft ripples.

```powershell
rac run-stage sharpen-reference --source registered\stone.png `
  --output registered\stone-sharp.png --report registered\stone-sharp.json
```

Then name `stone-sharp.png` (and its hash) in the patch recipe in place of the
picture. The guides are not remade: the patch samples a picture by position,
whatever its size. A face that took the picture mirrored takes the sharpened
picture mirrored.

What the stage does:

- Enlarges the picture four times with RealESRGAN x4, the weights
  Hunyuan3D-Paint already ships, in the painter's own Python (both are found
  in the studio tree; the weights are checked against one hash). About 3 GiB
  of card for a few seconds; the stage waits its turn for the GPU.
- Puts the picture's own tone back. The upscaler moved the limestone's blue by
  3.5 levels on its own. Everything broader than a hundred-and-twentieth of
  the picture is taken from the original again; only what is finer is kept
  from the upscale. On the wall the mean shift went from (+3.5, +0.5, −1.0) to
  0.0 with all of the added detail kept.
- Refuses a picture with transparent pixels, one already past 2048 pixels, and
  an output that already exists.

Measured on the wall, against the same wall with the picture as registered:

| | As registered | Sharpened |
|---|---|---|
| Fine detail in the stone colour (Laplacian variance on the sheet) | 4.1 | 74.0 |
| Lost when the 8K sheet is shrunk to 4K and back | 0.4 levels | 2.1 levels |
| Stone colour, mean shift at 8 mm | | 0.0 |
| Oak colour, texels changed | | 0 |
| Stage time | | 31 s |
| `reference-patch` time, same load | 328 s | 330 to 366 s |

Use the four-times picture as it comes. Brought down to the sheet's own
density first (3072 pixels) it landed softer on the sheet: 29.8 against 74.0.

One side effect to know: `bake-detail` sets relief-from-paint by one gain for
the whole sheet, and sharper stone lowers it (3.31 to 2.36 on the wall), so
another material's derived relief gets shallower by the same share. It is
listed in [AGENT_TASKS.md](AGENT_TASKS.md).

What it does not fix: a material boundary that follows triangles, the softness
of a joint that comes from the shape bake, and anything finer than the sheet's
texels. That last is [the detail layer](DETAIL_LAYER.md)'s job.

## A picture flattened out of an angled view

When the reference shows a wall only at a steep angle, flattening that wall to
face-on widens everything on it. Both walls of the CT-04.3-B corner module were
flattened this way. Their stones came out about twice as wide as they are tall
(1.7 to 1.8 times at the median, up to 3.6 at the ends and on the corner post), and on the
model they read as streaks. Sharpening the reference before flattening it was
tried and is not the fix: the chips came out crisper and the stones stayed
twice as wide.

So `sharpen-reference` measures a picture before it asks for the GPU: how much
finer its detail runs down the picture than across it, on the subject only.
Padding copied outward from an edge and a flat backdrop are left out. It takes
under a second. Past 1.5 either way the stage stops and says which way. On
Frastown's registered pictures:

| Pictures | Down over across | |
|---|---|---|
| Face-on registered pictures (CT-04.3-A, CT-12.1-A, CT-13.1-A and B) | 0.95 to 1.13 | goes ahead |
| The other ten that go ahead (stone, slate, a deck, a window, a casting) | 0.71 to 1.44 | goes ahead |
| Four face-on pictures stretched twice across | 1.58 to 2.83 | stopped |
| CT-04.3-B's street and return walls | 1.75 and 1.91 | stopped |
| CT-01.1-B and CT-01.1-C slate side pictures, visibly smeared | 3.00 and 2.67 | stopped |
| CT-08.2-B deck boards, CT-04.3-C fascia, CT-07.1-A oak | 3.12, 2.38 and 0.49 | stopped; may run one way |

A stopped picture is redrawn face-on (step 3 of the repair loop above). The
image tool edits the flattened picture with the wall's clay render and the
reference beside it, and keeps the windows, beams and trim where they are. The
redraw is then measured again by the same stage.

Some materials do run one way: wood grain along a board, boards laid edge to
edge, rope. Say so and the stage goes ahead, with the reason and the measure
kept under `proportion` in its report:

```powershell
rac run-stage sharpen-reference --source registered\oak.png `
  --output registered\oak-sharp.png --report registered\oak-sharp.json `
  --detail-runs-one-way "oak grain runs along the boards"
```

What it does not catch: a slight stretch (face-on pictures stretched 1.25 times
across stayed under the limit, apart from the CT-08.1-B stone, whose tool marks
already run 1.42 one way), and a picture too small or too bare to measure,
which the report says was not checked. A picture projected without going
through `sharpen-reference` is not measured at all; `reference-patch` does not
check it.

## Local detail and joinery

For a close-view repair, compare the current material to the **same camera**
in clay, unlit colour and the lit, packed model. Treat nominal map size as a
storage measurement. Look for the detail a player can resolve at their nearest
viewing distance.

* For each face of a corner, start from its own orthographic guide. Preserve
  the acquired geometry, UVs, scale and connection points. Register against
  the clay silhouette, window crossbars, beam ends, fasteners and sill.
  A distorted old colour map makes a poor guide. Recheck retained strips
  and transitions even when only the field was redrawn.
* For composites, run a separate check on each vulnerable area of nominally
  even detail. Use original input pixels, top left origin, right and bottom
  exclusive. The example below is for a 1254-square image. Pick the rectangles
  again for every different layout. Keep them off padding and unrelated trim.

```powershell
rac run-stage sharpen-reference --source registered\street.png `
  --output registered\street-sharp.png --report registered\street-sharp.json `
  --detail-region corner 1078 361 1200 911 `
  --detail-region surround 127 459 890 732
```

Each named rectangle is measured independently before the upscaler runs.
The existing 1.5 limit applies in both directions. Local analysis uses 64 px
tiles with 32 px steps and requires at least 24 usable tiles. A narrow strip
100 px wide by 449 px high can supply 26. A named patch with insufficient
detail stops the stage. Get a larger sample of that surface, or acquire a
closer face-on view. The receipt records names, bounds, sample counts and
ratios under `detail_regions`. Existing calls without rectangles retain the
whole-picture check and receipt. A reason for directional grain on the whole
picture cannot exempt a named rectangle. Use regions for stone or mixed
surrounds and inspect intentional wood grain, weave and rope lay separately.

* Count the courses on **both** faces and match every shared bed joint in
  physical height before projecting. Look down each seam in an oblique
  view, including the coping, foot and cut ends. Exclude edge-on hits from
  the other wall. Check underside, returns and back for stray projections,
  missed surfaces and copied borders. Inspect the final GLB in the consumer.
  A passing ratio cannot detect a misplaced joint, mirrored pattern or
  duplicate hinge.
* For streaks, compare the source, pre-section and post-section views in
  both directions. Preserve real joints and grain. Replace a bad source
  before repainting. If only the section pass introduced the lines, retain
  the clean input for those faces and check the transition under moving light.
* Align material IDs to the new relief and colour. Check that metal stops at
  each hinge, ring and rivet. Look for individual cloth threads, stitch shadows,
  correctly oriented wood and clean end grain. Check normal and occlusion
  maps, intentional glass exceptions and duplicated specular multipliers.
  A painted eyelet still has no opening. Record geometry limitations explicitly.
* Keep the revision on the original review card, retain its references and
  compare the downloaded file with the reviewed candidate. Record the visual
  decision separately. Carry accepted, reusable corrections into the playbook
  with a regression case before merging them into the production route.
