"""Exercise the pinned studio runner's adapters without allocating CUDA tensors."""
import ast
import hashlib
import inspect
import textwrap
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "workflows/texture/hunyuan3d21/run_hy3d21_studio.py"


def runner_function(name, **names):
    tree = ast.parse(RUNNER.read_text(encoding="utf-8"))
    fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
    namespace = dict(hashlib=hashlib, inspect=inspect, textwrap=textwrap, **names)
    exec(compile(ast.Module([fn], []), str(RUNNER), "exec"), namespace)
    return namespace[name]


@pytest.mark.parametrize("grouped,round_trips", [(False, 3), (True, 1)])
def test_encodes_preserve_order_and_restore_before_denoising(grouped, round_trips):
    moves, calls = [], []
    def encode(value):
        assert moves[-1] == "cpu"
        calls.append(value)
        return value

    def denoise():
        assert moves[-1] == "cuda"
        return tuple(calls)

    pipeline = SimpleNamespace(unet=SimpleNamespace(to=moves.append), encode_images=encode, denoise=denoise)
    empty_cache = Mock()
    restore = runner_function("offload_for_encodes")(pipeline, "cuda", empty_cache, grouped)
    for value in ["reference", "normal", "position"]:
        assert pipeline.encode_images(value) == value
    assert pipeline.denoise() == ("reference", "normal", "position")
    restore()
    assert moves == ["cpu", "cuda"] * round_trips
    assert empty_cache.call_count == round_trips


def test_failed_group_can_restore_and_start_another_job():
    moves = []
    encoder = Mock(side_effect=[ValueError("bad reference"), "encoded"])
    pipeline = SimpleNamespace(unet=SimpleNamespace(to=moves.append), encode_images=encoder,
                               denoise=Mock())
    restore = runner_function("offload_for_encodes")(pipeline, "cuda", Mock(), True)
    with pytest.raises(ValueError):
        try:
            pipeline.encode_images("bad reference")
        finally:
            restore()
    assert moves == ["cpu", "cuda"]
    assert pipeline.encode_images("next reference") == "encoded"
    pipeline.denoise()
    assert moves == ["cpu", "cuda"] * 2


def test_atlas_patch_refuses_an_unknown_projector():
    with pytest.raises(RuntimeError, match="Unsupported back_project"):
        runner_function("without_unused_atlases")(test_atlas_patch_refuses_an_unknown_projector)


def test_grouped_learned_prompt_tokens_follow_the_weights_to_the_device():
    denoise = Mock()
    pipeline = SimpleNamespace(unet=Mock(), encode_images=Mock(), denoise=denoise)
    runner_function("offload_for_encodes")(pipeline, "cuda", Mock(), True)
    pipeline.encode_images("reference")
    positive, negative = Mock(), Mock()
    pipeline.denoise(prompt_embeds=positive, negative_prompt_embeds=negative)
    positive.to.assert_called_once_with("cuda")
    negative.to.assert_called_once_with("cuda")
    denoise.assert_called_once_with(prompt_embeds=positive.to.return_value, negative_prompt_embeds=negative.to.return_value)


def test_grouped_jobs_after_the_first_move_the_weights_once_each():
    moves, empty_cache = [], Mock()
    pipeline = SimpleNamespace(unet=SimpleNamespace(to=moves.append), encode_images=Mock(), denoise=Mock())
    restore = runner_function("offload_for_encodes")(pipeline, "cuda", empty_cache, True)
    for _job in range(3):
        for value in ["reference", "normal", "position"]:
            pipeline.encode_images(value)
        pipeline.denoise()
        restore()
        restore.park()
    # The first job parks them at its first encode. Every later job finds them
    # parked by the job before: to the card for the denoise, and back once.
    assert moves == ["cpu", "cuda", "cpu", "cuda", "cpu", "cuda", "cpu"]
    assert empty_cache.call_count == 1


def test_held_weights_stay_on_the_card_through_the_encodes():
    moves, empty_cache = [], Mock()
    pipeline = SimpleNamespace(unet=SimpleNamespace(to=moves.append), encode_images=Mock(), denoise=Mock())
    restore = runner_function("offload_for_encodes")(pipeline, "cuda", empty_cache, True, lambda: True)
    for _job in range(2):
        for value in ["reference", "normal", "position"]:
            pipeline.encode_images(value)
        pipeline.denoise()
        restore()
    assert moves == []
    empty_cache.assert_not_called()


