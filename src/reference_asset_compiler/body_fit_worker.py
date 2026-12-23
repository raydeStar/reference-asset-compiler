"""Fit Google's GNM Body inside a character's surface. Executed only in the GNM environment, on the CPU.

Reads surface.npz (points, normals, optional guide joints), writes fit.npz. It never sees the character's rig,
except for the arm directions of `guide_*`, which are one more place to start looking and nothing else.
"""

import json
from pathlib import Path
import sys
import time

import numpy as np
from scipy.spatial import cKDTree

FAR = .06            # a surface this far away explains nothing
ARM_ANGLES = (8, 20, 32, 45, 60, 75, 90)      # from hanging to a T pose, degrees
ARM = ("arm", "elbow", "hand")


def _turn(a, b):
    """Axis-angle that takes direction a onto b."""
    a, b = a / np.linalg.norm(a), b / np.linalg.norm(b)
    axis, c = np.cross(a, b), float(np.clip(a @ b, -1, 1))
    s = np.linalg.norm(axis)
    return np.zeros(3) if s < 1e-8 else axis / s * np.arctan2(s, c)


class Fitter:
    def __init__(self, gnm, surface, seed):
        import jax
        import jax.numpy as jnp
        from gnm.shape import gnm_jax, gnm_utils

        self.jax, self.jnp, self.G = jax, jnp, gnm
        self.rng = rng = np.random.default_rng(seed)
        self.P, self.N = surface["points"].astype(float), surface["normals"].astype(float)
        self.tree, self.J = cKDTree(self.P), list(gnm.joint_names)
        self.top = self.P[:, 1].max()
        J = self.J
        skin = gnm.vertex_group_mask("skin_exterior")
        if not skin.any():
            skin = gnm.vertex_group_mask("skin")
        self.skin = skin
        hand = gnm.vertex_group_mask("left_hand") | gnm.vertex_group_mask("right_hand")
        head = gnm.vertex_group_mask("head")

        def pick(mask, n):
            return rng.choice(np.where(mask)[0], min(n, int(mask.sum())), replace=False)

        keep = np.sort(np.concatenate([pick(skin & hand, 2200), pick(skin & head & ~hand, 900),
                                       pick(skin & ~hand & ~head, 4200)]))
        self.keep, self.is_hand, self.is_head = keep, hand[keep], head[keep]
        self.owner = np.asarray(gnm.skinning_segmentation)[keep]
        self.is_foot = np.array([("foot" in J[k]) or ("toe" in J[k]) for k in self.owner])
        small, full = gnm_jax.GNM.from_gnm(gnm), gnm_jax.GNM.from_gnm(gnm)
        small.prune_vertices(keep)
        index = gnm_utils.region_to_component_indices_map(gnm_utils.BasisType.IDENTITY, gnm)

        def identity(p):
            b = jnp.zeros(gnm.identity_dim)
            b = b.at[index["skel"]].set(p["skel"] @ jnp.asarray(gnm.skeletal_pca_mapping) + p["bone"])
            for name in ("body", "hand", "face"):
                b = b.at[index[name]].set(p[name])
            return b

        def forward(p, model=small):
            return jnp.exp(p["logs"]) * model(identity(p), None, p["rot"], p["t"])

        self.forward = jax.jit(forward)
        self.full = jax.jit(lambda p: forward(p, full))
        self.joints = jax.jit(lambda p: jnp.exp(p["logs"]) * full.get_posed_joint_transforms(
            identity(p), p["rot"], p["t"])[:, :3, 3])
        size = self.top / float(np.asarray(gnm.template_vertex_positions)[:, 1].max())
        self.start = {
            "logs": jnp.array(np.log(size)),
            "t": jnp.array([np.median(self.P[:, 0]) / size, 0., np.median(self.P[:, 2]) / size]),
            "skel": jnp.zeros(gnm.skeletal_pca_mapping.shape[0]), "bone": jnp.zeros(gnm.skeletal_pca_mapping.shape[1]),
            "body": jnp.zeros(np.arange(gnm.identity_dim)[index["body"]].size),
            "hand": jnp.zeros(np.arange(gnm.identity_dim)[index["hand"]].size),
            "face": jnp.zeros(np.arange(gnm.identity_dim)[index["face"]].size),
            "rot": jnp.zeros((len(J), 3))}
        fingers = np.array(["hand_" in n for n in J])
        weight = np.where(fingers, .6, 1.)
        for n in ("spine_1", "spine_2", "spine_3", "neck", "head", "left_shoulder", "right_shoulder",
                  "left_toe_base", "right_toe_base"):
            weight[J.index(n)] = 3.
        weight[["eye" in n for n in J]] = 100.
        self.fingers, self.stiff = jnp.asarray(fingers)[:, None], jnp.asarray(weight)[:, None]
        bare = jnp.asarray(self.is_hand | self.is_head | self.is_foot)

        def robust(r2, c):
            return r2 / (r2 + c * c) * c * c

        def loss(p, c, reg, rest):
            v = forward(p)
            d = v - c["p"]
            plane = (d * c["n"]).sum(-1)
            r2 = .8 * plane ** 2 + .2 * (d ** 2).sum(-1)
            # Clothes stand off the body: a body point inside the surface is a quarter as wrong as one outside.
            w = c["w"] * jnp.where((plane < 0) & ~bare, .25, 1.)
            body = (w * robust(r2, c["c"])).sum() / c["w"].sum()
            d2 = v[c["j"]] - c["q"]
            plane2 = (d2 * c["m"]).sum(-1)
            seen = (c["w2"] * robust(.8 * plane2 ** 2 + .2 * (d2 ** 2).sum(-1), c["c"])).sum() / c["w2"].sum()
            prior = ((p["skel"] ** 2).mean() + 3000 * (p["bone"] ** 2).mean() + (p["body"] ** 2).mean()
                     + (p["hand"] ** 2).mean() + (p["face"] ** 2).mean()
                     + 2 * (self.stiff * (p["rot"] - rest) ** 2).mean())
            return 1e4 * (body + .6 * seen) + reg * prior

        self.grad = jax.jit(jax.value_and_grad(loss))
        self.sample = rng.choice(len(self.P), min(7000, len(self.P)), replace=False)
        self.boost = np.ones(len(self.sample))

    def aim(self, p, joint, end, direction):
        """Turn a whole limb so that joint -> end points along direction."""
        at = np.asarray(self.joints(p))
        turn = np.zeros((len(self.J), 3))
        turn[self.J.index(joint)] = _turn(at[self.J.index(end)] - at[self.J.index(joint)], np.asarray(direction, float))
        return {**p, "rot": p["rot"] + self.jnp.asarray(
            np.asarray(self.G.world_aligned_to_bone_aligned_rotations(turn)))}

    def look_closer(self, p):
        """More samples around the hands and feet, where they now are."""
        v, P = np.asarray(self.forward(p)), self.P
        hands = np.where(cKDTree(v[self.is_hand]).query(P)[0] < .05)[0]
        feet = np.where(P[:, 1] < .09 * self.top)[0]
        extra = [self.rng.choice(i, min(n, len(i)), replace=False) for i, n in ((hands, 3000), (feet, 1500)) if len(i)]
        near = np.zeros(len(P))
        near[feet], near[hands] = 1, 2
        self.sample = np.concatenate([self.rng.choice(len(P), min(7000, len(P)), replace=False), *extra])
        self.boost = 1 + near[self.sample]

    def match(self, p, c, hand_weight):
        V = np.asarray(self.full(p))
        from gnm.shape import gnm_numpy
        nn = np.asarray(gnm_numpy.compute_vertex_normals(V, self.G.triangles))[self.keep]
        v = V[self.keep]
        dist, near = self.tree.query(v, k=12)
        along = np.einsum("ijk,ik->ij", self.N[near], nn)
        rows, best = np.arange(len(v)), (dist + .04 * (1 - along)).argmin(1)
        near, facing = near[rows, best], along[rows, best]
        q, qn = self.P[self.sample], self.N[self.sample]
        back, j = cKDTree(v).query(q, k=12)
        along2 = np.einsum("ijk,ik->ij", nn[j], qn)
        r2, best2 = np.arange(len(q)), (back + .04 * (1 - along2)).argmin(1)
        a = self.jnp.asarray
        self.dist, self.facing = dist[rows, best], facing
        self.back, self.back_facing = back[r2, best2], along2[r2, best2]
        w = np.clip(facing, 0, 1) * np.where(self.is_hand, hand_weight, np.where(self.is_foot, 1.5, 1.))
        return dict(p=a(self.P[near]), n=a(self.N[near]), w=a(w), j=a(j[r2, best2]), q=a(q), m=a(qn),
                    w2=a(np.clip(along2[r2, best2], 0, 1) * self.boost), c=c)

    RATES = {"logs": .004, "t": .004, "skel": .05, "bone": .004, "body": .05, "hand": .05, "face": .05, "rot": .01}

    def descend(self, p, free, outer, c, reg, rest, *, hand_weight=1., hold_fingers=False):
        import optax
        jnp = self.jnp
        opt = optax.multi_transform({k: optax.adam(v) for k, v in self.RATES.items()}, {k: k for k in p})
        state = opt.init(p)
        for _ in range(outer):
            pairs = self.match(p, c, hand_weight)
            for _ in range(12):
                value, g = self.grad(p, pairs, reg, rest)
                g = {k: (v if k in free else jnp.zeros_like(v)) for k, v in g.items()}
                if hold_fingers:
                    g["rot"] = jnp.where(self.fingers, 0., g["rot"])
                step, state = opt.update(g, state, p)
                p = optax.apply_updates(p, step)
        return p, float(value)

    def side_score(self, p, side):
        """How badly this pose explains one side: arm points with no surface, and surface with no body.

        The second half is what a coat skirt cannot fake: the real arm is left over."""
        self.match(p, .05, 1.)
        sign = 1 if side == "left" else -1
        arm = np.array([self.J[k].startswith(side) and any(q in self.J[k] for q in ARM) for k in self.owner])
        off = np.where(self.facing > .3, np.minimum(self.dist, FAR), FAR)[arm].mean()
        q = self.P[self.sample]
        # Between the crotch and the chin, outside the torso's middle: where arms can be.
        x0 = np.median(self.P[:, 0])
        region = ((q[:, 0] - x0) * sign > .1 * self.top) & (q[:, 1] > .35 * self.top) & (q[:, 1] < .9 * self.top)
        left = np.where(self.back_facing > .3, np.minimum(self.back, FAR), FAR)[region]
        return float(off + (left.mean() if len(left) else 0.))

    def choose_start(self, guide):
        """Try arms from hanging to a T pose, let each settle, and keep what explains each side best."""
        p = self.start
        tries = [(str(a), {s: np.array([k * np.sin(np.radians(a)), -np.cos(np.radians(a)), 0.])
                           for s, k in (("left", 1), ("right", -1))}) for a in ARM_ANGLES]
        if guide:
            tries.append(("rig", guide))
        settled, log = [], []

        def settle(name, way):
            q = p
            for side in ("left", "right"):
                q = self.aim(q, f"{side}_arm", f"{side}_hand", way[side])
            rest = q["rot"]
            q, _ = self.descend(q, {"logs", "t", "rot"}, 9, .08, 1., rest, hand_weight=.5, hold_fingers=True)
            score = {s: self.side_score(q, s) for s in ("left", "right")}
            settled.append((name, q, rest, score))
            log.append(dict(arms=name, **{s: round(v * 1000, 2) for s, v in score.items()}))

        def best_of(side):
            return min(settled, key=lambda e: e[3][side])

        for name, way in tries:
            settle(name, way)
        # People stand symmetrically. Where one arm settled well and the other did not, try the good one mirrored.
        found = {}
        for side, other in (("left", "right"), ("right", "left")):
            at = np.asarray(self.joints(best_of(side)[1]))
            found[side] = at[self.J.index(f"{side}_hand")] - at[self.J.index(f"{side}_arm")]
        for side, other in (("left", "right"), ("right", "left")):
            settle(f"mirrored {side}", {side: found[side], other: found[side] * [-1, 1, 1]})
        best = {s: best_of(s) for s in ("left", "right")}
        base = min(settled, key=lambda e: sum(e[3].values()))
        rot, rest = np.array(base[1]["rot"]), np.array(base[2])
        for side, (_, q, r, _) in best.items():
            mine = [k for k, n in enumerate(self.J) if n.startswith(side) and any(x in n for x in ("shoulder", *ARM))]
            rot[mine], rest[mine] = np.asarray(q["rot"])[mine], np.asarray(r)[mine]
        a = self.jnp.asarray
        return {**base[1], "rot": a(rot)}, a(rest), dict(tried=log, chosen={s: e[0] for s, e in best.items()})

    def fit(self, guide=None):
        began = time.time()
        p, rest, start = self.choose_start(guide)
        print("start", start["chosen"], round(time.time() - began), "s", flush=True)
        self.look_closer(p)
        everything = set(p)
        for name, free, outer, c, reg, hand, hold in (
                ("pose", {"logs", "t", "rot"}, 15, .08, 1., .2, True),
                ("bones", {"logs", "t", "rot", "skel"}, 35, .05, .5, .2, False),
                ("shape", everything, 50, .03, .12, .5, False),
                ("fine", everything, 50, .015, .05, 1., False)):
            p, value = self.descend(p, free, outer, c, reg, rest, hand_weight=hand, hold_fingers=hold)
            print(name, round(value, 4), round(time.time() - began), "s", flush=True)
        self.match(p, .015, 1.)
        return p, start, value, time.time() - began


