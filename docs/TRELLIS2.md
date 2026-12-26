# TRELLIS.2: the model that turns a drawing into a shape

*Type: how-to*

The [drawn-character build](DRAWN_CHARACTER.md) and `scripts/run_trellis2.py` use Microsoft's TRELLIS.2 to turn one picture into a
3D shape. It needs an NVIDIA card with 12 GB free (6.5 GB is what it took on an RTX 4090) and Linux or WSL.

## Licences

| Part | Licence |
|---|---|
| TRELLIS.2, code and model | MIT |
| Warp (distances), CuMesh (mesh work) | Apache-2.0, MIT |
| Voyager's exporter (painted models only) | MIT |
| DINOv3, the part that looks at the picture | Meta's own: commercial use allowed, with terms. Read and accept them on its Hugging Face page |
| nvdiffrast, nvdiffrec, and cubvh inside CuMesh | NVIDIA, research only. **Blocked here, and checked after every job** |

TRELLIS.2's own export button (`o_voxel.postprocess.to_glb`) uses the last row. The runner never calls it. Do not either, for
anything you sell.

## Set it up once

In Linux or WSL (`Ubuntu-22.04` unless `RAC_WSL_DISTRO` names another), as TRELLIS.2's own README describes:

1. Clone `https://github.com/microsoft/TRELLIS.2` to `~/ai/TRELLIS.2`. Tried here at commit `75fbf018`.
2. Make its Python environment: PyTorch 2.6, then the parts `basic`, `cumesh`, `o-voxel` and `flexgemm` of its `setup.sh`. Leave
   out `nvdiffrast` and `nvdiffrec`. `flash-attn` is not needed. CuMesh brings cubvh along; the runner keeps it from loading.
3. Add `pip install warp-lang==1.19.0 xatlas==0.0.11`.
4. Fetch the models once (about 16 GB): `huggingface-cli download microsoft/TRELLIS.2-4B`, the two `ckpts/ss_dec_conv3d_16l8_fp16`
   files of `microsoft/TRELLIS-image-large`, and `facebook/dinov3-vitl16-pretrain-lvd1689m` after accepting its terms. The
   runner itself never goes online.
5. Only for painted models: clone `https://github.com/voyager-so/comfyui-voyager-trellis` and check out `777b5b0c`. The runner
   refuses any other version, because this one was read and tried.

| Set | When it is not at |
|---|---|
| `RAC_TRELLIS2_ROOT` | `~/ai/TRELLIS.2` |
| `RAC_TRELLIS2_PYTHON` | `~/ai/envs/trellis2-turbo/bin/python` |
| `RAC_TRELLIS2_EXPORTER` | `~/ai/trellis2-turbo/exporter` |

## One picture, without a character around it

```powershell
python scripts\run_trellis2.py picture.png out --drafts 10
```

```powershell
python scripts\run_trellis2.py picture.png out --seed 6
```

The first makes ten quick shapes. The second makes number 6 in full, with colours and materials, as `out/painted-6/painted.glb`.
A draft and a full model of the same number begin with the same steps, so they are the same design. `--solid` gives one closed
solid without paint instead. A picture on a plain backdrop is cut out by itself.

Painting takes from half a minute to two minutes, nearly all of it for laying the surface out flat. Keep the 4096 paint sheet:
a small one leaves dark specks.

## What the solid step is for

TRELLIS.2 draws only the skin of a thing: two walls a hair apart, hollow inside, here and there with a hole through both. A
character is cut from a solid. `workflows/geometry/trellis2/solid.py` fills space from outside and from within at the same
time, widest places first, so the two meet in the hole and close it there. The gap between two legs stays open. What was tried first
and failed is in [DECISIONS.md](DECISIONS.md) under 2026-12-25.

If a scan says `torn too wide to be made solid`, that draft had a hole more than half as wide as the body is there. The build
then takes the next best draft by itself.

## What did not make it

TRELLIS.2-Turbo, a sped-up version of the model, was tried on 2026-12-25. It saved 2 to 7 seconds a model and broke the back of the
goblin's head or trousers in two of three tries.
