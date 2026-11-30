"""Painting a large model again in sections and laying them over its first paint.

The painter sees a whole model in 768 pixels whatever its size, so a large model
is cut into sections, each painted on its own with the reference cropped to
match. Everything in that chain that does not need a GPU is exercised here: how
a model is cut, that every face's weights sum to one, which way a model faces
in its picture, where each section's crop falls, that the first paint's tone
survives while a section's detail comes through, and that a small model is
passed through untouched.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from paint_sections import (  # noqa: E402
    GENERATOR_FRAME,
    composite,
    crop_box,
    figure_box,
    harmonize,
    masked_blur,
    main,
    match_orientation,
    mesh_silhouette,
    reusable_paint,
    bake_size_for,
    face_sheet,
    plan_grid,
    smooth_weights,
    orientations,
    plan_sections,
    project,
    section_counts,
    texel_density,
)
from reference_asset_compiler.stages import StageError, prepare_paint_sections  # noqa: E402
from test_head_detail import glb_with_mesh, solid_png  # noqa: E402
from test_texture_stage import paint_stack  # noqa: E402


def strip(length=2.4, width=0.3, columns=48):
    """A flat strip along +X in the picture plane, with its UVs laid out along u."""
    positions, uvs, triangles = [], [], []
    for column in range(columns + 1):
        x = length * column / columns
        positions += [[x, 0.0, 0.0], [x, width, 0.0]]
        u = 0.05 + 0.9 * column / columns
        uvs += [[u, 0.6], [u, 0.4]]
    for column in range(columns):
        a, b, c, d = 2 * column, 2 * column + 1, 2 * column + 2, 2 * column + 3
        triangles += [[a, c, d], [a, d, b]]
    return (np.array(positions, dtype=np.float32), np.array(uvs, dtype=np.float32),
            np.array(triangles, dtype=np.int64))


def ell(step=0.1):
    """An L in the picture plane: a long arm along +X and a short one up +Y. No symmetry.

    Tiled in squares `step` across, so a section holds a realistic number of faces.
    """
    positions, triangles = [], []

    def quad(x0, y0, x1, y1):
        start = len(positions)
        positions.extend([[x0, y0, 0.0], [x1, y0, 0.0], [x1, y1, 0.0], [x0, y1, 0.0]])
        triangles.extend([[start, start + 1, start + 2], [start, start + 2, start + 3]])

    def tiles(x0, y0, x1, y1):
        for x in np.arange(x0, x1 - 1e-9, step):
            for y in np.arange(y0, y1 - 1e-9, step):
                quad(x, y, x + step, y + step)

    tiles(0.0, 0.0, 2.0, 0.4)
    tiles(0.0, 0.4, 0.4, 1.2)
    return np.array(positions, dtype=np.float32), np.array(triangles, dtype=np.int64)


def picture_of(positions, triangles, frame, canvas=(900, 600), size=400):
    """A figure's alpha: the model seen in `frame`, set in a larger picture."""
    outline = mesh_silhouette(project(positions, frame), triangles, size)
    alpha = np.zeros((canvas[1], canvas[0]), dtype=np.uint8)
    top, left = (canvas[1] - size) // 2, (canvas[0] - size) // 2
    alpha[top:top + size, left:left + size] = outline * 255
    return alpha


