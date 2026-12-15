import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch


def _run_street_front_pipeline():
    from dashboard_prototype.generator_service import run_pipeline

    with patch(
        "src.geo.osm_surroundings.get_surrounding_buildings",
        return_value={"type": "FeatureCollection", "features": []},
    ):
        return run_pipeline(
            {
                "site_mode": "concept",
                "concept_width": 200,
                "concept_depth": 180,
                "override_lat": 55.75,
                "override_lon": 37.62,
                "typology": "STREET_FRONT",
                "max_building_height_m": 45.0,
                "target_floors": 14,
                "max_bcr": 0.35,
                "only_ground_parking": True,
                "block_seed": 42,
                "min_block_area": 2500.0,
                "insolation_include_surroundings": False,
            }
        )


class TestMvpExports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pipeline_result = _run_street_front_pipeline()

    def test_export_3d_html_returns_valid_html(self):
        from dashboard_prototype.generator_service import (
            _LAST_STATE,
            export_file_3d_html,
        )
        from src.export.html_3d_export import export_3d_html

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "test_3d.html"
            saved_path = export_file_3d_html(out_path)
            self.assertTrue(saved_path.exists())
            html = saved_path.read_text(encoding="utf-8")

            self.assertGreater(len(html), 1000)
            self.assertIn("maplibregl", html)
            self.assertIn("fill-extrusion", html)
            self.assertIn("insolation_summary", html)
            self.assertIn("tile.openstreetmap.de", html)
            self.assertNotIn("basemaps.cartocdn.com", html)
            self.assertNotIn("tile.openstreetmap.org", html)
            self.assertIn("ТЭП застройки", html)
            self.assertIn("tep-sidebar", html)
            self.assertIn("initBasemapKey = 'osm'", html)

            # Direct call to export_3d_html with insolation_report
            direct_path = Path(tmpdir) / "direct_3d.html"
            export_3d_html(
                site=_LAST_STATE["site"],
                buildings=_LAST_STATE["buildings"],
                tep=_LAST_STATE["tep"],
                filepath=direct_path,
                insolation_report=_LAST_STATE.get("insolation_report"),
            )
            direct_html = direct_path.read_text(encoding="utf-8")
            self.assertIn("maplibregl", direct_html)
            self.assertIn("buildings", direct_html)
            self.assertIn("tile.openstreetmap.de", direct_html)
            self.assertNotIn("basemaps.cartocdn.com", direct_html)
            self.assertNotIn("tile.openstreetmap.org", direct_html)
            self.assertIn("ТЭП застройки", direct_html)
            self.assertIn("initBasemapKey = 'osm'", direct_html)

    def test_export_txt_report_returns_tep_summary(self):
        from dashboard_prototype.generator_service import (
            _LAST_STATE,
            export_file_report,
            get_config,
        )
        from src.export.report import generate_report

        site = _LAST_STATE["site"]
        buildings = _LAST_STATE["buildings"]
        tep = _LAST_STATE["tep"]
        config = _LAST_STATE["config"] or get_config()
        insol = _LAST_STATE.get("insolation_report")

        # Direct call with balance=None
        report_txt = generate_report(
            site=site,
            buildings=buildings,
            tep=tep,
            config=config,
            balance=None,
            insolation_report=insol,
        )
        self.assertIsInstance(report_txt, str)
        self.assertGreater(len(report_txt), 200)
        self.assertIn("Площадь участка", report_txt)
        self.assertIn("Общая площадь (GFA)", report_txt)
        self.assertIn("Средняя этажность", report_txt)
        self.assertIn("Квартиры всего", report_txt)
        self.assertIn("КВАРТИРОГРАФИЯ ПО ЗДАНИЯМ", report_txt)
        self.assertIn("ИНСОЛЯЦИЯ", report_txt)

        # Service helper call
        service_txt = export_file_report()
        self.assertIn("Площадь участка", service_txt)
        self.assertIn("Общая площадь (GFA)", service_txt)

    def test_export_endpoints_in_handler(self):
        from dashboard_studio.server import StudioHandler

        server = ThreadingHTTPServer(("127.0.0.1", 0), StudioHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{port}"

            # 1. 3D HTML export endpoints
            for ep in ("/api/export/3d-html", "/api/export/3d"):
                with urllib.request.urlopen(f"{base}{ep}", timeout=10) as resp:
                    self.assertEqual(resp.status, 200)
                    ctype = resp.headers.get("Content-Type", "")
                    self.assertIn("text/html", ctype)
                    body = resp.read().decode("utf-8")
                    self.assertIn("maplibregl", body)

            # 2. TXT TEP report endpoint
            with urllib.request.urlopen(f"{base}/api/export/report", timeout=10) as resp:
                self.assertEqual(resp.status, 200)
                ctype = resp.headers.get("Content-Type", "")
                self.assertIn("text/plain", ctype)
                body = resp.read().decode("utf-8")
                self.assertIn("ТЕХНИКО-ЭКОНОМИЧЕСКИЕ ПОКАЗАТЕЛИ", body)
                self.assertIn("ИНСОЛЯЦИЯ", body)

            # 3. DXF and GeoJSON must be disabled (404)
            for disabled_ep in ("/api/export/dxf", "/api/export/geojson"):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{base}{disabled_ep}", timeout=5)
                self.assertEqual(ctx.exception.code, 404)
        finally:
            server.shutdown()
            server.server_close()

    def test_3d_section_joint_and_bim_markers(self):
        from shapely.geometry import Polygon, shape
        from dashboard_prototype.generator_service import get_library
        from src.models.building import Building, PlacedSection
        from src.models.site import Site
        from src.visualization.viewer_3d import build_3d_geojson_data, generate_3d_viewer_html

        lib = get_library()
        sh1 = lib.get_by_id("end_sh1_9")
        sh2 = lib.get_by_id("end_sh2_8")
        m8 = lib.get_by_id("mid_m8_9")
        self.assertIsNotNone(sh1)
        self.assertIsNotNone(sh2)
        self.assertIsNotNone(m8)
        self.assertTrue(sh1.has_bim_model)
        self.assertFalse(sh2.has_bim_model)
        self.assertFalse(m8.has_bim_model)

        # Размещаем Ш1, Ш2 и М8 вплотную друг к другу на одной этажности (9 эт.)
        x0 = 0.0
        sec_sh1 = PlacedSection(section_type=sh1, x=x0 + sh1.width / 2, y=0.0, floors=9, angle=0.0)
        x1 = x0 + sh1.width
        sec_sh2 = PlacedSection(section_type=sh2, x=x1 + sh2.width / 2, y=0.0, floors=9, angle=0.0)
        x2 = x1 + sh2.width
        sec_m8 = PlacedSection(section_type=m8, x=x2 + m8.width / 2, y=0.0, floors=9, angle=0.0)

        building = Building(sections=[sec_sh1, sec_sh2, sec_m8], typology="LINEAR")
        site = Site(boundary=Polygon([(-20, -30), (100, -30), (100, 30), (-20, 30)]), geo_center=(55.75, 37.62))

        data = build_3d_geojson_data(site, [building], include_surroundings=False)
        b_feats = data["buildings"]["features"]
        m_feats = data["bim_markers"]["features"]

        self.assertEqual(len(b_feats), 3)
        self.assertEqual(len(m_feats), 1)

        # Проверяем признаки has_bim и неизменность расчётной площади пятна
        self.assertTrue(b_feats[0]["properties"]["has_bim"])
        self.assertFalse(b_feats[1]["properties"]["has_bim"])
        self.assertFalse(b_feats[2]["properties"]["has_bim"])
        self.assertAlmostEqual(b_feats[1]["properties"]["footprint_area"], round(sec_sh2.footprint.area, 1), places=1)
        self.assertAlmostEqual(b_feats[2]["properties"]["footprint_area"], round(sec_m8.footprint.area, 1), places=1)

        # Проверяем, что визуальные 3D-полигоны Ш2 и М8 не сливаются (между ними есть зазор)
        poly_sh2 = shape(b_feats[1]["geometry"])
        poly_m8 = shape(b_feats[2]["geometry"])
        self.assertFalse(poly_sh2.intersects(poly_m8))

        # Проверяем маркер BIM на крыше Ш1
        self.assertEqual(m_feats[0]["properties"]["section_code"], "Ш1")
        self.assertAlmostEqual(m_feats[0]["properties"]["min_height"], round(sec_sh1.height, 2), places=2)
        self.assertGreater(m_feats[0]["properties"]["marker_height"], m_feats[0]["properties"]["min_height"])

        html = generate_3d_viewer_html(site, [building], standalone=True)
        self.assertIn("buildings-bim-markers", html)
        self.assertIn("BIM-модель (IFC)", html)
        self.assertIn("Шов между секциями", html)
        self.assertIn("BIM-модель:", html)


if __name__ == "__main__":
    unittest.main()
