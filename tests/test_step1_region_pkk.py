import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


PKK_ERROR_MSG = (
    "Контур участка не найден в ПКК. "
    "Проверьте кадастровый номер или введите координаты с указанием МСК."
)


class TestStep1RegionPkk(unittest.TestCase):
    def test_sanpin_zone_by_region_and_spb_exception(self):
        from src.core.insolation import resolve_sanpin_insolation_zone
        from dashboard_prototype.generator_service import preview_site

        # Krasnodar (45.03) -> South (1.5 h)
        self.assertEqual(
            resolve_sanpin_insolation_zone(45.03, region_name="Краснодарский край"),
            ("south", 1.5, "Южная зона (≥ 1.5 ч)"),
        )
        # Moscow (55.75) -> Central (2.0 h)
        self.assertEqual(
            resolve_sanpin_insolation_zone(55.75, region_name="г. Москва"),
            ("central", 2.0, "Центральная зона (≥ 2.0 ч)"),
        )
        # Saint Petersburg (59.93 / MSK-78) -> Central (2.0 h) exception despite lat >= 58
        self.assertEqual(
            resolve_sanpin_insolation_zone(59.93, region_name="г. Санкт-Петербург", msk_zone="MSK-78"),
            ("central", 2.0, "Центральная зона (≥ 2.0 ч)"),
        )
        self.assertEqual(
            resolve_sanpin_insolation_zone(59.93, region_name="", msk_zone="МСК-78"),
            ("central", 2.0, "Центральная зона (≥ 2.0 ч)"),
        )
        # Tobolsk / Surgut (58.2) -> North (2.5 h)
        self.assertEqual(
            resolve_sanpin_insolation_zone(58.2, region_name="Тюменская область, Тобольск"),
            ("north", 2.5, "Северная зона (≥ 2.5 ч)"),
        )
        self.assertEqual(
            resolve_sanpin_insolation_zone(61.25, region_name="ХМАО, Сургут"),
            ("north", 2.5, "Северная зона (≥ 2.5 ч)"),
        )

        # Verify preview_site returns insolation_zone metadata
        res_north = preview_site({
            "site_mode": "concept",
            "concept_width": 200,
            "concept_depth": 150,
            "override_lat": 58.2,
            "override_lon": 68.25,
        })
        self.assertEqual(
            res_north.get("insolation_zone"),
            {"zone_name": "north", "norm_hours": 2.5, "label": "Северная зона (≥ 2.5 ч)"},
        )

    def test_pkk_failure_returns_error_without_synthetic_polygon(self):
        from src.core.cadastre import get_cadastral_parcel, _PARCEL_CACHE
        from dashboard_prototype.generator_service import (
            lookup_pkk_parcel,
            preview_site,
            run_pipeline,
        )

        _PARCEL_CACHE.clear()
        cad_num = "23:43:0101001:9999"

        with (
            patch("src.core.cadastre.fetch_pkk_parcel_data", return_value=None),
            patch("dashboard_prototype.generator_service.fetch_pkk_parcel_data", return_value=None),
        ):
            parcel = get_cadastral_parcel(cad_num, allow_synthetic_fallback=False)
            self.assertIsNone(parcel)

            res_lookup = lookup_pkk_parcel(cad_num)
            self.assertFalse(res_lookup.get("success"))
            self.assertEqual(res_lookup.get("error"), PKK_ERROR_MSG)

            res_preview = preview_site({"site_mode": "cadastre", "cad_query": cad_num})
            self.assertFalse(res_preview.get("success"))
            self.assertEqual(res_preview.get("error"), PKK_ERROR_MSG)

            res_pipeline = run_pipeline({"site_mode": "cadastre", "cad_query": cad_num})
            self.assertFalse(res_pipeline.get("success"))
            self.assertEqual(res_pipeline.get("error"), PKK_ERROR_MSG)

    def test_zouit_disabled_and_fixed_setbacks(self):
        from dashboard_prototype.generator_service import preview_site, run_pipeline

        params = {
            "site_mode": "concept",
            "concept_width": 200,
            "concept_depth": 150,
            "override_lat": 55.75,
            "override_lon": 37.61,
            "boundary_setback": 15.0,
            "red_line_setback": 20.0,
            "use_zouit": True,
            "zouit_list": [
                {
                    "name": "ЛЭП",
                    "enabled": True,
                    "coordinates": [[10, 10], [100, 10], [100, 50], [10, 50]],
                }
            ],
            "zouit_zones": [
                {
                    "name": "Газопровод",
                    "enabled": True,
                    "coordinates": [[20, 20], [80, 20], [80, 60], [20, 60]],
                }
            ],
        }

        res_preview = preview_site(params)
        self.assertEqual(res_preview.get("zouit_paths"), [])
        self.assertEqual(res_preview.get("zouit_info"), [])
        # Fixed 6.0m boundary setback on 200x150 -> (200 - 12) * (150 - 12) = 188 * 138 = 25944.0
        self.assertAlmostEqual(res_preview.get("buildable_area_sqm", 0.0), 25944.0, places=1)

        res_pipe = run_pipeline({**params, "target_floors": 9, "insolation": {"include_surroundings": False}})
        self.assertEqual(res_pipe.get("zouit_paths"), [])
        self.assertEqual(res_pipe.get("zouit_info"), [])
        self.assertAlmostEqual(res_pipe.get("buildable_area_sqm", 0.0), 25944.0, places=1)
        self.assertIn("insolation_zone", res_pipe)
        self.assertEqual(res_pipe["insolation_zone"]["norm_hours"], 2.0)

    def test_wgs84_lat_lon_krasnodar_auto_detects_south_zone(self):
        from src.core.cadastre import create_site_from_coordinate_table
        from dashboard_prototype.generator_service import preview_site

        coords_text = (
            "45.0300, 38.9700\n"
            "45.0300, 38.9725\n"
            "45.0315, 38.9725\n"
            "45.0315, 38.9700\n"
        )
        site, meta = create_site_from_coordinate_table(coords_text, msk_zone="")
        self.assertEqual(meta["coordinate_system"], "WGS-84")
        self.assertAlmostEqual(site.geo_center[0], 45.03075, places=4)
        self.assertAlmostEqual(site.geo_center[1], 38.97125, places=4)
        self.assertGreater(site.area, 25000.0)

        res_preview = preview_site({
            "site_mode": "coords",
            "gpzu_coordinates": coords_text,
            "msk_zone": "",
            "crs": "WGS-84",
        })
        self.assertNotIn("error", res_preview)
        self.assertEqual(
            res_preview.get("insolation_zone"),
            {"zone_name": "south", "norm_hours": 1.5, "label": "Южная зона (≥ 1.5 ч)"},
        )

    def test_run_pipeline_high_rise_h_max_150_and_building_gap(self):
        from dashboard_prototype.generator_service import run_pipeline

        res = run_pipeline({
            "site_mode": "concept",
            "concept_width": 220,
            "concept_depth": 160,
            "override_lat": 55.75,
            "override_lon": 37.61,
            "target_floors": 30,
            "max_building_height_m": 150.0,
            "building_gap": 20.0,
            "insolation": {"include_surroundings": False},
        })
        self.assertNotIn("error", res)
        self.assertTrue(len(res.get("variants", [])) >= 1)


if __name__ == "__main__":
    unittest.main()
