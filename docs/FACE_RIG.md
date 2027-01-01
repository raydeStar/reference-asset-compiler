# Facial expressions and the live webcam face

*Type: how-to*

`rac face-rig` gives a finished character a full set of facial expression
controls, and `rac face-live` drives them from a webcam in a local page. It is
for a head built from a placed Google GNM Head fit, the route in
[CHARACTER_FRONT_END.md](CHARACTER_FRONT_END.md#optional-portrait-study-with-google-gnm)
and [`rac portrait-finish`](releases/portrait-studies.md). Ennix was the first
(2026-12-18); his prototype and evidence are in `work/ennix-face-20261218/`.

Everything runs on this computer. The webcam picture never leaves the browser
tab, and nothing is uploaded.

## What it makes

A derivative GLB, `<character>-face.glb`, with:

- **68 morph targets named for the OpenXR `XR_ANDROID_face_tracking` standard**
  (63 face, 5 tongue: `jaw_drop`, `lip_corner_puller_l`, `eyes_closed_r`,
  `tongue_out` and so on). `_l` is the character's own left. They sit on the skin,
  its ink outline, the teeth and the tongue. A head built from an expressive
  pose also gets `rest_neutral`, which relaxes the sculpted expression.
- **Eye gaze** as rotation morphs of the eyeballs about GNM's eye joints, 16°
  across and 12° up and down at weight 1. GNM's own `eyes_look_*` shapes move
  the lids, and the rig keeps those too.
- **Mouth and lids made fit to move.** Teeth and tongue are set back 2.5 mm and
  narrowed 6%. They get ivory enamel, gums and back-of-mouth shading as vertex
  colour. The tongue keeps a pink-red over its front 14 mm, the part that comes
  out, and darkens to 30% by 34 mm back. The mouth bag is painted dark red. Lid texels a blink stretches are
  lightened toward that eye's lid colour, so a closed eye shows skin rather
  than painted socket shadow. The ink outline is removed around the lips and
  eyes, where it would show as dark bands.
- **Masks for viewers that can stencil.** The skin's mouth-bag triangles, then
  its eye-socket triangles, go last in its index list. `extras.rac_face_rig`
  records their ranges, the head and neck pivots, which parts turn with the
  head, and the camera target the page uses.

The character itself, and any accepted authority, is never modified.

## How it is built

1. **Shapes.** `face_rig_worker.py` runs in the GNM environment. GNM v4
   `OPENXR_HEAD` names the 68 controls but has its own, smaller identity space.
   Each control is therefore converted to the full Head expression basis with
   Google's `OpenXRToPCAConverter`, then evaluated on the fitted identity.
   `delta = Head(identity, converted control) − Head(identity, 0)`. The
   receipt's `bake.json` records the linearity, about 0.03 mm for jaw plus smile.
2. **Placement.** This is the per-axis scale and offset that took GNM metres
   onto the character. It is solved by fitting the rest head to the
   registration mesh, starting from the eyes. You can also pass it as JSON. For
   Ennix, the solved values matched the hand-measured ones to 0.01 mm.
3. **Matching.**
   - Parts are found by distance to GNM's vertex groups: skin, eyes, upper and
     lower teeth, tongue.
   - Skin vertices that sit exactly on placed GNM vertices take theirs. Matches
     then grow through GNM's connectivity across later reshaping, as far down
     as the lowest exact match and within 25 mm.
   - The rest are filled smoothly, fading to no motion 35 mm below.
4. **Build.** This writes the sparse morph targets, gaze, teeth fit, mouth
   colours, paint, outline trim, masks and extras. Then comes the **teeth
   check**: tooth vertices that end up in front of the lips. It covers 46 mouth
   poses, seen from the front and from 35° on either side.

## Run it

GNM environment as for `rac gnm-fit`. Tested at GNM `46d0608a`, which includes
`gnm/shape/conversion/openxr`; the first run downloads `gnm_openxr_head.npz`
(34 MB) into the GNM cache.

```powershell
$gnm = @('--python', 'C:\gnm-env\Scripts\python.exe', '--gnm-root', 'C:\src\GNM',
         '--cache-dir', 'C:\models\gnm')
rac face-rig character.glb work/face-rig `
    --identity work/face-fit/parameters.npz `
    --rest-head work/face-fit/head.npz --rest-key expr @gnm
```

| Option | Use |
| --- | --- |
| `--registration earlier.glb` | the character's head was reshaped after assembly; give the GLB whose head still sits on GNM (same vertices) |
| `--rest-key neutral` | the head was built from the neutral pose: no `rest_neutral` |
| `--placement p.json` | `{"scale":[sx,sy,sz],"source_origin":[…],"target_origin":[…]}` instead of solving |
| `--node ROLE=NAME` | name a part the search misses (`skin`, `eyes`, `upper_teeth`, `lower_teeth`, `tongue`) |
| `--shapes shapes.npz` | rebuild from an earlier bake without GNM (about 4 minutes for Ennix) |
| `--whole-jaw` | off; the drawn-character build turns it on for people | the sides of the jaw follow GNM's own all the way to where the new face is sewn on, so the cheek does not stop short of the chin |
| `--blink-gain`, `--gaze`, `--teeth-back-mm`, `--teeth-scale` | the measured defaults: 1.2, 16 12, 2.5, 0.94 |
| `--sewn` | for a GNM face sewn into another skin (`scripts/drawn_character` does this): points outside the seam are never taken for GNM's, and close neighbours move alike, so the seam does not fold |
| `--no-lid-paint`, `--no-mouth-paint`, `--keep-mouth-materials` | leave a part of the surface as it was |

`face-rig.json` records hashes, the placement, the matches, paint, masks, the
teeth check and any correction to the input (Ennix K's understated buffer
length). Its status is `pending_visual_review`, and the output carries `.rac-keep`.

Ennix's replay (rac4, the tongue painted for being out; rac3 had the dark tongue):

```powershell
rac face-rig work/ennix-planes-20261218/Ennix-K.glb work/ennix-face-20261218/rac4 `
    --registration work/ennix-finished-20261217/Ennix-E.glb `
    --shapes work/ennix-face-20261218/rac/shapes.npz --rest-label "His smirk at rest"
```

## Try it on the webcam

For the whole body as well as the face, see [BODY_LIVE.md](BODY_LIVE.md). Its `rac live-finish` closes lips that part
when they should touch and tucks eyeballs that poke through a lid.

Once per checkout, install the page's two pinned libraries: three.js (MIT) and
MediaPipe Tasks Vision (Apache 2.0).

```powershell
npm ci --prefix scripts/face_live
```

The page also needs MediaPipe's Face Landmarker model (Apache 2.0, about 3.6 MB):
[face_landmarker.task](https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task).
The copy tested here has SHA-256 `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff`.
Keep it outside the repository and point `--model` or `RAC_FACE_LANDMARKER` at it.

```powershell
rac face-live work/face-rig/character-face.glb --model C:\models\face_landmarker.task
```

The command opens the page on 127.0.0.1:5288. Allow the camera, hold a relaxed
face and press **Calibrate neutral**.

- **Mirror** (on by default) behaves like a mirror. **Swap sides** fixes a wink
  landing on the wrong eye.
- **Expressiveness** scales every control except gaze; lip controls stop at 1.
- **Smoothing** steadies jitter, and **Head motion** sets how much of your head
  turn he copies.
- The **tongue** comes from the tongue camera below when face-live has GNM.
  Otherwise hold **T** or the **Tongue** button, which also force it with the
  camera on. The button lights while either is held. At full hold the tongue is
  out 1.7 and down 0.6, with the jaw at least 0.5. Out alone reads as an open
  mouth from the front, and 1.3 and 0.4 stopped short of a real tongue-out.

### Tongue camera

MediaPipe's tracker reports no tongue. Give face-live the GNM environment and
the page reads it from the camera with GNM's GLR landmark model (`edge_xxs`,
33 MB; its first start fetches it into the GNM cache, as `rac gnm-fit --preset
edge_xxs` does). Of its 729 points, 30 sit on the tongue tip:

```powershell
rac face-live work/face-rig/character-face.glb --model C:\models\face_landmarker.task @gnm
```

- The server starts `face_tongue_worker.py` in the GNM interpreter. While the
  page sees a face it sends a square crop around it (at most 448 px, raw RGB,
  to 127.0.0.1 only), one at a time, and eases the returned weights in. The
  panel says whether the tongue camera is on, starting or off, and why.
- What it reads is GLR's own uncertainty on the tip points, in eye widths. On
  GNM's four sample clips it sits near 0.012 with the tongue in, whether the
  mouth is closed, smiling, puckered or wide open, and rises to 0.035–0.09 with
  the tongue out, side licks included. The tracker counts it from
  max(0.026, 2.2 × this face's baseline), full 0.016 later. The baseline is the
  20th percentile of the last 150 crops.
- A hard laugh on a webcam reaches 0.06 too, because the open mouth is dark. So
  the tip must also be at least 1.6 to 2.2 times less certain than the lips, and
  must hang at the lower lip: the wider the mouth, the lower. A tip up inside a
  wide mouth is a tongue lying in it.
- Only a level past 0.3 to 0.6 shows. Half a tongue lies across the lower teeth.
- Replayed on the clips it finds 59 of 61 tongue-out frames and shows any tongue
  in 6 of the 327 others, 15 when blurred (`tests/test_face_tongue.py`). Nearly
  all are a frame or two of lag as the tongue goes out and in.
- Where the tip points sit gives the side: past 0.1 of a mouth half-width it
  adds `tongue_left` or `tongue_right` (mirrored like the rest), up to 0.8.
- **Tongue sensitivity** (0.5–2) divides those thresholds for a camera or face
  that needs it.
- Speed on the i9-14900K workstation, CPU only: about 40 ms a crop on 4 threads,
  which is `--tongue-threads`' default. With the default thread count it was
  130 ms, and 8 or more threads were slower again. The page sends about 9–15
  crops a second. LiteRT's GPU path failed here (`dxcompiler.dll`), and the
  large GLR model sees no more tongue at 3.2 s a frame.
- Crops go as raw pixels because the browser's JPEG encoder took a second per
  crop while the face tracker kept the page busy.

The page draws teeth only over the mouth bag and eyes only over their sockets.
A lip pressed onto the teeth, or a lid squeezed past the eyeball, then covers
them.

`--unreal` also sends the weights to a game review's play session; see
[GAME_REVIEW.md](GAME_REVIEW.md) (Face rigs). The page then says so above the
hint and must stay visible, since a hidden tab stops tracking.

For review renders without a camera, add `?pose=jaw_drop:.5,lip_corner_puller_l:1`
with `view=front|three|side`, `yaw=`, `pitch=` and `roll=` in degrees, and
`smirk=` for the rest weight. `mask=0` shows the unmasked mouth and eyes.
`window.__face` exposes `ready`, `error`, `frames`, `face`, `delegate` and
`tongue` (the tongue camera's state, level and counters) for headless checks.

## Gates and limits

- Review it live and with fixed renders: the front, three-quarter and side
  views, then a blink, a grin, talking, the tongue, gaze and a head turn. The
  tracker test proves only that it runs.
- Google's converted mouth shapes press the lips 1–5 mm through the teeth in
  smiles. GNM's own head does the same, with 1,599 vertices flagged over 95
  poses. The teeth fit brings Ennix's count from 1,459 to 104, and the page
  masks the rest. Engines without the stencil mask show what the teeth check
  reports.
- The eye mesh is usually a front cap. Gaze past about 20° shows its edge.
- MediaPipe gives 52 ARKit-style blendshapes. The page maps them onto the
  OpenXR names, but there is no tongue, cheek suck or separate funnel corners.
  The tongue camera adds out, down, left and right, but not up. Its direction
  is reliable only for a clear lick to one side: on a sideways lick along the
  lips, GLR's tip points stay near the middle, though the tongue still counts
  as out. It has been measured on GNM's sample clips and a fake webcam, not
  yet on Mark's own camera.
- In Unreal, the game review road takes a face rig as it is
  ([GAME_REVIEW.md](GAME_REVIEW.md), Face rigs). It adds the game face
  component's MakeHuman names as mixes of these controls, pushes the teeth back
  by a pixel depth offset in place of the page's mask, and carries the mouth's
  vertex colour. `rac face-live <glb> --unreal` sends the page's weights to a
  play session started with `run_game_review.ps1 -FaceLive`. The smirk slider
  does not reach the game, which bakes the rest at 0.75; head turn is not sent.
- Ennix's rig is 75 MB, over Framewright's 65 MiB upload limit. Review it in
  the live page.