def test_a_held_job_after_a_released_one_gets_the_weights_back_at_its_denoise():
    moves, held = [], [False]
    pipeline = SimpleNamespace(unet=SimpleNamespace(to=moves.append), encode_images=Mock(), denoise=Mock())
    restore = runner_function("offload_for_encodes")(pipeline, "cuda", Mock(), True, lambda: held[0])
    pipeline.encode_images("reference")
    pipeline.denoise()
    restore.park()
    held[0] = True
    pipeline.encode_images("reference")
    assert moves == ["cpu", "cuda", "cpu"]
    pipeline.denoise()
    assert moves == ["cpu", "cuda", "cpu", "cuda"]


class Part:
    """Stands in for a torch module: remembers where it is and logs each move that changes it."""

    def __init__(self, name, log, where="cuda"):
        self.name, self.log, self.device = name, log, where

    def to(self, target):
        if str(target) != self.device:
            self.log.append((self.name, str(target)))
            self.device = str(target)
        return self

    def parameters(self):
        return iter([SimpleNamespace(numel=lambda: 1, element_size=lambda: 1, device=self.device)])

    def modules(self):
        return []


def painter_run(mode, bake_sizes):
    """The runner's own release_between_stages over fake models. Returns the moves each job made."""
    log = []

    class Pipeline:
        def __init__(self):
            self.unet, self.vae, self.text_encoder = Part("unet", log), Part("vae", log), Part("text", log)
            self.unet.use_learned_text_clip = True
            self.vae.decode = lambda latents: latents
            self.components = {"vae": self.vae, "text_encoder": self.text_encoder, "unet": self.unet,
                               "scheduler": object()}

        def to(self, target):
            for part in (self.vae, self.text_encoder, self.unet):
                part.to(target)
            return self

        def encode_images(self, images):
            assert self.vae.device == "cuda"
            return images

        def denoise(self):
            assert self.unet.device == "cuda"
            return self.vae.decode("latents")

    class Dino(Part):
        def __call__(self, image):
            assert self.device == "cuda"
            return "states"

    class Multiview:
        def __init__(self):
            self.pipeline, self.dino_v2 = Pipeline(), Dino("dino", log)

        def __call__(self, images):
            self.dino_v2(images)
            for value in ("reference", "normal", "position"):
                self.pipeline.encode_images(value)
            return self.pipeline.denoise()

    multiview = Multiview()
    painter = SimpleNamespace(models={"multiview_model": multiview, "super_model": lambda image: image})
    torch = SimpleNamespace(nn=SimpleNamespace(Module=Part),
                            cuda=SimpleNamespace(empty_cache=lambda: None))
    current = {"bake_size": 0}
    release = runner_function(
        "release_between_stages", torch=torch, gc=SimpleNamespace(collect=lambda: None),
        args=SimpleNamespace(transfer_mode=mode), offload_for_encodes=runner_function("offload_for_encodes"))
    rearm = release(painter, lambda: current["bake_size"])
    setup = list(log)
    jobs = []
    for number, bake_size in enumerate(bake_sizes):
        del log[:]
        current["bake_size"] = bake_size
        if number > 0:
            rearm()
        assert painter.models["multiview_model"]("images") == "latents"
        jobs.append(list(log))
    return setup, jobs


def uploads(job, name):
    return job.count((name, "cuda"))


def test_the_text_encoder_is_parked_once_and_a_baseline_job_still_moves_everything():
    setup, jobs = painter_run("baseline", [1024, 1024, 1024])
    assert setup == [("text", "cpu")]
    # The control keeps upstream's shape: to the card for the job, and off and
    # on again round each of its three encodes.
    assert uploads(jobs[1], "unet") == 4 and uploads(jobs[2], "unet") == 4
    assert uploads(jobs[1], "text") == 1


@pytest.mark.parametrize("mode", ["encodes", "both"])
def test_a_grouped_job_brings_the_weights_to_the_card_once_and_never_the_text_encoder(mode):
    setup, jobs = painter_run(mode, [1024, 1024, 1024])
    assert setup == [("text", "cpu")]
    assert jobs[0] == [("dino", "cpu"), ("unet", "cpu"), ("unet", "cuda"), ("unet", "cpu"), ("vae", "cpu")]
    for job in jobs[1:]:
        assert job == [("vae", "cuda"), ("dino", "cuda"), ("dino", "cpu"), ("unet", "cuda"), ("unet", "cpu"),
                       ("vae", "cpu")]


def test_held_section_jobs_move_nothing_at_all():
    setup, jobs = painter_run("held", [1089, 1051, 1024])
    assert setup == [("text", "cpu")]
    assert jobs == [[], [], []]


def test_a_held_run_releases_a_whole_model_job_as_both_does():
    assert painter_run("held", [0, 0])[1] == painter_run("both", [0, 0])[1]
    # A whole model between two sections: released for its bake, back for the next section.
    _, jobs = painter_run("held", [1089, 0, 1089])
    assert jobs[0] == []
    assert jobs[1] == [("dino", "cpu"), ("unet", "cpu"), ("unet", "cuda"), ("unet", "cpu"), ("vae", "cpu")]
    assert jobs[2] == [("vae", "cuda"), ("dino", "cuda"), ("unet", "cuda")]


