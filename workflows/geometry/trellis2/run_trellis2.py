"""TRELLIS.2 (Microsoft, MIT) from one cut-out picture: quick drafts, solid shapes for a character build, or a painted GLB.

  python run_trellis2.py <request.json>          (in TRELLIS.2's own Linux environment; scripts/run_trellis2.py starts it there)

The request lists jobs, done in one go so the models load once:
  {"jobs": [{"picture": cutout.png, "seed": 6, "kind": "draft" | "shape" | "painted", "output": folder}, ...]}

  draft    512 grid, the bare shell in draft.npz (V, T). Seconds each. A shape with the same picture and seed starts from
           the very same first steps, so it is the same design, finer.
  shape    1024 grid, made one closed solid (solid.py), in shape.npz (V, T). With "colours": true also the colour of each
           point (C, 0 to 255), to find painted eyes by; the shape is the same with and without.
  painted  1024 grid, with colours and materials, in painted.glb. The unwrap can take two minutes.

The exporter that comes with TRELLIS.2 needs two NVIDIA parts (nvdiffrast, and cubvh inside CuMesh) whose licences allow
research only. They are blocked here and nothing uses them: distances come from Warp (Apache-2.0), painting from Voyager's
exporter (MIT). z is up and the character looks along -y, as in Blender.
"""
import hashlib
import json
import os
import sys
import time
import traceback
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ.setdefault('PYTORCH_CUDA_ALLOC_CONF', 'expandable_segments:True')
os.environ.setdefault('ATTN_BACKEND', 'sdpa')
os.environ.setdefault('HF_HUB_OFFLINE', '1')
MODEL = 'microsoft/TRELLIS.2-4B'
RESTRICTED = ('nvdiffrast', 'nvdiffrec_render', 'cumesh._cubvh', 'cubvh', 'kaolin')
# Voyager's exporter as read and tried: github.com/voyager-so/comfyui-voyager-trellis, commit 777b5b0c
EXPORTER = '9c825808d516ebda973144f0ce00c2b308d02bc2bc8633cf97ae4af2fe897adc'


def restricted(name):
    return any(name == f or name.startswith(f + '.') for f in RESTRICTED)


class Refuse:
    def find_spec(self, name, path=None, target=None):
        if restricted(name):
            raise ImportError(f'{name} is blocked: its licence is for research only')


def block():
    """Before trellis2, o_voxel or cumesh are imported: two of their files load a restricted part as they start."""
    sys.meta_path.insert(0, Refuse())

    def refuse(*a, **k):
        raise RuntimeError('this part of TRELLIS.2 needs a library licensed for research only')
    a, b = types.ModuleType('cumesh.bvh'), types.ModuleType('o_voxel.postprocess')
    a.cuBVH, b.to_glb = refuse, refuse
    sys.modules[a.__name__], sys.modules[b.__name__] = a, b


def check_clean():
    """By what is really loaded, in Python and in this process's memory."""
    bad = [n for n in sys.modules if restricted(n)]
    bad += sorted({x.split()[-1] for x in open('/proc/self/maps') if any(k in x for k in ('nvdiffrast', 'cubvh', 'kaolin'))})
    if bad:
        raise RuntimeError(f'parts licensed for research only were loaded: {bad}')


def exporter_hash(folder):
    h = hashlib.sha256()
    for p in sorted(folder.glob('*.py')):
        h.update(p.name.encode() + b'\0' + p.read_bytes().replace(b'\r\n', b'\n'))
    return h.hexdigest()


def distance_to(V, T):
    """The distance from points to the nearest triangle, on the card."""
    import torch
    import warp as wp
    wp.config.quiet = True
    wp.init()

    @wp.kernel
    def nearest(mesh: wp.uint64, at: wp.array(dtype=wp.vec3), out: wp.array(dtype=float)):
        i = wp.tid()
        q = wp.mesh_query_point_no_sign(mesh, at[i], 4.0)
        out[i] = wp.length(wp.mesh_eval_position(mesh, q.face, q.u, q.v) - at[i])
    V, T = V.float().contiguous(), T.int().contiguous().view(-1)
    m = wp.Mesh(points=wp.from_torch(V, dtype=wp.vec3), indices=wp.from_torch(T), bvh_constructor='lbvh')

    def f(p):
        d = torch.empty(len(p), device=p.device)
        p = p.contiguous()
        wp.launch(nearest, dim=len(p), inputs=[m.id, wp.from_torch(p, dtype=wp.vec3)], outputs=[wp.from_torch(d)], device=m.device)
        wp.synchronize_device(m.device)
        return d
    f.keep = m, V, T
    return f


def colours(m, V):
    """The model's own colour at each point: that of the nearest painted cell."""
    import numpy as np
    from scipy.spatial import cKDTree
    at = m.coords.cpu().numpy() * m.voxel_size + np.array(m.origin.cpu() if hasattr(m.origin, 'cpu') else m.origin)
    rgb = m.attrs[:, m.layout['base_color']].float().cpu().numpy()
    near = cKDTree(at + m.voxel_size / 2).query(V.cpu().numpy(), workers=-1)[1]
    return (rgb[near].clip(0, 1) * 255).round().astype(np.uint8)


def check(request):
    """The jobs, or a plain reason why not. Before anything heavy is loaded."""
    jobs = request.get('jobs') or []
    if not jobs:
        raise SystemExit('the request has no jobs')
    for j in jobs:
        if j.get('kind') not in ('draft', 'shape', 'painted'):
            raise SystemExit(f"a job's kind is draft, shape or painted, not {j.get('kind')!r}")
        if not Path(j['picture']).is_file():
            raise SystemExit(f"no such picture: {j['picture']}")
        if Path(j['output']).exists():
            raise SystemExit(f"{j['output']} is already there; an attempt is never overwritten")
    return jobs