class CuttingTests(unittest.TestCase):
    def test_focused_stitch_preserves_base_on_excluded_surface_even_inside_crop(self):
        from paint_sections import Stitch
        base = np.full((2, 3, 3), 50, np.uint8)
        surface = np.ones((2, 3), dtype=bool)
        selected = surface.copy()
        selected[:, 1:] = False
        layout = [(np.arange(6), np.ones(6), surface)]
        stitch = Stitch(base, layout, 0)
        stitch.lay(0, np.full_like(base, 200))
        pixels = stitch.result((selected, surface))
        np.testing.assert_array_equal(pixels[:, 0], 200)
        np.testing.assert_array_equal(pixels[:, 1:], 50)

    def test_focus_requires_selected_faces_bound_to_this_mesh_and_uv(self):
        from label_parts import mesh_sha256
        from paint_sections import read_focus
        pos, uv, tri = strip()
        selected = np.arange(len(tri)) % 2 == 0
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "faces.npz"
            np.savez(path, faces=selected, mesh_sha256=mesh_sha256(pos, uv, tri))
            np.testing.assert_array_equal(read_focus(path, pos, uv, tri), selected)
            with self.assertRaisesRegex(ValueError, "different mesh"):
                read_focus(path, pos, uv + .01, tri)
            np.savez(path, faces=selected & False, mesh_sha256=mesh_sha256(pos, uv, tri))
            with self.assertRaisesRegex(ValueError, "nonempty"):
                read_focus(path, pos, uv, tri)

    def test_a_long_model_is_cut_along_its_length_only(self):
        positions, _, triangles = strip()
        plan = plan_sections(positions, triangles, 0.6, 0.25, 0.1, 12, min_faces=1)
        self.assertEqual(plan["counts"], [4, 1, 1])
        self.assertEqual(len(plan["cells"]), 4)

    def test_every_faces_weights_sum_to_one(self):
        positions, _, triangles = strip()
        plan = plan_sections(positions, triangles, 0.6, 0.25, 0.1, 12, min_faces=1)
        total = sum(cell["weights"] for cell in plan["cells"])
        np.testing.assert_allclose(total, 1.0, atol=1e-6)

    def test_a_cell_paints_every_face_it_weighs_and_a_little_more(self):
        positions, _, triangles = strip()
        plan = plan_sections(positions, triangles, 0.6, 0.25, 0.1, 12, min_faces=1)
        for cell in plan["cells"]:
            weighed = cell["weights"] > 0
            self.assertTrue(np.all(cell["faces"][weighed]))
            self.assertGreater(cell["faces"].sum(), weighed.sum())
        # the faces in the middle of the first section are its alone
        first = plan["cells"][0]
        centre = positions[triangles].mean(axis=1)[:, 0]
        np.testing.assert_allclose(first["weights"][centre < 0.4], 1.0)

    def test_too_many_sections_grow_until_they_fit_the_cap(self):
        counts, size = section_counts(np.array([3.0, 3.0, 3.0]), 0.6, 12)
        self.assertLessEqual(int(np.prod(counts)), 12)
        self.assertGreater(size, 0.6)

    def test_a_corner_the_model_barely_reaches_is_not_painted(self):
        positions, triangles = ell()
        plan = plan_sections(positions, triangles, 0.6, 0.25, 0.1, 12, min_faces=1)
        # the top right of the L's box holds no face at all
        self.assertTrue(plan["skipped"])
        self.assertLess(len(plan["cells"]), int(np.prod(plan["counts"])))

    def test_faces_of_a_cell_too_small_to_paint_go_to_their_nearest_neighbour(self):
        positions, triangles = ell()
        # with a high floor the cells the L only clips are folded into their neighbours
        plan = plan_sections(positions, triangles, 0.5, 0.25, 0.1, 12, min_faces=12)
        self.assertTrue(plan["skipped"])
        total = sum(cell["weights"] for cell in plan["cells"])
        np.testing.assert_allclose(total, 1.0, atol=1e-6)
        painted = np.zeros(len(triangles), dtype=bool)
        for cell in plan["cells"]:
            painted |= cell["faces"]
        self.assertTrue(painted.all())


class OrientationTests(unittest.TestCase):
    def test_there_are_twenty_four_frames_and_the_generators_is_first(self):
        frames = orientations()
        self.assertEqual(len(frames), 24)
        self.assertEqual(len(set(frames)), 24)
        self.assertEqual(frames[0], GENERATOR_FRAME)

    def test_a_model_left_as_generated_keeps_the_generators_frame(self):
        positions, triangles = ell()
        frame, scores = match_orientation(positions, triangles, picture_of(positions, triangles, GENERATOR_FRAME))
        self.assertEqual(frame, GENERATOR_FRAME)
        self.assertGreater(scores[frame], 0.9)

    def test_a_turned_model_is_found_facing_the_way_it_was_turned(self):
        positions, triangles = ell()
        turned = (1, 1, 0, -1)                  # +Y runs right in the picture, -X runs up
        frame, scores = match_orientation(positions, triangles, picture_of(positions, triangles, turned))
        self.assertEqual(frame, turned)
        self.assertGreater(scores[turned], scores[GENERATOR_FRAME] + 0.2)


class CropTests(unittest.TestCase):
    def test_each_sections_crop_falls_where_it_is_in_the_picture(self):
        positions, _, triangles = strip()
        alpha = picture_of(positions, triangles, GENERATOR_FRAME)
        figure = figure_box(alpha)
        points = project(positions, GENERATOR_FRAME)
        low, high = points.min(axis=0), points.max(axis=0)
        plan = plan_sections(positions, triangles, 0.6, 0.25, 0.1, 12, min_faces=1)
        centres = []
        for cell in plan["cells"]:
            used = np.unique(triangles[cell["faces"]])
            left, top, right, bottom = crop_box(points[used], figure, low, high, 0.1)
            self.assertEqual(right - left, bottom - top)
            centres.append((left + right) / 2.0)
        self.assertEqual(centres, sorted(centres))
        self.assertGreater(centres[0], figure[0])
        self.assertLess(centres[-1], figure[2])

    def test_a_crop_is_never_smaller_than_a_fifth_of_the_figure(self):
        figure = (100, 100, 600, 300)                       # 500 wide
        tip = np.array([[0.99, 0.5], [1.0, 0.51]])          # a sliver at the far end
        left, top, right, bottom = crop_box(tip, figure, np.array([0.0, 0.0]), np.array([1.0, 1.0]), 0.1)
        self.assertGreaterEqual(right - left, 100)

    def test_each_axis_is_fitted_to_the_figure_on_its_own(self):
        # a model twice as wide as tall, in a figure as tall as it is wide: the
        # model's bottom still lands on the figure's bottom
        figure = (0, 0, 400, 400)
        bottom = np.array([[0.4, 0.0], [0.6, 0.05]])
        _, top, _, low_edge = crop_box(bottom, figure, np.array([0.0, 0.0]), np.array([2.0, 1.0]), 0.0)
        self.assertGreater((top + low_edge) / 2.0, 340)


