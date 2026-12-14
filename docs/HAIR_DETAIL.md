# Directional hair detail

Use `hair-detail` when the cut already reads correctly and the individual
locks need more definition. The stage bakes four maps per selected material,
keeps the acquired triangle corners and adds a small number of tapered
flyaways. It produces a single static portrait GLB. Processing runs locally
on CPU after installation. No provider account, inference or strand
generator is involved.

## Run a retained recipe

Use a checkout, Node.js and Blender with offline mode. Install the optional
Python dependencies and the locked MikkTSpace implementation once. Set
`RAC_BLENDER` to the Blender executable or pass `--blender` to each command.

```powershell
python -m pip install -e ".[hair]"
npm ci --prefix scripts/hair --ignore-scripts --no-audit --no-fund
rac polish examples/polish/remora-hair-detail.json --output work/hair/remora01
rac polish examples/polish/ennix-hair-detail.json --output work/hair/ennix01
```

The examples require the retained local portrait GLBs. The repository
contains no character binaries. For a different acquired portrait, copy a
recipe and supply the relative source path, SHA-256, actual image-conditioned
acquisition history and exact material names. A fresh attempt writes
`steps/hair/artifact.glb` and `steps/hair/receipt.json`. Use `--resume` to
verify completed work. The workflow fingerprints the scripts, tangent
module, Node, Blender and installed Python dependency versions.

To exercise the complete path without character files, set
`$env:RAC_HAIR_TEST_BLENDER = $env:RAC_BLENDER` and run
`python -m pytest tests/test_hair_detail.py`. The integration test uses
a synthetic swatch with a separate clearance surface.

## Input and controls

Use one flat scene in metres, Y up, looking down +Z from the head towards
the viewer. Centre the head near the origin. The selected hair must fit
within ±174 mm on each axis. Nodes can have translations. Export a static
snapshot first if the original has a rig, morphs or animation. Keep the
original authority and rig untouched.

Each entry of `sections` maps a preset below to one unique, single-primitive
hair node by **material name**. Supply positions, normals and untiled UV0
in the unit square with an opaque, untinted embedded base colour PNG or
JPEG. The bake replaces the selected material response, including normal
and roughness. Check that any existing custom effects can be set aside.

| Preset | Direction and charting | Map size | Flyaway limit |
| --- | --- | ---: | ---: |
| `sweep` | Smoothed curvature with a parting bias for a swept braid, fresh charts | 2048 | 28 |
| `fringe` | Curvature with a lateral parting bias for shorter front locks, fresh charts | 1280 | 13 |
| `crown` | Existing UV islands with the locks running along V | 1536 | 16 |

Choose `tone` as `cool` or `warm`. These presets also set highlight strength,
crown falloff, flyaway tint and spacing. List untouched scalp caps and
existing silhouette accents in `retained_hair` to exclude them from the
clearance test. Other surfaces provide vertex samples for clearance. A
sampled distance test can miss a collision through a large triangle.
Inspect the part, ears and outline on each new portrait.

MikkTSpace tangents orient the grain. The material uses
`KHR_materials_anisotropy` and `KHR_materials_specular`. Roughness uses
green and specular strength uses alpha in the same texture. A viewer
that drops these extensions will change the highlights. The GLB keeps
the entire old buffer, and UV and tangent splits add vertices. Use a
separate review for pruning, runtime cost, rig binding and motion.

## Reviewed appearance on 2026-12-14

The reviewer accepted the `fine04` hair treatment on both static portraits.
Two fresh runs gave identical output bytes per character on the test machine.
After removing the comparison offset, the three rebuilt hair sections and
both flyaway meshes matched the reviewed side in every attribute and index.
All twelve embedded PNGs and material settings matched. The original buffer
and every unselected node were preserved.

| Portrait | Retained hair triangles | Flyaways | Added triangles | Visual caveat |
| --- | ---: | ---: | ---: | --- |
| [Remora](../examples/polish/remora-hair-detail.json) | 26,000 | 28 | 1,792 | The braid holds its shape. The part can still catch a strong highlight. |
| [Ennix](../examples/polish/ennix-hair-detail.json) | 62,187 | 29 | 1,856 | Better lock separation. Some crown joins still look sculpted. |

| Retained file | SHA-256 |
| --- | --- |
| Remora reviewed pair | `255ec57b879b1982745e7d6966df305a78639368f685453a42f96e30e8f44b5b` |
| Remora single portrait | `8e7119df1703749439f1bb41b212312f34ce9688f58aaff7d85657ba1f7e923e` |
| Ennix reviewed pair | `7222ee7d8025aef0af59a173dd3b2f390e4bf51330e8ebc6a260c1d12df3aff5` |
| Ennix single portrait | `d706dc703b06109dee8f97f24e602f4ba60e308e6ed676da0e564a5f880b1a5a` |

These hashes describe a local replay with Python 3.12.7, NumPy 2.1.3,
SciPy 1.15.1, Pillow 10.4.0, OpenCV 4.11.0.86, Numba 0.61.0,
xatlas 0.0.9, Node 22.15.0, Three.js 0.187.0 and Blender 5.3.
Other toolchains can yield different bytes. Inspect a new run under
matched camera and light conditions. Each new candidate starts with
visual review pending and leaves the production ledger unchanged.
