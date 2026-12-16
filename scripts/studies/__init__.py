"""Optional GLSL Studies fields for RAC's material sweep (OpenGL 4.3)."""

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path

import numpy as np

REVISION = "fbd8580b87b6b29578f3a4a0f9249128a7de64c9"
ROOT = Path(__file__).resolve().parent / "shaders"
PROGRAMS = {
    "glsl_leather": ("materials.glsl", "15_leather.glsl", "grain.comp"),
    "glsl_twill": ("sculpt.glsl", "10_weave.glsl", "weave.comp"),
    "glsl_metal": ("wear.comp",),
    "glsl_hardware": ("wear.comp",),
    "glsl_concrete": ("concrete.comp",),
    "glsl_skin": ("skin.comp",),
    "glsl_wood": ("materials.glsl", "07_endgrain.glsl", "wood.comp"),
}


def assignment_path(path, directory):
    """Prefer relative references. Windows has no stairway between drives."""
    if path.anchor.casefold() != directory.anchor.casefold():
        return str(path)
    return os.path.relpath(path, directory)


def fade(x):
    u = np.clip(x, 0, 1)
    return u * u * (3 - 2 * u)


def rms(v):
    return float(np.sqrt(np.mean(np.sum(v * v, axis=1))))


def projected(g, t, b):
    return -np.stack([(g * v).sum(1) for v in (t, b)], axis=1)


def scaled(slope, target, limit):
    slope *= target / max(rms(slope), 1e-8)
    return slope / np.maximum(1, np.linalg.norm(slope, axis=1, keepdims=True) / limit)


