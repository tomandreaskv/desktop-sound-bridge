import unittest

try:
    import tkinter  # noqa: F401

    HAS_TK = True
except ImportError:
    HAS_TK = False


@unittest.skipUnless(HAS_TK, "tkinter er ikke tilgjengelig")
class GuiImportTests(unittest.TestCase):
    def test_module_imports_without_starting_gui(self):
        import sonos_gui

        self.assertTrue(callable(sonos_gui.main))
        self.assertIn("{url}", sonos_gui.FIREWALL_HELP)


if __name__ == "__main__":
    unittest.main()