def main():
    jobs = check(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')))
    painted, coloured = (any(j['kind'] == 'painted' for j in jobs), any(j.get('colours') for j in jobs))
    if painted:
        vendor = Path(os.environ.get('RAC_TRELLIS2_EXPORTER') or 'exporter') / '_vendor'
        if not (vendor / 'turbo_export').is_dir() or exporter_hash(vendor / 'turbo_export') != EXPORTER:
            raise SystemExit("RAC_TRELLIS2_EXPORTER is not Voyager's exporter at the commit that was checked; see docs/TRELLIS2.md")
        sys.path.insert(0, str(vendor))
    sys.path[:0] = [str(HERE), str(HERE.parents[2] / 'src')]
    from reference_asset_compiler.gpu_reservation import linux_reservation, wait_for_memory
    hold = linux_reservation()
    lifetime = os.dup(hold.__enter__().fileno())        # kept until this process has let go of the card  # noqa: F841
    wait_for_memory(max(12000, int(os.environ.get('RAC_MIN_FREE_VRAM_MIB', 0))))
    block()
    import numpy as np
    import torch
    from PIL import Image
    from solid import solid
    from trellis2.pipelines import Trellis2ImageTo3DPipeline, rembg

    class NoBackground:
        def __init__(self, *a, **k):
            pass
        to = cuda = cpu = lambda self, *a: self

        def __call__(self, im):
            raise RuntimeError('the picture must be a cut-out, with a see-through background')
    rembg.BiRefNet = NoBackground                       # upstream loads a gated model here that a cut-out never needs

    class ShapeOnly(Trellis2ImageTo3DPipeline):
        model_names_to_load = ['sparse_structure_decoder', 'sparse_structure_flow_model', 'shape_slat_decoder',
                               'shape_slat_flow_model_512', 'shape_slat_flow_model_1024']

        def sample_tex_slat(self, *a, **k):
            return None

        def decode_latent(self, shape, tex, res):
            m = self.decode_shape_slat(shape, res)[0]
            m[0].fill_holes()
            return m

    class Both(Trellis2ImageTo3DPipeline):              # colours only for the jobs that want them
        bare = False

        def sample_tex_slat(self, *a, **k):
            return None if self.bare else super().sample_tex_slat(*a, **k)

        def decode_latent(self, shape, tex, res):
            return super().decode_latent(shape, tex, res) if tex is not None else ShapeOnly.decode_latent(self, shape, tex, res)

    t = time.time()
    full = painted or coloured
    pipe = (Both if full else ShapeOnly).from_pretrained(MODEL)
    eye = pipe.image_cond_model.model
    if not hasattr(eye, 'layer'):                       # Transformers 5 moved the blocks
        eye.layer = eye.model.layer
    if not full:
        for k in ('tex_slat_flow_model_512', 'tex_slat_flow_model_1024'):
            pipe.models[k] = None                       # only their presence is asked after
    pipe.cuda()
    print(f'[TRELLIS2] models loaded in {time.time() - t:.0f} s', flush=True)
    bad = 0
    for j in jobs:
        out, t = Path(j['output']), time.time()
        out.mkdir(parents=True)
        done = {'schema': 'reference-asset-compiler.trellis2.v1', **j, 'picture_sha256': hashlib.sha256(Path(j['picture']).read_bytes()).hexdigest(),
                'model': MODEL, 'ok': False}
        torch.cuda.reset_peak_memory_stats()
        try:
            im = Image.open(j['picture'])
            pipe.bare = not (j['kind'] == 'painted' or j.get('colours'))
            m = pipe.run(im, seed=int(j['seed']), pipeline_type='512' if j['kind'] == 'draft' else '1024_cascade')[0]
            done['generate_seconds'] = round(time.time() - t, 1)
            if j['kind'] == 'draft':
                m.simplify(150000)
                V, T = m.vertices, m.faces
            elif j['kind'] == 'shape':
                torch.cuda.empty_cache()
                V, T = m.vertices, m.faces
                with torch.no_grad():
                    V, T, done['solid'] = solid(distance_to(V, T), V.amin(0), V.amax(0), int(j.get('resolution', 640)))
                if done['solid']['thickness_cells'] < 4:
                    raise RuntimeError('the shape is torn too wide to be made solid; try another seed')
            if j['kind'] == 'painted':
                from turbo_export import export_glb
                export_glb(m, str(out / 'painted.glb'), target_tris=int(j.get('triangles', 1000000)), tex_size=int(j.get('texture', 4096)), remesh_res=None)
            else:
                done.update(vertices=len(V), triangles=len(T))
                if os.environ.get('RAC_TRELLIS2_KEEP_RAW') and j['kind'] == 'shape':        # the shell as it came, to work on solid.py
                    np.savez(out / 'raw.npz', V=m.vertices.cpu().numpy(), T=m.faces.cpu().numpy())
                more = {'C': colours(m, V)} if j.get('colours') else {}
                np.savez(out / f"{j['kind']}.npz", V=V.cpu().numpy().astype(np.float32), T=T.cpu().numpy().astype(np.int32), **more)
            check_clean()
            done['ok'] = True
        except Exception as e:                          # the other jobs still get their turn
            done['error'] = f'{type(e).__name__}: {e}'
            bad += 1
            traceback.print_exc()
        m = V = T = None
        torch.cuda.empty_cache()
        done.update(seconds=round(time.time() - t, 1), peak_mib=torch.cuda.max_memory_reserved() >> 20)
        (out / 'generation.json').write_text(json.dumps(done, indent=1), encoding='utf-8')
        print(f"[TRELLIS2] {j['kind']} {out.name}: {'done' if done['ok'] else done['error']}, {done['seconds']} s", flush=True)
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
