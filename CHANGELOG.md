# Changelog

Release notes live under `docs/releases/`; GitHub releases carry the same text
and any attached wheel.

## Unreleased

### Characters, December 2026

- Drawn characters: people get talking faces, not only creatures. Their narrow eyes are found by the whites, GNM's face goes on as one
  sheet that does not fold, the lids close, and `add_face.py` gives an approved character such a face with its paint kept.
  [Guide](docs/DRAWN_CHARACTER.md#added-to-a-finished-character)
- Body fit: a thick sleeve costs only its own arm, where it used to throw away the whole fit, hips and all.
- Face bones: narrow eyes, of which the lids hide more than half, get their pivots at the centre of the ball.
- Sewn faces: only GNM's own points follow it, so a hair strand or lip corner beside the seam no longer jumps in a laugh; specks along
  the hairline, slits at the collar and folded bits of neck are closed at the same step.
- Drawn characters: a `plain` place marked `whole` is cleaned however small it is, such as the fold between a neck and its collar.
- Game review: a long coat and the trousers under it are told apart by the sheet of cloth, not point by point, so a bagged-out knee no
  longer hangs on the coat's bones and sticks out over the boot.
- Game review: a shirt collar moves with the neck it is sewn to, so no crack opens when the head turns; the recipe's matte teeth reach a
  talking face's own teeth and tongue; expressions are checked on the mesh and set by the review when the game's face keeps its own;
  a crash while the bend pictures are made no longer stops the build.
- Game review: eye textures are kept sharp in memory (Unreal showed a 64-pixel copy, without pupils), and teeth that are GNM's own are
  no longer pushed back into the tongue.
- Drawn characters: the sensible pass. Before the scan the four drawings are compared with each other, before the paint the drawn
  lines are laid over the bare sculpt, and at the end the paint is searched for lines no drawing shows, each with its picture and
  place and the `plain` entry that cleans it. [Guide](docs/DRAWN_CHARACTER.md#the-sensible-pass)
- Drawn characters: a sculpt launcher that freezes before its scan begins is closed and
  started again, up to three times. A scan that has begun is never repeated.
- Drawn characters: the side close-up can no longer shrink away from the face, and a poor
  fit is reported. `"collar": "body"` keeps a standing collar whole and `"side_face"` lays the
  side close-up on by eye, chin and nose. [Guide](docs/DRAWN_CHARACTER.md)
- Drawn characters: `"skin_match": "even"` matches the side close-up's skin to the front's without plates on the cheeks. `worn` can
  reach the cloth behind a cuff and the inside of a collar.
- Drawn characters: `trims` carries a trim on where no picture shows it, and `again` has named spots of the finished clothes drawn
  once more with everything else held still.
- Drawn characters: `hairline` ends sideburns and napes in strands and takes hair painted on a bare cheek back to skin,
  `plain` takes smudges and flecks off plain cloth, and `level` works on the side and back pictures too, for a badge on a sleeve.
  `skip` keeps one picture from painting a place the others see better.
- Drawn characters: with `"maps": "exact"` a dark coat below dark hair is no longer taken for hair, so piping on the shoulders and collar
  is painted. With `"collar": "body"` the made-up coat in the side and back close-ups is left out.
- Drawn characters: with `"maps": "exact"` the shaded fingertips of the side pictures are no longer painted on the coat behind them.
- Drawn characters: bare hands take the thickness of their fingers from the drawing, a thumb's middle joint found too near its
  knuckle is put right, and the hand joins the forearm without a ring. Buttons closer together than 8 cm are all painted.
- Drawn characters: `"hair": "strands"` lays fine strands along every sculpted lock, `buttons` makes each metal button one clean round piece,
  and a lock of hair grown to an ear is parted from it by itself. `plain` takes the garment's own colour when a whole place is smudged,
  `trims` draws in a given colour and in stitches, and both can keep to cloth that faces the picture or lies inside a second outline.
- Drawn characters: the clothes `redraw` draws are kept, and what is mended on them has its own step, `mend`: minutes, not a new half hour of pictures.
- Drawn characters: fitting no longer tears a long coat across its front at hip height, and `smooth` says so when its outline
  touches nothing.
- Drawn characters: ears, laces, clasps and hems can be moved onto the sculpted ones by
  points read off a grid, a clasp or seam is no longer painted twice, and
  `"redraw": "on"` draws what no picture saw over pictures of the finished sculpt.
  [Guide](docs/DRAWN_CHARACTER.md#clothes-drawn-again-on-the-finished-sculpt)
- The game review road bends the finished character eight ways before Unreal starts and
  marks limbs that come through cloth, torn cloth and hems that open.
  [Guide](docs/GAME_REVIEW_FIXES.md)
- `rac run-stage rig --joints` builds a rig on joints a person placed, keeps every other
  joint where it was, and records how far each one moved.
  [Guide](docs/PLACED_JOINTS.md)
- `rac match-artwork` fits a finished character to its drawing, paints it from that
  drawing and draws artwork, before and after side by side.
  [Guide](docs/MATCH_ARTWORK.md) (#67)
- `rac body-live` drives a rigged character's body, hands and face from a webcam in a
  local page. `rac body-take` saves a recorded take into the character's GLB, and
  `rac live-finish` repairs necks, lips and eyes that go wrong in motion.
  [Guide](docs/BODY_LIVE.md) (#66)
- `rac face-rig` adds 68 expression controls to a GNM-built head and `rac face-live`
  drives them from a webcam. [Guide](docs/FACE_RIG.md) (#58, #59)
- `rac body-fit` checks a rig's joints against a human body fitted inside the mesh.
  Both rig routes use it by default where GNM is set up, so set `"body_fit": false` to
  repeat a character approved before 2026-12-23. [Guide](docs/BODY_FIT.md) (#68)
- The game review road now fits hands, hips, climb reach and the glider grip from the
  character, moves long coats on their own bones, looks for holes in cloth, and can
  install and undo a build. [Guide](docs/GAME_REVIEW_FIXES.md) (#61 to #65)
- `rac game-weight` reduces a finished character to a game budget part by part, and
  `rac paint-match` brings garment colours to the artwork's.
  [Game weight](docs/GAME_WEIGHT.md), [paint match](docs/PAINT_MATCH.md) (#59)
- Library clips can be assembled into one performance and exported as a versioned
  package for an engine. [Motion package](docs/MOTION_PACKAGE.md) (#60)
- A local directional finish adds grain and flyaways to sculpted hair.
  [Guide](docs/HAIR_DETAIL.md) (#57)

### Props and materials

`hybrid-finish` tries a material variation on an existing painted prop, reusing its
geometry and occlusion, on the CPU. [Guide](docs/HYBRID_FINISH.md) (#56)

Close-surface review renders a model at stated distances and keeps relief and repairs
inside one material. [Guide](docs/CLOSE_INSPECTION.md) (#53 to #55)

Meshy can be chosen for single-image geometry. It is optional, needs your own key and
uploads the reference picture. Local Hunyuan3D stays the default. (#52)

RAC can fit a single portrait with optional Google GNM, measure feature
drift in matched views and replay fitted proportions, a traced jaw or
comic outlines on a static GLB. Private surface layers stay separate.
[Portrait release notes, evidence and limits](docs/releases/portrait-studies.md).

RAC can propose editable masks for `Material.001`, vary metal scratches
and repair gaps in fitted finishes. A separate local vision pilot uses
eight views of a painted prop. The Raider coverage option is experimental.
[Release notes, limitations and Framewright comparisons](docs/releases/material-coverage.md).

The opt-in [GLSL Studies sweep](docs/GLSL_STUDIES.md) now handles skin,
leather, cloth and metal together on painted GLBs. It recognizes whole
material names, accepts class masks for mixed textures and reports when
a pattern is too fine to survive sampling.
[Release notes and six before-and-after comparisons](docs/releases/material-studies.md).

Stone that looked soft at arm's length has two new answers, both proved on the
CT-08.1-B corner return and asked for by the owner after seeing them there.

`sharpen-reference` enlarges a registered picture four times before
`reference-patch` projects it, with RealESRGAN x4 (the weights Hunyuan3D-Paint
already ships, run in the painter's Python) and then puts the picture's own
tone back, because the upscaler moves colour. The wall's limestone was one
1440 pixel picture over 3.5 m on a sheet with 843 pixels a metre; its tool
marks now read as cut grooves instead of soft ripples, the stone's colour is
unchanged on average, and the oak is untouched texel for texel. About 30 s and
3 GiB of card for a picture; the patch stage takes no longer.

`sharpen-reference` now stops a picture whose detail runs much finer one way
than the other (past 1.5 times, either way) before the GPU is asked for. That
is what a wall flattened out of a steep view of the reference looks like:
CT-04.3-B's two walls measured 1.75 and 1.91, and on the model their stones
were twice as wide as tall. Face-on pictures measured 0.95 to 1.13, and the
other Frastown pictures that go ahead 0.71 to 1.44. Padding copied
outward from an edge and a flat backdrop are not measured. A material that
runs one way (wood grain, boards, rope) goes ahead with
`--detail-runs-one-way "why"`, and the report keeps the reason and the
measure. See [docs/REFERENCE_PATCH.md](docs/REFERENCE_PATCH.md).

`detail-tiles` makes seamless detail maps (height, normal, roughness; 4096
pixels a metre) from the surface profile `material-sweep` reads, for the
classes whose fine pattern a sheet cannot hold. `scripts/run_detail_layer.py`
builds the Unreal material that repeats them by world position on the class
the surface mask marks, stands each model plain and detailed in a level of its
own, and photographs both. It hashes every other level in the project before
and after each engine run and stops if one changed. See
[docs/DETAIL_LAYER.md](docs/DETAIL_LAYER.md).

`paint-sections` takes `--skip-views`: a view is left out of a section's paint
when it adds next to nothing to it, which is when under 1% of the section's
area is painted from it alone and under 10% of the blend comes from it
(`--skip-views ALONE,PART` names another rule). A section that keeps every view
is painted byte for byte as before; one that loses a view is painted again
whole, so its paint differs in detail. On the CT-09.2 cooling shelf it left out
8 of 79 views over 12 sections and took about 8% off the section paint. The
owner compared it with production in Framewright and chose it. It is off unless
asked for, each section's receipt lists every view with what it gave, and a
section painted under another rule is not reused.

The section painter moves its weights less, and paints the same. With the
encodes grouped (`both`), every job after the first brought the denoising
weights to the card only for its first encode to send them back; they now wait
in host memory until the denoise, and the unused text encoder is not moved at
all. `-TransferMode held` (`RAC_PAINT_TRANSFER_MODE=held`) leaves everything on
the card through section and part jobs, for a card with 16 GiB free; below that
the launcher paints as `both`. On four real sections a later job took about
44.4 s as `both` and 42.4 s as `held`, against 45.8 s in production, and `both`
peaked at 8.0 GiB allocated instead of 8.5. Every map is byte for byte the same.

`bake-detail` with relief from paint is faster and bakes the same. Before the
relief is read, each island's edge colour is carried into the gutter a texel a
step; every step passed over the whole sheet, 73 times at 8192. A step now
visits only the texels it can change, with the same sums in the same order. On
two Frastown models at 8192 the stage took 45 s instead of 181 s and 52 s
instead of 184 s, and each model file and its three maps are byte for byte the
same as the ones in production.

`paint-sections` and `paint-parts` take `--no-upscale`: the painter skips its 4x
upscale of each view, which these passes shrink to the bake size anyway. On the
PR-02.3 counter its sections looked the same up close and took 27.7 minutes
instead of about 33. The owner chose it for pieces like that one; the upscale
stays the default, for complex pieces. A section or piece painted with the other
setting is not reused.

`rac time-to-model <folder>`: how long a model took front to back, from the
stage receipts under its folder: each stage in order with its start and
seconds, the time in stages and between them, pauses over 30 minutes left out
(`--each` for a folder of models, `--json`). Stage receipts now carry
`started_utc` and `finished_utc`.

`paint-parts` paints as `paint-sections` does: one painter run for every piece,
each piece's maps finished while the next paints, and each piece's unseen
texels filled near its own faces. The PR-02.3 counter's four pieces took 5.9
minutes instead of 11.4; its colour moved on 0.0087 % of texels, on faces no
outside view reaches, and its metal-rough not at all. `--separate-runs` and
`--inpaint-reach 0` bring back the old way. `bake-shape` hands Blender its
normal map in bulk instead of as a Python list (about 6 s of 72).

The playbook has the Hunyuan3D prop route end to end, with times.

`paint-sections` keeps the card busier and lays sections as they come. The
painter finishes each section's maps (the fills, their conversion and the PNGs)
on a thread while the next section paints, and the pass lays each section over
the first paint as soon as it is written, so little is left once the last one is
painted. The maps are byte for byte the same. The WK-04.1 stair's section pass
took 42 minutes instead of 114, with 26 s left after the last section where
reading and compositing took about 6 minutes; against the stair the owner
passed, the texels that moved lie only on faces no outside view reaches. A
section is about 35 s slower whenever the CPU is busy with other work, such as
another model's bakes or composite, so nothing CPU-heavy should run beside
painting.

`paint-sections` is faster and paints the same. One painter run paints every
section with its models loaded once and writes only the maps; each section's
unseen texels are filled near its own faces instead of across the whole 8192
sheet; and the composite sums and blurs only where a section weighs. On the
WK-04.1 stair a section took 99-132 s instead of 140-197 s, and the composite
4.5 minutes instead of 14.5. The passed stair re-composited from its own
sections is byte-identical; with three sections painted the new way, its
finished maps moved by at most 9/255, on 0.05 % of texels. `--separate-runs`
and `--inpaint-reach 0` bring back the old way.

`project-reference`: the reference picture laid onto the faces of a Pixal3D model
it shows, over the paint. Pixal3D builds its mesh in the picture's camera; the
stage fits that camera (Pixal3D's logged field of view, refined by the outline)
and blends the picture in per texel by facing, line of sight and the cutout, so
the WK-04.3 landing carries its reference's own scratches and dark steel, which
painting in sections had lost. Geometry and picture must be the same image; a
revised picture is refused until the geometry is made again. The Pixal route
bakes occlusion again (the overlapping UVs that broke it are fixed) and, after a
projection, no relief from the paint.

`uv-unwrap` no longer lets two faces share a texel. Smart Project laid the
WK-04.1 stair's folded treads on top of themselves (8.9 % of its texels shared),
which put hidden faces' occlusion and roughness onto visible ones as triangles.
Overlapping faces are now projected again, tighter, until none overlap, and a
layout that still overlaps is refused. The stair's sheet also gained about 55 %
more painted texels.

Pixal3D props look the same in Framewright and Unreal. `bake-detail --no-occlusion`
leaves out the occlusion map, which on Pixal3D's layered game meshes darkened
visible triangles in every viewer that reads it (the stair's treads), and the
browser copy now carries the tangents its normal map was baked against.

Pixal3D meshes the route can use as they come. `level_pair.py` mends each game
mesh: specks, fins on edges shared by three faces, slivers and small holes (the
crate's 9 to 58 open edges went to 0 on four seeds of six). `bake-shape` bakes
again from closer cages where the first bakes a normal facing into the surface,
which removed the stair's black crescent. Notes: [docs/DECISIONS.md](docs/DECISIONS.md).

`pixal-geometry`: one picture to a levelled game mesh and dense mesh with Pixal3D,
in one stage, so Framewright can drive the prop route. `level_pair.py` gains
`--up` (tall and edge-standing pieces), `--flip` and `--height`.

Every GPU stage of the prop route within a 12 GB card, with the same results.
The studio painter at an 8192 sheet peaked at 13.2 to 18 GiB and now at the
diffusion's own 9.1 GiB, maps byte for byte the same (the bake adds one view at
a time; the texel map keeps only covered texels). Pixal3D at 1024 peaked at
14.2 GiB and now at 7.7 GiB, its conditioning exactly the same (NAF upsamples
one attention head at a time). Notes: [docs/DECISIONS.md](docs/DECISIONS.md).

## v0.5.0 — 2026-11-24

Paint by parts. `label-parts` finds a painted model's parts face by face, and in
its reference (Grounding DINO and SAM on 24 renders, votes onto faces, review
views in part colours). `paint-parts` paints each part alone from the reference
with the other parts masked out and lays it on its own faces, so one part's
colour no longer bleeds onto another. `paint-sections` goes over it with its
sections reused. Notes: [docs/releases/v0.5.0.md](docs/releases/v0.5.0.md).

## v0.4.0 — 2026-11-24

Props that hold up at arm's length. A Pixal3D route end to end: Pixal's own
simplification of the same generation as the game mesh (`run_pixal3d.py
--extra-targets`), `level_pair.py`, and a new `bake-shape` stage that bakes the
dense mesh into the normal map. Section paint is baked at texel scale (no more
specks), can be painted on an 8192 sheet, cross-fades between sections, and
keeps the first paint's colour as painted. Notes: [docs/releases/v0.4.0.md](docs/releases/v0.4.0.md).

## v0.3.0 — 2026-11-24

Large models as sharp as small ones. `paint-sections` paints a large model again
in sections at small-prop scale: a 2.2 m skiff went from about 3 mm to about
0.7 mm of surface per painted pixel. It keeps the first paint's colour by default.
`bake-detail --relief-tilt` sets relief from paint to a measured steepness.
New hard-surface finishing stages, an automatic part map, and fixes for the
painter's doubled specular and for seam-cut meshes in the voxel reductions.
Notes: [docs/releases/v0.3.0.md](docs/releases/v0.3.0.md).

## v0.2.1 — 2026-10-31

Faster AI stages: geometry generation is about 3× faster (three views 63 → 21 s,
one picture 55 → 13 s; meshes match to 0.008% of the diagonal), studio paint is
about 40 s faster with byte-identical maps, and the geometry launcher starts
again when run directly under Windows PowerShell 5.1.
Notes: [docs/releases/v0.2.1.md](docs/releases/v0.2.1.md).

## v0.2.0 — 2026-10-30

RAC on a 12 GB GPU: geometry needs 8 GB (byte-identical meshes), studio-route
texture painting peaks under 10 GB at best quality (was 35–44 GB, spilling into
RAM) and runs faster, every AI run records its peak VRAM, and review renders can
use the CPU. Notes: [docs/releases/v0.2.0.md](docs/releases/v0.2.0.md).

## v0.1.2 — 2026-09-11

Stronger lineage and promotion guards, retained compile/bake attempts, consistent
Windows launchers, a shorter resume path and a runnable CC0 crate example.
Notes: [docs/releases/v0.1.2.md](docs/releases/v0.1.2.md).
Completion checklist: [docs/MAINTENANCE_REVIEW_2026-09-11.md](docs/MAINTENANCE_REVIEW_2026-09-11.md).

## v0.1.1 — 2026-09-11

Reliability maintenance for the existing Codex-operated workflow: audits
require every expected stage, failed prop exports stay failed, the installed
CLI works outside the checkout, the doctor gained route profiles, and local
verification matches CI. Notes: [docs/releases/v0.1.1.md](docs/releases/v0.1.1.md);
release: <https://github.com/raydeStar/reference-asset-compiler/releases/tag/v0.1.1>.

## workshop-2026-09-06

The Workshop Update: textures, rigging and the real UE 5.8 showcase (Ayric
v051 in the night workshop, walk GIF, provenance JSON). Release:
<https://github.com/raydeStar/reference-asset-compiler/releases/tag/workshop-2026-09-06>;
the dated record is in `docs/HANDOFF.md` under 2026-09-06.
