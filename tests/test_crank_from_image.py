from __future__ import annotations

import base64
import io
import json
import struct
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from scripts import crank_from_image as crank
from scripts.crank_from_image import generation_request, write_passthrough_retopology
from reference_asset_compiler.io import read_json, sha256_file


class CrankFromImageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.job = self.root / "brass-lantern"
        self.source = self.job / "references" / "primary.png"
        self.source.parent.mkdir(parents=True)
        self.source.write_bytes(b"approved-image")
        self.args = Namespace(
            asset_id="brass-lantern",
            seed=42,
            attempt=1,
            steps=40,
            octree_resolution=512,
            chunks=20000,
        )
        self.intake = {
            "source": {
                "path": "references/primary.png",
                "sha256": sha256_file(self.source),
            }
        }

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_generation_request_uses_the_immutable_single_image(self) -> None:
        request, candidate, receipt = generation_request(self.args, self.job, self.intake)
        payload = json.loads(request.read_text(encoding="utf-8"))
        self.assertEqual("single_view", payload["mode"])
        self.assertEqual(["primary"], [item["view"] for item in payload["inputs"]])
        self.assertEqual(self.intake["source"]["sha256"], payload["inputs"][0]["sha256"])
        self.assertEqual(candidate.parent / "candidate-receipt.json", receipt)

    def test_generation_request_refuses_changed_attempt_settings(self) -> None:
        generation_request(self.args, self.job, self.intake)
        self.args.steps = 30
        with self.assertRaisesRegex(ValueError, "different settings"):
            generation_request(self.args, self.job, self.intake)

    def test_under_budget_passthrough_is_a_hash_bound_mechanical_report(self) -> None:
        cleaned = self.root / "cleaned.blend"
        cleaned.write_bytes(b"cleaned-mesh")
        report = self.root / "retopology.json"
        write_passthrough_retopology(
            cleaned,
            {"roundtrip": {"boundary_edges": 0, "non_manifold_edges": 0}},
            {"verts": 8000, "tris": 12000},
            report,
        )
        payload = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual("mechanical_pass", payload["status"])
        self.assertEqual(sha256_file(cleaned), payload["output"]["sha256"])
        self.assertEqual(12000, payload["output"]["triangles"])


class MeshyGeometryTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        image = root / "approved.png"
        image.write_bytes(b"approved-image")
        (root / "configs").mkdir()
        (root / "configs" / "model-adapters.json").write_bytes(
            (crank.ROOT / "configs" / "model-adapters.json").read_bytes()
        )
        self.args = Namespace(
            asset_id="lantern", image=image, kind="static_prop", skeleton_profile=None,
            maximum_vertices=15000, maximum_triangles=20000, geometry_adapter="meshy",
            seed=42, attempt=1, steps=40, octree_resolution=512, chunks=20000,
        )
        with patch.object(crank, "ROOT", root):
            self.job, self.intake = crank.ensure_workspace(self.args)
        self.request, self.candidate, self.receipt = crank.generation_request(
            self.args, self.job, self.intake
        )
        environment = patch.dict("os.environ", {"MESHY_API_KEY": "dummy-key"})
        environment.start()
        self.addCleanup(environment.stop)

    def response(self, value, headers=None):
        body = value if isinstance(value, bytes) else json.dumps(value).encode()
        stream = io.BytesIO(body)
        stream.headers = headers or {}
        return stream

    def run_geometry(self):
        crank.ensure_geometry(self.args, self.job, self.request, self.candidate, self.receipt)

    def test_meshy_promotes_hash_bound_geometry_and_resumes_offline(self):
        chunk = b'{"asset":{"version":"2.0"}} '
        glb = struct.pack("<4sIII4s", b"glTF", 2, 20 + len(chunk), len(chunk), b"JSON") + chunk
        download = "https://example.invalid/candidate.glb?signature=test"
        with patch.object(crank.meshy_geometry.time, "sleep") as sleep, \
                patch.object(crank.meshy_geometry, "urlopen", side_effect=[
                    self.response({"id": "task-id", "status": "PENDING"}, {"Retry-After": "3"}),
                    self.response({"id": "task-id", "status": "SUCCEEDED",
                                   "output": {"model_urls": {"glb": download}}}),
                    self.response(glb),
                ]) as http:
            self.run_geometry()
            self.run_geometry()
        sleep.assert_called_once_with(3)
        submit, poll, fetch = [call.args[0] for call in http.call_args_list]
        self.assertEqual("https://api.meshy.ai/openapi/v2/image-to-3d", submit.full_url)
        self.assertEqual("POST", submit.get_method())
        self.assertEqual("Bearer dummy-key", submit.get_header("Authorization"))
        payload = json.loads(submit.data)
        self.assertEqual("latest", payload["ai_model"])
        self.assertIs(payload["should_texture"], False)
        self.assertNotIn("texture_model", payload)
        self.assertEqual(["glb"], payload["target_formats"])
        self.assertEqual(self.args.image.read_bytes(),
                         base64.b64decode(payload["image_url"].split(",", 1)[1]))
        self.assertEqual("https://api.meshy.ai/openapi/v2/tasks/task-id", poll.full_url)
        self.assertEqual("GET", poll.get_method())
        self.assertEqual(download, fetch.full_url)
        self.assertIsNone(fetch.get_header("Authorization"))
        for request in (submit, poll, fetch):
            self.assertTrue(request.get_header("User-agent").startswith("reference-asset-compiler/"))
        self.assertEqual("meshy-single-attempt001", self.candidate.parent.name)
        self.assertEqual(glb, self.candidate.read_bytes())
        receipt = read_json(self.receipt)
        self.assertEqual(sha256_file(self.candidate), receipt["candidate_sha256"])
        self.assertEqual(self.intake["source"]["sha256"], receipt["image_sha256"])
        self.assertEqual(sha256_file(self.request), receipt["request_sha256"])
        self.assertEqual("task-id", receipt["task_id"])
        self.assertNotIn("signature=test", self.receipt.read_text(encoding="utf-8"))
        self.assertTrue(crank.audit_workspace(self.job)["ok"])
        state = read_json(self.job / "state.json")["stages"]
        self.assertEqual("passed", state["generate_candidates"]["status"])
        self.assertEqual("pending", state["modeling_approval"]["status"])

        self.request.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "no longer matches its request"):
            self.run_geometry()

    def test_failed_task_preserves_attempt_without_resubmitting(self):
        with patch.object(crank.meshy_geometry, "urlopen", return_value=self.response(
            {"id": "failed-id", "status": "FAILED"}
        )) as http:
            with self.assertRaisesRegex(RuntimeError, "failed-id ended with FAILED"):
                self.run_geometry()
            with self.assertRaisesRegex(ValueError, "attempt is partial"):
                self.run_geometry()
        http.assert_called_once()
        self.assertFalse(self.candidate.exists())
        self.assertFalse(self.receipt.exists())
        self.assertEqual("pending", read_json(self.job / "state.json")["stages"][
            "generate_candidates"]["status"])

    def test_changed_workspace_image_is_never_uploaded(self):
        (self.job / self.intake["source"]["path"]).write_bytes(b"not-approved")
        with patch.object(crank.meshy_geometry, "urlopen") as http:
            with self.assertRaisesRegex(ValueError, "immutable source hash"):
                self.run_geometry()
        http.assert_not_called()
        self.assertFalse(self.candidate.parent.exists())

    def test_invalid_download_is_not_published_as_evidence(self):
        with patch.object(crank.meshy_geometry, "urlopen", side_effect=[
            self.response({"id": "task-id", "status": "SUCCEEDED",
                           "output": {"model_urls": {"glb": "https://example.invalid/model"}}}),
            self.response(b"not-a-glb"),
        ]):
            with self.assertRaisesRegex(RuntimeError, "not a complete GLB"):
                self.run_geometry()
        self.assertFalse(self.candidate.exists())
        self.assertFalse(self.receipt.exists())


if __name__ == "__main__":
    unittest.main()
