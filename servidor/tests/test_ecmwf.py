"""El ensamble del ECMWF (app/meteo/cartas/ecmwf.py): ventanas de 9 a 9 hs,
solo los campos que se usan, lo que se guarda y la API."""
import json
from datetime import datetime, timezone

import numpy as np

UTC = timezone.utc


def test_ventanas_de_9_a_9():
    """En la corrida de 00 UTC, de 12 a 12 UTC empieza en +12 h; en la de 12 UTC, en +0 h."""
    from meteo.cartas import ecmwf
    v0 = ecmwf.ventanas(datetime(2026, 12, 5, 0, tzinfo=UTC))
    v12 = ecmwf.ventanas(datetime(2026, 12, 5, 12, tzinfo=UTC))
    assert [p for p, _, _ in v0][:3] == ["12-36", "36-60", "60-84"] and len(v0) == 7
    assert [p for p, _, _ in v12][:2] == ["0-24", "24-48"] and len(v12) == 7
    assert v0[0][1] == datetime(2026, 12, 5, 12, tzinfo=UTC) == v12[0][1]       # la misma ventana: de 9 a 9 hs


def test_baja_solo_los_campos_que_usa(monkeypatch):
    from meteo.cartas import ecmwf, gfs
    inicio = datetime(2026, 12, 5, 0, tzinfo=UTC)
    filas, ofs = [], 0
    for p in ("tpg1", "tpg5", "tpg10", "tpg20", "tpg25", "tpg50", "10fgg10", "10fgg15", "10fgg25", "msl", "tpg100"):
        for paso in ("0-24", "12-36", "36-60", "60-84", "84-108", "108-132", "132-156", "156-180", "180-204"):
            filas.append({"param": p, "step": paso, "_offset": ofs, "_length": 10}); ofs += 10
    pedidos = []

    class R:
        def __init__(self, texto="", contenido=b"", codigo=200):
            self.text, self.content, self.status_code = texto, contenido, codigo
        def raise_for_status(self):
            pass

    class Sesion:
        def get(self, url, headers=None, timeout=None):
            if url.endswith(".index"):
                return R("\n".join(json.dumps(f) for f in filas))
            a, b = headers["Range"].removeprefix("bytes=").split("-")
            pedidos.append((int(a), int(b)))
            return R(contenido=bytes(range(256)) * 40)
    monkeypatch.setattr(gfs, "decodificar", lambda mensaje, region: len(mensaje))
    campos = ecmwf.bajar(inicio, Sesion(), (-76, -50, -56, -20))
    # 5 productos con mapa + 4 solo en puntos, x 7 ventanas (no msl ni tpg100, ni la ventana 0-24 de la corrida de 00 UTC)
    assert len(campos) == 63 and ("lluvia1", "12-36") in campos and ("lluvia5", "12-36") in campos and not any(k[1] == "0-24" for k in campos)
    assert all(v == 10 for v in campos.values())
    assert len(pedidos) < 63                           # los campos seguidos van en un solo pedido


def test_corrida_y_api(tmp_path, monkeypatch, cliente):
    from meteo.cartas import ecmwf
    from meteo.cartas.gfs import Campo
    from meteo.web import app as web
    inicio = datetime(2026, 12, 5, 0, tzinfo=UTC)
    monkeypatch.setattr(ecmwf, "ultima_corrida", lambda sesion, ahora=None: inicio)
    lat, lon = np.arange(-20, -56.1, -0.25), np.arange(-76, -49.9, 0.25)
    campo = lambda v: Campo(lat, lon, np.full((len(lat), len(lon)), float(v)))
    monkeypatch.setattr(ecmwf, "bajar", lambda inicio, sesion, region: {
        (prod, paso): campo(10 * k + (5 if prod == "lluvia1" else 0)) for prod in [*ecmwf.PRODUCTOS, *ecmwf.PUNTOS_EXTRA]
        for k, (paso, _, _) in enumerate(ecmwf.ventanas(inicio))})
    dibujos = []
    monkeypatch.setattr(ecmwf, "dibujar", lambda c, prod, *a, **k: dibujos.append(prod) or b"PNG")
    latidos = []
    assert ecmwf.correr({"activo": True}, tmp_path, None, latir=lambda: latidos.append(1)) == 70     # 5 x 7 x 2 zonas
    d = ecmwf.carpeta(tmp_path) / "2026120500"
    assert (d / "bsas" / "lluvia10_d3.png").exists() and (d / "argentina" / "rafagas54_d0.png").exists()
    p = json.loads((d / "puntos.json").read_text())
    assert p["ciudades"]["La Plata"][2] == {"lluvia1": 25, "lluvia10": 20, "lluvia25": 20, "rafagas54": 20, "rafagas90": 20,
                                            "lluvia5": 20, "lluvia20": 20, "lluvia50": 20, "rafagas36": 20}
    assert ecmwf.leer_puntos(tmp_path, "2026120500")["ventanas"][0]["desde"] == "2026-12-05T12:00:00+00:00"
    assert len(latidos) == 14 and ecmwf.correr({"activo": True}, tmp_path, None) == 0          # ya estaba
    monkeypatch.setattr(web, "ARCHIVO_DIR", str(tmp_path))
    c = cliente.get("/api/cartas/ecmwf").json()["corridas"][0]
    assert c["plantilla"] == "/cartas-img/_ecmwf/2026120500/{zona}/{producto}_d{dia}.png" and len(c["ventanas"]) == 7


def test_no_pregunta_por_una_corrida_que_no_puede_existir(monkeypatch):
    """A las 00:15 UTC la corrida de las 00 no salió: no se la pide (si Amazon
    contestaba 503, la tarea fallaba sin motivo). Se empieza por la de las 12."""
    from datetime import datetime, timezone
    from meteo.cartas import ecmwf, ecmwf_det
    pedidas = []
    monkeypatch.setattr(ecmwf_det, "_pedir", lambda sesion, u, **kw: pedidas.append(u))
    ahora = datetime(2026, 12, 30, 0, 15, tzinfo=timezone.utc)
    assert ecmwf.ultima_corrida(None, ahora) == datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
    assert ecmwf_det.ultima_corrida(None, ahora) == datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
    assert not any("20261230" in u for u in pedidas)