class Engine:
    """One context per sweep. Compile only explicitly assigned, bundled programs."""

    def __init__(self):
        self.ctx = None
        self.cache = {}
        self.digests = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        for shader in self.cache.values():
            shader.release()
        if self.ctx is not None:
            self.ctx.release()

    def program(self, kind):
        if kind not in PROGRAMS:
            raise ValueError(f"Unknown GLSL Studies field {kind}")
        if kind in self.cache:
            return self.cache[kind]
        try:
            import moderngl
        except ImportError as exc:
            raise ValueError("Install RAC's studies extra in the stage Python environment") from exc
        if self.ctx is None:
            try:
                self.ctx = moderngl.create_standalone_context(require=430)
            except Exception as exc:
                raise ValueError("GLSL Studies needs a standalone OpenGL 4.3 context") from exc
        prefix = "#version 430\n" + ("#define HARDWARE\n" if kind == "glsl_hardware" else "")
        code = prefix + "\n".join(
            (ROOT / name).read_text(encoding="utf-8-sig") for name in PROGRAMS[kind]
        )
        try:
            shader = self.ctx.compute_shader(code)
        except moderngl.Error as exc:
            raise ValueError(f"Cannot compile {kind}: {exc}") from exc
        self.cache[kind] = shader
        self.digests[kind] = hashlib.sha256(code.encode()).hexdigest()
        return shader

    def receipt(self):
        if not self.cache:
            return {}
        return {
            "studies": {
                "revision": REVISION,
                "program_sha256": self.digests,
                "renderer": self.ctx.info["GL_RENDERER"],
                "driver": self.ctx.info["GL_VERSION"],
            }
        }

    @contextmanager
    def kernel(self, kind, data, **uniforms):
        shader = self.program(kind)
        channels = 2 if kind == "glsl_twill" else 4
        src = self.ctx.buffer(np.asarray(data, dtype="f").tobytes())
        dst = self.ctx.buffer(reserve=len(data) * channels * 4)
        try:
            src.bind_to_storage_buffer(0)
            dst.bind_to_storage_buffer(1)
            for key, value in uniforms.items():
                shader[key].value = value

            def evaluate(*offset):
                if offset:
                    shader["offset"].value = offset
                shader.run((len(data) + 127) // 128)
                self.ctx.memory_barrier()
                result = np.frombuffer(dst.read(), dtype="f").reshape(-1, channels)
                if not np.isfinite(result).all():
                    raise ValueError(f"{kind} yielded a non-finite sample")
                return result

            yield evaluate
        finally:
            dst.release()
            src.release()

    def weave(self, uv, foot, pitch):
        # Average four crossings along each edge to keep fine threads from sparkling.
        step = np.maximum(0.15, foot / pitch)
        out = []
        for start in range(0, len(uv), 524288):
            k = slice(start, start + 524288)
            with self.kernel("glsl_twill", np.c_[uv[k], step[k], step[k]]) as sample:
                sx = sy = 0.0
                for q in (-0.375, -0.125, 0.125, 0.375):
                    sx = sx + (sample(0.5, q)[:, 0] - sample(-0.5, q)[:, 0])
                    sy = sy + (sample(q, 0.5)[:, 0] - sample(q, -0.5)[:, 0])
                out.append(np.stack([sx, sy], axis=1) / step[k, None] / 4)
        return np.concatenate(out)

    def wear(self, uv, foot, pressure, angle, seed, small=False, *, scatter=False):
        kind = "glsl_hardware" if small else "glsl_metal"
        with self.kernel(
            kind, np.c_[uv, foot, pressure], angle=angle, seed=seed * 2.714, scatter=scatter
        ) as sample:
            return sample()

    def grain(self, p, t, b, fp, pitch, ss=1, kind="glsl_leather"):
        offsets = [0.0] if ss == 1 else [-0.5, 0.5]
        weights = np.abs(np.cross(t, b)) ** 5
        weights /= np.maximum(weights.sum(1, keepdims=True), 1e-10)
        grad = np.zeros_like(p)
        fields = np.zeros((len(p), 3), dtype="f")
        for i, j, k in [(0, 1, 2), (1, 2, 0), (2, 0, 1)]:
            active = np.flatnonzero(weights[:, i] > 0.0005)
            for start in range(0, len(active), 524288):
                ids = active[start : start + 524288]
                data = np.c_[p[ids, j], p[ids, k], fp[ids] / ss, weights[ids, i]]
                with self.kernel(kind, data, pitch=pitch) as sample:
                    for a in offsets:
                        for c in offsets:
                            fields[ids] += sample(a, c)[:, 1:] * weights[ids, i, None] / (ss * ss)
                            for axis, (dx, dy) in [(j, (0.5, 0.0)), (k, (0.0, 0.5))]:
                                dh = sample(a + dx, c + dy)[:, 0] - sample(a - dx, c - dy)[:, 0]
                                grad[ids, axis] += (
                                    dh * weights[ids, i] / (np.maximum(fp[ids], 1e-6) * ss)
                                )
        return projected(grad, t, b), fields

    def sample(self, prop, p, t, b, foot):
        """Return tangent slope and roughness offset in the material-sweep convention."""
        kind, pitch = prop["pattern"], prop["pitch_mm"]
        grad = np.zeros_like(p)
        dr = np.zeros(len(p), "f")
        if kind in ("glsl_leather", "glsl_skin", "glsl_concrete"):
            slope, fields = self.grain(p, t, b, foot, pitch, kind=kind)
            dr = fields @ np.array(
                [0.105, 0.033, 0.24] if kind == "glsl_leather" else [0.05, 0, 0], "f"
            )
            dr -= dr.mean()
        elif kind == "glsl_wood":
            for start in range(0, len(p), 262144):
                k = slice(start, start + 262144)
                with self.kernel(kind, np.c_[p[k], foot[k]], pitch=pitch) as sample:
                    a = sample()
                    grad[k] = a[:, :3]
                    dr[k] = 0.10 * (0.55 - a[:, 3])
            slope = projected(grad, t, b)
        else:
            w = np.abs(np.cross(t, b)) ** 5
            w /= np.maximum(w.sum(1, keepdims=True), 1e-10)
            # A shallow oblique projection gives opposite faces distinct wear.
            skew = np.array([0.31, -0.23], dtype="f")
            for i, j, k in [(0, 1, 2), (1, 2, 0), (2, 0, 1)]:
                indices = np.flatnonzero(w[:, i] > 0.0005)
                for start in range(0, len(indices), 524288):
                    ix = indices[start : start + 524288]
                    uv = p[ix][:, [j, k]] / pitch
                    if kind == "glsl_twill":
                        g = self.weave(uv, foot[ix], pitch)
                    else:
                        # Keep physical coordinates unwrapped so a scratch can cross any grid line.
                        uv += p[ix, i, None] * skew / pitch
                        a = self.wear(
                            uv,
                            foot[ix] / pitch,
                            np.full(len(ix), 0.36, "f"),
                            0.23,
                            i,
                            kind == "glsl_hardware",
                            scatter=True,
                        )
                        g = a[:, :2]
                        grad[ix, i] += (g @ skew) * w[ix, i]
                        dr[ix] -= w[ix, i] * (0.13 * a[:, 2] + 0.085 * a[:, 3])
                    grad[ix, j] += g[:, 0] * w[ix, i]
                    grad[ix, k] += g[:, 1] * w[ix, i]
            slope = projected(grad, t, b)
        aa = fade((pitch / np.maximum(foot, 0.0001) - 1.55) / 1.0)
        return scaled(slope, prop["slope"], 0.35) * aa[:, None], dr * aa


# Match a whole, unambiguous slot name only. "Leather and brass" needs a class mask.
def preset(name):
    key = "_".join(name.lower().replace("-", " ").split())
    groups = {
        "skin_relief": {"skin", "skin_relief", "exposed_skin", "body_skin", "human_skin"},
        "worn_leather": {"worn_leather", "leather"},
        "glove_leather": {"glove_leather"},
        "canvas": {"canvas", "fabric", "cloth", "cotton", "linen", "twill", "denim"},
        "upholstery": {"upholstery", "woven_upholstery", "coarse_canvas"},
        "trouser_cloth": {"trouser_cloth"},
        "worn_steel": {"worn_steel", "steel", "metal", "iron"},
        "tarnished_metal": {"tarnished_metal"},
        "hardware": {"hardware", "buckle", "buckles", "brass"},
        "wood_grain": {"wood", "wood_grain", "oak", "timber"},
        "board_concrete": {"board_concrete", "board_formed_concrete"},
    }
    return next((key_name for key_name, names in groups.items() if key in names), None)