def test_the_launcher_offers_held_and_falls_back_below_its_floor():
    launcher = (ROOT / "scripts/run_hy3d21_texture.ps1").read_text(encoding="utf-8")
    assert "[ValidateSet('baseline','atlas','encodes','both','held')]" in launcher
    assert "if ($freeForHeld -lt $heldFloorMiB) {" in launcher
    assert "$TransferMode = 'both'" in launcher
    assert "transfer_mode_requested = $requestedTransferMode" in launcher
    runner = RUNNER.read_text(encoding="utf-8")
    assert 'choices=("baseline", "atlas", "encodes", "both", "held")' in runner


def worth(areas, served, cosines, weights, alone_under=0.003, part_under=0.03):
    import numpy as np
    rule = runner_function("views_worth_painting", np=np)
    return rule(np.array(areas, float), np.array(served, bool), np.array(cosines, float), weights,
                alone_under, part_under)


def test_a_slab_keeps_the_view_that_faces_it_and_the_floor():
    # Six views of one flat face: only the first sees it within the bake's angle.
    served = [[True]] + [[False]] * 5
    cosines = [[1.0]] + [[0.0]] * 5
    keep, given = worth([1.0], served, cosines, [1, 0.1, 0.5, 0.1, 0.05, 0.05])
    assert keep[0] == 0 and len(keep) == 2
    assert given[0] == {"part": 1.0, "alone": 1.0}


def test_a_view_that_alone_paints_an_edge_is_kept_however_little_it_gives():
    # A big face the front view paints, and a rim of 1% that only a side view sees.
    areas = [0.99, 0.01]
    served = [[True, False], [False, True], [False, False], [False, False]]
    cosines = [[1.0, 0.0], [0.0, 1.0], [0.0, 0.0], [0.0, 0.0]]
    keep, given = worth(areas, served, cosines, [1, 0.1, 0.5, 0.1])
    assert keep == [0, 1]
    assert given[1]["alone"] == 0.01 and given[1]["part"] == 0.01
    # Under the bolder rule's 1%, it would still stay at exactly that share; a thinner rim goes.
    keep, _ = worth([0.999, 0.001], served, cosines, [1, 0.1, 0.5, 0.1])
    assert keep[0] == 0 and 1 not in keep[:1] and len(keep) == 2


def test_a_view_that_gives_much_of_the_blend_is_kept_though_nothing_is_its_alone():
    # Two views see the same face equally: neither is alone, each gives half.
    keep, given = worth([1.0], [[True], [True], [False]], [[0.9], [0.9], [0.0]], [1, 1, 1])
    assert keep == [0, 1]
    assert given[0]["part"] == 0.5 and given[0]["alone"] == 0.0


def test_views_are_judged_against_the_ones_still_kept():
    # Two side views share a small rim. Either can go, not both: once one has
    # gone, the rim is the other's alone.
    areas = [0.98, 0.02]
    served = [[True, False], [False, True], [False, True]]
    cosines = [[1.0, 0.0], [0.0, 0.5], [0.0, 0.5]]
    keep, given = worth(areas, served, cosines, [1, 0.1, 0.1], alone_under=0.01, part_under=0.03)
    assert keep == [0, 2]
    assert given[2]["alone"] == 0.02


class Tensor:
    """Enough of a tensor for the facing sum: the runner's own arithmetic, on numpy."""

    def __init__(self, values):
        import numpy as np
        self.values = np.asarray(values, dtype=float)

    def __getitem__(self, key):
        return Tensor(self.values[key.values if isinstance(key, Tensor) else key])

    def __sub__(self, other):
        return Tensor(self.values - other.values)

    def __truediv__(self, other):
        return Tensor(self.values / other.values)

    def __neg__(self):
        return Tensor(-self.values)

    def detach(self):
        return self

    def cpu(self):
        return self

    def numpy(self):
        return self.values


