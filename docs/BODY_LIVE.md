# The live body page: your webcam moves the character

`rac body-live` opens a local page where a webcam drives a rigged character: body, hands and face together. If the
camera sees only a face, the page does just the face. Everything runs in the browser tab on your computer; the
video is not sent anywhere, and is saved only when you press **Record**. It does not need Unreal or any other engine.

Status: working on Ennix. The artist tried it on a webcam on 2026-12-22 and liked the face; the arms, neck and
expressions were reworked afterwards and wait for a second look.

## Start it

Once per checkout, install the page's two libraries (three.js and MediaPipe Tasks Vision):

```powershell
npm ci --prefix scripts/face_live
```

It needs MediaPipe's models (Apache 2.0). Keep them outside the repository:

| Model | Size | SHA-256 of the copy tested | Variable |
|---|---|---|---|
| [Face](https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task) | 3.6 MB | `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff` | `RAC_FACE_LANDMARKER` |
| [Body](https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_heavy/float16/1/pose_landmarker_heavy.task) | 30.7 MB | `64437af838a65d18e5ba7a0d39b465540069bc8aae8308de3e318aad31fcbc7b` | `RAC_POSE_LANDMARKER` |
| [Hands](https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task), optional | 7.8 MB | `fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1` | `RAC_HAND_LANDMARKER` |

```powershell
rac body-live character.glb --face-model C:\models\face_landmarker.task --pose-model C:\models\pose_landmarker_heavy.task --hand-model C:\models\hand_landmarker.task
```

It opens <http://127.0.0.1:5289/>. Allow the camera, stand up straight with a relaxed face and press **Calibrate**.

## The character

