# Body fit: are the joints where a body has them?

*Type: how-to*

`rac body-fit` puts a real human body inside a character and compares joints. It catches what a slice through a coat
cannot: hips at mid-thigh under an apron, a head that turns about its nose, an elbow at the wrist end of a gauntlet.
The body is Google's GNM Body (Apache 2.0). It runs on the CPU, two to six minutes a character, for any engine.

## Use it

```powershell
rac body-fit .\work\hero\hero.glb .\work\hero\body-fit
```

Open `body-fit.png`: orange is the rig, blue is the body. Then read the flags in `body-fit.json`. Exit code 0 means it
ran, not that the rig is good.

New rigs use it by default once GNM is set up (below). Without GNM the route says so and rigs from the joints it
derived itself.

| Route | Default | Insist (stop if it cannot run) | Turn off |
|---|---|---|---|
| Any engine: `run_rig_candidate.ps1`, FBX or GLB, and `rac run-stage rig` | `-BodyFit auto` | `-BodyFit on` | `-BodyFit off` |
| The game review road | `"body_fit": "auto"` | `"body_fit": true` | `"body_fit": false` |

A fit that crashes or does not suit the character never stops a default build: the derived joints stand, and
`rig-route.json` or `game-review.json` says why. The default covers humanoids on the landmark route, not your own
`-Landmarks` file, Auto-Rig Pro or mascots. `rac run-stage rig` has no switch; it follows the setup.

To repeat a character approved before 2026-12-23, put `"body_fit": false` in the recipe, or the joints will move.

By hand: give `body-fit` the landmark step's file with `--landmarks`, then rig from the
`humanoid-landmarks-body.json` it writes. The original file is never changed.

## Set it up once

It needs a Python 3.12 environment with `jax`, `numpy` and `scipy`, and a checkout of
[google/GNM](https://github.com/google/GNM) from 2026-12-21 or later (tested at `69a73d4e`). The first run downloads the
body model, 76 MB, into the cache folder. Nothing about the character leaves the machine.

```powershell
$env:RAC_GNM_PYTHON = "C:\path\to\gnm-env\Scripts\python.exe"
$env:RAC_GNM_ROOT   = "C:\path\to\GNM"
$env:GNM_CACHE_DIR  = "C:\path\to\cache"
```

`rac body-fit --check` says whether they are right.

## What it moves, and what it leaves alone

- **Pelvis, spine, neck, head:** always, in height and depth. Left and right stay on the character's own middle.
- **Shoulders, elbows, wrists, hips, knees, ankles:** only when more than 4% of the character's height off, and then on
  both sides, so the two stay a pair.
- **Fingers:** never judged. They travel with their wrist; `hand_fit` places them.
- **Anything unsure:** left alone. A joint is unsure when two separate fits disagree, or its hand did not lock on.

## When it says no

| It says | Means | Do |
|---|---|---|
| `Not a body this can judge` | The shape is not close enough to a person: a mascot, an animal, a huge skirt | Keep the ordinary landmarks. Do not raise the limits. |
| The character faces -Z | A GLB must face +Z | Turn it, export again |
| `unsure` on one arm | A thick or rolled sleeve: that arm of the body sits 24 to 40 mm off the surface | Only that arm keeps its old joints; hips, spine and the rest are used. Over 40 mm the whole fit is refused |
| `unsure` on a hand | A cuff or a fist hides the wrist | Look at the picture; the old joint was kept |

## Check the result on the model

Never by the flags alone. Pose the old and the new rig the same way and look from the side: look up, sit, bend the
elbows, reach forward. Use the skinning you will ship. With the rig's plain weights the Raider's belt pouches crushed
when he sat, whichever joints he had; with the game road's bind they did not.

The settings that made up for a wrong joint need another look after a correction: climb reach, glider grip, gait.
