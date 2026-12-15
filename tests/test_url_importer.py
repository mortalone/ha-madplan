"""Tests for URL recipe extraction (Facebook Reels oEmbed/og:title and JSON-LD)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import types
import unittest

_ROOT = Path(__file__).resolve().parents[1]
_PKG_DIR = _ROOT / "custom_components" / "madplan"
if "custom_components" not in sys.modules:
    pkg_cc = types.ModuleType("custom_components")
    pkg_cc.__path__ = [str(_ROOT / "custom_components")]
    sys.modules["custom_components"] = pkg_cc
if "custom_components.madplan" not in sys.modules:
    pkg_mp = types.ModuleType("custom_components.madplan")
    pkg_mp.__path__ = [str(_PKG_DIR)]
    sys.modules["custom_components.madplan"] = pkg_mp

# Stub aiohttp if not installed in local Windows Python
if "aiohttp" not in sys.modules:
    sys.modules["aiohttp"] = types.ModuleType("aiohttp")

# Stub homeassistant modules if not installed in local Windows Python
if "homeassistant" not in sys.modules:
    ha = types.ModuleType("homeassistant")
    ha.__path__ = []
    ha_core = types.ModuleType("homeassistant.core")
    ha_core.HomeAssistant = object  # type: ignore[attr-defined]
    ha_util = types.ModuleType("homeassistant.util")
    ha_util.__path__ = []
    ha_dt = types.ModuleType("homeassistant.util.dt")
    ha_helpers = types.ModuleType("homeassistant.helpers")
    ha_helpers.__path__ = []
    ha_storage = types.ModuleType("homeassistant.helpers.storage")
    ha_storage.Store = object  # type: ignore[attr-defined]
    sys.modules["homeassistant"] = ha
    sys.modules["homeassistant.core"] = ha_core
    sys.modules["homeassistant.util"] = ha_util
    sys.modules["homeassistant.util.dt"] = ha_dt
    sys.modules["homeassistant.helpers"] = ha_helpers
    sys.modules["homeassistant.helpers.storage"] = ha_storage

_SPEC = importlib.util.spec_from_file_location(
    "custom_components.madplan.url_importer",
    _PKG_DIR / "url_importer.py",
)
assert _SPEC and _SPEC.loader
url_importer = importlib.util.module_from_spec(_SPEC)
sys.modules["custom_components.madplan.url_importer"] = url_importer
_SPEC.loader.exec_module(url_importer)


class TestUrlImporter(unittest.TestCase):
    """Verify Facebook Reel oEmbed/og:title and JSON-LD recipe extraction."""

    def test_facebook_reel_oembed_extracts_full_recipe(self) -> None:
        html_doc = '''
        <html><head>
        <link rel="alternate" type="application/json+oembed" title="One-Pot Garlic Butter Chicken and Rice

Ingredients
1.5 lbs (680 g) boneless, skinless chicken thighs
1 1/2 cups uncooked long-grain white rice

Instructions
Season and Sear Chicken (7 min):
Heat olive oil and sear chicken. | Even recipes" href="https://graph.facebook.com/v27.0/oembed_video" />
        <meta property="og:description" content="One-Pot Garlic Butter Chicken and Rice..." />
        </head></html>
        '''
        res = url_importer.extract_recipe_text_from_html(html_doc, "https://www.facebook.com/reel/1952404912794889")
        self.assertEqual(res["source_type"], "social_meta")
        self.assertIn("One-Pot Garlic Butter Chicken and Rice", res["title"])
        self.assertIn("680 g", res["extracted_text"])
        self.assertIn("Instructions", res["extracted_text"])

    def test_json_ld_recipe_extraction(self) -> None:
        html_doc = '''
        <html><head>
        <script type="application/ld+json">
        {"@context":"https://schema.org","@type":"Recipe","name":"Cremet Kyllingepasta",
         "recipeYield":"4 personer","recipeIngredient":["400 g kylling","300 g pasta"],
         "recipeInstructions":[{"@type":"HowToStep","text":"Steg kyllingen."}]}
        </script>
        </head></html>
        '''
        res = url_importer.extract_recipe_text_from_html(html_doc, "https://example.dk/opskrift")
        self.assertEqual(res["source_type"], "json_ld")
        self.assertEqual(res["title"], "Cremet Kyllingepasta")
        self.assertIn("400 g kylling", res["extracted_text"])
        self.assertIn("Steg kyllingen.", res["extracted_text"])

    def test_find_external_recipe_urls_ignores_social(self) -> None:
        text = (
            "See video at https://www.facebook.com/reel/123 and "
            "full recipe here: https://myfoodblog.dk/cremet-pasta/!"
        )
        urls = url_importer.find_external_recipe_urls(text)
        self.assertEqual(urls, ["https://myfoodblog.dk/cremet-pasta/"])


if __name__ == "__main__":
    unittest.main()
