# The live body page: your webcam moves the character

`rac body-live` opens a local page where a webcam drives a rigged character: body, hands and face together. If the
camera sees only a face, the page does just the face. Everything runs in the browser tab on your computer; the
video is not recorded or sent anywhere. It does not need Unreal or any other engine.

Status: working on Ennix, tested with recorded video. Not yet reviewed by the artist on a real webcam.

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

## What it does with the camera

| In the picture | Mode | What moves |
|---|---|---|
| Face, or face and shoulders | face | head, expression |
| An elbow or the hips as well | half | arms, hands, back, head, expression |
| Knees as well | full | everything, including steps, crouches and jumps |

**Auto** picks the mode and waits about half a second before it switches. **Face** and **Body** hold one. Stand far
enough back that your feet show for the full body. Expressions fade out when the face is too small to read.
**Video file…** plays a clip instead of the webcam. Hold **T** for the tongue; this page has no tongue camera.

Coat and skirt bones swing by themselves and are pushed out by the legs. Any chain of three or more extra bones that
hangs from the pelvis counts, whatever it is called.

Across and up come from the picture itself; the tracker's 3D guess only says how near or far a joint is. Taken whole,
that guess tilted the shoulders 9 degrees and leaned the back 5. The body is read on every camera picture, hands and
face on alternate ones, and the pose looks 35 ms ahead to make up for the reading. On the jumping-jacks clip, held
still, most limbs are within 1 degree of the person; playing, upper arms average 8 degrees and thighs under 2.

## When something looks wrong

| You see | Cause | Do |
|---|---|---|
| Pale streaks or shards under a raised arm | a few huge triangles between sleeve and body, with the arm's weight ending across one row | cut edges there to about 9 mm, spread the weight over the cloth round the armpit, recompute the normals |
| Brown or black flakes on the cloth when it folds | the ink outline poking through the opposite side of a fold | leave the outline's faces out where other cloth faces them within 14 mm |
| A ragged dark smear on a closed eyelid | lash paint that was never seen with the eye shut | keep an even line at the lid's edge, fill the rest from the skin beside it |
| Shirt showing through the coat at the armpit | hidden cloth moving differently from what covers it | leave out the part of the shirt the coat always covers |
| Wrong arm moves | the **Mirror** button | switch it |
| A finger or hand holds still | the hand is too small or blurred to read | come closer or add light; it follows the wrist until it is found |

The first four are faults of the character, not the page, and show in any engine. Check raised arms from behind and
closed eyes before calling a character finished.

## Limits

- One camera guesses depth. Arms pointing straight at the camera and turning your back are the weakest cases.
- One person at a time.
- It is a live preview. To record a take as animation, use a recorded video; that road is not a `rac` stage yet.

Pages and code: `scripts/face_live/body.html`, `body.js` (tracking), `solve.js` (motion to bones, coat), `face.js`
(expression names), and `src/reference_asset_compiler/body_live.py`.
