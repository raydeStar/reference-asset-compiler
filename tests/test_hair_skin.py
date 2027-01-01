"""Skin painted on the hair's surface gets the face's finish; hair of any colour keeps its own."""
import unittest

import numpy as np

from reference_asset_compiler import hair_skin

SKIN = {"albedo": 0.92, "saturation": 0.82}
HAIR = {"albedo": 0.65}
TAN = (0.66, 0.39, 0.24)


def sheet(colour):
    return np.tile(np.array(colour, np.float32), (40, 40, 1))


class HairSkinTest(unittest.TestCase):
    def setUp(self):
        self.skin = hair_skin.typical(sheet(TAN))

    def test_temple_comes_out_as_the_face_does(self):
        hair = sheet((0.15, 0.12, 0.10))
        hair[:4] = TAN
        fixed, share = hair_skin.match_skin(hair, self.skin, SKIN, HAIR)
        self.assertAlmostEqual(share, 0.1, places=3)
        np.testing.assert_array_equal(fixed[4:], hair[4:])
        lit = hair_skin.to_linear(fixed[0, 0]) * HAIR["albedo"]
        face = hair_skin.to_linear(np.array(TAN))
        grey = face @ hair_skin.LUMA
        np.testing.assert_allclose(lit, (grey + (face - grey) * SKIN["saturation"]) * SKIN["albedo"], atol=2e-3)

    def test_all_hair_is_left_alone(self):
        for name, colour in {"black": (0.05, 0.05, 0.06), "brown": (0.25, 0.16, 0.10), "red": (0.55, 0.20, 0.06),
                             "blond": (0.80, 0.65, 0.38), "white": (0.9, 0.9, 0.9)}.items():
            shades = sheet(colour) * np.linspace(0.6, 1.25, 40, dtype=np.float32)[:, None, None]
            fixed, share = hair_skin.match_skin(np.clip(shades, 0, 1), self.skin, SKIN, HAIR)
            self.assertEqual(share, 0.0, name)
            np.testing.assert_array_equal(fixed, np.clip(shades, 0, 1))


if __name__ == "__main__":
    unittest.main()
