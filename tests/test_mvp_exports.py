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


if __name__ == "__main__":
    unittest.main()
