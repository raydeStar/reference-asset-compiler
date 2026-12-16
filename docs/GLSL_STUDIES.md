# GLSL Studies in the material sweep

RAC can bake several surface finishes into an acquired GLB in one
`material-sweep` run. Each assigned slot is rasterized once. The stage samples
the required [shader fields](../scripts/studies/shaders/credit.md) and writes
tangent normals and packed material response. Base color and geometry stay
intact. Framewright and other viewers need no custom shader. The stock
sweep and renderer target remain separate options.

[Automatic masks and continuous coverage in Framewright](releases/material-coverage.md) ·
[View the release notes and six Framewright comparisons](releases/material-studies.md).

## Use with an acquired asset

Run from a source checkout. Install the optional dependency in the Python
environment that runs the stage. Baking these fields needs a standalone
OpenGL 4.3 context. The stock path works without ModernGL.

```powershell
python -m pip install -e ".[studies]"
$src = 'work/example/source.glb'
$out = 'work/example/studies-01'
python scripts/material_sweep.py --init $src "$out/assignments.json" --studies
rac run-stage material-sweep --source $src --textures "$out/assignments.json" --output "$out/finished.glb" --report "$out/sweep.json"
```

Use a fresh destination. The first command after setting the paths inventories
the material names and binds the source and [profile](../profiles/materials/glsl-studies.json)
by hash. Generated profile and mask paths are relative when possible. On
different Windows drives or shares, RAC uses absolute paths. Regenerate the
assignments if you move those files to another machine.
Review the assignments before baking unfamiliar assets. The matcher
uses whole names, ignoring case and normalizing spaces and hyphens. Unknown
and mixed names stay on `keep`. A completely unassigned sweep stops.

| Example name | Class | Finish |
| --- | --- | --- |
| Leather, Glove Leather | worn_leather, glove_leather | 1.45 mm leather grain |
| Fabric, Canvas, Trouser Cloth | canvas, trouser_cloth | 1.50 mm twill |
| Upholstery, Coarse Canvas | upholstery | 3.2 mm twill for broader surfaces |
| Steel, Metal, Tarnished Metal | worn_steel, tarnished_metal | directional scuffs and contact polish |
| Buckles, Brass | hardware | shorter strokes for small fittings |
| Oak, Wood | wood_grain | experimental growth rings with fibres along local Z |
| Board Formed Concrete | board_concrete | experimental formwork relief and pores |
| Skin, Human Skin, Body Skin, Exposed Skin | skin_relief | 1.36 mm microrelief without recoloring |

To assign a single material by hand, replace its keep entry with e.g.
`{"class":"skin_relief","size":2048}`. Test a small region first.
Only use whole-slot skin on bare skin. The matcher leaves names like
`Face_skin` and `skin and hair` alone because they often include brows,
lips or hair. For mixed paint use a mask. Subsurface scattering remains
a renderer setting. The stock profile retains its original skin response.

Scale assumes metres in mesh coordinates. Set `meters_per_mesh_unit` per
assigned slot when needed. Use untransformed UV0 with enough texel density
for the pitch. The default atlas size is 1024. For a mixed atlas, supply
`size`, a relative `mask` path, `mask_sha256` and a `labels` mapping such as
`{"1":"canvas","2":"worn_leather","3":"hardware"}`. Use a square L or P PNG
at the chosen size and account for every occupied label. The matcher cannot
locate a buckle painted into a leather slot. A reusable mask or a fitted
recipe supplies that information. For anonymous prop materials, RAC can
also propose the mask from the textures.

Check `relief_texels` in each study class receipt. If all detail is filtered
out, the report warns that the pitch, scale or resolution needs attention.
Try a denser atlas or an appropriately coarser fabric. For example the
sofa used `upholstery` after its original 1.5 mm weave fell below the
sampling limit. A normal map already present on the source can still
produce nonzero overall tilt when the new field contributed nothing.

### Metal scuffs

The general metal and hardware sweep places scratches in object space, with
irregular spacing, direction, curvature and length. Quiet areas and occasional
paired marks are intentional. Opposite faces sample different positions.
The same source and settings reproduce the placement. Existing baked GLBs
retain their old appearance until rebaked. Explicit local wear zones in the
Raider study keep their authored strokes.

## Automatic masks for generic prop slots

Use `--auto-masks` to enable Studies matching and propose editable masks for
generic slots such as `Material.001`. Existing `--studies` calls are unchanged.

```powershell
$src = 'work/example/source.glb'
$out = 'work/example/auto-01'
python scripts/material_sweep.py --init $src "$out/assignments.json" --auto-masks --mask-size 2048
rac run-stage material-sweep --source $src --textures "$out/assignments.json" --output "$out/finish.glb" --report "$out/receipt.json"
```

The first command runs on CPU. It reads occupied UV0 samples from embedded
base color and metallic-roughness maps. It estimates a finish family from
the palette and roughness distribution, then uses local color and metal
response to assign enamel, hardware, steel, leather, wood, upholstery or
tarnished metal. It has no learned model or input filename rules. The
second command bakes the resulting classes with the usual Studies backend.

On mixed enamel and metal surfaces, the v3 matcher can use the color ratios
of strongly metallic brass as a guide across UV islands. It also checks
dark areas against blue-gray steel samples. Inspect the mask for paint
chips or dark recesses that share those colors. General metal wear varies
scuff spacing, length and intensity. Explicitly placed wear zones retain
their authored strokes.