class CompositeTests(unittest.TestCase):
    def setUp(self):
        size = 64
        ramp = np.linspace(40, 200, size, dtype=np.float32)
        self.base = np.repeat(np.repeat(ramp[None, :, None], size, axis=0), 3, axis=2)
        checker = ((np.indices((size, size)).sum(axis=0) % 2) * 2 - 1).astype(np.float32) * 20
        # a section painted 40 levels warmer than the first paint, with fine detail in it
        self.section = self.base + 40.0 + checker[..., None]
        self.weights = np.zeros((size, size), dtype=np.float32)
        self.weights[:, :32] = 1.0
        self.mask = self.weights > 0

    def test_the_first_paints_tone_survives_and_the_sections_detail_comes_through(self):
        out = composite(self.base, [(self.section, self.weights, self.mask)], sigma=3.0)
        inside = (out - self.base)[8:56, 4:28]
        self.assertLess(abs(float(inside.mean())), 3.0)          # not 40 warmer
        self.assertGreater(float(inside.std()), 15.0)            # the checker is there

    def test_without_keeping_tone_the_section_is_laid_as_it_is(self):
        out = composite(self.base, [(self.section, self.weights, self.mask)], sigma=0.0)
        np.testing.assert_allclose(out[:, :32], self.section[:, :32], atol=1e-3)

    def test_the_padding_outside_every_island_is_refilled_from_the_nearest_painted_texel(self):
        # what a mip level reads at an island's edge must be the section's colour, not the first paint's
        out = composite(self.base, [(self.section, self.weights, self.mask)], sigma=0.0)
        np.testing.assert_allclose(out[:, 32:], np.repeat(self.section[:, 31:32], 32, axis=1), atol=1e-3)

    def test_where_two_sections_both_reach_they_share(self):
        other = self.base - 30.0
        both = np.ones_like(self.weights)
        out = composite(self.base, [(self.section, both, both > 0), (other, both, both > 0)], sigma=0.0)
        np.testing.assert_allclose(out, (self.section + other) / 2.0, atol=1e-3)

    def test_neighbours_painted_a_shade_apart_are_matched_where_they_overlap(self):
        size = 64
        left = np.zeros((size, size), dtype=np.float32)
        left[:, :36] = 1.0
        right = np.zeros((size, size), dtype=np.float32)
        right[:, 28:] = 1.0
        # weights fall across the shared columns and sum to one
        ramp = np.clip((np.arange(size) - 28) / 8.0, 0, 1).astype(np.float32)
        weights_left, weights_right = left * (1 - ramp), right * ramp
        warm = np.clip(self.base * 1.25, 0, 255)
        sections = [(self.base, weights_left, left > 0), (warm, weights_right, right > 0)]
        gains, pairs = harmonize(sections)
        self.assertEqual(len(pairs), 1)
        self.assertAlmostEqual(float(np.prod(gains[:, 0])), 1.0, places=3)   # the sections' own colour overall
        self.assertAlmostEqual(float(gains[1, 0] / gains[0, 0]), 0.8, places=2)
        out = composite(self.base, sections, sigma=0.0, gains=gains)
        unmatched = composite(self.base, sections, sigma=0.0)

        def steepest(image):
            return float(np.abs(np.diff(image[:, 24:40, 0], axis=1)).mean(axis=0).max())

        self.assertGreater(steepest(unmatched), steepest(out) + 2.0)


class KeepTheDesignTests(unittest.TestCase):
    """A section's painter sees too little to know iron from wood; the first paint's colour stays."""

    def test_the_first_paints_colour_survives_and_the_sections_light_and_dark_come_through(self):
        size = 64
        base = np.zeros((size, size, 3), np.float32)
        base[...] = (190.0, 40.0, 35.0)                      # a red fin, as the first paint has it
        checker = ((np.indices((size, size)).sum(axis=0) % 2) * 2 - 1).astype(np.float32) * 25
        section = np.zeros_like(base)
        section[...] = (130.0, 95.0, 60.0)                   # the section painted it as wood,
        section += checker[..., None]                        # with grain in it
        section[..., 2] += checker * 1.5                     # and the grain has its own colour
        weights = np.ones((size, size), np.float32)
        inner = composite(base, [(section, weights, weights > 0)], sigma=3.0, mode="light")[8:56, 8:56]
        hue_ratio = inner[..., 0].mean() / max(inner[..., 1].mean(), 1e-3)
        self.assertGreater(hue_ratio, 3.5)                    # still red, not wood
        self.assertGreater(float((inner @ np.array([0.2126, 0.7152, 0.0722])).std()), 4.0)  # the detail is there
        chroma = inner / np.maximum(inner.sum(axis=2, keepdims=True), 1e-3)
        self.assertLess(float(chroma[..., 2].std()), 0.01)    # none of the section's colour came with it
        # The colour mode, by contrast, lets the grain's own colour through.
        other = composite(base, [(section, weights, weights > 0)], sigma=3.0, mode="colour")[8:56, 8:56]
        other_chroma = other / np.maximum(other.sum(axis=2, keepdims=True), 1e-3)
        self.assertGreater(float(other_chroma[..., 2].std()), 0.05)

    def test_a_sharp_colour_edge_in_the_first_paint_stays_sharp(self):
        # Two islands side by side on the sheet, teal paint and iron. The first
        # paint's colour used to be blurred across the sheet, so each picked up
        # the other's colour near the edge they share on the sheet but not on
        # the model: the skiff's teal chips smeared and its stern went grey.
        size = 64
        base = np.zeros((size, size, 3), np.float32)
        base[:, :32] = (40.0, 150.0, 160.0)                   # teal paint
        base[:, 32:] = (70.0, 60.0, 55.0)                     # iron
        section = np.full_like(base, 120.0)                   # the section, flat: no detail to add
        weights = np.ones((size, size), np.float32)
        out = composite(base, [(section, weights, weights > 0)], sigma=6.0, mode="light")
        np.testing.assert_allclose(out[:, 28:32], base[:, 28:32], atol=1.0)
        np.testing.assert_allclose(out[:, 32:36], base[:, 32:36], atol=1.0)

    def test_the_fast_blur_agrees_with_a_full_one(self):
        from scipy.ndimage import gaussian_filter  # noqa: PLC0415
        rng = np.random.default_rng(1)
        image = gaussian_filter(rng.random((256, 256, 3)).astype(np.float32), (4, 4, 0)) * 255
        mask = np.ones((256, 256), bool)
        fast = masked_blur(image, mask, 24.0)
        full = np.stack([gaussian_filter(image[..., c], 24.0) for c in range(3)], axis=2)
        self.assertLess(float(np.abs(fast - full)[32:-32, 32:-32].mean()), 0.5)


