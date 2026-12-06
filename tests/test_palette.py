import unittest

from pixelpulse.palette import band_for_bpm


class PaletteTests(unittest.TestCase):
    def test_every_boundary_is_covered_without_the_legacy_gaps(self):
        for bpm, expected in ((1,"Blue"),(74,"Blue"),(75,"Yellow"),(89,"Yellow"),
                              (90,"Red"),(91,"Red"),(118,"Red"),
                              (119,"Red"),(129,"Red"),(130,"Purple"),(255,"Purple")):
            with self.subTest(bpm=bpm):
                self.assertEqual(band_for_bpm(bpm)["name"], expected)

    def test_restored_palette_reuses_the_original_texture_hue_shifts(self):
        self.assertEqual([band_for_bpm(bpm)["hue"] for bpm in (60,80,100,140)],
                         [0.0,-0.3,-0.5,0.2])
