"""Тесты парсинга OSM (<way> + <relation multipolygon>), Overpass fallback и защиты кэша."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.geo import osm_surroundings


SAMPLE_OSM_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6">
  <!-- Way building (4 nodes, >= 35 sqm) -->
  <node id="1" lat="59.9000" lon="30.3000"/>
  <node id="2" lat="59.9000" lon="30.3004"/>
  <node id="3" lat="59.9003" lon="30.3004"/>
  <node id="4" lat="59.9003" lon="30.3000"/>

  <way id="101">
    <nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="1"/>
    <tag k="building" v="yes"/>
    <tag k="building:levels" v="4"/>
  </way>

  <!-- Multipolygon relation building (split outer ways) -->
  <node id="11" lat="59.9010" lon="30.3010"/>
  <node id="12" lat="59.9010" lon="30.3016"/>
  <node id="13" lat="59.9014" lon="30.3016"/>
  <node id="14" lat="59.9014" lon="30.3010"/>

  <way id="201">
    <nd ref="11"/><nd ref="12"/><nd ref="13"/>
  </way>
  <way id="202">
    <nd ref="13"/><nd ref="14"/><nd ref="11"/>
  </way>

  <relation id="301">
    <member type="way" ref="201" role="outer"/>
    <member type="way" ref="202" role="outer"/>
    <tag k="type" v="multipolygon"/>
    <tag k="building" v="apartments"/>
    <tag k="height" v="27.5"/>
  </relation>
</osm>
"""


class TestOsmSurroundings(unittest.TestCase):
    def test_parse_way_and_multipolygon_relation(self):
        features = osm_surroundings._parse_osm_xml(SAMPLE_OSM_XML, center_lat=59.9005)
        self.assertEqual(len(features), 2)

        by_id = {f["properties"]["id"]: f for f in features}
        self.assertIn("osm_101", by_id)
        self.assertIn("osm_rel_301", by_id)

        way_feat = by_id["osm_101"]
        self.assertEqual(way_feat["geometry"]["type"], "Polygon")
        self.assertEqual(way_feat["properties"]["levels"], 4)
        self.assertEqual(way_feat["properties"]["height"], 12.0)

        rel_feat = by_id["osm_rel_301"]
        self.assertEqual(rel_feat["geometry"]["type"], "Polygon")
        self.assertEqual(rel_feat["properties"]["building_type"], "apartments")
        self.assertEqual(rel_feat["properties"]["height"], 27.5)
        self.assertEqual(rel_feat["properties"]["levels"], 9)

    def test_failed_network_fetch_does_not_write_empty_cache(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with patch.object(osm_surroundings, "CACHE_DIR", tmp_path):
                with patch("src.geo.osm_surroundings.requests.get", side_effect=OSError("network down")):
                    with patch("src.geo.osm_surroundings.requests.post", side_effect=OSError("overpass down")):
                        res = osm_surroundings.get_surrounding_buildings(59.9005, 30.3005, radius_m=220.0, use_cache=True)

            self.assertEqual(res["features"], [])
            self.assertEqual(list(tmp_path.glob("*.geojson")), [])

    def test_overpass_fallback_on_osm_http_400(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            mock_get_resp = MagicMock()
            mock_get_resp.raise_for_status.side_effect = osm_surroundings.requests.HTTPError("400 Client Error")

            mock_post_resp = MagicMock()
            mock_post_resp.raise_for_status.return_value = None
            mock_post_resp.content = SAMPLE_OSM_XML

            with patch.object(osm_surroundings, "CACHE_DIR", tmp_path):
                with patch("src.geo.osm_surroundings.requests.get", return_value=mock_get_resp):
                    with patch("src.geo.osm_surroundings.requests.post", return_value=mock_post_resp) as mock_post:
                        res = osm_surroundings.get_surrounding_buildings(59.9005, 30.3005, radius_m=220.0, use_cache=True)

            self.assertTrue(mock_post.called)
            self.assertEqual(len(res["features"]), 2)
            self.assertEqual(len(list(tmp_path.glob("*.geojson"))), 1)

    def test_get_surrounding_roads_parses_primary_highway_linestring(self):
        roads_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6">
  <node id="1" lat="59.9000" lon="30.3000"/>
  <node id="2" lat="59.9010" lon="30.3020"/>
  <node id="3" lat="59.9020" lon="30.3040"/>
  <way id="501">
    <nd ref="1"/><nd ref="2"/><nd ref="3"/>
    <tag k="highway" v="primary"/>
    <tag k="name" v="Main Avenue"/>
  </way>
</osm>
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            mock_post_resp = MagicMock()
            mock_post_resp.raise_for_status.return_value = None
            mock_post_resp.content = roads_xml

            with patch.object(osm_surroundings, "CACHE_DIR", tmp_path):
                with patch("src.geo.osm_surroundings.requests.post", return_value=mock_post_resp):
                    res = osm_surroundings.get_surrounding_roads(59.9005, 30.3005, radius_m=300.0, use_cache=True)

            self.assertEqual(res["type"], "FeatureCollection")
            self.assertEqual(len(res["features"]), 1)
            feat = res["features"][0]
            self.assertEqual(feat["geometry"]["type"], "LineString")
            self.assertEqual(len(feat["geometry"]["coordinates"]), 3)
            self.assertEqual(feat["properties"]["highway"], "primary")
            self.assertEqual(feat["properties"]["name"], "Main Avenue")
            self.assertEqual(len(list(tmp_path.glob("osm_roads_*.geojson"))), 1)


if __name__ == "__main__":
    unittest.main()
