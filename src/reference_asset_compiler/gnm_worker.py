"""Optional Google GNM v4 adapter. Executed only in the prediction environment."""

from pathlib import Path
import sys

import numpy as np


def _adjust_lips(mesh, identity, expression):
    """Propose one small identity change shared by the neutral and expressive face."""
    from scipy.optimize import minimize

    groups = ("lower_lip", "upper_lip", "lower_lip_region", "upper_lip_region")
    triangles = np.unique(np.vstack([mesh.triangles_group(g) for g in groups]), axis=0)

    def edges(vertices):
        a, b, c = vertices[triangles].transpose(1, 0, 2)
        return b - a, c - a

    # Signed projected area relative to each corresponding template triangle.
    ref = np.cross(*edges(mesh.template_vertex_positions)).astype(float)
    area2 = (ref * ref).sum(axis=1, keepdims=True)
    if (area2 == 0).any():
        raise ValueError("Degenerate GNM lip template")
    ref /= area2

    def poses(coefficients):
        return np.stack((mesh(identity=coefficients),
                         mesh(identity=coefficients, expression=expression)))

    def counts(pair):
        return np.array([np.count_nonzero((np.cross(*edges(v)) * ref).sum(axis=1) <= 0)
                         for v in pair])

    original = poses(identity)
    before = counts(original)
    if not before.any():
        return identity

    # Penalize mean squared whole-head movement in mm and large coefficient changes.
    basis = mesh.vertex_identity_basis.astype(float)
    flat = basis.reshape(len(identity), -1) * 1000
    penalty = flat @ flat.T / len(original[0]) + 0.008 * np.eye(len(identity))
    a, b, c = basis[:, triangles].transpose(2, 0, 1, 3)
    db, dc = b - a, c - a
    initial = [edges(v) for v in original]

    def objective(delta):
        loss = delta @ penalty @ delta
        grad = 2 * penalty @ delta
        for first, second in initial:
            u = first + np.einsum("i,itj->tj", delta, db)
            v = second + np.einsum("i,itj->tj", delta, dc)
            # Leave a margin before the triangle becomes edge-on to its template.
            residual = np.minimum(0, (np.cross(u, v) * ref).sum(axis=1) - 0.14)
            loss += 5 * (residual @ residual)
            active = residual < 0
            for derivative, direction in (
                (db, np.cross(v[active], ref[active])),
                (dc, np.cross(ref[active], u[active])),
            ):
                grad += 10 * np.einsum("tj,itj,t->i", direction, derivative[:, active],
                                       residual[active])
        return loss, grad

    result = minimize(objective, np.zeros(len(identity)), jac=True, method="L-BFGS-B",
                      options={"maxiter": 100})
    if not np.isfinite(result.x).all():
        return identity
    candidate = (identity + result.x).astype(identity.dtype)
    # Verify with the actual model. The linear basis above is only an approximation.
    actual = poses(candidate)
    after = counts(actual)
    movement = np.linalg.norm(actual - original, axis=-1).max()
    if movement <= 0.002 and (after <= before).all() and after.sum() < before.sum():
        return candidate
    return identity


