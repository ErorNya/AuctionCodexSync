"""The window's curves are drawn with smooth edges."""
__import__('_setup')  # this repository and the addon's test helpers on the path
import tkinter as tk
import unittest

import smooth


@unittest.skipUnless(smooth.available(), 'needs Pillow')
class SmoothTests(unittest.TestCase):
    def test_an_edge_has_in_between_shades(self):
        surface = smooth.Surface(0, 0)
        surface.create_oval(2, 2, 22, 22, fill='#000000')
        alpha = surface.render((24, 24)).getchannel('A')
        levels = {value for _, value in alpha.getcolors(1000)}
        self.assertTrue({0, 255} <= levels)
        self.assertGreater(len(levels), 6, 'anti-aliased, not stepped')

    def test_pictures_of_deleted_items_are_let_go(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest('no display')
        root.withdraw()
        try:
            canvas = tk.Canvas(root)
            for _ in range(5):
                canvas.delete('all')
                smooth.draw(canvas, (0, 0, 20, 20), lambda c: c.create_oval(0, 0, 20, 20, fill='#112233'))
            self.assertEqual(len(canvas._pictures), 1)
        finally:
            root.update_idletasks()
            root.destroy()


if __name__ == '__main__':
    unittest.main()
