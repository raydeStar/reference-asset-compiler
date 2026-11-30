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
