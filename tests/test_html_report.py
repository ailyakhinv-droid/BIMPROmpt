import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch


def _run_test_pipeline():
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


class TestHtmlReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pipeline_result = _run_test_pipeline()

    def test_generate_html_report_all_sections_and_variants(self):
        from src.export.report import generate_html_report

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "report.html"
            html_str = generate_html_report(self.pipeline_result, filepath=out_path)
            self.assertTrue(out_path.exists())
            saved = out_path.read_text(encoding="utf-8")
            self.assertEqual(html_str, saved)

            # Базовая структура и печать в PDF
            self.assertIn("<!DOCTYPE html>", html_str)
            self.assertIn("SiteEval MVP", html_str)
            self.assertIn("window.print()", html_str)
            self.assertIn("@media print", html_str)
            self.assertIn("break-inside: avoid", html_str)

            # Отсутствие внешних CDN/JS зависимостей
            self.assertNotIn("<script src=", html_str)
            self.assertNotIn("cdn.", html_str)

            # Все 3 варианта в матрице сравнения
            variants = self.pipeline_result.get("variants") or []
            self.assertGreaterEqual(len(variants), 3)
            for v in variants:
                self.assertIn(v["variant_name"], html_str)

            # 2D SVG-схема, диаграмма баланса и квартирографии
            self.assertIn('class="plan-svg"', html_str)
            self.assertIn('class="donut-svg"', html_str)
            self.assertIn('class="bars-svg"', html_str)
            self.assertIn("ТЭП и процентные показатели", html_str)
            self.assertIn("Продаваемая площадь (жильё + комм.)", html_str)
            self.assertIn("Покорпусная ведомость застройки", html_str)
            self.assertIn("Посекционная детализация", html_str)
            self.assertIn('class="sec-details"', html_str)
            self.assertIn("Инсоляция (СанПиН 1.2.3685-21)", html_str)
            self.assertNotIn("Стандарт КРТ ДОМ.РФ", html_str)

            # ЗОУИТ и парковки временно исключены из отчёта
            self.assertNotIn("ЗОУИТ", html_str)
            self.assertNotIn("Парковочные места", html_str)

    def test_generate_html_report_active_variant_and_escaping(self):
        from src.export.report import generate_html_report

        variants = self.pipeline_result.get("variants") or []
        second_id = variants[1]["variant_id"]
        patched = dict(self.pipeline_result)
        patched_variants = [dict(v) for v in variants]
        patched_variants[1]["address"] = '<script>alert("xss")</script>'
        patched["variants"] = patched_variants

        html_str = generate_html_report(patched, active_variant_id=second_id)
        self.assertIn(variants[1]["variant_name"], html_str)
        self.assertNotIn('<script>alert("xss")</script>', html_str)
        self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;", html_str)

    def test_service_and_http_endpoint(self):
        from dashboard_prototype.generator_service import export_html_report
        from dashboard_studio.server import StudioHandler

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "svc_report.html"
            svc_html = export_html_report(out_path)
            self.assertTrue(out_path.exists())
            self.assertIn("SiteEval MVP", svc_html)

        server = ThreadingHTTPServer(("127.0.0.1", 0), StudioHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{port}/api/export/report_html?variant_id=var_2"
            with urllib.request.urlopen(url, timeout=10) as resp:
                self.assertEqual(resp.status, 200)
                ctype = resp.headers.get("Content-Type", "")
                self.assertIn("text/html", ctype)
                body = resp.read().decode("utf-8")
                self.assertIn("SiteEval MVP", body)
                self.assertIn('class="plan-svg"', body)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
