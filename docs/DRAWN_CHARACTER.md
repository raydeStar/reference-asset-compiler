# A front drawing to a painted, game-ready character

*Type: how-to*

Three drawings go in: front, left side and back. A character comes out with a scanned head and body, real fingers and ears, paint taken
from the drawing, and cloth, leather, metal and skin that hold up from 30 cm away. It is ready for either rig route.
Cartoon people and creatures work too, and one line in the character file gives any of them [a talking face](#a-talking-face).

## What to ask the artist for

| Drawing | Shows | Save as |
|---|---|---|
| Front | The whole person in an A-pose, arms out, palms visible, legs apart | `ref/front.png` |
| Left side | Exact profile, standing straight, the arm hanging | `ref/left.png` |
| Back | The same A-pose from directly behind | `ref/back.png` |

All three: the same clothes, the head and the soles at the same height in every picture, a plain light background, even
light, no shadow on the floor, about 1024 x 1536. List the ones that were drawn: `"drawn": ["front", "left", "back"]`.
Draw the right side too when it differs (a bow, a satchel).

Only the front is a must. What nobody drew, a picture model makes up from your words in `describe`, and everything behind
that side is then a guess: it is what gets sent back most. The build says so when it starts and when it ends.

## Run it

Make a folder under this checkout's `work/` (the scan launcher works only there):

```
work/porter/character.json
work/porter/ref/front.png
```

```json
{
 "id": "CH-01.2", "name": "Porter", "person": "man", "height_m": 1.80, "drawn": ["front", "left", "back"],
 "describe": {
  "head": "short wavy black hair, warm brown skin, short dark stubble, open cream collar",
  "head_back": "short wavy black hair tapering to the nape, both ears visible, cream collar",
  "left": "what is seen from the character's left side: hair, sleeve, apron, trousers, boots",
  "back": "what is seen from behind. Say what is NOT there too: a plain band, no bow"
 },
 "materials": {
  "the shirt": "linen",
  "the apron with its band, bow and strings": "canvas",
  "the trousers": "denim",
  "the boots with their laces and soles": "leather",
  "the metal buttons, rivets and eyelets": "metal"
 }
}
```

`materials` lists what the person wears and what each thing is made of. Name everything that is worn, six things at most,
and put small metal parts last. The surfaces are `linen`, `cotton`, `canvas`, `burlap`, `denim`, `wool`, `knit`, `silk`,
`felt`, `leather`, `suede`, `wood` and `metal`. Do not list skin or hair. Without `materials` everything is painted but
nothing has a weave, and parts of one garment can take the colour of another.

Add `describe.right` only when the two sides differ (a bow, a satchel). Otherwise the left side is mirrored.

```powershell
python scripts\drawn_character\build.py work\porter\character.json --until views
```

**Stop and look at `ref/`.** Is it the same person in the same clothes in every picture? A wrong picture becomes wrong
geometry. The `map-*.png` pictures are the same views in flat colours, one colour per line of `materials`: red, green,
blue, yellow, magenta, cyan. Each garment must be one colour all over.

To try out the words in `describe`, `make_views.py ... --only left --quick` draws a picture in about 11 seconds in place of
60 to 90. Do not build from quick pictures: the hair turns glossy, cloth changes colour, and a coded picture can come back
at another size than the drawing. Draw the ones you keep again without `--quick`. Then:

```powershell
python scripts\drawn_character\build.py work\porter\character.json --from scan
```

Open `scratch/compare.jpg`. The model is `character.glb`: metres, feet on the floor, facing the viewer, three materials
(`Skin`, `Hair`, `Outfit`), about 65,000 triangles. Each material has a colour, a relief and a response picture
(occlusion, roughness, metal), 8192 for the outfit and 4096 for skin and hair, also in `tex/final/`.

The build also writes `game-review.json`, the recipe for [the game review road](GAME_REVIEW.md): height, materials, sleeves
and, for a creature, its joints from the drawing. It is written once; change it as you like.

```powershell
scripts\run_game_review.ps1 -Recipe work\porter\game-review.json -OutputDirectory work\porter\game-V1 -Through finish
```

`-Through finish` only rigs, on the processor, in about a minute. Look at `02-landmarks/overlay-front.png` there: each dot
must lie in the joint it stands for. `-Through export` adds `04d-bend-check/bend-check.jpg`, the character in eight bends
with faults in red. Then run it without `-Through` (add `-Face` for a talking face) for the game.
For an apron or a skirt front that hangs past the crotch, put `"apron": true` in the character file before building.

### Another scanner: TRELLIS.2

The scan comes from Hunyuan3D, which looks at all three drawings. `"generator": "trellis2"` in the character file uses
[TRELLIS.2](TRELLIS2.md) instead. Choose it when Hunyuan3D's licence rules it out: that one does not cover the European Union, the
United Kingdom and South Korea, nor what is made with it there. TRELLIS.2 is MIT.

It sees the front drawing only. From the front the result is as good, with crisper hair and clothes; from the side and the back it is
worse: hair and skin get mixed at the temples, and a tuft that only the side shows is missing. It takes three to four minutes longer.

It adds a step, `drafts`: ten quick tries of the body and ten of the head, of which the build takes the one that covers all your
drawings best. To choose for yourself, stop there:

```powershell
python scripts\drawn_character\build.py work\porter\character.json --from drafts --until drafts
```

Look at `scratch/drafts-body.jpg` and `scratch/drafts-head.jpg`; the green one is what it will take. Count the fingers, look at the
back. Another is better? Put its number in the character file, for either part or both: `"pick": {"body": 3, "head": 7}`. The
finished scan is the same design as its draft, only finer. None is good? `"drafts": 20` adds ten more; those that exist stay.
Then go on with `--from scan`.

## A cartoon or a creature

The face and hand finders were trained on people. A goblin's face they miss or put in the wrong place, so say where it is,
in pixels of `ref/front.png`:

```json
"face_points": {"l_eye": [589, 318], "r_eye": [437, 320], "mouth": [520, 420], "chin": [515, 495]},
"settings": {"ears": "scan"}
```

`l_` is the character's own left, on the right of the picture. The middle of each eye, the middle of the closed mouth line
and the lowest point of the chin are enough; the outlines are traced from there. `measure` stops and asks for these when it
finds no face. With `face_points` in the file nothing is measured by human proportions any more: the scan keeps its own
hands and ears, and the head is laid on the drawing by its outline. Its skeleton comes from the drawing too: shoulders,
elbows, wrists, every finger joint, knees and ankles. Placed by human shares, a goblin's shoulders were at eye level.

## A talking face

```json
"face": "talking"
```

This needs GNM set up once, as [BODY_FIT.md](BODY_FIT.md) says; [FACE_RIG.md](FACE_RIG.md) has the expressions. GNM's face is
bent onto the character's, sewn into the head, and given real eyeballs with the drawn irises, teeth, a tongue and 68
expressions. The model with the expressions is `face/rig/character-face.glb`; `rac face-live` shows it moving with a webcam.

| Look at | Good | If not |
|---|---|---|
| `scratch/face-marks.jpg` | A line round each eye opening, one along the mouth, one round each tusk | Correct `face_points` |
| `scratch/face-points.jpg` | Dots on the brows, the sides of the nose, the lips and the jaw, none on an ear or a lock of hair | Correct `face_points`; hair over a brow is allowed |
| `scratch/face-fit.jpg` | Resting, open mouth, blink, half blink, smile and pucker, each without holes round the eyes; a cartoon's lids are smooth and round like the ball under them. Two lips with a rolled edge meet along the mouth, whole at the corners in the smile too | The scan of the head is poor there: another `"scan_seed"` |
| `scratch/faces.jpg` | The finished model in eight expressions: the smile shows teeth and no lining outside the lips, both eyes shut in the blink | Lining or inner lip outside the mouth: check the mouth line in `face-marks.jpg` first |

A cartoon mouth already runs from cheek to cheek, so a full human grin has nowhere to go. The steps hold each expression to
what the face has room for, let it follow the curve of the cheeks and take the skin beside the lips along. Eyeballs larger
than a person's narrow behind the lids, or they would show through the temples. Eyes taller than a person's also get an
upper and a lower lid of their own, waiting behind the skin: a human blink borrows the skin under the brow, and a cartoon
has none to spare. The mouth line of the drawing becomes two lips: they touch on the line, have a round edge sized to the
face, and take the colour of the clean skin round them, with the drawn line only down in the crease. The line
stops where the mouth does; a small tick drawn across the end of a smile is a dimple. A tusk drawn on the mouth line becomes a tooth
of its own, with the drawn foot, tip, width and lean, and its root in the lip. The teeth behind are drawn in where a cheek has no
room for them in some expression. A person's eyes are found by their whites, a creature's by `face_points`. None of this has a setting. What the drawing cannot tell with the mouth shut is what the teeth look like:
`"teeth": "pointed"` in the character file draws every tooth to a tip, for goblins and other biters.

### Added to a finished character

```powershell
python scripts\drawn_character\add_face.py work\porter work\porter-face
```

When a character is approved with a still face, this gives it one that talks and leaves the rest alone. The first folder is only
read. The finished paint is laid back onto the new skin line for line; hair and clothes keep their sheets and give up about a
fifth of their triangles for the eyes and teeth. It takes four to eight minutes on a 75,000-triangle hero. Look at the four pictures above, and at the old
and the new face side by side: only the eyes should differ. They are round now, so they no longer break up seen from below.

## Production finish

```json
"finish": "production"
```

No picture sees the inside of a boot, an inner trouser seam or the back of an apron, so `paint` can only run the nearest
colour into them. For a hero, or anyone the player gets close to, the `gaps` step has the picture model paint those spots
on the finished model. Not every material gains by it: leather, suede, canvas and denim get back their seams and edges;
soft cloth such as a linen shirt only turns blotchy, so it keeps its own paint. Everything the drawings did see stays as
it was. Without this line the step does nothing.

It changes little at a distance. Look at `scratch/gaps.jpg`, before over after. Pictures that moved the figure, or came
back in other colours, are refused by themselves, and `scratch/gaps.log` says which. A part of a picture that disagrees
with what the drawings show close by, like an apron drawn too long, is left out. To choose the garments yourself, name
them: `"settings": {"gaps": ["the boots with their laces and soles"]}`. To take everything back:

```powershell
python scripts\drawn_character\fill_gaps.py work\porter\character.json --undo
```

A picture takes about 20 seconds with `Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors` in ComfyUI's `loras`
folder, about 2 minutes without. The paint is the picture model's idea of what is there: two boots may not match stitch
for stitch, and the straight back is never repainted, because the model draws the front of the clothes there.

### Clothes drawn again on the finished sculpt

```json
"settings": {"redraw": "on"}
```

Side and back pictures are made before there is a sculpt, and a seam, a hem or a lace in them never lies quite where the sculpt
has it. No setting repairs that for good, since every new character is off in other places. With this setting the `gaps` step
goes the other way round. It turns the painted model, takes a picture from six sides of the clothes without head and arms, and
four round each forearm that has something of its own on it, and has the picture model draw what is missing in those pictures.

- Only what nobody has drawn is free to change. All else in the picture is held still, the outline too, so nothing can turn, grow
  arms or move. Each turn gets four tries with fixed seeds, and each garment is taken from the try that did it best: none does
  them all well. What stayed blank is drawn once more. A garment that every try spoiled keeps its old paint.
- The picture to copy from is our own front view, but only the half that the turn shows. With the whole front in sight a pouch on
  the left hip was drawn on the right one too, in five tries out of five.
- Each turn starts from what the turns before it painted, so that laces and trims go on round the corner.
- The drawn clothes are kept in `redraw/drawn.png`. `plain`, `again` and `trims` are done to them in the step `mend`, so a change to one
  of those takes minutes: `build.py <character.json> --from mend`.
- Leather, canvas and denim are drawn wherever the artist's drawings do not show them squarely; `gaps` names other garments. A
  linen shirt comes back blotchy, so there only what no picture saw at all is drawn. Sleeves on an arm keep their paint.
- Every picture is measured: nothing outside the sculpt, the artist's lines still there, the old colours. Something nobody asked
  for, like a second pouch, is cut out.

Look at `scratch/redraw.jpg`: asked, drawn and used, one above the other, pink where nothing was taken. `redraw/report.json`
has the seeds and what was measured. The way back is `redraw.py <character.json> --undo`, then the two commands it names.

A narrow line that nobody asked for can still get through, like a gold stripe down a boot, and a hem's trim can break off where no
drawing showed it. Look for those two.

It draws over the sculpt; it does not mend it. A hem cut ragged by `label` stays ragged, and what lies on the hidden side of a
bracer is still the picture model's idea.

## How heavy it is

`reduce` keeps the finished model inside the triangle budget of its tier (`profiles/triangle-budgets.json`): 80,000 for a
`hero`, which is what you get unless the character file says another `"tier"`. Hands, a talking face, eyes and teeth stay as they are; clothes, hair and the rest
give up the same share. `scratch/reduce.log` has the count. It stops when a tier is too small for a face that talks.

## What it needs

`python -m pip install -e ".[drawn]"`, PyTorch with torchvision for the point finder, Blender 5, and:

| Variable | Points at | Used by |
|---|---|---|
| `RAC_COMFY_ROOT` | ComfyUI with the Qwen-Image-Edit-2511 weights (about 18 GB of card memory) | `views`, `gaps` |
| `RAC_TRELLIS2_ROOT` and two more | only with `"generator": "trellis2"`, and only if it is not in the usual place: [TRELLIS2.md](TRELLIS2.md) (about 7 GB of card memory) | `drafts`, `scan` |
| `RAC_LEGACY_ROOT` | the studio tree of [AI_STAGES_SETUP.md](AI_STAGES_SETUP.md) (about 10 GB of card memory) | `scan`, sharpening |
| `RAC_DWPOSE_MODEL` | `dw-ll_ucoco_384_bs5.torchscript.pt` | `measure`, `fit` |
| `RAC_GNM_PYTHON`, `RAC_GNM_ROOT`, `GNM_CACHE_DIR` | GNM, see [BODY_FIT.md](BODY_FIT.md) | `pieces`, only for a talking face |
| `RAC_HUMAN_TEMPLATE` | an hm08 template from `scripts/blender/export_human_template.py`; use `--gender 1` for a man, `0` for a woman | `label`, `pieces` |

The scans wait their turn on the workstation's GPU reservation. Everything after them runs on the CPU: about 7 minutes for a creature with
a talking face on a 24-core computer, half of it painting. `gaps` is the exception, it draws pictures on the GPU.
You can draw the views elsewhere and drop them into `ref/`; pictures that exist are kept.

## The sensible pass

A picture model draws things that cannot be: a hem that is lower from the side, a stripe down one boot, the outline of a hand on a
coat. The build looks for them at three points and writes a picture each time. It only points; look at each spot and decide.

| When | Look at | What it tells you | What to do |
|---|---|---|---|
| End of `views`, before the scan | `scratch/sense-drawings.jpg` | The four drawings at one height, with every garment's ends marked. The log lists what does not agree and asks what cannot be measured | Draw the wrong picture again now (delete it in `ref/`, `--from views --until views`): later it costs an hour |
| End of `reduce`, before the paint | `scratch/sense-lines.jpg` | The drawn lines in red on the bare sculpt. A belt whose red lines run beside the sculpted belt will be painted beside it | `pins` for what is off |
| Step `sense`, after the paint | `scratch/sense.jpg` and `sense.json` | Lines on the clothes no drawing shows, strongest first: where on the body, how it is painted, what the drawings show there (pink: nothing). *Hidden* ones lie behind an arm or flap and show once the character moves, or on a garment's inner side, where they never show | Copy the spot's `plain` entry from `sense.json` into the setting `plain`, then `--from mend`. Not for a spot with a trim or a seam in it: `plain` takes those off too |

Many of the spots are fine as they are: cloth the picture model drew where nobody had, and drew well. An empty list is no
proof either. The check sees the clothes only, not skin or hair.

## When something looks wrong

Each step leaves a picture. Look at the first one that is wrong, fix that step, and run again `--from` it.

| Step | Look at | Good | If not |
|---|---|---|---|
| `measure` | `scratch/points.jpg` | A line down the middle of every finger | Give the bad points in drawing pixels: `"hands": {"l": {"8": [612, 790]}}` (0 wrist, then four per finger from the thumb) |
| `views` | `ref/*.png` | Same person, same clothes, straight side view | `make_views.py ... --fix left "Remove the bow at the back."` corrects one thing; `--only left --seed 7` redraws |
| `views` | `scratch/sense-drawings.jpg` | Belts, hems and boots at one height in all four | [The sensible pass](#the-sensible-pass) |
| `drafts`, only TRELLIS.2 | `scratch/drafts-body.jpg`, `drafts-head.jpg` | The green one has whole hands, legs apart and a back like the drawing's | `"pick"` another number, or more `"drafts"` |
| `scan` | `candidates/*/` | Whole hands and feet, nothing fused | Fix the views first. Then another `"scan_seed"` (with TRELLIS.2 another `"pick"`) |
| `fit` | `scratch/fit.jpg` | The green outline lies on the drawing | A sleeve or hem far out means the scan differs from the drawing: rescan |
| `label` | `scratch/seg.jpg`, `lab-head.jpg`, `lab-body.jpg` | Hair green, skin pink, cloth red; the cuff where the drawing has it | Usually hair or skin the colour of the cloth. See the note below |
| `fit`, a creature with TRELLIS.2 | `scratch/head-features.jpg` | In the last picture scan and drawing are one: one pair of eyes, one mouth | Another head `"pick"`: a scan with a different face cannot be laid on |
| `label` | `scratch/lab-head.jpg` | Whole ears, one on each side, at the height of the drawn ones | `"ears": "scan"` keeps the scan's own ears, for hair that hides them |
| `label` | `scratch/neckline.jpg` | The green line follows the open collar down to the point of the V | Shirt and skin of one colour. List the shirt in `materials` and run again from `views` |
| `label` | `scratch/materials.jpg`; `scratch/label.log` says how far each outline is off | Every garment one colour, edges on the drawing's edges | Over 8% off: delete that `ref/map-*.png` and run `--from views` to draw it again |
| `pieces` | `scratch/lab-cut.jpg` | Smooth borders between skin, hair and cloth, no crumbs | Fix `label` first; the cut only follows it |
| `label` | `body/left.png`, `right.png`, `back.png` beside `ref/front.png` | Waist, hem, boot tops and soles at the same height in all four; `scratch/label.log` lists the rows it matched | Redraw that view: a garment drawn much longer than in front cannot be matched |
| `sheet` | `scratch/compare.jpg` | Matches the drawing in front, and plausible from the sides | Blurred: no picture sees that spot, or a view is out of line. Check `head/views.json` |

How a common fault looks on the model, and where it comes from:

| On the model | Cause | Do this |
|---|---|---|
| No sculpt: `the launcher froze 3 times` | The launcher held the graphics card for two minutes without starting the scan, three times over | The last lines of `scan/<part>/<number>/run-frozen1.log` say which of its checks it stopped in. Nothing was generated, so run `--from scan` again |
| Cloth paint on the skin, or skin paint on the collar | The cut is not where the paint changes | Look at `lab-cut.jpg`, then `neckline.jpg` |
| A patch of one garment has another garment's colour | It is missing from `materials`, or its coded picture is wrong | Look at `materials.jpg` |
| Skin looks like plastic | The rig recipe sets its own skin roughness | Leave `skin_look` out: the skin brings its own |
| Weave far too large | The height in `height_m` is wrong | Correct it; surfaces are in real millimetres |
| A button there twice, or squeezed | It is missing from the coded picture of the side it faces | `metal` must list the buttons in `materials`; look for them in `scratch/materials.jpg` |
| Pale patches at the soles | The shadow on the drawing's floor | `materials.jpg` must leave the shadow black; list the shoes in `materials` |
| A strap or belt twice, or with a rim in a third garment's colour | The side picture has it a little elsewhere, or the coded picture blurred its edge | Both are corrected when the garments' colours differ clearly. Two browns are left as coded: redraw `ref/map-*.png` |
| A creature's collar has a rim of skin | The scan's collar is higher than the drawn one | Corrected in `label`; the log says `collar rim taken for neck` |
| Streaks on the lids when he blinks | A brow close above the eye painted onto the folded lid | Lids take the colour of the skin round the eye. If it shows, look at `scratch/faces.jpg` and give the brow's place in `face_points` |
| Crinkled skin round a big cartoon eye | GNM's narrow lids folded over in a wide opening, and the scan's bumps of its own eyes in the normal map | Both are evened out for eyes that get lids of their own; the log of `pieces` says `a cartoon's eyes`. If it shows, look at the outline in `face-marks.jpg` |
| Dark cracks at the corners of the mouth in a smile | The line in `face-marks.jpg` runs past the mouth, or a cheek too short to take up the smile | Ticks are cut off the ends and 4 cm of cheek past them moves along. If it shows, correct `mouth` in `face_points` |
| Brown or dark marks on the lips | The dark lining behind them counted as shade on the skin | Left out of the evening of the light by `paint` |
| The coat's colour in the fold between neck and shirt collar | No picture sees in there, so the nearest paint won | `plain` with `"whole": true`, once per picture that looks into the fold (`front`, and both sides with `"out": -0.3` so the far wall counts), each with `inside` a second outline. Then `--from mend` |
| Blue or white glints on the back teeth in the game | Wet teeth mirror the sky, which should not reach in there | `teeth_look` in `game-review.json`: a talking face starts at roughness 0.7, specular 0.15, albedo 1.5 |
| Teeth come out through a cheek | A wide mouth, and a cheek an expression draws in | `face` draws the back teeth in and says how far (`FACE back teeth drawn in to`). Under 80% the mouth in `face-marks.jpg` is likely too wide |
| A tusk is missing, or an odd lump | Too few white points on the mouth line | It must be outlined in light blue in `face-marks.jpg`; draw it whiter or larger |
| The inside of the boots or legs is a smear | No picture sees it | `"finish": "production"` |
| A crease from the nostril to the mouth corner | A person's smile line squeezed between a wide nose and a wide mouth | `face` lays such skin down on the scan and says how much (`points stood off the scan`). If one stays, compare it with the scan in `face-fit.jpg` |
| Raised brows or a frown hardly show | Big eyes or a wide mouth, moved only as far as a person's | `face` makes them as large as the features and lists them (`moved more:`) |
| A frown is still a grin | The mouth was drawn smiling, and a person's frown is too small to undo it | `face` measures the drawn grin (`drawn with a grin`) and bends the whole mouth out of it for a frown and puckered lips |
| A coloured nose turns to cheek colour before its edge | The modelled nose is wider than the drawn one | `paint` carries the nose's colour round to where the ball meets the cheek; its nostrils stay as drawn |
| Specks down the side of a cheek in a smile | The moving face pinched against the still skin beside it | Smiles die away towards that edge. Look at the smile in `face-fit.jpg` |
| A brace or strap spreads out on top of the shoulders | Only the side picture sees there, almost edge on | `paint` keeps it as wide as the front and back pictures show it; both must have it in their coded pictures |
| A thin lip on the floor round the soles | The scan took the drawn floor shadow for a surface | Taken in by `pieces`; the log says how wide it was |
| White or grey marks along a boot or an edge | The paper or the shadowed floor of a drawing counted as clothes | Trimmed off every picture by `paint`; clothes that are white all over keep all but their rim |
| A small dark mark on a creature's face | A drawn eye, brow or lock lands beside the modelled one | Dropped in `paint` when it is small. A large one means a view is out of line |
| Laces or seams drawn twice | Two views disagree about where they are | `"redraw": "on"`, or redraw the side view |
| Shirt or skin colour on something worn on a bare arm | The garment's outline in `ref/map-right.png` or `map-left.png` is loose, or the drawn arm hangs otherwise than the model's | Outline it exactly and set `"maps": "exact"`; `paint` then lays the drawn bracer onto the model's (`what is worn on the arm`) |
| A clasp, a seam or a brow's end painted a second time further round | A side picture has it elsewhere than the front drawing | Nothing to set: where the front drawing sees most of such a mark and does not have it, it is painted over with the cloth round it. If it still shows, most of it lies out of the front's sight; use `worn` |
| A patch of skin on the shirt under an arm | No drawing sees there, and `label` had run the arm's skin on | Nothing to set for bare arms: what faces out on the body's side of the arm bone is shirt |
| A gold trim that stops in the middle of the cloth, or skips part of a hem | It ran on behind an arm, where no picture sees it, and the redraw fills in plain cloth | `trims` |
| A hair or a stroke painted on the clothes | It lay over them in the drawing | `again` |
| A smudge on a white cuff, flecks on a plain sleeve, a pale patch above the cuff | Folds and light of a drawn arm that hangs otherwise than the sculpted one | `plain` |
| Laces, belts or trims that stop short at the side | No drawing shows that side squarely | `"redraw": "on"` |
| A dark curl painted on the shirt beside the real strand | The drawn strand counted as shirt | Leave the strand white in the map, to its very tip, and set `"maps": "exact"` |
| A dark wedge on the jaw, a dot on the chin | The shadow drawn under the chin, or a strand's end, lies a few millimetres up on the face | `"jaw_shadow": "clean"` |
| Hair painted as skin round the ear, the ear on the neck | The drawn profile is not the sculpted one, and the side close-up went on at the wrong size | `side_face` |
| Black slots across the chest, a ragged or doubled collar | The close-up scan has its own copy of the collar, cut off flat, and the two were blended | `"collar": "body"` |
| Loose strands like strings of beads, or a dark patch of hair on the cheek behind them | So the scan has them; the pictures show hair where the cheek is behind it | `"strands": "smooth"`, with `"voxel_mm": 0.9` and more `hair_triangles` |
| An ear, a nostril, a clasp or a hem is painted beside the sculpted one | The scan has it elsewhere than the drawing; no registration of the whole picture moves one detail alone | `pins`, read off the grid `pins.py` draws |
| Hem or gold trim painted on the seat of the trousers | The drawn hem hangs lower than the sculpted one | `pins` for that picture, the drawn edge onto the sculpted edge |
| Cords and lumps beside a chain or a clasp that the drawing does not have | The scan made them up | `level`, with the drawn ring or clasp under `raised` |
| Buttons painted across a strap, a wheel badge that is a cog, all spread and smeared from the side | The scan made up another thing than the drawing has; the paint is in place but its shape is not | `level` with the drawn buttons or badge under `raised`, on the `left` or `right` picture for a sleeve, and `pins` that bring the drawn one onto it |
| A gold or copper edge painted a finger's breadth inside a lapel or a coat's front edge | The sculpted edge lies elsewhere than the drawn one | `pins`, a point every 2 cm along the edge and along the edges beside it |
| A trim smeared wide over the front of a coat, below the hand | A side drawing has the hand right beside the coat's edge and the sculpt has them apart, so `pins` stretched what lies between | Pin the trim's inner edge as well as its outer one, and `skip` the strip behind the hand on that side picture. Rebuild from `label` |
| A coat's edge is saw-toothed: the scan made lumps of drawn stitching | Stitches are drawn with shadows, so they were sculpted | `smooth` with a strip about 30 pixels wide along the edge and `rounds` 300. Rebuild from `pieces` |
| The back of the hand has a step across the fingers, or fingers are joined | `"hands": "scan"` keeps the scan's bare hands | Leave `hands` out: bare hands come from the template, with nails, in the drawing's pose |
| Copper or stitching repeated in blotches over the side of a coat; half a white cuff painted as forearm | The `left` and `right` drawings put the coat's front edge and the cuffs up to 12 cm from the sculpted ones, and a coat's side takes its paint from them | `pins` for `left` and `right`: the front edge from lapel to hem, the cuff's corners, the wrist and the hand, in one group with `reach` 170 and `smooth` 10 |
| Orange or blue patches on a shoulder, along the waist or down a skirt | Light the artist drew along the figure's edge, painted on as if it were cloth | `plain` there, on the picture that shows it |
| Metal buttons that are uneven, doubled or drawn out, with a broken highlight | They are a few pixels across in the drawing, and two pictures paint each one | `buttons` |
| The rolled edge of a lapel, or a coat's front edge, painted as one wide band | The picture sees it at a slant and its thin trim runs out | `plain` with `"whole": true` and `face`, then `trims` with `colour` |
| A smudged place that `plain` leaves smudged | Its marks were taken for another garment | `"whole": true` |
| The edge of a coat painted in the brown of the trousers or a strap behind it | It was taken for that garment where a hand hides it in the drawing | `worn` with `inside`, then rebuild from `paint` |
| A dark patch in the shape of a hand on a coat | The hand hid the cloth in the drawing, and `redraw` refused the pictures of that garment (`redraw/report.json`, `took` above 1) | `plain` round it, then rebuild from `mend` |
| Hair blotched on top, with pale specks | No picture looks down on a head | `"hair": "strands"` |
| A lock of hair over an ear painted as skin | The scan grew them together and the picture shows an ear there. They are parted by themselves now | Rebuild from `label` |
| A badge on a sleeve with a second one smeared over half of it | The front picture sees it at a slant and drew it another size | `skip` for it on the `front` picture |
| Plates with hard edges on the cheeks, seen from the side | The front close-up's last centimetre of cheek is sideburn or a rim of light, and the side close-up was matched to it | `"skin_match": "even"`; call the sideburn hair in `ref/map-head-front.png` |
| Trousers with ragged edges on the tunic behind the arm, cloth on the thigh behind a flap | No picture sees there, and the build guessed | `worn` |
| The cloth inside a ring shines like a mirror | The ring was outlined as a solid disc | The ring under `raised` in `level` |
| Brown or pale streaks on dark hair from every side | Light drawn on the hair, baked in | `"hair_shine": "plain"` |
| Sideburns or a nape with one hard outline, like a cap; a flat dark patch on the cheek | Smooth cheek that counts as hair: the scan has no strands there | `hairline` |

`label` learns the colours of skin, hair and cloth from each drawing. Skin and cloth of nearly the same colour are the
hard case; the cuff is still found, because it is fitted as one slanted ring round the forearm.
  An arm the drawing shows bare nearly from the shoulder has no cuff to find: skin and whatever is worn on it, a bracer or a band,
  then go by the front and back pictures, and the cut settles into the sculpted crease.
  Loose strands and collars are told from skin and shirt by being a few millimetres thick, each piece as a whole.

Optional settings go under `"settings"` in the character file:

| Setting | Default | What it does |
|---|---|---|
| `cloth_colours` | 5 | How many cloth colours are matched between the drawing and the other pictures |
| `seat_rounds` | 500 | How much the seat of the trousers is loosened; 0 keeps the scan's |
| `bare_legs` | `false` | `true` for shorts or a skirt: skin-coloured parts below the hip are skin, not brown boots |
| `ears` | `template` | `scan` keeps the scan's ears; with `face_points` that is the default |
| `side_face` | none | Three numbers from `ref/head-left.png`, in pixels of a picture 1024 across: the height of the pupil, the height of the underside of the chin, and where the nose ends. The side close-up is then laid on by them instead of by its profile. The log of `label` says `LOOK: the side close-up does not fit` when it is needed |
| `collar` | `close-up` | `body` when a stiff collar stands up round the neck: the close-up scan then gives head, hair and neck only, the body scan keeps its whole collar and shirt, the side and back close-ups paint no clothes, and the drawn neckline is followed all the way up |
| `hands` | `template` | `scan` keeps the scan's hands, for gloves and claws; with `face_points` that is the default |
| `outfit_texture` | 8192 | Size of the outfit's pictures; 4096 for a small card |
| `gaps` | the leather, suede, canvas and denim ones | Garments the `gaps` step paints |
| `again` | none | With `redraw`: spots to draw once more on the finished clothes, all else held: `{"in": "front", "points": [...], "say": "The collar is plain cloth."}`, the points off `pins.py`. Good for taking a stray stroke away, not for adding a trim. Alone: `redraw.py <character.json> --again`, 2 min |
| `trims` | none | Carries a trim on where no picture shows it: `{"in": "left", "what": "tunic", "wide": 3.7, "like": [474, 469], "points": [...]}`. Begin on the painted trim; along a hem the points go on its very edge; `"seam": [[x, y], [x, y]]` ends it cleanly on a seam. `"colour": [140, 84, 46]` instead of `like` where none is painted, `"dash": [14, 2]` for stitching, `face` and `inside` as for `plain`. Rebuild from `mend` (minutes), or `paint` without `redraw` |
| `plain` | none | Cloth that is meant to be plain: `{"in": "front", "what": "shirt", "arm": true, "points": [...]}`. Marks inside the outline go to the garment's own colour and its folds stay. `"arm": true` takes in the forearm and its cuff, `"behind": true` the far half of the body as well (the inside of the other leg), `"out": 0.2` on a side picture spares the coat behind a sleeve, `"like": [x, y]` for a spot to take the colour from, `["front", x, y]` on another picture, `folds` (7) how strong the folds may be, `"whole": true` when a mark stays because it was taken for another garment. `"face": 0.35` keeps to cloth turned that squarely to the picture, `"inside": {"in": "front", "points": [...]}` to what a second picture shows inside that outline too. Runs before `again` and `trims`. Rebuild from `mend` (minutes), or `paint` without `redraw` |
| `buttons` | none | Round metal buttons, one clean piece each: `{"mm": 25, "at": [["front", 404, 356], ...]}`, the middles on the sculpt as `pins.py` shows it. What was painted round them goes back to cloth. `colour` [red, green, blue] 0 to 1 (off the painted brass), `high` in mm (2.2). Rebuild from `mend`, or `paint` without `redraw` |
| `skip` | none | Places where one picture has no say and the others paint: `{"in": "front", "what": "badge", "points": [...]}`, the points on the sculpt as `pins.py` shows it. For a badge on a sleeve or a lapel's edge that a picture sees only at a slant. Rebuild from `paint` |
| `redraw` | `off` | `on` draws the clothes again over pictures of the finished sculpt; takes the place of what `gaps` does |
| `teeth` | `human` | `pointed` draws every tooth of a talking face to a tip |
| `palms` | `as drawn` | `flat` keeps the template's palm square to the viewer |
| `maps` | `redrawn` | `exact` when `ref/map-*.png` and `ref/map-head-*.png` were made on the pictures themselves, pixel for pixel: they are then taken at their word. For clothes of nearly one colour, or when the picture model gets the garments wrong |
| `voxel_mm` | 1.3 | How fine the joined surface is; 0.9 for loose strands of hair a few millimetres thick |
| `hair_triangles` | 17000 | What the hair asks of the triangle budget; more for many thin strands |
| `strands` | `as scanned` | `smooth` when loose strands of hair come out like strings of beads: they are smoothed and keep their thickness |
| `jaw_shadow` | `as drawn` | `clean` when the shadow drawn under the chin shows as a dark wedge on the jaw. Not for a beard |
| `pins` | none | Moves a drawn detail onto the sculpted one: `{"head-left": [{"what": "ear", "reach": 110, "points": [[x, y, X, Y], ...]}]}`. Run `pins.py` for the numbers. `reach`: how far outside the points the move fades out. `smooth` (100): lower holds the points harder. Two details that pull against each other go in two groups, one after the other. Rebuild from `label` |
| `level` | none | Regions of the front drawing, or of the picture `in` names (`left`, `right`, `back`), where the surface nearest to it is laid even from edge to edge (`points`, its pixels); `raised` lists what stands up from it again: a `ring` (x, y, radius), a `line` or an `area`, with `half` its half width in pixels and `mm` its height. Rebuild from `pieces` |
| `skin_match` | `close` | `"even"` moves the side close-up's skin to the front's as a whole. `close` matches it spot by spot, and a sideburn or a pale rim at the edge of the drawn face then leaves plates on the cheek. Rebuild from `paint` |
| `worn` | none | Says what is worn where no picture sees: `{"in": "left", "what": "tunic", "points": [...]}`, `what` a word out of one material's name, the points off `pins.py`. `"away": true` means the back of the sheet that picture sees (the inside of a flap; a number such as 0.3 takes its rim in), `"behind": true` the leg close behind it, `out` only what stands out so many metres from the middle, `to` only what stands out no further than that (the inside of a collar, inside the coat collar round it). `"arm": true` reaches the coat close behind a cuff, which otherwise counts as the arm's. Later entries win. Rebuild from `paint` |
| `smooth` | none | Regions of the front drawing where wrinkles are eased away, front and back alike (`rounds`, 60) |
| `hair` | `as drawn` | `strands` lays fine strands along every sculpted lock in the hair's one colour, lighter on its back and dark between two. For hair in one colour; takes the place of `hair_shine`. Rebuild from `paint` |
| `hair_shine` | `as drawn` | `plain` takes light drawn in another colour than the hair's own back to it |
| `hairline` | none | Ends a hairline in strands: `{"in": "left", "skin": [...], "hair": [...], "comb": [0.1, 1], "long": 20}`. What `skin` outlines goes back to the skin round it, and strands about `long` pixels long, rooted in `hair`, are combed along `comb`. Read the points off `hairline.py <character.json> --look left right --around 540 470 130`. Rebuild from `paint`, or run `hairline.py` and `export_glb.py` alone, 1 min |

## Known limits

- Without `"face": "talking"` the eyes are painted on.
- Strips no picture sees (inside of the arms, under an apron's edge) are filled from the cloth beside them, not drawn, unless `finish` is `production`.
- The hands and ears are the template's shape at the drawing's size. Gloves and rings are not modelled.
- One smooth surface runs from skin to cloth. A collar or cuff has thickness, but nothing is modelled under the clothes.
- Long skirts, capes and hair over the shoulders are untested.
