"""Las plumas del ensamble GEFS (app/meteo/cartas/gefs.py)."""
import json
from datetime import datetime, timezone

UTC = timezone.utc


def test_ultima_corrida_completa():
    from meteo.cartas import gefs

    class R:
        def __init__(self, codigo):
            self.status_code = codigo

    class Sesion:
        def get(self, url, headers=None, timeout=None):
            # La de 12 UTC del 04/12 completa (su último miembro tiene el +168 h); la de 00 UTC del 05 todavía no.
            return R(200 if "gefs.20261204/12/" in url and "gep30" in url and "f168" in url else 404)
    assert gefs.ultima_corrida(Sesion(), ahora=datetime(2026, 12, 5, 4, tzinfo=UTC)) == datetime(2026, 12, 4, 12, tzinfo=UTC)


def test_corrida_entera(tmp_path, monkeypatch, cliente):
    from meteo.cartas import gefs
    from meteo.web import app as web
    inicio = datetime(2026, 12, 5, 0, tzinfo=UTC)
    monkeypatch.setattr(gefs, "ultima_corrida", lambda sesion, corridas, ahora=None: inicio)
    pedidos = []

    def bajar_uno(ini, miembro, plazo, sesion, ciudades, region=gefs.REGION):
        pedidos.append((miembro, plazo))
        m = gefs.MIEMBROS.index(miembro)
        return {c: {"tmax": 25.0 + m / 10, "tmin": 12.0, "lluvia": 1.0 if plazo % 12 == 0 else 0.0} for c in ciudades}
    monkeypatch.setattr(gefs, "bajar_uno", bajar_uno)
    latidos = []
    assert gefs.correr({"activo": True, "hilos": 2}, tmp_path, None, latir=lambda: latidos.append(1)) == 31 * 28
    assert len(set(pedidos)) == 31 * 28 and len(latidos) == 31                          # un latido por miembro
    d = json.loads((gefs.carpeta(tmp_path) / "2026120500.json").read_text())
    lp = d["ciudades"]["La Plata"]
    assert len(lp["tmax"]) == 31 and len(lp["tmax"][0]) == 28 and lp["tmax"][30][0] == 28.0 and lp["lluvia"][0][:2] == [0.0, 1.0]
    assert d["fin_6h"][0] == "2026-12-05T06:00:00+00:00" and d["fin_6h"][-1] == "2026-12-12T00:00:00+00:00"
    assert gefs.correr({"activo": True}, tmp_path, None) == 0                           # ya estaba
    monkeypatch.setattr(web, "ARCHIVO_DIR", str(tmp_path))
    c = cliente.get("/api/cartas/gefs").json()["corridas"][0]
    assert c == {"clave": "2026120500", "inicio": "2026-12-05T00:00:00+00:00", "url": "/cartas-img/_gefs/2026120500.json"}


def test_zoom_en_las_plumas(cliente):
    """Las plumas tienen zoom: la página carga el agregado (guardado en vendor/, sin depender de afuera)."""
    html = cliente.get("/").text
    assert 'src="vendor/chartjs-plugin-zoom-2.0.1.js"' in html and 'src="vendor/hammer-2.0.8.min.js"' in html
    assert "zoom: { zoom: { drag:" in html and 'id="gefs-zoom-ayuda"' in html
    js = cliente.get("/vendor/chartjs-plugin-zoom-2.0.1.js")
    assert js.status_code == 200 and "chart_js.Chart.register(Zoom)" in js.text
