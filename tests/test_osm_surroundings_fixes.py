"""Юнит-тесты исправлений загрузки и кэширования окружающей застройки (OSM) и WGS-84 эвристики."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from shapely.geometry import box

from src.core.cadastre import create_site_from_coordinate_table
from src.geo import osm_surroundings


EMPTY_OSM_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6">
  <node id="1" lat="56.7750" lon="60.5390"/>
</osm>
"""

TWO_BUILDINGS_OSM_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6">
  <!-- Building 1: inside exclude_geom -->
  <node id="1" lat="56.7750" lon="60.5390"/>
  <node id="2" lat="56.7750" lon="60.5394"/>
  <node id="3" lat="56.7753" lon="60.5394"/>
  <node id="4" lat="56.7753" lon="60.5390"/>
  <way id="101">
    <nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="1"/>
    <tag k="building" v="yes"/>
    <tag k="building:levels" v="5"/>
  </way>

  <!-- Building 2: outside exclude_geom -->
  <node id="11" lat="56.7760" lon="60.5400"/>
  <node id="12" lat="56.7760" lon="60.5405"/>
  <node id="13" lat="56.7764" lon="60.5405"/>
  <node id="14" lat="56.7764" lon="60.5400"/>
  <way id="102">
    <nd ref="11"/><nd ref="12"/><nd ref="13"/><nd ref="14"/><nd ref="11"/>
    <tag k="building" v="apartments"/>
    <tag k="building:levels" v="9"/>
  </way>
</osm>
"""


class TestOsmSurroundingsFixes(unittest.TestCase):
    def test_empty_response_is_not_cached(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            mock_post_resp = MagicMock()
            mock_post_resp.raise_for_status.return_value = None
            mock_post_resp.content = EMPTY_OSM_XML

            with patch.object(osm_surroundings, "CACHE_DIR", tmp_path):
                with patch("src.geo.osm_surroundings.requests.post", return_value=mock_post_resp):
                    res = osm_surroundings.get_surrounding_buildings(56.7751, 60.5397, radius_m=220.0, use_cache=True)

            self.assertEqual(res["features"], [])
            self.assertEqual(list(tmp_path.glob("*.geojson")), [])

    def test_exclude_geom_filters_over_cache_without_mutating_cache_file(self):
        exclude_site_1 = box(60.5389, 56.7749, 60.5395, 56.7754)
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            mock_post_resp = MagicMock()
            mock_post_resp.raise_for_status.return_value = None
            mock_post_resp.content = TWO_BUILDINGS_OSM_XML

            with patch.object(osm_surroundings, "CACHE_DIR", tmp_path):
                with patch("src.geo.osm_surroundings.requests.post", return_value=mock_post_resp) as mock_post:
                    res1 = osm_surroundings.get_surrounding_buildings(
                        56.7755, 60.5395, radius_m=220.0, exclude_geom=exclude_site_1, use_cache=True
                    )
                    # Второй вызов без exclude_geom должен прочитать полный кэш с диска без сети
                    res2 = osm_surroundings.get_surrounding_buildings(
                        56.7755, 60.5395, radius_m=220.0, exclude_geom=None, use_cache=True
                    )

            self.assertEqual(mock_post.call_count, 1)
            self.assertEqual([f["properties"]["id"] for f in res1["features"]], ["osm_102"])
            self.assertEqual(sorted(f["properties"]["id"] for f in res2["features"]), ["osm_101", "osm_102"])

            cache_files = list(tmp_path.glob("*.geojson"))
            self.assertEqual(len(cache_files), 1)
            cached_data = json.loads(cache_files[0].read_text(encoding="utf-8"))
            self.assertEqual(len(cached_data["features"]), 2)

    def test_overpass_mirror_fallback_on_first_mirror_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            fail_resp = MagicMock()
            fail_resp.raise_for_status.side_effect = osm_surroundings.requests.HTTPError("502 Bad Gateway")

            ok_resp = MagicMock()
            ok_resp.raise_for_status.return_value = None
            ok_resp.content = TWO_BUILDINGS_OSM_XML

            with patch.object(osm_surroundings, "CACHE_DIR", tmp_path):
                with patch("src.geo.osm_surroundings.requests.post", side_effect=[fail_resp, ok_resp]) as mock_post:
                    res = osm_surroundings.get_surrounding_buildings(56.7755, 60.5395, radius_m=220.0, use_cache=True)

            self.assertEqual(mock_post.call_count, 2)
            self.assertEqual(mock_post.call_args_list[0].args[0], osm_surroundings.OVERPASS_MIRRORS[0])
            self.assertEqual(mock_post.call_args_list[1].args[0], osm_surroundings.OVERPASS_MIRRORS[1])
            self.assertEqual(len(res["features"]), 2)

    def test_coordinate_table_wgs84_lon_lat_ekaterinburg_with_cad_num(self):
        coords_text = (
            "60.5397 56.7751\n"
            "60.5417 56.7751\n"
            "60.5417 56.7761\n"
            "60.5397 56.7761\n"
        )
        site, meta = create_site_from_coordinate_table(
            coords_text,
            cad_num="66:41:0502015:12",
        )
        self.assertEqual(meta["coordinate_system"], "WGS-84")
        self.assertAlmostEqual(site.geo_center[0], 56.7756, places=4)
        self.assertAlmostEqual(site.geo_center[1], 60.5407, places=4)

    def test_coordinate_table_wgs84_lon_lat_ekaterinburg_with_expected_center(self):
        coords_text = (
            "60.5397 56.7751\n"
            "60.5417 56.7751\n"
            "60.5417 56.7761\n"
            "60.5397 56.7761\n"
        )
        site, meta = create_site_from_coordinate_table(
            coords_text,
            expected_center=(56.77, 60.54),
        )
        self.assertEqual(meta["coordinate_system"], "WGS-84")
        self.assertAlmostEqual(site.geo_center[0], 56.7756, places=4)
        self.assertAlmostEqual(site.geo_center[1], 60.5407, places=4)


if __name__ == "__main__":
    unittest.main()
