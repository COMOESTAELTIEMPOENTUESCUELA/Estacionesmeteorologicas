"""Pronósticos personales: privados, solo para hoy o mañana, corregibles hasta
las 12 del Día 1, y verificados (también el cielo) contra lo observado."""
import json
from datetime import date, datetime, timedelta

import psycopg
import pytest

from test_cuentas import DSN, X, cuentas, ingresar  # noqa: F401  (fixture)

pytestmark = pytest.mark.skipif(not DSN, reason="sin TEST_DATABASE_URL")
CIUDAD = "Bolívar"
HOY = date(2026, 3, 10)


def _ahora(h, m=0, dia=HOY):
    from meteo.ingesta.base import HORA_ARG
    return lambda: datetime(dia.year, dia.month, dia.day, h, m, tzinfo=HORA_ARG)


def _dias(tmax=25):
    from meteo.web.personal import ESTRUCTURA
    return [{"temp_min": 12, "temp_max": tmax, "temp_min_suburban": 10, "temp_max_suburban": tmax - 1,
             "period_forecasts": [{"period": p, "sky_condition": "despejado", "wind_direction": "norte",
                                   "wind_intensity": "leves"} for p in per]} for per in ESTRUCTURA]


@pytest.fixture
def limpio():
    with psycopg.connect(DSN) as conn:
        conn.execute("DELETE FROM verif_observado WHERE ciudad = %s", (CIUDAD,))
        conn.commit()
        yield conn
        conn.execute("DELETE FROM verif_observado WHERE ciudad = %s", (CIUDAD,))
        conn.execute("DELETE FROM pron_personal WHERE ciudad = %s", (CIUDAD,))
        conn.commit()


def test_pronostico_personal(cliente, cuentas, monkeypatch, limpio):  # noqa: F811
    from meteo.web import personal
    monkeypatch.setattr(personal, "_ahora", _ahora(7, 30))
    cuerpo = {"ciudad": CIUDAD, "fecha_pronostico": HOY.isoformat(), "daily_forecasts": _dias()}
    cliente.cookies.clear()
    assert cliente.put("/api/yo/personal", json=cuerpo, headers=X).status_code == 401
    ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
    assert cliente.put("/api/yo/personal", json=cuerpo).status_code == 403                 # sin X-Pedido (CSRF)
    assert cliente.put("/api/yo/personal", json=cuerpo, headers=X).json()["versiones"] == 1
    assert cliente.put("/api/yo/personal", json={**cuerpo, "daily_forecasts": _dias(27)}, headers=X).json()["versiones"] == 2
    # Nada para atrás, nada con datos fuera del formulario.
    assert cliente.put("/api/yo/personal", json={**cuerpo, "fecha_pronostico": "2026-03-09"}, headers=X).status_code == 400
    malo = _dias(); malo[0]["period_forecasts"][0]["sky_condition"] = "soleado"
    assert cliente.put("/api/yo/personal", json={**cuerpo, "daily_forecasts": malo}, headers=X).status_code == 400
    malo = _dias(); malo[1]["temp_min"] = 40
    assert cliente.put("/api/yo/personal", json={**cuerpo, "daily_forecasts": malo}, headers=X).status_code == 400
    [p] = [x for x in cliente.get("/api/yo/personal", params={"desde": "2026-03-01", "hasta": "2026-03-11"}).json()["pronosticos"]
           if x["ciudad"] == CIUDAD]
    assert p["editable"] and p["contenido"]["daily_forecasts"][0]["temp_max"] == 27 and p["contenido"]["daily_forecasts"][3]["date"] == "2026-03-13"
    # Privado: otro usuario no lo ve.
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
    assert all(x["ciudad"] != CIUDAD for x in cliente.get("/api/yo/personal", params={"desde": "2026-03-01"}).json()["pronosticos"])
    assert cliente.delete(f"/api/yo/personal/{p['id']}", headers=X).status_code == 404
    # Después de las 12 del Día 1 ya no se corrige ni se borra.
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
    monkeypatch.setattr(personal, "_ahora", _ahora(12, 5))
    assert cliente.put("/api/yo/personal", json=cuerpo, headers=X).status_code == 409
    assert cliente.delete(f"/api/yo/personal/{p['id']}", headers=X).status_code == 409

    # Verificación: máxima observada 25 el día 1; cielo observado por período.
    cielo = {"octas": 3.0, "categoria": "algo nublado",
             "periodos": {"mañana": {"octas": 0.0, "categoria": "despejado", "n": 3}, "tarde": {"octas": 3.0, "categoria": "algo nublado", "n": 3},
                          "noche": {"octas": 8.0, "categoria": "cubierto", "n": 3}, "madrugada": None},
             "mitades": {"mañana": None, "tarde": None}}
    for el, v, cat, det in (("tmax_urbana", 25.0, None, {}), ("tmax_urbana", 20.0, None, {}), ("cielo", 3.0, "algo nublado", cielo)):
        dia = HOY if v != 20.0 else HOY - timedelta(days=1)
        limpio.execute("INSERT INTO verif_observado (ciudad, fecha, elemento, valor, categoria, estacion_id, detalle) "
                       "VALUES (%s, %s, %s, %s, %s, NULL, %s)", (CIUDAD, dia, el, v, cat, json.dumps(det)))
    limpio.commit()
    d = cliente.get("/api/yo/personal/verificacion", params={"ciudad": CIUDAD, "desde": "2026-03-10", "hasta": "2026-03-13"}).json()
    [f] = [f for f in d["dias"] if f["fecha"] == "2026-03-10"]
    assert f["tmax_urbana"]["pron"] == 27 and f["tmax_urbana"]["obs"] == 25.0 and f["tmax_urbana"]["pers"] == 20.0
    assert [(x["periodo"], x["dif"]) for x in f["cielo"]] == [("mañana", 0), ("tarde", 2), ("noche", 4)]
    r = d["resumen"]["0"]
    assert r["tmax_urbana"]["mae"] == 2.0 and r["cielo"] == {"n": 3, "aciertos": 1, "cerca": 1, "sesgo": 2.0, "nivel": "exploratorio"}


def test_cielo_observado():
    from datetime import timezone

    from meteo.verificacion import observado
    ini = observado.limites(HOY)[0]
    nubes = [(ini + timedelta(hours=h), n) for h, n in ((1, 8), (4, 8), (7, 0), (10, 1), (13, 4), (16, 3), (19, 6), (22, 6))]
    c = observado.cielo(nubes + [(ini - timedelta(hours=1), 8)], HOY)
    assert c["periodos"]["madrugada"]["categoria"] == "cubierto" and c["periodos"]["mañana"]["categoria"] == "despejado"
    assert c["periodos"]["tarde"]["categoria"] == "algo nublado" and c["periodos"]["noche"]["categoria"] == "parcialmente nublado"
    assert c["mitades"]["mañana"]["octas"] == 4.2 and c["octas"] == 4.5 and c["categoria"] == "algo nublado"
    assert observado.cielo([(ini + timedelta(hours=3), 5)], HOY) is None          # un solo reporte: no alcanza
    assert observado.cielo([], HOY) is None and timezone
