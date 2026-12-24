# A front drawing to a painted, game-ready character

*Type: how-to*

One approved front drawing goes in. A character with a scanned head and body, real fingers, and paint taken from the
drawing comes out, ready for either rig route. It is for people you see up close but who do not talk: no live eyes, no
speaking face. Two townsfolk were made with it, first by hand and then with these steps.

The drawing must show the whole person from the front in an A-pose, arms out, palms visible, on a plain light
background, about 1024 x 1536.

## Run it

Make a folder under this checkout's `work/` (the scan launcher works only there):

```
work/porter/character.json
work/porter/ref/front.png
```

```json
{
 "id": "CH-01.2", "name": "Porter", "person": "man", "height_m": 1.80,
 "describe": {
  "head": "short wavy black hair, warm brown skin, short dark stubble, open cream collar",
  "head_back": "short wavy black hair tapering to the nape, both ears visible, cream collar",
  "left": "what is seen from the character's left side: hair, sleeve, apron, trousers, boots",
  "back": "what is seen from behind. Say what is NOT there too: a plain band, no bow"
 }
}
```

Add `describe.right` only when the two sides differ (a bow, a satchel). Otherwise the left side is mirrored.

```powershell
python scripts\drawn_character\build.py work\porter\character.json --until views
```

**Stop and look at `ref/`.** Is it the same person in the same clothes in every picture? A wrong picture becomes wrong
geometry. Then:

```powershell
python scripts\drawn_character\build.py work\porter\character.json --from scan
```

Open `scratch/compare.jpg`. The model is `character.glb`: metres, feet on the floor, facing the viewer, three materials
(`Skin`, `Hair`, `Outfit`), about 58,000 triangles. Give it to [the game review road](GAME_REVIEW.md) or to
`run_rig_candidate.ps1`. For the road, start from this:

```json
"skin_materials": ["Skin"], "hair_materials": ["Hair"],
"bind": {"sleeve_hold_cm": 9, "upperarm_reach_cm": 9, "leg_split_cm": 7},
"hair_look": {"shading": "default", "specular": 0.12, "roughness": 0.8, "albedo": 0.65}
```

`leg_split_cm` is for an apron or skirt front that hangs past the crotch. Leave it out for trousers.

## What it needs

| Variable | Points at | Used by |
|---|---|---|
| `RAC_COMFY_ROOT` | ComfyUI with the Qwen-Image-Edit-2511 weights (about 18 GB of card memory) | `views` |
| `RAC_LEGACY_ROOT` | the studio tree of [AI_STAGES_SETUP.md](AI_STAGES_SETUP.md) (about 10 GB of card memory) | `scan`, sharpening |
| `RAC_DWPOSE_MODEL` | `dw-ll_ucoco_384_bs5.torchscript.pt` | `measure`, `fit` |
| `RAC_HUMAN_TEMPLATE` | an hm08 template from `scripts/blender/export_human_template.py`; use `--gender 1` for a man, `0` for a woman | `pieces` |

The scans wait their turn on the workstation's GPU reservation. Everything after them runs on the CPU, about 6 minutes.
You can draw the views elsewhere and drop them into `ref/`; pictures that exist are kept.

## When something looks wrong

Each step leaves a picture. Look at the first one that is wrong, fix that step, and run again `--from` it.

| Step | Look at | Good | If not |
|---|---|---|---|
| `measure` | `scratch/points.jpg` | A line down the middle of every finger | Give the bad points in drawing pixels: `"hands": {"l": {"8": [612, 790]}}` (0 wrist, then four per finger from the thumb) |
| `views` | `ref/*.png` | Same person, same clothes, straight side view | `make_views.py ... --fix left "Remove the bow at the back."` corrects one thing; `--only left --seed 7` redraws |
| `scan` | `candidates/*/candidate.glb` | Whole hands and feet, nothing fused | Fix the views first. Then another `"scan_seed"` |
| `fit` | `scratch/fit.jpg` | The green outline lies on the drawing | A sleeve or hem far out means the scan differs from the drawing: rescan |
| `label` | `scratch/seg.jpg`, `lab-head.jpg`, `lab-body.jpg` | Hair green, skin pink, cloth red; the cuff where the drawing has it | Usually hair or skin the colour of the cloth. See the note below |
| `label` | `body/left.png`, `right.png`, `back.png` beside `ref/front.png` | Waist, hem, boot tops and soles at the same height in all four; `scratch/label.log` lists the rows it matched | Redraw that view: a garment drawn much longer than in front cannot be matched |
| `sheet` | `scratch/compare.jpg` | Matches the drawing in front, and plausible from the sides | Blurred: no picture sees that spot, or a view is out of line. Check `head/views.json` |

`label` learns the colours of skin, hair and cloth from each drawing. Skin and cloth of nearly the same colour are the
hard case; the cuff is still found, because it is fitted as one slanted ring round the forearm.

Optional settings go under `"settings"` in the character file:

| Setting | Default | What it does |
|---|---|---|
| `cloth_colours` | 5 | How many cloth colours are matched between the drawing and the other pictures |
| `seat_rounds` | 500 | How much the seat of the trousers is loosened; 0 keeps the scan's |
| `bare_legs` | `false` | `true` for shorts or a skirt: skin-coloured parts below the hip are skin, not brown boots |
| `palms` | `as drawn` | `flat` keeps the template's palm square to the viewer |

## Known limits

- Eyes are painted on. For a speaking face use [FACE_RIG.md](FACE_RIG.md).
- Strips no picture sees (inside of the arms, under an apron's edge) are filled from the cloth beside them, not drawn.
- The hands are the template's shape at the drawing's size. Gloves and rings are not modelled.
- Long skirts, capes and hair over the shoulders are untested.
