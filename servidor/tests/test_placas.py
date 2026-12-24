"""Archivo de placas: las originales se cargan de un .zip y se consultan con
sesión; las redibujadas salen del JSON de la emisión."""
import io
import json
import os
import zipfile

import psycopg
import pytest
from psycopg.rows import dict_row

from test_cuentas import DSN, cuentas, ingresar  # noqa: F401  (fixture)

pytestmark = pytest.mark.skipif(not DSN, reason="sin TEST_DATABASE_URL")
CIUDAD = "Placalandia"


def _png():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (4, 4), "blue").save(b, "PNG")
    return b.getvalue()


def _zip(archivos):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for nombre, datos in archivos.items():
            z.writestr(nombre, datos)
    return b.getvalue()


def test_archivo_de_placas(cliente, cuentas, monkeypatch):  # noqa: F811
    from meteo.web import placas
    with psycopg.connect(DSN, row_factory=dict_row) as conn:
        conn.execute(placas.SQL.read_text())
        conn.execute("DELETE FROM placa_imagen WHERE ciudad = %s", (CIUDAD,))
        conn.execute("DELETE FROM pronostico_emision WHERE ciudad = %s", (CIUDAD,))
        cont = {"city": CIUDAD, "forecast_date": "2026-07-19", "publicado_por": None, "team_password": "NO-SALE", "daily_forecasts": []}
        em = conn.execute("""INSERT INTO pronostico_emision (ciudad, fecha_pronostico, hora_emision, contenido, huella, capturado)
                             VALUES (%s, '2026-07-19', '07:45', %s, 'placas-1', '2026-07-19 10:45Z') RETURNING id""",
                          (CIUDAD, json.dumps({**cont, "origen": "imagen WhatsApp"}))).fetchone()["id"]
        conn.commit()
        png = _png()
        r = placas.importar(conn, _zip({f"{CIUDAD}_2026-07-19_p1.png": png, f"x/{CIUDAD}_2026-07-19_p2.png": b"no es una imagen",
                                        f"{CIUDAD}_2026-07-20_p1.png": png, "cualquiera.jpg": png}), "imagen WhatsApp")
    try:
        # p2 roto no es imagen; el del 20 es el mismo PNG (misma huella): no entra dos veces.
        assert r["nuevas"] == 1 and {"cualquiera.jpg", f"{CIUDAD}_2026-07-19_p2.png"} <= set(r["malas"])
        q = {"ciudad": CIUDAD, "desde": "2026-07-18", "hasta": "2026-07-21"}
        cliente.cookies.clear()
        assert cliente.get("/api/yo/placas", params=q).status_code == 401
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")          # cualquiera del grupo
        d = cliente.get("/api/yo/placas", params=q).json()
        fila = next(p for p in d["placas"] if p["fecha"] == "2026-07-19")
        assert fila["objeto"] == f"emision|{em}" and fila["origen"] == "imagen WhatsApp" and fila["hora"] == "07:45"
        img = cliente.get(f"/api/yo/placas/original/{fila['originales'][0]['id']}")
        assert img.status_code == 200 and img.headers["content-type"] == "image/png" and img.content == png
        placa = cliente.get("/api/yo/pronostico/placa", params={"objeto": f"emision|{em}"}).json()
        assert placa["city"] == CIUDAD and "NO-SALE" not in json.dumps(placa)
        assert cliente.get("/api/yo/pronostico/placa", params={"objeto": "emision|x"}).status_code == 400
        # También en la copia pública (con sesión).
        from meteo.web import app as web
        monkeypatch.setattr(web, "WEB_MODO", "cartas")
        assert cliente.get("/api/yo/placas", params=q).status_code == 200
    finally:
        with psycopg.connect(DSN) as conn:
            conn.execute("DELETE FROM placa_imagen WHERE ciudad = %s", (CIUDAD,))
            conn.execute("DELETE FROM pronostico_emision WHERE ciudad = %s", (CIUDAD,))
