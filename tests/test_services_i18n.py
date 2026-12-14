"""Tests for Storage Manager service localization and translation parity.

These tests use only the standard library so they can run without a Home
Assistant installation. They load ``strings_services.py`` directly (the
package ``__init__`` imports Home Assistant).
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "storage_manager"


def _load_strings_services():
    path = COMPONENT / "strings_services.py"
    spec = importlib.util.spec_from_file_location("strings_services", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ss = _load_strings_services()


class LanguageSelectionTest(unittest.TestCase):
    def test_spanish_variants(self):
        self.assertEqual(ss.normalize_language("es"), "es")
        self.assertEqual(ss.normalize_language("es-ES"), "es")
        self.assertEqual(ss.normalize_language("ES"), "es")

    def test_fallback_to_english(self):
        for lang in ("en", "en-GB", "fr", "", None):
            self.assertEqual(ss.normalize_language(lang), "en")

    def test_language_for_hass(self):
        class Config:
            def __init__(self, language):
                self.language = language

        class Hass:
            def __init__(self, language):
                self.config = Config(language)

        self.assertEqual(ss.language_for(Hass("es-ES")), "es")
        self.assertEqual(ss.language_for(Hass("en")), "en")
        self.assertEqual(ss.language_for(Hass(None)), "en")
        self.assertEqual(ss.language_for(object()), "en")


class MessageTableTest(unittest.TestCase):
    def test_language_parity(self):
        self.assertEqual(set(ss.MESSAGES["en"]), set(ss.MESSAGES["es"]))

    def test_item_phrase_units(self):
        self.assertEqual(
            ss.item_phrase("es", 3, "ud", "pilas recargables"),
            "3 pilas recargables",
        )
        self.assertEqual(
            ss.item_phrase("en", 3, "ud", "rechargeable batteries"),
            "3 rechargeable batteries",
        )
        self.assertEqual(
            ss.item_phrase("es", 15, "m", "cable de red"),
            "15 m de cable de red",
        )
        self.assertEqual(
            ss.item_phrase("en", 15, "m", "network cable"),
            "15 m of network cable",
        )

    def test_quick_add_speech(self):
        es = ss.service_text(
            "es",
            "speech_quick_add",
            phrase=ss.item_phrase("es", 3, "ud", "pilas recargables"),
            box_code="CAJ-003",
        )
        en = ss.service_text(
            "en-GB",
            "speech_quick_add",
            phrase=ss.item_phrase("en", 3, "ud", "rechargeable batteries"),
            box_code="CAJ-003",
        )
        self.assertEqual(es, "He añadido 3 pilas recargables a la caja CAJ-003.")
        self.assertEqual(
            en,
            "Added 3 rechargeable batteries to box CAJ-003.",
        )
        self.assertTrue(
            ss.service_text("es", "speech_quick_add_created", name="x").startswith(
                " He creado"
            )
        )
        self.assertTrue(
            ss.service_text("en", "speech_quick_add_created", name="x").startswith(
                " I created"
            )
        )

    def test_find_item_speech_all_cases(self):
        results = [
            {
                "name": "pilas recargables",
                "unit": "ud",
                "total_quantity": 0,
                "boxes": [],
            }
        ]
        self.assertEqual(
            ss.service_text("es", "speech_find_none", query="pilas"),
            "No encuentro ningún artículo parecido a 'pilas'.",
        )
        self.assertEqual(
            ss.service_text("en", "speech_find_none", query="batteries"),
            "I can't find any item similar to 'batteries'.",
        )
        self.assertIn(
            "no está en ninguna caja",
            ss.service_text("es", "speech_find_registered", name="pilas"),
        )
        self.assertIn(
            "not in any box",
            ss.service_text("en", "speech_find_registered", name="pilas"),
        )
        self.assertEqual(
            ss.service_text(
                "es",
                "speech_find_one_box",
                phrase=ss.item_phrase("es", 5, "ud", "pilas"),
                code="CAJ-001",
            ),
            "Tienes 5 pilas en la caja CAJ-001.",
        )
        self.assertEqual(
            ss.service_text(
                "en",
                "speech_find_one_box",
                phrase=ss.item_phrase("en", 5, "ud", "batteries"),
                code="CAJ-001",
            ),
            "You have 5 batteries in box CAJ-001.",
        )
        part = ss.service_text(
            "en",
            "speech_find_many_parts",
            phrase=ss.item_phrase("en", 2, "ud", "batteries"),
            code="CAJ-001",
        )
        many = ss.service_text(
            "en",
            "speech_find_many_boxes",
            phrase=ss.item_phrase("en", 5, "ud", "batteries"),
            parts=part,
        )
        self.assertEqual(
            many, "You have 5 batteries distributed: 2 batteries in CAJ-001."
        )

    def test_missing_language_or_key_falls_back_to_english(self):
        self.assertEqual(
            ss.service_text("fr", "not_configured"),
            "Storage Manager is not configured",
        )
        self.assertEqual(
            ss.service_text("fr", "box_read_failed", status=500),
            "Could not read the box: HTTP 500",
        )

    def test_all_keys_used_in_services_exist(self):
        source = (COMPONENT / "services.py").read_text(encoding="utf-8")
        keys = set(re.findall(r'service_text\(\s*lang,\s*"([a-z0-9_]+)"', source))
        self.assertTrue(keys)
        for key in keys:
            self.assertIn(key, ss.MESSAGES["en"], key)
            self.assertIn(key, ss.MESSAGES["es"], key)


class TranslationsTest(unittest.TestCase):
    def _load(self, path):
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)

    def test_strings_matches_english(self):
        strings = self._load(COMPONENT / "strings.json")
        english = self._load(COMPONENT / "translations" / "en.json")
        self.assertEqual(strings, english)

    def test_spanish_has_same_structure(self):
        english = self._load(COMPONENT / "translations" / "en.json")
        spanish = self._load(COMPONENT / "translations" / "es.json")

        def keys(node, prefix=""):
            if isinstance(node, dict):
                out = set()
                for key, value in node.items():
                    out.add(f"{prefix}.{key}")
                    out |= keys(value, f"{prefix}.{key}")
                return out
            return set()

        self.assertEqual(keys(english), keys(spanish))


if __name__ == "__main__":
    unittest.main()