Any GLB with a humanoid skeleton. Bones are found by name (Unreal's Manny, Mixamo, VRM and common hand-made names);
lengths, directions and floor height are measured from the rest pose, so there is nothing to tune. If a bone is not
found, the error lists the names in the file and what to type: `--bone upperarm_l=ArmL`, once per bone. Face shapes
from `rac face-rig`, or ARKit-named ones, follow the face. Without any, the head still turns.

To make a light GLB from a rigged `.blend` (the source is only read):

```powershell
blender -b character_game.blend --python scripts/blender/body_live_export.py -- character-live.glb
```

Two numbers may follow the file name: the largest texture in pixels (2048) and how much skin and hair reflect, 0 to 1. The page's
studio light is bright, so a face that looks like wax there wants about `4096 0.35`.

A head much larger than a person's, a cartoon's for instance, is measured, and every shot is framed to show all of it.
Such a face also plays larger: frowns, brows, sneers and puffed cheeks, which hardly score on a webcam, count for more.
If that is still too little, raise **Expressiveness**; if a resting face twitches, press **Calibrate** with a relaxed one.

### Finish the neck and the expressions

A character that looks right standing still can show faults once somebody moves it. One command looks for them:

```powershell
rac live-finish character-live.glb --out character-finished.glb
```

It writes a new file and never changes the one you give it. Nothing has to be named: the face is the part with the most
face shapes, the neck is the skin joined to it under the chin. Each neck fault is measured first, and a sound neck is
left exactly as it was, because spreading a good neck evenly makes it worse.

| It looks at | Fixed when | What it does |
|---|---|---|
| The join between head and chest | it bends over twice as much as the neck beside it (`join_reshaped`) | runs the surface smoothly across |
| How the neck follows the head | it changes over 15% per centimetre (`bend_spread`) | spreads the bend over every neck bone |
| Skin colour from jaw to chest | it changes over 15% per centimetre (`tone_evened`) | evens it out, keeps the brushwork |
| Lips | they part in a shape that should keep them closed (`lips_parted_mm`, before and after) | closes them; rounds the open mouth |
| Eyeballs | they poke through a lid by up to 2 mm (`eyes`) | tucks them behind it; an eye built further out is left alone |

Add `--painted` for a face with shading painted in: it softens smudges at the mouth corners, chin and lids that turn
grey when they move. `--no-neck`, `--no-face`, `--no-tone` and `--eyes tuck` or `keep` switch parts off or force them.
The character must stand in metres and face +z. Look at the result looking down, turned and smiling before keeping it.

## What it does with the camera

| In the picture | Mode | What moves |
|---|---|---|
| Face, or face and shoulders | face | head, expression |
| You from the chest up, sitting or standing close | bust | arms, hands, shoulders, head, expression |
| The hips as well | half | arms, hands, back, head, expression |
| Knees as well | full | everything, including steps, crouches and jumps |

**Auto** picks the mode and waits about half a second before it switches. **Face** and **Body** hold one. Stand far
enough back that your feet show for the full body. Expressions fade out when the face is too small to read.
**Video file…** plays a clip instead of the webcam. Hold **T** for the tongue, or let the
camera read it: the page takes the same `--gnm-root`, `--python` and `--cache-dir` as `rac face-live`
([FACE_RIG.md](FACE_RIG.md)). Without them it says so and the key still works.

Coat and skirt bones swing by themselves and are pushed out by the legs. Any chain of three or more extra bones that
hangs from the pelvis counts, whatever it is called.

**Depth.** The picture says exactly along which line of sight a joint lies. How far along follows from the length of
the bone it hangs on, which settles on your own proportions over a few seconds. The tracker's 3D guess only decides
whether the limb comes nearer or goes away, and fills in when a limb lies flat to the picture (`lift.js`).

**Turning.** The tracker reads everyone a little twisted (about 10 degrees at the chest, 15 at the hips) and shows only
about half of a turn: its shoulders shrink instead. Shoulders do not shrink, so the missing width is taken as depth. The
twist is learned whenever you seem to face the camera; **Calibrate** sets it at once. Average error over known turns,
tilts and leans: chest up 14 to 5 degrees, from the hips up 15 to 5, whole body 12 to 3.

**Hands.** Close up, hands are looked for in the whole picture; far away, in a close-up around each wrist. A hand is
taken only if it sits where the body tracker saw that wrist, because a rolled cuff at the elbow can pass for one.
When a raised hand leaves the picture the arm keeps its last bend for a moment; a lowered one relaxes.

**Face.** Three habits of the tracker are corrected (`makeSettle` in `face.js`): a resting mouth scores as a slight
smile, a webcam above the screen reads as always looking down, and eyes opened wide hardly score.

Average error against clips of the character itself, where every joint is known (degrees off in 3D, left/right):

| Clip | Upper arms | Forearms, before | Forearms, now |
|---|---|---|---|
| very close, hands often out of the picture | 12 / 12 | 66 / 103 | 30 / 50 |
| from the chest up | 16 / 10 | 34 / 42 | 18 / 8 |
| whole body | 17 / 16 | 26 / 14 | 20 / 12 |

## Record a take

Press **Record** or **R**. After a three-second count it records until you press again (60 s at most) into
`takes/<date-time>/` beside the character, or the folder given with `--takes`:

| File | What it is |
|---|---|
| `side-by-side` | you on the left, the character on the right, 1920 x 720 |
| `webcam` | your camera alone |
| `motion.json` | every joint and face shape of the character, about 25 to 30 times a second |

`mp4` where the browser can write it, otherwise `webm`. There is no sound. Then:

```powershell
rac body-take takes\20261222-180000 --start 0.5 --end 3.5
```

writes `character.glb`: the character's own file with the take as an animation at an even 30 frames a second, coat and
face included. Any program that reads glTF plays it. The character's file itself is never changed.

## When something looks wrong

| You see | Cause | Do |
|---|---|---|
| Pale streaks or shards under a raised arm | a few huge triangles between sleeve and body, with the arm's weight ending across one row | cut edges there to about 9 mm, spread the weight over the cloth round the armpit, recompute the normals |
| Brown or black flakes on the cloth when it folds | the ink outline poking through the opposite side of a fold | leave the outline's faces out where other cloth faces them within 14 mm |
| A ragged dark smear on a closed eyelid | lash paint that was never seen with the eye shut | keep an even line at the lid's edge, fill the rest from the skin beside it |
| Shirt showing through the coat at the armpit | hidden cloth moving differently from what covers it | leave out the part of the shirt the coat always covers |
| The tongue comes out when you only open your mouth | the tracker is as unsure of a dark open mouth as of a tongue | fixed 2026-12-22; if it returns, turn a light toward your face |
| Wrong arm moves | the **Mirror** button | switch it |
| The neck stretches when the head looks down | the head bone alone carries the bend | `rac live-finish` |
| Smiles turn muddy | full light on top of cheeks that are already painted with shading | `rac live-finish` keeps about a third of the light's change |
| The white of an eye shows beside the eye in a sideways look | an eyeball narrowed to fit under the temple took its narrow side along | build the face rig again; since 2026-12-24 that side stays with the head |
| The face shines like wax | the page's light is stronger than a game's | export again with less shine (see above) |
| A finger or hand holds still | the hand is too small or blurred to read | come closer or add light; it follows the wrist until it is found |

Apart from muddy smiles, the wax shine and a still finger, these are faults of the character, not the page, and show in any engine. Check raised arms from behind and
closed eyes before calling a character finished.

## Limits

- One camera guesses depth. Arms pointing straight at the camera and turning your back are the weakest cases.
- One person at a time.
- A hand outside the picture is a guess. Very close to the camera the forearms are the weakest part.
- Past about 45 degrees he turns less than you: 60 degrees shows as 40 to 47.
- From the chest up a forward lean is not seen. Turning only the chest also turns the hips somewhat.
- A deep frown reads weaker than it looks; the tracker scores it low.

Pages and code: `scripts/face_live/body.html`, `body.js` (tracking), `lift.js` (picture to joints in space), `solve.js`
(motion to bones, coat), `face.js` (expressions), `tongue.js`, `record.js`, and `body_live.py` and `live_finish.py` in `src/reference_asset_compiler/`.
