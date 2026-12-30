"""Los reportes de cielo comparados con el satélite (como GLOBE): la cuenta,
los mensajes para los chicos y que llegue a la página."""
from datetime import datetime, timedelta, timezone

import numpy as np
import psycopg
import pytest

from meteo.satelite import reportes as sr
from test_comunidad import CIELO, ORIGEN, buzon  # noqa: F401  (fixture)
from test_cuentas import DSN, cuentas  # noqa: F401

M = lambda *v: np.array(v, dtype=float)


def test_comparar_coincide_y_nivel():
    r = sr.comparar("cielo", {"nubes": ["cumulus"], "octas": 6}, M(1, 1, 1, 0), M(1200, 1500, np.nan), M(1, 1, 4))
    assert r["sat_octas"] == 6 and r["cobertura"] == "coincide" and r["nivel"] == "bajas" and r["nivel_coincide"]
    assert r["fase"] == "agua" and "¡Coinciden!" in r["mensaje"] and "1,4 km" in r["mensaje"]


def test_comparar_cirros_que_el_satelite_no_ve():
    r = sr.comparar("cielo", {"nubes": ["cirrus"], "octas": 5}, M(0, 0, 0, 0, 0, 0, 0, 1))
    assert r["sat_octas"] == 1 and r["cobertura"] == "mas_suelo" and r["nivel"] is None
    assert "cirros" in r["mensaje"]


def test_comparar_varias_capas_y_niebla():
    r = sr.comparar("cielo", {"nubes": ["stratus"], "octas": 8}, M(1, 1), M(11000, 11500), M(4, 4))
    assert r["nivel"] == "altas" and r["nivel_coincide"] is False and "varias capas" in r["mensaje"]
    n = sr.comparar("niebla", None, M(1, 1, 1, 1), M(300, 400))
    assert n["cobertura"] == "coincide" and n["nivel_coincide"] is True
    assert sr.comparar("cielo", {}, M(np.nan)) is None                  # sin datos buenos


def test_procesar_y_publicar(buzon, monkeypatch):  # noqa: F811
    c = buzon
    id_ = c.post("/api/comunidad/reporte", json=CIELO, headers=ORIGEN).json()["id"]
    hace = datetime.now(timezone.utc) - timedelta(hours=3)
    with psycopg.connect(DSN) as conn:
        conn.execute("UPDATE reporte_comunidad SET ts = %s, estado = 'aprobado' WHERE id = %s", (hace, id_))
        conn.commit()
        monkeypatch.setattr(sr, "buscar", lambda sesion, prod, ts: (f"https://x/{prod}.nc", ts))
        vistos = []
        def leer(url, lat, lon, variables, sesion=None):
            vistos.append((round(lat, 2), round(lon, 2)))
            return {variables[0]: {"BCM": M(1, 1, 0, 1, 1, 0, 1, 1), "HT": M(1800), "Phase": M(1)}[variables[0]]}
        monkeypatch.setattr(sr, "leer_circulo", leer)
        assert sr.procesar(conn, None) == 1
        assert len(vistos) == 3                                              # máscara, altura y fase
        assert sr.procesar(conn, None) == 0                                  # ya está: no se repite
    pub = c.get("/api/comunidad/reportes?dias=2").json()
    sat = pub[0]["satelite"]
    assert sat["sat_octas"] == 6 and sat["cobertura"] == "coincide" and "pixeles" not in sat
    res = c.get("/api/comunidad/satelite/resumen").json()
    assert res["todos"]["coincide"] == 1 and res["por_nube"]["cirrus"]["total"] == 1