def main(surface_path: Path, out: Path, seeds: int) -> None:
    from gnm.shape import gnm_numpy

    surface = dict(np.load(surface_path))
    gnm = gnm_numpy.GNM.from_remote(version=gnm_numpy.GNMMajorVersion.V4, variant=gnm_numpy.GNMVariant.BODY)
    guide = None
    if "guide_left" in surface:
        guide = {"left": surface["guide_left"], "right": surface["guide_right"]}
    runs = []
    for seed in range(seeds):
        f = Fitter(gnm, surface, seed)
        p, start, value, seconds = f.fit(guide)
        owner = np.array(f.J)[f.owner]
        rms = {k: float(np.sqrt((np.asarray(p[k]) ** 2).mean())) for k in ("skel", "body")}
        off = np.where(f.facing > 0, np.minimum(f.dist, .2), .2)
        q = f.P[f.sample]
        runs.append(dict(seed=seed, joints=np.asarray(f.joints(p)), vertices=np.asarray(f.full(p)), loss=value,
                         info=dict(seed=seed, start=start, loss=value, seconds=seconds, size=float(np.exp(p["logs"])),
                                   rms=rms, off_mm={n: float(np.median(off[owner == n]) * 1000)
                                                    for n in f.J if (owner == n).any()},
                                   unexplained=float((np.where(f.back_facing > .3, f.back, FAR)[:min(7000, len(q))]
                                                      >= .04).mean()))))
        # Each finished seed is kept, so a crash later costs one seed and not the run.
        np.savez(out / "fit.npz", joint_names=np.array(f.J), joints=np.stack([r["joints"] for r in runs]),
                 vertices=np.stack([r["vertices"] for r in runs]), triangles=np.asarray(
                     gnm.triangles[np.isin(gnm.triangles, np.where(f.skin)[0]).all(1)]))
        (out / "runs.json").write_text(json.dumps([r["info"] for r in runs], indent=1), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]))
