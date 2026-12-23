import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ConfigureTemplateTests(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "templates" / "configure.html").read_text(encoding="utf-8")

    def test_new_provider_cards_and_inputs_exist(self):
        for provider in ("providerV3x", "providerPepetorrent"):
            self.assertEqual(self.html.count(f'id="{provider}"'), 1, provider)
            self.assertIn(f"'{provider}'", self.html)

        for input_id in ("v3xApikey", "pepetorrentApikey", "tr4kerApikey"):
            self.assertEqual(self.html.count(f'id="{input_id}"'), 1, input_id)

    def test_sortable_list_has_new_sources(self):
        for source in ("v3x", "pepetorrent"):
            self.assertEqual(
                self.html.count(f'data-id="{source}"'),
                1,
                source,
            )

    def test_prefill_restore_and_payload_wiring(self):
        self.assertIn("prefillConfig.v3x_apikey || ''", self.html)
        self.assertIn("prefillConfig.pepetorrent_apikey || ''", self.html)
        self.assertIn("const v3xApikey = document.getElementById('v3xApikey').value.trim();", self.html)
        self.assertIn("const pepetorrentApikey = document.getElementById('pepetorrentApikey').value.trim();", self.html)
        self.assertEqual(self.html.count("v3x_apikey"), 2)  # prefill + payload
        self.assertEqual(self.html.count("pepetorrent_apikey"), 2)

    def test_payload_includes_new_keys_without_wildcard(self):
        payload = re.search(r"const config = \{(.*?)\n\s*max_size:", self.html, re.S)
        self.assertIsNotNone(payload)
        block = payload.group(1)
        self.assertNotIn(": ***", block)
        for expected in (
            "c411_apikey: c411Apikey,",
            "tr4ker_apikey: tr4kerApikey,",
            "v3x_apikey: v3xApikey,",
            "pepetorrent_apikey: pepetorrentApikey,",
        ):
            self.assertIn(expected, block)


if __name__ == "__main__":
    unittest.main()
