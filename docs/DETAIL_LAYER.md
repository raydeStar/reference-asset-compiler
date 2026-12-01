# The detail layer

*Type: reference*

A model's sheet stops at about a millimetre a texel. One 8192 sheet over the
CT-08.1-B corner return (45.7 m² of wall, both sides) is 843 pixels a metre:
1.2 mm a texel, and at best 1,200 if the sheet were packed with no waste. A
headset at arm's length wants roughly two to three times that (inferred from
headset pixel density, not measured here). A pore or a grain of stone is
smaller than a texel anyway, which is why `material-sweep` fades its own fine
pattern out on a sheet that coarse.

So the finest layer does not go on the sheet. It is a small tile the engine
repeats by world position, switched on class by class by the surface mask the
compiler already writes. Two pieces:

| Piece | What it does | Where it runs |
|---|---|---|
| `rac run-stage detail-tiles` | Makes the tiles from the surface profile | CPU, about half a minute a class at 4096 |
| `scripts/run_detail_layer.py` | Builds the Unreal material, a level to stand in, and photographs it | Unreal 5.8; the capture needs the GPU |

It is the second half of a pair. The first half is making the sheet itself
hold what it can: see "Sharpening a registered picture first" in
[REFERENCE_PATCH.md](REFERENCE_PATCH.md). On the wall, the detail layer alone
added grain and pits but left the soft ripples; the sharpened picture alone
made the tool marks crisp; the two together were the best of the four.

## Making the tiles

```powershell
rac run-stage detail-tiles --source finish\material-response.json `
  --output finish\detail-tiles.json --report finish\detail-tiles.report.json
```

The source is the same `rac.surface-response.v1` profile `material-sweep` was
run with. For each class whose `pattern` a tile is made for, the stage writes
a height map, a normal map and a roughness map into a folder beside the
manifest, and the manifest names them with their hashes. Today that is
`pores` (pitted stone). A class with `smooth`, or with a pattern no tile is
made for yet, is named in the report with the reason.

- The tile is always 4096 pixels to the metre (0.24 mm a texel).
  `--resolution 2048` makes a half-metre tile, not a coarser one.
- The amounts are physical. Everything scales with the profile's `pitch_mm`;
  for the wall's limestone (3.8 mm) the tile has 0.11 mm RMS of relief, 1.3 mm
  from the deepest pit to the highest grain, and tilts 6.9° at the 90th
  percentile.
- It is seamless because it is built in the frequency domain, and it comes
  from the profile and `--seed`. Nothing is downloaded and nothing is taken
  from a picture.
- The normal is stored green-down, as Unreal reads it. The roughness is a
  multiplier centred on a half, stored sRGB-encoded, because Unreal's
  world-aligned texture function samples as colour.

## Building and photographing it in Unreal

```powershell
python scripts\run_detail_layer.py --project work\ue5-validate\RacValidate.uproject `
  --content-root /Game/DetailLayer/CT081B --out work\detail-layer\ct081b `
  --model shipped=finish\model.glb --mask finish\surface-ids.png `
  --assignments finish\surface-assignments.json --tiles finish\detail-tiles.json --capture
```

Give `--model LABEL=GLB` more than once to compare versions of the same model
side by side; they share the mask. Without `--capture` it only builds. In Git
Bash, set `MSYS_NO_PATHCONV=1` or the shell rewrites `/Game/...` into a
Windows path.

What it makes, all under the content root:

- `M_RacDetailLayer`: the GLB's own colour, normal, response and occlusion,
  plus the detail normal and roughness laid by world position
  (`WorldAlignedNormal`, `WorldAlignedTexture`) and blended in where the mask
  holds the detailed class. Parameters: `DetailSurfaceClass` (the mask's value
  for the class), `DetailTileCm`, `DetailNormalStrength`,
  `DetailRoughnessStrength`.
- For each model, `MI_<label>_plain` (both strengths 0) and
  `MI_<label>_detail` (1 and 0.5).
- `L_DetailLayer`: every model in both versions, side by side, under one sun
  and a sky light. Open it to stand in front of the wall yourself.

With `--capture` it then photographs each shot of each version three times, a
few tens of seconds apart, and builds `sheet-detail-layer.jpg` from the last
pass. The run report says how far the last two passes differ, in two parts:
how much brighter the whole frame got (exposure keeps settling, two or three
per cent a pass on the wall) and what is left once that is taken out (about
half a grey level when settled). A frame still changing in its picture, which
is what a texture or shader arriving late looks like, stops the run, and so
does a black capture.
The raw frames are deleted once the sheet is built unless `--keep-frames` is
given. Shots default to the whole front from three metres and its middle from
arm's length; `--shots shots.json` names your own, in the model's own metres.

On the wall: 28 s to build two models, about 2.7 minutes to capture sixteen
frames once the GPU was free.

## What it will not do to your project

On 30 November 2026 an early version of the build script cleared and saved the
validation project's startup map: its own level had failed to create, the
startup map stayed open, and the script carried on. There was no backup; the
map was rebuilt with `scripts/ue5/build_gallery_level.py`. Three things came
out of that and are tested:

- The script works in a content root of its own and refuses one that exists.
  It never deletes, and never clears a level's actors.
- It checks that the open level is the one it has just made before the first
  spawn and again before the save.
- The launcher hashes every other level in the project before and after each
  engine run, and stops with the level's name if one changed.

A model whose import does not land where its GLB says (the cameras would miss)
stops the build before anything is saved.

## Limits, said plainly

- One class of one material is layered. Where a profile gives tiles for
  several classes the first in name order is used and the rest are named in
  the job (`classes_not_layered`).
- Only `pores` has a tile. Wood, cloth and metal have none yet.
- The tile is generated, not authored. It was judged on one wall.
- Framewright's viewer shows a GLB's own maps, so this layer can only be
  judged in Unreal.
- The capture's light is a low sun with default exposure and Lumen off, and
  the test textures have streaming off. The frames are dim, and because
  exposure is still settling the version photographed last in a pass is a
  fraction of a per cent brighter than the first. They are for comparing
  versions with each other, not for judging the scene's look.
- The default glTF import brings the response map in twice, one copy flagged
  sRGB. The material reads the linear copy; a material built another way
  should check which it got.

## Launch modes, because each script needs a different one

| Flag | What you get | Used for |
|---|---|---|
| `UnrealEditor-Cmd -run=pythonscript -script=X` | No editor world | Import and read-back only |
| `UnrealEditor-Cmd -ExecutePythonScript=X -nullrhi` | A world, no renderer; exits when the script returns | Building and saving the level |
| `UnrealEditor -ExecCmds="py X" -RenderOffscreen` | The full editor; stays up until the script quits it | Capturing frames |

`-ExecutePythonScript` on the full editor closes it the moment the script
returns, before a frame is drawn. The capture script drives itself from a tick
callback and calls `quit_editor()` when its last pass is written.
