import io
import os
import re
import unittest
from unittest.mock import patch

import minions_art as art


class ArtTests(unittest.TestCase):
    def test_laptop_stays_unlit_throughout_the_pulse(self):
        checked = 0
        for y in range(29, 42):
            for x in range(21, 52):
                if art.scene_pixel(x, y)[0] == 'laptop':
                    self.assertEqual(art.lit_pixel(x, y, 0), art.lit_pixel(x, y, 1))
                    checked += 1
        self.assertGreater(checked, 300)

    def test_screen_light_reaches_all_three_faces_and_overalls(self):
        for x, y in ((17, 28), (36, 25), (55, 27), (17, 34), (55, 34)):
            dim, _ = art.lit_pixel(x, y, 0)
            bright, _ = art.lit_pixel(x, y, 1)
            self.assertGreater(bright[2], dim[2])
        def blue_change(y):
            return art.lit_pixel(36, y, 1)[0][2] - art.lit_pixel(36, y, 0)[0][2]
        self.assertGreater(blue_change(25), blue_change(7))

    def test_side_mouths_have_yellow_skin_instead_of_denim_around_them(self):
        for cx, mouth_y in ((17, 29), (55, 26)):
            for x, y in ((cx-3, mouth_y+1), (cx+3, mouth_y+1), (cx, mouth_y+2)):
                self.assertEqual(art.scene_pixel(x, y)[0], 'skin')

    def test_reflected_light_has_a_gentle_lime_tint(self):
        rgb, _ = art.lit_pixel(31.8, 14, 1)
        self.assertGreater(rgb[1], rgb[2])
        self.assertLess(abs(rgb[0]-rgb[1]), 20)

    def test_light_is_repeatable_with_gentle_flicker_and_faster_swells(self):
        times = [frame / 24 for frame in range(240)]
        levels = [art.screen_light(t) for t in times]
        self.assertEqual(levels, [art.screen_light(t) for t in times])
        self.assertTrue(all(0 < level <= 1 for level in levels))
        self.assertGreater(art.screen_light(1.4), .8)
        self.assertLess(art.screen_light(2.8), .3)
        self.assertLess(max(abs(b-a) for a, b in zip(levels, levels[1:])), .1)

    def test_title_has_bright_faces_and_deep_shadows(self):
        rgb = [color for row in art.title_cells() for _, fg, bg in row for color in (fg, bg) if color]
        luma = [sum(c*w for c,w in zip(color, (.2126, .7152, .0722))) for color in rgb]
        self.assertGreater(max(luma), 220)
        self.assertLess(min(luma), 40)
        self.assertGreater(max(luma)/min(luma), 6)

    def test_header_fits_common_sizes_without_wrapping(self):
        for width, height in ((80, 24), (100, 44), (60, 20), (40, 12)):
            with self.subTest(size=(width, height)), patch.dict(os.environ, {'TERM': 'xterm', 'COLORTERM': 'truecolor'}, clear=True):
                lines = art.header_art(.5, width, max_rows=height-10)
                plain = [re.sub(r'\x1b\[[0-9;]*m', '', line) for line in lines]
                self.assertLessEqual(len(lines), height-10)
                self.assertTrue(all(len(line) < width for line in plain))

    def test_ascii_and_no_color_fallbacks_preserve_art(self):
        for term in ('xterm', 'dumb'):
            with patch.dict(os.environ, {'TERM': term, 'NO_COLOR': '1'}):
                text = '\n'.join(art.header_art(.5))
                text.encode('ascii')
                self.assertNotIn('\x1b', text)
                self.assertTrue(text.endswith(art.SUBTITLE))
        with patch.object(art.sys, 'stderr', io.TextIOWrapper(io.BytesIO(), encoding='ascii')):
            self.assertFalse(art.extended_characters())

    def test_256_color_fallback_uses_both_foreground_and_background(self):
        with patch.dict(os.environ, {'TERM': 'xterm-256color', 'TERM_PROGRAM': 'Apple_Terminal'}, clear=True):
            text = '\n'.join(art.header_art(.5))
            self.assertIn('\x1b[38;5;', text)
            self.assertIn('\x1b[48;5;', text)
            self.assertNotIn('\x1b[38;2;', text)

    def test_solid_blocks_fill_background_to_avoid_font_line_gaps(self):
        rgb = (62, 70, 82)
        self.assertEqual(art.half_cell(rgb, rgb), ('█', rgb, rgb))

    def test_rgb_color_is_not_reduced_to_palette_steps_without_colorterm(self):
        with patch.dict(os.environ, {'TERM': 'xterm-256color'}, clear=True):
            self.assertEqual(art.color_code((100, 131, 167)), '\x1b[38;2;100;131;167m')
            self.assertEqual(art.color_code((101, 132, 168)), '\x1b[38;2;101;132;168m')

    def test_selector_is_two_rows_with_no_arms_and_aligned_labels(self):
        with patch.dict(os.environ, {'TERM': 'xterm'}, clear=True):
            for selected in (True, False):
                rows = [re.sub(r'\x1b\[[0-9;]*m', '', row) for row in art.selection_icon(selected, extended=True)]
                self.assertEqual(len(rows), 2)
                self.assertTrue(all(len(row) == 5 for row in rows))
                self.assertTrue(rows[1].startswith(' ') and rows[1].endswith(' '))
                if selected:
                    self.assertTrue(rows[0].startswith('▄') and rows[0].endswith('▄'))


if __name__ == '__main__':
    unittest.main()
