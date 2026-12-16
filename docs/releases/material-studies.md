# One material sweep for skin, leather, cloth and metal

16 December 2026 · Release candidate on main

RAC can now bake all four finishes in one run on an existing painted GLB.
The result uses ordinary glTF textures. Framewright needs no extra shader.
See the [setup and assignment guide](../GLSL_STUDIES.md) for the optional
OpenGL 4.3 dependency, supported slot names and reusable class masks.

![Six original and finished assets captured in Framewright](../images/material-studies/collection.jpg)

## What changed

- Start with `python scripts/material_sweep.py --init source.glb assignments.json --studies`
  in a source checkout, then run `rac run-stage material-sweep` with that assignment.
  Existing recipes keep their current behavior unless they select the new profile.
- The initializer matches whole material names. It leaves unfamiliar names
  alone. Supply the material boundaries once for a shared atlas, then reuse
  the assignment. Source, mask and profile digests protect against stale inputs.
- A single graphics context compiles the needed fields on demand. The report
  records the programs and driver. Generic assignments warn when no new relief
  survives texture filtering. Oak grain and board-formed concrete are experimental.
- The procedural fields are adapted from [GLSL Studies by Gökay Aydoğan](../../scripts/studies/shaders/credit.md).
  The baked maps carry surface detail. Highlights follow the viewer's lights.

## Raider replay

[Compare the pre-trial Raider with the sweep](../images/material-studies/raider.jpg).
The selected version J combined separate trials. K started from the same
pre-trial model and three fitted masks. It applied 1.45 mm leather grain,
less shine on the straps, fabric twill, wear at two metal scales and
1.36 mm skin detail in a single stage. J was never a bake input.

Across the master files, all 24 active images matched after decoding and
all 503 non-image data blocks matched byte for byte. The same checks passed
for the two review packages. Framewright comparisons covered 20 matched
views in three lighting setups. The review packages share a simplification
of unused head texture padding beyond a 32-pixel guard. Masters retain
the original padding.

## Five more finished assets

Each link opens a matched Framewright capture. The original is on the left.
The right side uses the same geometry, paint, camera and lighting. The
inputs used a generic material name, so these examples have reusable
assignments based on their existing paint and material channels.

| Asset | What to look for |
| --- | --- |
| [Field radio](../images/material-studies/radio.jpg) | Highlights break across the tarnished case and small fittings. The display stays smooth. |
| [Sunset sofa](../images/material-studies/sofa.jpg) | A 3.2 mm weave softens the cushion highlights. The original tears, seams and patterned pillow stay visible. |
| [Winged boot](../images/material-studies/boot.jpg) | The pale upper takes a leather grain. Short scuffs break up the gold trim. |
| [Lakeside rowboat](../images/material-studies/boat.jpg) | Oak relief follows the mesh axes. This single assignment does not track the direction of individual planks. |
| [Wind-up duck](../images/material-studies/duck.jpg) | Metal feet, rim and joints contrast with the smooth enamel shell. |

These are visual trials on existing work. All five retained their base color
and mesh data and replayed identically on the test machine. Driver differences
may affect numeric results elsewhere. The screenshots are review evidence.
The source models, full-resolution maps and local project remain separate.
Asset approval, deformation and Unreal runtime checks remain independent.
