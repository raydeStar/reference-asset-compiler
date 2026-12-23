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

To correct a new rig, turn it on in the route you already use. Both are off by default.

| Route | Turn on with |
|---|---|
| Any engine: `run_rig_candidate.ps1`, GLB input | `-BodyFit` |
| The game review road | `"body_fit": true` in the recipe |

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

`scripts\workflow_doctor.ps1` says whether they are set.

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
| `unsure` on a hand | A cuff or a fist hides the wrist | Look at the picture; the old joint was kept |

## Check the result on the model

Never by the flags alone. Pose the old and the new rig the same way and look from the side: look up, sit, bend the
elbows, reach forward. Use the skinning you will ship. With the rig's plain weights the Raider's belt pouches crushed
when he sat, whichever joints he had; with the game road's bind they did not.

The settings that made up for a wrong joint need another look after a correction: climb reach, glider grip, gait.
