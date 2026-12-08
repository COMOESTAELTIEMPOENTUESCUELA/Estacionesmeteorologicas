"""Seguimiento de celdas con rayos del GLM (app/meteo/cartas/celdas_glm.py):
agrupar, seguir, la velocidad de celdas sintéticas con movimiento conocido, y
que la API sea solo para administradores."""
import json
import math
import random
from datetime import datetime, timedelta, timezone

import pytest

from test_cuentas import DSN, X, cuentas, ingresar  # noqa: F401  (fixture)

UTC = timezone.utc


def _celda(t, lat, lon, n, rnd, radio_km=6):
    """n destellos alrededor de (lat, lon) en el instante t."""
    salida = []
    for _ in range(n):
        r, a = radio_km * math.sqrt(rnd.random()), rnd.random() * 2 * math.pi
        salida.append((t, lat + r * math.sin(a) / 110.57, lon + r * math.cos(a) / (111.32 * math.cos(math.radians(lat))), float("nan")))
    return salida


def test_agrupar_separa_celdas():
    from meteo.cartas import celdas_glm as g
    rnd = random.Random(1)
    t = datetime(2026, 12, 8, 20, tzinfo=UTC)
    pts = [(la, lo) for _, la, lo, _ in _celda(t, -35.0, -58.0, 40, rnd) + _celda(t, -36.0, -60.0, 25, rnd)]
    pts += [(-33.0, -55.0), (-33.0, -55.01)]                          # 2 destellos sueltos: no son celda
    c = g.agrupar(pts, -35.6, -58.5)
    assert [x["n"] for x in c] == [40, 25]
    assert abs(c[0]["lat"] + 35.0) < 0.03 and abs(c[1]["lon"] + 60.0) < 0.03


def test_recupera_la_velocidad():
    """Dos celdas: una va hacia el NE a 50 km/h, otra hacia el E a 30 km/h; 60 minutos, ventanas de 10."""
    from meteo.cartas import celdas_glm as g
    rnd = random.Random(2)
    desde = datetime(2026, 12, 8, 20, tzinfo=UTC)
    lista = []
    for s in range(0, 3600, 20):                                      # un archivo cada 20 s
        t, h = desde + timedelta(seconds=s), s / 3600
        u, v = 50 * math.sin(math.radians(45)), 50 * math.cos(math.radians(45))
        la1, lo1 = g.de_km(u * h, v * h, -35.5, -59.0)
        la2, lo2 = g.de_km(30 * h, 0, -37.0, -61.0)
        lista += _celda(t, la1, lo1, 2, rnd) + _celda(t, la2, lo2, 1, rnd)
    r = g.analizar(sorted(lista), desde, desde + timedelta(minutes=60))
    tr = [x for x in r["trayectorias"] if x["vel"]]
    assert len(tr) == 2 and r["n_ventanas"] == 6
    ne, e = tr
    assert abs(ne["vel"]["kmh"] - 50) < 4 and abs(ne["vel"]["hacia"] - 45) < 8 and ne["vel"]["hacia_txt"] == "NE"
    assert ne["vel"]["desde_txt"] == "SO" and ne["vel"]["confianza"] == "alta"
    assert abs(e["vel"]["kmh"] - 30) < 4 and abs(e["vel"]["hacia"] - 90) < 8
    # En 30 min: 25 km más al NE.
    la, lo = ne["en_30min"]
    x, y = g.a_km(la, lo, ne["puntos"][-1][1], ne["puntos"][-1][2])
    assert abs(math.hypot(x, y) - 25) < 3
    assert r["resumen"]["confiables"] == 2 and len(r["destellos"]) == len(lista)


def test_celda_que_aparece_y_muere():
    """Una celda que dura 20 min no tiene velocidad (hacen falta 3 ventanas y 18 min o más)."""
    from meteo.cartas import celdas_glm as g
    rnd = random.Random(3)
    desde = datetime(2026, 12, 8, 20, tzinfo=UTC)
    lista = [p for s in range(0, 1200, 20) for p in _celda(desde + timedelta(seconds=s), -35, -58, 1, rnd)]
    r = g.analizar(lista, desde, desde + timedelta(minutes=60))
    assert len(r["trayectorias"]) == 1 and r["trayectorias"][0]["vel"] is None


@pytest.mark.skipif(not DSN, reason="sin TEST_DATABASE_URL")
def test_api_solo_admin(cliente, cuentas, monkeypatch, tmp_path):  # noqa: F811
    from meteo.cartas import celdas_glm as g
    m = cuentas
    monkeypatch.setattr(m, "ARCHIVO_DIR", str(tmp_path))
    m.main(["agregar", "--email", "jefa@gmail.com", "--nombre", "Jefa", "--rol", "admin"])
    try:
        cliente.cookies.clear()
        assert cliente.get("/api/yo/admin/celdas-glm").status_code in (401, 403)          # sin cuenta
        ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
        assert cliente.get("/api/yo/admin/celdas-glm").status_code == 403                  # coordinador: no
        assert cliente.post("/api/yo/admin/celdas-glm", json={"minutos": 60}, headers=X).status_code == 403
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "jefa@gmail.com")
        # Sin bajar nada: un análisis ya guardado.
        d = g.carpeta(tmp_path); d.mkdir(parents=True)
        (d / "202612082100_60.json").write_text(json.dumps({"desde": "a", "hasta": "b", "n_destellos": 5, "resumen": {"confiables": 0}}))
        r = cliente.get("/api/yo/admin/celdas-glm").json()
        assert r["analisis"][0]["clave"] == "202612082100_60" and r["estado"]["corriendo"] is False
        assert cliente.get("/api/yo/admin/celdas-glm/202612082100_60").json()["n_destellos"] == 5
        assert cliente.get("/api/yo/admin/celdas-glm/..%2F..%2Fetc").status_code == 404
        assert cliente.post("/api/yo/admin/celdas-glm", json={"minutos": 999}, headers=X).status_code == 400
        # En la copia pública (todo en solo lectura) no se lanza: se explica por dónde entrar.
        monkeypatch.setenv("WEB_MODO", "cartas")
        r = cliente.post("/api/yo/admin/celdas-glm", json={"minutos": 60}, headers=X)
        assert r.status_code == 403 and "copia pública" in r.json()["detail"]
        monkeypatch.delenv("WEB_MODO")
        # Lanzar: con la descarga simulada.
        lanzados = []
        monkeypatch.setattr(g, "lanzar", lambda raiz, hasta, minutos, fab: lanzados.append((hasta, minutos)) or "202612082100_60")
        assert cliente.post("/api/yo/admin/celdas-glm", json={"minutos": 90, "hasta": "2026-12-07T21:00:00Z"}, headers=X).json()["clave"]
        assert lanzados == [(datetime(2026, 12, 7, 21, tzinfo=UTC), 90)]
        # Lo guardado NO está en lo público (/cartas-img).
        assert cliente.get("/cartas-img/../privado/celdas_glm/202612082100_60.json").status_code == 404
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM usuario WHERE email = 'jefa@gmail.com'")
            conn.commit()
