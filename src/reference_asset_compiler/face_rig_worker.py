"""Bake GNM v4 facial-expression controls for one fitted identity.

Executed only in the GNM prediction environment (python -P face_rig_worker.py ...).
Each XR_ANDROID_face_tracking control of the OPENXR_HEAD variant is converted to the
full HEAD expression basis with Google's OpenXRToPCAConverter and evaluated on the
fitted identity there, because OPENXR_HEAD has its own, smaller identity space:

    delta[k] = HEAD(identity, expression=convert(onehot k)) - HEAD(identity, 0)
"""

import json
import os
from pathlib import Path
import sys

import numpy as np

GROUPS = ("skin", "eyes", "upper_teeth_and_gums", "lower_teeth_and_gums", "tongue",
          "mouth_sock", "irises", "eye_sockets", "upper_lip", "lower_lip", "eyelid_shrinkwrap")


def main(identity_path, rest_path, rest_key, out):
    from gnm.prediction import gnm_loader
    from gnm.shape import gnm_numpy as gn
    from gnm.shape.conversion.openxr.openxr_to_pca import openxr_to_pca_converter

    cache = os.environ.get("GNM_CACHE_DIR")
    kwargs = {"cache_dir": cache} if cache else {}
    head = gnm_loader.load_gnm_from_remote(gn.GNM, version=gn.GNMMajorVersion.V4,
                                           variant=gn.GNMVariant.HEAD, **kwargs)
    openxr = gn.GNM.from_remote(version=gn.GNMMajorVersion.V4,
                                variant=gn.GNMVariant.OPENXR_HEAD, **kwargs)
    with np.load(identity_path, allow_pickle=False) as fit:
        identity = fit["identity"].astype(np.float32)
    convert = openxr_to_pca_converter.OpenXRToPCAConverter(head, openxr)
    names = [str(n) for n in openxr.expression_names]
    pca = np.asarray(convert(np.eye(len(names), dtype=np.float32)))
    zero = np.zeros(head.expression_dim, np.float32)
    base = np.asarray(head(identity=identity, expression=zero))
    delta = np.stack([np.asarray(head(identity=identity, expression=p)) - base for p in pca])
    rest, neutral = base, base
    if rest_path:
        with np.load(rest_path, allow_pickle=False) as sculpt:
            rest = sculpt[rest_key].astype(base.dtype)
            neutral = sculpt["neutral"].astype(base.dtype) if "neutral" in sculpt else base
    if rest.shape != base.shape or neutral.shape != base.shape:
        raise ValueError("The rest head does not have GNM v4 Head topology")

    jaw, smile = names.index("jaw_drop"), names.index("lip_corner_puller_l")
    both = np.asarray(head(identity=identity, expression=pca[jaw] + pca[smile])) - base
    half = np.asarray(head(identity=identity, expression=.5 * pca[jaw])) - base
    closed = np.linalg.norm(delta[names.index("eyes_closed_l")], axis=1)
    groups = {}
    for group in GROUPS:
        try:
            groups["g_" + group] = np.ravel(head.vertex_group_indices(group)).astype(np.int32)
        except Exception:  # Older checkouts lack some names; the rig reports what it used.
            pass
    joints = head.joint_positions_bind_pose
    joints = np.asarray(joints(identity=identity) if callable(joints) else joints)
    np.savez_compressed(out / "shapes.npz", names=np.array(names), delta=delta.astype(np.float32),
                        base=base, rest=rest, neutral=neutral,
                        faces=np.asarray(head.triangles).astype(np.int32), pca=pca,
                        joint_names=np.array([str(n) for n in head.joint_names]),
                        joints=joints, **groups)
    report = {
        "controls": len(names),
        "identity_matches_rest_neutral_mm": float(abs(neutral - base).max() * 1e3),
        "linearity_mm": float(abs(both - delta[jaw] - delta[smile]).max() * 1e3),
        "half_weight_mm": float(abs(half - .5 * delta[jaw]).max() * 1e3),
        "left_is_positive_x": bool(base[closed > closed.max() * .5, 0].mean() > 0),
        "peak_mm": {n: float(np.linalg.norm(d, axis=1).max() * 1e3) for n, d in zip(names, delta)},
        "groups": sorted(g[2:] for g in groups),
    }
    (out / "bake.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    identity_arg, rest_arg, key_arg, out_arg = sys.argv[1:5]
    main(Path(identity_arg), Path(rest_arg) if rest_arg != "-" else None, key_arg, Path(out_arg))