class DensityTests(unittest.TestCase):
    def test_a_metre_square_on_half_a_1024_sheet_is_512_texels_a_metre(self):
        positions = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], dtype=np.float32)
        uvs = np.array([[0, 0], [0.5, 0], [0.5, 0.5], [0, 0.5]], dtype=np.float32)
        triangles = np.array([[0, 1, 2], [0, 2, 3]])
        self.assertAlmostEqual(texel_density(positions, uvs, triangles, 1024), 512.0, places=3)


class RunTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def write_model(self, positions, uvs, triangles):
        source = self.root / "painted.glb"
        source.write_bytes(glb_with_mesh(positions, uvs, triangles, [solid_png(64, (120, 90, 60))]))
        return source

    def test_a_small_model_is_passed_through_byte_for_byte(self):
        positions, uvs, triangles = strip(length=0.5, columns=8)
        source = self.write_model(positions, uvs, triangles)
        reference = self.root / "reference.png"
        reference.write_bytes(solid_png(32, (200, 200, 200)))
        output, report = self.root / "out.glb", self.root / "out.json"
        self.assertEqual(main(["--", str(source), str(output), str(report), "--reference", str(reference)]), 0)
        self.assertEqual(output.read_bytes(), source.read_bytes())
        receipt = json.loads(report.read_text(encoding="utf-8"))
        self.assertFalse(receipt["painted"])
        self.assertEqual(receipt["reason"], "shorter_than_min_length")
        self.assertGreater(receipt["whole_model_mm_per_pixel"], 0)
        self.assertEqual(receipt["output_sha256"], receipt["source_sha256"])

    def test_a_plan_names_its_sections_and_crops_without_painting(self):
        positions, uvs, triangles = strip()
        source = self.write_model(positions, uvs, triangles)
        alpha = picture_of(positions, triangles, GENERATOR_FRAME)
        picture = np.zeros(alpha.shape + (4,), dtype=np.uint8)
        picture[..., :3] = 150
        picture[..., 3] = alpha
        reference = self.root / "reference.png"
        Image.fromarray(picture, "RGBA").save(reference)
        output, report = self.root / "out.glb", self.root / "out.json"
        code = main(["--", str(source), str(output), str(report), "--reference", str(reference),
                     "--plan-only"])
        self.assertEqual(code, 0)
        self.assertFalse(output.exists())
        receipt = json.loads(report.read_text(encoding="utf-8"))
        self.assertFalse(receipt["painted"])
        self.assertEqual(receipt["plan"]["grid"], [4, 1, 1])
        self.assertEqual(len(receipt["plan"]["sections"]), 4)
        self.assertEqual(receipt["orientation"]["chosen"], "+X right, +Y up")
        self.assertEqual(receipt["reason"], "plan_only")
        self.assertEqual(receipt["settings"]["keep_colour_m"], 0.01)
        whole = receipt["plan"]["whole_model_mm_per_pixel"]
        for section in receipt["plan"]["sections"]:
            self.assertLess(section["painted_mm_per_pixel"], whole)
            crop = Image.open(Path(section["folder"]) / "reference.png")
            self.assertEqual(crop.mode, "RGBA")
            self.assertTrue((Path(section["folder"]) / "section.obj").is_file())

    def test_a_model_with_two_materials_is_refused(self):
        positions, uvs, triangles = strip()
        source = self.write_model(positions, uvs, triangles)
        from compress_textures import read_glb, write_glb  # noqa: PLC0415
        document, binary = read_glb(source.read_bytes())
        document["materials"].append({"name": "second"})
        source.write_bytes(write_glb(document, binary))
        reference = self.root / "reference.png"
        reference.write_bytes(solid_png(32, (200, 200, 200)))
        code = main(["--", str(source), str(self.root / "o.glb"), str(self.root / "o.json"),
                     "--reference", str(reference)])
        self.assertEqual(code, 1)


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.legacy = paint_stack(self.root / "studio")
        self.reference = self.root / "reference.png"
        self.reference.write_bytes(b"png")

    def test_the_section_pass_is_handed_the_picture_the_stack_and_its_settings(self):
        prepared = prepare_paint_sections({"reference": self.reference, "views": 12, "atlas": 4096,
                                           "section": 0.5, "keep_tone": 0.03, "max_sections": 8},
                                          self.legacy)
        arguments = prepared["arguments"]
        self.assertEqual(arguments[arguments.index("--reference") + 1], str(self.reference.resolve()))
        self.assertEqual(arguments[arguments.index("--legacy-root") + 1], str(self.legacy))
        self.assertEqual(arguments[arguments.index("--section") + 1], "0.5")
        self.assertEqual(arguments[arguments.index("--keep-tone") + 1], "0.03")
        self.assertEqual(arguments[arguments.index("--max-sections") + 1], "8")
        self.assertNotIn("--overlap", arguments)

    def test_the_playbooks_finer_settings_reach_the_section_pass(self):
        # The playbook's finer cut names --context; run-stage once refused it.
        from reference_asset_compiler import cli  # noqa: PLC0415
        args = cli.build_parser().parse_args([
            "run-stage", "paint-sections", "--source", "painted.glb", "--output", "s.glb",
            "--report", "s.json", "--reference", str(self.reference), "--section", "0.45",
            "--overlap", "0.2", "--context", "0.05", "--max-sections", "48"])
        self.assertEqual(args.context, 0.05)
        prepared = prepare_paint_sections({"reference": self.reference, "section": 0.45,
                                           "overlap": 0.2, "context": 0.05, "max_sections": 48},
                                          self.legacy)
        arguments = prepared["arguments"]
        self.assertEqual(arguments[arguments.index("--context") + 1], "0.05")
        self.assertEqual(arguments[arguments.index("--overlap") + 1], "0.2")

    def test_the_listing_says_how_long_a_section_takes(self):
        from reference_asset_compiler.stages import describe_stages  # noqa: PLC0415
        listing = describe_stages(ROOT, None, self.legacy)
        entry = next(stage for stage in listing["stages"] if stage["stage"] == "paint-sections")
        self.assertEqual(entry["estimate"]["unit"], "section")
        self.assertGreater(entry["estimate"]["minutes"], 0)

    def test_without_a_reference_it_refuses(self):
        with self.assertRaises(StageError):
            prepare_paint_sections({}, self.legacy)

    def test_without_the_paint_stack_it_says_what_is_missing(self):
        shutil.rmtree(self.legacy / "upstream" / "Hunyuan3D-2.1")
        with self.assertRaises(StageError):
            prepare_paint_sections({"reference": self.reference}, self.legacy)


