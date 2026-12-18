"""Opt-in UI smoke test. Run with the ui extra and no running server."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class StreamlitSmokeTests(unittest.TestCase):
    def test_index_search_and_restrict_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "project"
            root.mkdir()
            (root / "main.py").write_text(
                "def discount(total):\n    return total - 5\n"
            )
            settings = {
                "HOME": str(base),
                "FIRELENS_ALLOWED_ROOTS": str(root),
                "FIRELENS_DATA_DIR": str(base / "data"),
                "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false",
            }
            with patch.dict(os.environ, settings):
                from streamlit.testing.v1 import AppTest

                app = (
                    Path(__file__).resolve().parents[1] / "app/client/streamlit_app.py"
                )
                test = AppTest.from_file(str(app), default_timeout=30).run()
                refresh = next(b for b in test.button if b.label == "Refresh index")
                refresh.click().run()
                self.assertFalse(test.exception)
                self.assertTrue(test.success)
                query = next(
                    field
                    for field in test.text_input
                    if field.label == "Symbol or text"
                )
                query.set_value("discount").run()
                self.assertFalse(test.error)
                self.assertEqual(test.subheader[0].value, "main.py:1")
                self.assertIn("def discount(", test.code[0].value)
                field = next(
                    field for field in test.text_input if field.label == "Path"
                )
                field.set_value(str(base)).run()
                self.assertFalse(test.exception)
                self.assertTrue(test.error)
                self.assertFalse(test.code)


if __name__ == "__main__":
    unittest.main()
