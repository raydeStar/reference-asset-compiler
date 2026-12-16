# GLSL Studies in the material sweep

RAC can bake several surface finishes into an acquired GLB in one
`material-sweep` run. Each assigned slot is rasterized once. The stage samples
the required [shader fields](../scripts/studies/shaders/credit.md) and writes
tangent normals and packed material response. Base color and geometry stay
intact. Framewright and other viewers need no custom shader. The stock
sweep and renderer target remain separate options.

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
recipe supplies that information.

Check `relief_texels` in each study class receipt. If all detail is filtered
out, the report warns that the pitch, scale or resolution needs attention.
Try a denser atlas or an appropriately coarser fabric. For example the
sofa used `upholstery` after its original 1.5 mm weave fell below the
sampling limit. A normal map already present on the source can still
produce nonzero overall tilt when the new field contributed nothing.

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

## Verify

```powershell
$env:RAC_TEST_GLSL = '1'
python -m pytest tests/test_material_sweep.py tests/test_glsl_studies.py
```

The opt-in test bakes a seven-class atlas twice and checks every region,
normal length and identical output on the same machine. Cross-driver
floating-point results can vary. When adding a field, include its provenance,
scale and filtering, a class in the profile and a repeatable swatch test.