if __name__ == "__main__":
    unittest.main()


class ReuseTests(unittest.TestCase):
    """A stopped pass picks up where it stopped, and never takes the wrong section."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.args = type("Args", (), {"views": 12, "resolution": 768, "atlas": 4096})()
        self.folder = self.root / "new" / "section-03"
        self.folder.mkdir(parents=True)
        (self.folder / "section.obj").write_text("v 0 0 0", encoding="utf-8")
        (self.folder / "reference.png").write_bytes(solid_png(16, (90, 60, 30)))
        self.earlier = self.root / "earlier"
        self.paint = self.earlier / "section-03" / "paint"
        self.paint.mkdir(parents=True)
        (self.paint / "section.glb").write_bytes(b"glTF")
        self.gate({"faces_equal": True, "geometry_delta": 0.0, "uv_delta": 0.0})
        # As the launcher writes it: PowerShell's upper-case hashes, and a
        # failed status from the painter's known teardown fault.
        self.record(views=12)

    def gate(self, gate):
        (self.paint / "section.validation.json").write_text(json.dumps(gate), encoding="utf-8")

    def record(self, views, mesh=None, crop=None):
        import hashlib  # noqa: PLC0415
        digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest().upper()  # noqa: E731
        (self.paint / "section.execution.json").write_text(json.dumps({
            "status": "failed", "exit_code": -1073741819,
            "input_mesh_sha256": mesh or digest(self.folder / "section.obj"),
            "reference_sha256": crop or digest(self.folder / "reference.png"),
            "views": views, "resolution": 768, "atlas": 4096}), encoding="utf-8")

    def test_the_same_section_painted_before_is_reused(self):
        self.assertEqual(reusable_paint(self.earlier, self.folder, self.args), self.paint)

    def test_renumbered_section_requires_matching_provenance_and_valid_maps(self):
        import os
        from unittest.mock import patch
        from paint_sections import MAPS, previous_section_index, sha256

        self.args.launcher = ROOT / "scripts/run_hy3d21_texture.ps1"
        self.args.atlas = 16
        self.args.no_upscale = True
        self.args.inpaint_reach = 32
        (self.paint / "section.glb").unlink()
        for name in MAPS:
            (self.paint / name).write_bytes(solid_png(16, (90, 60, 30)))
        receipt = self.paint / "section.execution.json"
        record = json.loads(receipt.read_text(encoding="utf-8"))
        record.update(status="completed", atlas=16, no_upscale=True, bake_size=512,
                      inpaint_reach=32, transfer_mode="both", release_stages=True,
                      runner_kind="studio", conditioning_normals="face",
                      runner_sha256=sha256(ROOT / "workflows/texture/hunyuan3d21/run_hy3d21_studio.py").upper())
        receipt.write_text(json.dumps(record), encoding="utf-8")
        renamed = self.folder.with_name("section-09")
        self.folder.rename(renamed)
        with patch.dict(os.environ, RAC_PAINT_TRANSFER_MODE="both"):
            def lookup():
                index = previous_section_index(self.earlier, self.args)
                return reusable_paint(self.earlier, renamed, self.args, 512, index)

            self.assertEqual(lookup(), self.paint)
            self.args.inpaint_reach = 64
            self.assertIsNone(lookup())
            self.args.inpaint_reach = 32
            # A section painted with every view is not one painted with views left out, nor the reverse.
            self.args.skip_views = "0.01,0.10"
            self.assertIsNone(lookup())
            record["skip_views"] = "0.01,0.10"
            receipt.write_text(json.dumps(record), encoding="utf-8")
            self.assertEqual(lookup(), self.paint)
            self.args.skip_views = "0.003,0.03"
            self.assertIsNone(lookup())
            self.args.skip_views = ""
            self.assertIsNone(lookup())
            del record["skip_views"]
            receipt.write_text(json.dumps(record), encoding="utf-8")
            self.assertEqual(lookup(), self.paint)
            # A held run the launcher painted as both, for want of free memory,
            # is still the held run that was asked for; a run asked for as both is not.
            with patch.dict(os.environ, RAC_PAINT_TRANSFER_MODE="held"):
                self.assertIsNone(lookup())
                record["transfer_mode_requested"] = "held"
                receipt.write_text(json.dumps(record), encoding="utf-8")
                self.assertEqual(lookup(), self.paint)
            self.assertIsNone(lookup())
            del record["transfer_mode_requested"]
            receipt.write_text(json.dumps(record), encoding="utf-8")
            self.assertEqual(lookup(), self.paint)
            gate = self.paint / "section.validation.json"
            original = gate.read_bytes()
            for bad_gate in ([], {"faces_equal": "false", "geometry_delta": 0, "uv_delta": 0}):
                gate.write_text(json.dumps(bad_gate), encoding="utf-8")
                self.assertIsNone(lookup())
            gate.write_bytes(original)
            (self.paint / MAPS[0]).write_bytes(b"incomplete PNG")
            self.assertIsNone(lookup())

    def test_without_an_earlier_attempt_nothing_is_reused(self):
        self.assertIsNone(reusable_paint(None, self.folder, self.args))
        self.assertIsNone(reusable_paint(self.root / "nowhere", self.folder, self.args))

    def test_a_different_crop_is_painted_again(self):
        self.record(views=12, crop="0" * 64)
        self.assertIsNone(reusable_paint(self.earlier, self.folder, self.args))

    def test_a_different_mesh_is_painted_again(self):
        self.record(views=12, mesh="0" * 64)
        self.assertIsNone(reusable_paint(self.earlier, self.folder, self.args))

    def test_other_painter_settings_are_painted_again(self):
        self.record(views=8)
        self.assertIsNone(reusable_paint(self.earlier, self.folder, self.args))

    def test_paint_made_with_another_upscale_is_painted_again(self):
        # Records from before the option say nothing, which is the 4x upscale.
        no_upscale = type("Args", (), {"views": 12, "resolution": 768, "atlas": 4096, "no_upscale": True})()
        self.assertIsNone(reusable_paint(self.earlier, self.folder, no_upscale))
        record = json.loads((self.paint / "section.execution.json").read_text(encoding="utf-8"))
        record["no_upscale"] = True
        (self.paint / "section.execution.json").write_text(json.dumps(record), encoding="utf-8")
        self.assertEqual(reusable_paint(self.earlier, self.folder, no_upscale), self.paint)
        self.assertIsNone(reusable_paint(self.earlier, self.folder, self.args))

    def test_paint_made_with_other_views_left_out_is_painted_again(self):
        # Records from before the option say nothing, which is every selected view painted.
        skipping = type("Args", (), {"views": 12, "resolution": 768, "atlas": 4096, "no_upscale": False,
                                     "skip_views": "0.01,0.10"})()
        self.assertIsNone(reusable_paint(self.earlier, self.folder, skipping))
        record = json.loads((self.paint / "section.execution.json").read_text(encoding="utf-8"))
        record["skip_views"] = "0.01,0.10"
        (self.paint / "section.execution.json").write_text(json.dumps(record), encoding="utf-8")
        self.assertEqual(reusable_paint(self.earlier, self.folder, skipping), self.paint)
        self.assertIsNone(reusable_paint(self.earlier, self.folder, self.args))
        skipping.skip_views = "0.003,0.03"
        self.assertIsNone(reusable_paint(self.earlier, self.folder, skipping))

    def test_a_section_the_painter_moved_is_painted_again(self):
        self.gate({"faces_equal": True, "geometry_delta": 0.01, "uv_delta": 0.0})
        self.assertIsNone(reusable_paint(self.earlier, self.folder, self.args))


class StageTimeoutTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.legacy = paint_stack(self.root / "studio")
        self.reference = self.root / "reference.png"
        self.reference.write_bytes(solid_png(16, (200, 200, 200)))
        self.source = self.root / "painted.glb"
        self.source.write_bytes(b"glTF")

    def waited(self, stage, **options):
        from reference_asset_compiler import stages  # noqa: PLC0415
        seen = {}

        class Stop(Exception):
            pass

        def record(command, **keywords):
            seen.update(keywords)
            raise Stop()

        original = stages.run_command
        stages.run_command = record
        try:
            with self.assertRaises(Stop):
                stages.run_stage(stage, self.source, self.root / "out.glb", self.root / "out.json",
                                 repo_root=ROOT, legacy_root=self.legacy, blender=sys.executable,
                                 options=options)
        finally:
            stages.run_command = original
        return seen["timeout"]

    def test_painting_in_sections_gets_four_hours_unless_told_otherwise(self):
        # The skiff's 32 sections were stopped at the twentieth by the hour
        # every stage used to get.
        self.assertEqual(self.waited("paint-sections", reference=self.reference), 14400)

    def test_other_stages_keep_their_hour(self):
        self.assertEqual(self.waited("compress-textures"), 3600)

    def test_the_listing_says_how_long_each_stage_is_given(self):
        from reference_asset_compiler.stages import describe_stages  # noqa: PLC0415
        listing = {entry["stage"]: entry for entry in describe_stages(ROOT, None, self.legacy)["stages"]}
        self.assertEqual(listing["paint-sections"]["timeout_seconds"], 14400)
        self.assertEqual(listing["compress-textures"]["timeout_seconds"], 3600)

    def test_the_command_line_leaves_the_timeout_to_the_stage(self):
        from reference_asset_compiler import cli  # noqa: PLC0415
        args = cli.build_parser().parse_args(["run-stage", "paint-sections"])
        self.assertIsNone(args.timeout)

    def test_an_earlier_attempt_reaches_the_section_pass_and_a_missing_one_is_refused(self):
        earlier = self.root / "sections-attempt001"
        earlier.mkdir()
        prepared = prepare_paint_sections({"reference": self.reference, "reuse_sections": earlier},
                                          self.legacy)
        arguments = prepared["arguments"]
        self.assertEqual(arguments[arguments.index("--reuse-sections") + 1], str(earlier.resolve()))
        with self.assertRaises(StageError):
            prepare_paint_sections({"reference": self.reference, "reuse_sections": self.root / "none"},
                                   self.legacy)


class TexelScaleBakeTests(unittest.TestCase):
    """Views far finer than a texel are point-sampled into specks; each section is baked near a texel a pixel."""

    def test_a_section_is_baked_at_about_a_texel_a_pixel(self):
        # The skiff's section 14: 0.63 m across a sheet holding 572 texels a metre.
        self.assertEqual(bake_size_for(0.6282, 571.6, 1.0), 395)
        self.assertEqual(bake_size_for(0.6282, 2 * 571.6, 1.0), 790)

    def test_zero_leaves_the_painter_its_own_sizes_and_the_size_is_kept_in_bounds(self):
        self.assertEqual(bake_size_for(0.6, 571.6, 0.0), 0)
        self.assertEqual(bake_size_for(0.01, 571.6, 1.0), 256)
        self.assertEqual(bake_size_for(20.0, 571.6, 1.0), 4096)

    def test_the_bake_size_reaches_the_painter(self):
        import paint_sections  # noqa: PLC0415
        seen = {}

        class Stop(Exception):
            pass

        def record(command, **keywords):
            seen["command"] = command
            raise Stop()

        args = type("Args", (), {"launcher": Path("launch.ps1"), "legacy_root": Path("studio"), "views": 12,
                                 "resolution": 768, "atlas": 8192, "min_free_vram": 0})()
        original = paint_sections.run_bounded
        paint_sections.run_bounded = record
        try:
            with self.assertRaises(Stop):
                paint_sections.paint_section(args, Path("s.obj"), Path("r.png"), Path("paint"), 790)
        finally:
            paint_sections.run_bounded = original
        command = seen["command"]
        self.assertEqual(command[command.index("-BakeSize") + 1], "790")
        self.assertEqual(command[command.index("-Atlas") + 1], "8192")

    def test_a_section_baked_another_way_is_painted_again(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        folder = root / "new" / "section-00"
        folder.mkdir(parents=True)
        (folder / "section.obj").write_text("v 0 0 0", encoding="utf-8")
        (folder / "reference.png").write_bytes(solid_png(16, (90, 60, 30)))
        paint = root / "earlier" / "section-00" / "paint"
        paint.mkdir(parents=True)
        (paint / "section.glb").write_bytes(b"glTF")
        (paint / "section.validation.json").write_text(json.dumps(
            {"faces_equal": True, "geometry_delta": 0.0, "uv_delta": 0.0}), encoding="utf-8")
        import hashlib  # noqa: PLC0415
        (paint / "section.execution.json").write_text(json.dumps({
            "input_mesh_sha256": hashlib.sha256((folder / "section.obj").read_bytes()).hexdigest(),
            "reference_sha256": hashlib.sha256((folder / "reference.png").read_bytes()).hexdigest(),
            "views": 12, "resolution": 768, "atlas": 4096}), encoding="utf-8")
        args = type("Args", (), {"views": 12, "resolution": 768, "atlas": 4096})()
        # Painted before the bake was sized: reusable only by a pass that does not size it.
        self.assertEqual(reusable_paint(root / "earlier", folder, args, 0), paint)
        self.assertIsNone(reusable_paint(root / "earlier", folder, args, 395))


class SmoothWeightTests(unittest.TestCase):
    """Sections cross-fade across a face instead of switching at its edges."""

    def setUp(self):
        self.positions, self.uvs, self.triangles = strip(length=2.4, columns=6)
        self.plan = plan_grid(self.positions, self.triangles, [2, 1, 1], 1.2, 0.5, 0.1, min_faces=1)

    def test_every_corners_weights_sum_to_one(self):
        total = sum(cell["vertex_weights"].astype(np.float64) for cell in self.plan["cells"])
        np.testing.assert_allclose(total, 1.0, atol=1e-6)

    def test_a_weight_changes_within_a_face_where_two_sections_meet(self):
        sheet = face_sheet(self.uvs, self.triangles, 256)
        cell = self.plan["cells"][0]
        weights, mask = smooth_weights(sheet, self.triangles, cell["vertex_weights"], cell["faces"])
        # The face straddling the join: one weight per face would be flat across it.
        middle = len(self.triangles) // 2
        on_face = sheet["faces"] == middle
        values = weights[sheet["rows"][on_face], sheet["columns"][on_face]]
        self.assertGreater(float(values.max() - values.min()), 0.05)
        self.assertTrue(mask[sheet["rows"][on_face], sheet["columns"][on_face]].all())

    def test_the_two_sections_share_every_texel_between_them(self):
        sheet = face_sheet(self.uvs, self.triangles, 256)
        total = np.zeros((256, 256), dtype=np.float64)
        for cell in self.plan["cells"]:
            weights, _ = smooth_weights(sheet, self.triangles, cell["vertex_weights"], cell["faces"])
            total += weights
        laid = total[sheet["rows"], sheet["columns"]]
        np.testing.assert_allclose(laid, 1.0, atol=1e-4)

    def test_a_face_the_section_did_not_paint_weighs_nothing(self):
        sheet = face_sheet(self.uvs, self.triangles, 256)
        cell = dict(self.plan["cells"][0])
        cell["faces"] = np.zeros(len(self.triangles), dtype=bool)
        weights, mask = smooth_weights(sheet, self.triangles, cell["vertex_weights"], cell["faces"])
        self.assertEqual(float(weights.max()), 0.0)
        self.assertFalse(mask.any())


class StudioPainterPinTests(unittest.TestCase):
    def test_the_launcher_and_the_catalog_pin_the_studio_painter_as_it_is(self):
        import hashlib  # noqa: PLC0415
        import re  # noqa: PLC0415
        runner = ROOT / "workflows" / "texture" / "hunyuan3d21" / "run_hy3d21_studio.py"
        actual = hashlib.sha256(runner.read_bytes()).hexdigest().upper()
        launcher = (ROOT / "scripts" / "run_hy3d21_texture.ps1").read_text(encoding="utf-8")
        self.assertEqual(re.search(r"\$expectedStudioRunnerHash = '([0-9A-F]{64})'", launcher).group(1), actual)
        catalog = json.loads((ROOT / "workflows" / "catalog.json").read_text(encoding="utf-8"))
        entry = next(item for item in catalog["routes"] if item.get("id") == "hunyuan3d21_studio_runner") \
            if "routes" in catalog else None
        if entry is None:
            entry = next(item for key in catalog for item in (catalog[key] if isinstance(catalog[key], list) else [])
                         if isinstance(item, dict) and item.get("id") == "hunyuan3d21_studio_runner")
        self.assertEqual(entry["sha256"].upper(), actual)

    def test_the_studio_painter_offers_an_8192_sheet_and_a_bake_size(self):
        source = (ROOT / "workflows" / "texture" / "hunyuan3d21" / "run_hy3d21_studio.py").read_text(encoding="utf-8")
        self.assertIn("choices=(2048, 4096, 8192)", source)
        self.assertIn('"--bake-size"', source)
        self.assertIn("def bake_at_texel_scale", source)


class BakeDetailStageTests(unittest.TestCase):
    def test_occlusion_is_left_out_only_when_asked(self):
        from reference_asset_compiler.stages import prepare_bake_detail  # noqa: PLC0415
        self.assertNotIn("--no-occlusion", prepare_bake_detail({"resolution": 2048})["arguments"])
        self.assertIn("--no-occlusion", prepare_bake_detail({"resolution": 2048, "no_occlusion": True})["arguments"])


class BakeShapeStageTests(unittest.TestCase):
    def test_the_shape_bake_is_handed_its_dense_mesh_and_refuses_without_one(self):
        from reference_asset_compiler.stages import prepare_bake_shape  # noqa: PLC0415
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        dense = root / "dense.blend"
        dense.write_bytes(b"BLENDER")
        arguments = prepare_bake_shape({"dense": dense, "cage": 0.01})["arguments"]
        self.assertEqual(arguments[arguments.index("--dense") + 1], str(dense.resolve()))
        self.assertEqual(arguments[arguments.index("--cage") + 1], "0.01")
        self.assertNotIn("--fallback-cages", arguments)
        arguments = prepare_bake_shape({"dense": dense, "fallback_cages": "0.004,0.002"})["arguments"]
        self.assertEqual(arguments[arguments.index("--fallback-cages") + 1], "0.004,0.002")
        with self.assertRaises(StageError):
            prepare_bake_shape({})
        with self.assertRaises(StageError):
            prepare_bake_shape({"dense": root / "missing.blend"})
        (root / "dense.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(StageError):
            prepare_bake_shape({"dense": root / "dense.txt"})