def fit(source: Path, out: Path, preset: str, mode: str) -> None:
    from gnm.prediction.fitter import collection, parameters, sample_data_loader
    from gnm.prediction.fitter.processors import box, landmarks, pipeline
    from gnm.prediction.fitter.scenarios import scenario
    from gnm.prediction.fitter.visualization import landmarks as vis
    from gnm.prediction.models import catalog
    from gnm.prediction.predictors.landmarks import LandmarkModel
    from gnm.prediction.predictors.detectors.iterative_detector import IterativeDetector
    from gnm.shape import gnm_numpy
    from PIL import Image

    sample = sample_data_loader.load_sample(str(source))
    if sample.scenario != scenario.Scenario.SINGLE_PERSON_IMAGE:
        raise ValueError("Expected one portrait")
    head = dict(version=gnm_numpy.GNMMajorVersion.V4, variant=gnm_numpy.GNMVariant.HEAD)
    model = LandmarkModel.from_remote(**head, preset=catalog.LandmarkModelPreset(preset))
    detect = pipeline.ProcessorPipeline(processors=(
        sample.image_processor,
        box.IndependentImageBoxProcessor(detector=IterativeDetector(model=model)),
        landmarks.DenseLandmarksProcessor(model=model, refinement_steps=0),
    ))
    obs, seed = detect.process(collection.Collection(), parameters.FittingParameters())
    marks = obs.landmarks
    coords = np.asarray(marks.points)[0, 0, 0]
    weights = np.asarray(marks.weights)[0, 0, 0]
    edges = np.asarray(marks.connectivity)
    if not np.asarray(marks.mask).all() or not np.isfinite(coords).all():
        raise ValueError("Incomplete face observations")
    np.savez(out / "landmarks.npz", coords=coords, weights=weights, edges=edges)
    overlay = vis.image_with_landmarks(image=sample.images.copy(), coordinates=coords,
                                       connectivity=edges)
    Image.fromarray(overlay).save(out / "landmarks.png")
    if mode == "landmarks":
        return

    from gnm.prediction import gnm_loader
    from gnm.prediction.fitter import first_order_fitter, forward
    from gnm.prediction.fitter.losses import face_losses
    from gnm.prediction.fitter.processors import gmr, intrinsics, landmark_weights, pnp_initializer
    from gnm.prediction.fitter.scenarios import collection_builder, presets
    from gnm.prediction.predictors.gmr import GMRModel
    from gnm.shape import gnm_jax

    mesh = gnm_loader.load_gnm_from_remote(gnm_numpy.GNM, **head)
    jax_mesh = gnm_jax.GNM.from_gnm(mesh)
    regressor = GMRModel.from_remote(**head, preset=catalog.GMRModelPreset.VIT_LARGE,
                                     signature="inference_with_camera_to_image")
    builder = collection_builder.CollectionBuilder.from_scenario(
        sample.scenario, gnm_np=mesh, image_processor=sample.image_processor
    )
    # Seed and optimize against the very same observations used for the overlay.
    regularized = mode == "regularized"
    solve = first_order_fitter.FirstOrderFitter(
        stages=presets.single_image_preset(),
        forward_fn=lambda parameters, collection: forward.landmark_fitting_forward(
            gnm_jnp=jax_mesh, parameters=parameters, collection=collection
        ),
        losses=face_losses.build_face_loss(
            gnm_np=mesh, overrides={"identity_prior": 1.0} if regularized else None
        ),
        verbose=False,
    )
    reconstruction = pipeline.ProcessorPipeline(processors=(
        *builder.processors[1:],
        landmark_weights.OutOfFrameWeightsProcessor(),
        intrinsics.IntrinsicsFromImageSizeProcessor(),
        gmr.GMRProcessor(model=regressor, gnm_np=mesh,
                         max_identity_rms=0.85 if regularized else 1.5),
        pnp_initializer.GNMPnPInitializer(gnm_np=mesh),
        solve,
    ))
    _, fitted = reconstruction.process(obs, seed)
    values = {k: np.asarray(v)[0, 0, 0] for k, v in fitted.gnm.as_dict().items()}
    if regularized:
        np.savez(out / "before_lip_check.npz", **values)
        values["identity"] = _adjust_lips(mesh, values["identity"], values["expression"])
    np.savez(out / "parameters.npz", **values)
    identity = values["identity"]
    np.savez(out / "head.npz", neutral=mesh(identity=identity),
             expr=mesh(identity=identity, expression=values["expression"]),
             faces=mesh.triangles, eyes=mesh.vertex_group_indices("eyes"),
             template=mesh.template_vertex_positions, lower_lip=mesh.triangles_group("lower_lip"),
             upper_lip=mesh.triangles_group("upper_lip"))


if __name__ == "__main__":
    fit(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4])