Inspect `automatic_masks.slots` for the estimated family or a reason to keep
the source. The mask is a grayscale PNG beside the manifest, with integer
IDs in each slot's `labels`. Resolution defaults to 2048. After editing a
mask, update its `mask_sha256` before baking. Use fresh output names for
each proposal. An all-kept assignment cannot bake.

This experiment targets opaque props. Unrecognized distributions and
generic slots on skinned meshes, tinted materials, transparent materials
or unsupported UV layouts stay on keep. Existing explicit name presets
still apply. Use a fitted layout for characters. Inspect narrow accents,
mixed trim, highlights and painted shadows. Similar colors or unreliable
metal maps can give plausible-looking wrong answers. The five comparison
assets informed the rules, so agreement with their previous assignments
does not establish performance on unfamiliar assets.

## Local visual segmentation pilot

For an opaque prop with one static node, one mesh, one named slot, embedded
base color and metallic-roughness textures and one untiled UV0 atlas,
the pilot can propose a 2048 px mask. It expects the trial export layout
with unit scale and a +90 degree rotation around X on the node. The barrel
fit uses local Z as the upright axis. Use the CPU proposal above for more
general layouts.

Install the Studies extra in the RAC environment. Supply a separate CUDA
Python interpreter with PyTorch, torchvision, Transformers 4.57.1, the
Segment Anything package (`segment_anything`), NumPy and Pillow. Provide
local model folders `clip-vit-large-patch14` and `grounding-dino-base`
under the same root, with processor files, configs and `model.safetensors`
in each. Use a trusted SAM ViT-B 01ec64 checkpoint. The runner verifies
its digest before loading. All inference runs offline. Model weights and
their licenses are separate from RAC.

Check GPU availability and free memory first. Set the paths below to local
files. Use a new output directory. Include `--hoops` only for a single
upright barrel in a barrel-and-crates scene.

```powershell
nvidia-smi
$src = 'work/example/barrel.glb'
$out = 'work/example/visual-01'
python scripts/visual_material_masks.py $src $out --models 'D:/models' --sam 'D:/models/sam_vit_b_01ec64.pth' --python 'D:/vision/Scripts/python.exe' --hoops
```

The pilot renders eight 768 px views with per-pixel UV coordinates. CLIP
ranks 30 descriptions. The winning description must win a majority of
views and have at least half the mean-logit softmax probability. Grounding
DINO and SAM suggest parts. The fusion code requires local evidence from
at least two views for a part to contribute spatial support. Color and
response rules refine the result. The supported finish recipes cover the
nine [pictured examples](releases/material-coverage.md#what-happens-with-unfamiliar-props).
Other families or insufficient object agreement leave the slot on `keep`.

Review `inference.json` for model hashes and detections, then inspect
`assignments.json`, the PNG mask and `palette.json`. A local `profile.json`
holds the extra classes. The `automatic_masks.support` entry includes
visibility, view support and any fitted rings. When the mask looks right,
run the same bake as for a CPU proposal.

```powershell
rac run-stage material-sweep --source $src --textures "$out/assignments.json" --output "$out/finished.glb" --report "$out/sweep.json"
```

## Reproduce the Raider comparison locally

This example depends on the acquired Candidate06 source and three retained
class masks (`material-1.png`, `material-4.png` and `material-8.png`).
These large asset inputs stay on the workstation. The fitted layout in [raider.py](../scripts/studies/raider.py)
checks their hashes and isolates the reviewed strap, knee, plate and hardware
rules from generic material matching. The `raider-v2` layout separates
face and neck weights, retains the repaired ear and handles skin beside
the gloves. Only the fitted layout layers relief over the previously
selected skin response. Generic classes use their own material ranges.
J is only used for comparison.

```powershell
$base = 'work/raider-polish-20261105'
$src = "$base/review-candidate06/Raider.glb"
$out = 'work/raider-rebuild-01'
python scripts/material_sweep.py --init $src "$out/assignments.json" --studies --raider-masks "$base/finish-masks"
rac run-stage material-sweep --source $src --textures "$out/assignments.json" --output "$out/Raider-K.glb" --report "$out/sweep.json"
```

The report records the active programs, revision, renderer, driver and
input/output hashes. The master preserves the original binary prefix.
Review packages can separately prune superseded maps and optimize PNGs.
Compare decoded maps by material and channel because storage order may change.
Visual approval is a separate step.

To reproduce candidate L, use a fresh directory and append
`--continuous-raider` to the initializer with the same inputs. This selects
`raider-v3`. The default fitted layout stays on K. The new option uses
surface votes, connected metal samples and fitted boundaries to protect
stitching, fittings and fabric. The receipt counts added grain and plate
samples separately.

```powershell
$out = 'work/raider-coverage-01'
python scripts/material_sweep.py --init $src "$out/assignments.json" --raider-masks "$base/finish-masks" --continuous-raider
rac run-stage material-sweep --source $src --textures "$out/assignments.json" --output "$out/Raider-L.glb" --report "$out/sweep.json"
```

## Verify

```powershell
$env:RAC_TEST_GLSL = '1'
python -m pytest tests/test_material_sweep.py tests/test_glsl_studies.py
```

The opt-in test bakes a seven-class atlas twice and checks every region,
normal length and identical output on the same machine. Cross-driver
floating-point results can vary. When adding a field, include its provenance,
scale and filtering, a class in the profile and a repeatable swatch test.