def selection_with_views_left_out(alone_under, part_under, seen_by_view):
    """The runner's wrapper around upstream's view selection, on two faces and three views.

    Face 1 is 98% of the mesh and faces view 0. Face 2 is the other 2% and faces
    views 1 and 2 alike. `seen_by_view` says which faces each view's render shows.
    """
    import sys
    import types
    import numpy as np

    # In the camera's frame a face that looks back at the camera has its normal along -z.
    vertices = np.array([[0, 0, 0, 1], [0, 1.4, 0, 1], [1.4, 0, 0, 1],      # face 1: normal -z
                         [0, 0, 0, 1], [0, 0.2, 0, 1], [0, 0, 0.2, 1]], float)  # face 2: normal +x
    faces = np.array([[0, 1, 2], [3, 4, 5]])
    front = np.eye(4)                                 # face 1 looks straight back, face 2 is edge-on
    side = np.array([[0, 0, 1, 0], [0, 1, 0, 0], [-1, 0, 0, 0], [0, 0, 0, 1]], float)  # turns +x to -z
    matrices = {0.0: front, 90.0: side, 270.0: side}
    cross = lambda a, b, dim=-1: Tensor(np.cross(a.values, b.values, axis=dim))  # noqa: E731
    normalize = lambda v, dim=-1: Tensor(v.values / np.linalg.norm(v.values, axis=dim, keepdims=True))  # noqa: E731
    torch = types.SimpleNamespace(cross=cross, nn=types.SimpleNamespace(
        functional=types.SimpleNamespace(normalize=normalize)))
    camera = types.ModuleType("DifferentiableRenderer.camera_utils")
    camera.get_mv_matrix = lambda elev, azim, camera_distance, center: matrices[azim]
    camera.transform_pos = lambda matrix, positions, keepdim: Tensor(positions.values @ matrix.T)
    renders = []

    class Render:
        bake_angle_thres, camera_distance = 75, 1.45
        pos_idx, vtx_pos = faces, Tensor(vertices)

        def get_face_areas(self):
            return np.array([0.98, 0.02])

        def render_alpha(self, elev, azim, resolution, return_type):
            renders.append((elev, azim, resolution, return_type))
            return np.array([[0] + seen_by_view[azim]])

    selected = ([0.0, 0.0, 0.0], [0.0, 90.0, 270.0], [1.0, 0.1, 0.1])
    painter = types.SimpleNamespace(
        render=Render(), config=types.SimpleNamespace(bake_exp=4),
        view_processor=types.SimpleNamespace(bake_view_selection=lambda *a, **k: tuple(list(x) for x in selected)))
    record = {"bake_size": 512}
    wrap = runner_function("skip_views_that_add_nothing", np=np, torch=torch,
                           views_worth_painting=runner_function("views_worth_painting", np=np))
    held = {name: sys.modules.get(name) for name in ("DifferentiableRenderer", camera.__name__)}
    sys.modules["DifferentiableRenderer"] = types.ModuleType("DifferentiableRenderer")
    sys.modules[camera.__name__] = camera
    try:
        wrap(painter, alone_under, part_under, record)
        painted = painter.view_processor.bake_view_selection("candidates", max_view=12)
    finally:
        for name, module in held.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
    assert renders == [(0.0, azim, 1024, "np") for azim in selected[1]]
    return selected, painted, record


def test_the_painter_leaves_out_a_view_whose_faces_another_view_paints(capsys):
    # Both side views see the rim: one goes, and the rim is then the other's alone, so it stays.
    selected, painted, record = selection_with_views_left_out(0.01, 0.10, {0.0: [1], 90.0: [2], 270.0: [2]})
    assert painted == ([0.0, 0.0], [0.0, 270.0], [1.0, 0.1])
    views = record["views"]
    assert (views["selected"], views["painted"]) == (3, 2)
    assert views["rule"] == {"alone_under": 0.01, "part_under": 0.10}
    assert [view["painted"] for view in views["each"]] == [True, False, True]
    assert views["each"][0] == {"elev": 0.0, "azim": 0.0, "weight": 1.0, "painted": True, "part": 0.98, "alone": 0.98}
    assert views["each"][2]["alone"] == 0.02
    assert record["bake_size"] == 512
    assert "HY3D21_VIEWS selected=3 painted=2 left_out=['0/90 part=0.01 alone=0.0']" in capsys.readouterr().out


def test_a_job_that_keeps_every_view_gets_the_selection_upstream_made():
    # Views 0 and 1 each paint a face nothing else sees: both stay, whatever they give.
    selected, painted, record = selection_with_views_left_out(0.01, 0.10, {0.0: [1], 90.0: [2], 270.0: []})
    assert painted == ([0.0, 0.0], [0.0, 90.0], [1.0, 0.1])  # the view that sees nothing goes
    selected, painted, record = selection_with_views_left_out(0.003, 0.004, {0.0: [1], 90.0: [2], 270.0: [2]})
    assert painted == tuple(list(values) for values in selected)
    assert (record["views"]["selected"], record["views"]["painted"]) == (3, 3)


def test_a_face_seen_edge_on_is_not_one_the_view_paints():
    # View 0 also renders the rim, but looks along it: past the bake's angle, it does not serve it.
    selected, painted, record = selection_with_views_left_out(0.01, 0.10, {0.0: [1, 2], 90.0: [2], 270.0: []})
    assert record["views"]["each"][1]["alone"] == 0.02
    assert painted[1] == [0.0, 90.0]
