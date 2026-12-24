"""Pronósticos recuperados de imagen: se marcan, no pisan lo publicado y se
pueden dejar afuera en Verificación."""
import json
import os

import psycopg
import pytest

from meteo.ingesta.fuentes import pronosticos, recuperados

DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="sin TEST_DATABASE_URL")
CIUDAD = "Recuperada"


def emision(fecha, tmax=15, hora="08:00:00"):
    return {"city": CIUDAD, "forecast_date": fecha, "emission_time": hora, "publicado_por": None,
            "es_correccion": False,
            "daily_forecasts": [{"date": fecha, "day_name": "x", "temp_min": 5, "temp_max": tmax,
                                 "temp_min_suburban": 4, "temp_max_suburban": tmax - 1,
                                 "custom_description": None, "period_forecasts": []}]}


@pytest.fixture
def conn():
    with psycopg.connect(DSN) as c:
        c.execute("DELETE FROM pronostico_emision WHERE ciudad = %s", (CIUDAD,))
        c.commit()
        yield c
        c.execute("DELETE FROM pronostico_emision WHERE ciudad = %s", (CIUDAD,))
        c.commit()


def test_importa_marca_y_no_duplica(conn):
    texto = "\n".join(json.dumps(emision(f)) for f in ("2026-07-19", "2026-07-21")) + "\n"
    r = recuperados.importar(conn, texto)
    assert r["nuevas"] == 2 and not r["salteadas"]
    origen, cap = conn.execute(
        "SELECT contenido->>'origen', capturado AT TIME ZONE 'America/Argentina/Buenos_Aires' "
        "FROM pronostico_emision WHERE ciudad = %s AND fecha_pronostico = '2026-07-19'", (CIUDAD,)).fetchone()
    assert origen == "imagen WhatsApp" and (cap.hour, cap.minute) == (8, 0)
    assert recuperados.importar(conn, texto)["nuevas"] == 0     # repetir no duplica


def test_no_pisa_lo_publicado(conn):
    pronosticos.guardar(conn, [emision("2026-08-06", tmax=20)])
    r = recuperados.importar(conn, json.dumps(emision("2026-08-06", tmax=10)))
    assert r["nuevas"] == 0 and r["salteadas"] == [f"{CIUDAD} 2026-08-06"]


def test_verificacion_los_deja_afuera(conn, cliente):
    recuperados.importar(conn, json.dumps(emision("2026-07-19")))
    pronosticos.guardar(conn, [emision("2026-07-20")])
    q = {"ciudad": CIUDAD, "desde": "2026-07-18", "hasta": "2026-07-22"}
    fechas = lambda **k: sorted(str(d["fecha"]) for d in cliente.get("/api/verificacion", params={**q, **k}).json()["dias"])
    assert fechas() == ["2026-07-19", "2026-07-20"]
    assert fechas(recuperados="no") == ["2026-07-20"]
    d = cliente.get("/api/verificacion", params=q).json()["dias"]
    assert all(f["placa"]["objeto"].startswith("emision|") and f["placa"]["originales"] == [] for f in d)
    assert cliente.get("/api/verificacion", params={**q, "recuperados": "x"}).status_code == 400
