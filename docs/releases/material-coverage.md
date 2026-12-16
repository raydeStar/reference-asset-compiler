# Automatic material masks and continuous metal wear

16 December 2026 · Release candidate on main

RAC can now propose an editable material mask when a painted prop arrives
as one slot called `Material.001`. The original paint stays in place.
Inspect the mask, then bake leather, metal, fabric and other finishes in one
pass. Framewright reads the resulting GLB directly.

**Start with the CPU proposal.** Use the optional local vision pilot when
similar colors hide different materials. Reserve the fitted character
option for the exact Raider source. The [setup guide](../GLSL_STUDIES.md)
covers all three paths and the [first six comparisons](material-studies.md)
show what the underlying sweep does.

## Brass, steel and scratches

The left lid band used to read as enamel. The matcher now follows brass
and blue-gray steel through shadows using color ratios sampled from the
same atlas. The general metal shader scatters curved scratches in object
space with varying length, direction, spacing and intensity. Fitted wear
zones keep their authored placement.

![Chest before and after, with the lid, end arch and mask in matching views](../images/material-coverage/chest.png)

The artist chose **D** on the right. In three small band interiors, brass
coverage rose from 0%, 90.6% and 92.2% to 100% each. Adjacent paint samples
stayed at zero. A separate chest-only correction averaged 114 vertex normals
on the arch to remove a shading break. The sweep leaves geometry alone.
Look closely at chipped paint and dark recesses when checking the mask.

## What happens with unfamiliar props

The first blind trial ran unchanged rules over ten completed assets. Five
received a finish and five stayed unchanged. The matcher confused warm
paint with wood on the bobbin, rock and cottage. A generated mask still
needs a visual check.

The next trial used eight views per object, local segmentation and the
existing paint and response maps. Eight of nine props received multiple
classes. The paper glider received one. We developed the prompts and
material rules with these nine assets in view, so the results tell us
little about accuracy on a new collection.

![Nine Framewright comparisons, each with the previous surface, visual proposal and proposed mask](../images/material-coverage/visual-nine.png)

## The barrel test

The visual proposal on the left missed metal where the hoops crossed
texture seams. **B**, selected on the right, fits four tapered rings to
the existing metal samples and extends the finish across gaps. The wear
settings stayed fixed.

![Barrel before and after continuous coverage in Framewright](../images/material-coverage/barrel.png)

![Barrel material masks before and after fitting the hoops](../images/material-coverage/barrel-masks.png)

| Measured on the same barrel | Visual proposal | With hoop fitting |
| --- | ---: | ---: |
| Metal in 55,131 sampled hoop interiors | 42,137 (76.4%) | 55,004 (99.8%) |
| Five-degree sectors below 80% metal | 94 of 288 | 1 of 288 |
| Rope samples | 47,204 | 47,204 |

These counts measure coverage against the fitted shape. One area near the
crate remains uncertain. A fresh run reproduced the selected mask and
packed GLB byte for byte on the review workstation.

## Raider straps and armor trim

**K** on the left reproduces the selected 1.45 mm leather, reduced strap
shine, cloth, skin and metal. **L** on the right uses nearby surface
samples to recover missing grain and steel across texture seams.
The shoulder lip stays leather. Fitted knee boundaries limit spill onto
gray trousers.

![Raider K and L under matched Framewright lighting](../images/material-coverage/raider.png)

![Raider K and L coverage masks showing repaired regions](../images/material-coverage/raider-masks.png)

The fitted pass changed 41,264 strap samples and 317,599 plate samples.
The rebuild matched all 31 texture bindings and 503 non-image streams in
the retained L comparison. L remains optional and awaits visual review,
especially at the knee edges and buckles.

## Try it from a source checkout

Use an acquired, painted GLB and a fresh output directory. The initializer
can run on CPU. Baking the Studies finish requires OpenGL 4.3.

```powershell
python -m pip install -e ".[studies]"
$src = 'work/example/source.glb'
$out = 'work/example/mask-review'
python scripts/material_sweep.py --init $src "$out/assignments.json" --auto-masks
```

Check the proposed classes in `assignments.json` and the numbered PNG
beside it. Skip the bake when every slot says `keep`. If you edit the mask,
update its SHA-256 in the manifest. Then run the sweep.

```powershell
rac run-stage material-sweep --source $src --textures "$out/assignments.json" --output "$out/finished.glb" --report "$out/sweep.json"
```

The stock path remains available. Existing GLBs are unchanged. Rebaking a
general Studies metal class uses the new scratch pattern. Keep the previous
GLB to preserve its precise appearance. The [vision pilot](../GLSL_STUDIES.md#local-visual-segmentation-pilot)
needs separately supplied local weights. No character files, model weights
or production replacements ship with this update.
