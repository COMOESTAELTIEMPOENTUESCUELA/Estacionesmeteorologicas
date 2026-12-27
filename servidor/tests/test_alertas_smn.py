"""Alertas del SMN (CAP): leer el XML, guardarlas sin repetir, estados y qué pasó."""
import os
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from test_cuentas import cuentas  # noqa: F401  (fixture)

from meteo import alertas_smn as al

AR = timezone(timedelta(hours=-3))
# Igual al que publica el SMN (recortado): una zona cuadrada alrededor de "Alertópolis".
CAP = """<?xml version="1.0"?>
<?xml-stylesheet type="text/xsl" href="https://ssl.smn.gob.ar/feeds/CAP/estilo_cap_interno_2026.xsl"?>
<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2"><identifier>urn:oid:2.49.0.1.32.0.2026.12.27.12.27.27.{n}</identifier>
<sender>smn@smn.gob.ar</sender><sent>2026-12-27T12:27:27-03:00</sent><status>Actual</status><msgType>{tipo}</msgType><scope>Public</scope>
{refs}<info><language>es-AR</language><category>Met</category><event>Tormentas</event><urgency>Future</urgency>
<severity>Moderate</severity><certainty>Likely</certainty><onset>2026-12-29T09:00:00-03:00</onset><expires>2026-12-29T14:59:59-03:00</expires>
<senderName>Servicio Meteorologico Nacional (SMN) de Argentina</senderName><headline>Tormentas</headline>
<description>El &#xE1;rea ser&#xE1; afectada por tormentas, r&#xE1;fagas intensas de hasta 90 km/h. Se esperan valores de precipitaci&#xF3;n acumulada entre 30 y 70 mm, que pueden ser superados.</description>
<instruction>1- Evit&#xE1; salir.</instruction><area><areaDesc></areaDesc><polygon>-40,-70 -40,-69 -41,-69 -41,-70 -40,-70</polygon></area></info></alert>"""


def cap(n=1, tipo="Alert", refs=""):
    return CAP.format(n=n, tipo=tipo, refs=refs).encode()


def test_leer_cap():
    a = al.leer_cap(cap())
    assert a["identifier"].endswith(".27.1") and a["msg_type"] == "Alert" and a["evento"] == "Tormentas"
    assert a["nivel"] == "amarillo" and a["onset"] == datetime(2026, 12, 29, 9, tzinfo=AR)
    assert "ráfagas intensas de hasta 90 km/h" in a["descripcion"] and a["instruccion"] == "1- Evitá salir."
    assert a["areas"][0]["poligonos"][0][0] == [-40.0, -70.0] and a["caja"] == [-41.0, -40.0, -70.0, -69.0]
    assert al.umbrales(a["descripcion"]) == {"lluvia_mm": [30, 70], "rafaga_kmh": 90}
    act = al.leer_cap(cap(2, "Update", "<references>smn@smn.gob.ar,urn:oid:2.49.0.1.32.0.2026.12.27.09.23.00,2026-12-27T09:23:00-03:00</references>"))
    assert act["referencias"] == ["urn:oid:2.49.0.1.32.0.2026.12.27.09.23.00"]
    with pytest.raises(ValueError):
        al.leer_cap(b"<html>no</html>")


def test_poligono_y_estados():
    pol = [[-40, -70], [-40, -69], [-41, -69], [-41, -70]]
    assert al.adentro(-40.5, -69.5, pol) and not al.adentro(-39.9, -69.5, pol) and not al.adentro(-40.5, -68.9, pol)
    html = '<a href="https://ssl.smn.gob.ar/feeds/CAP/xml_generados/CAP_1_Viento.xml" target="_blank"> <a href="https://ssl.smn.gob.ar/feeds/CAP/xml_generados/CAP_1_Viento.xml">'
    assert al.enlaces(html) == ["https://ssl.smn.gob.ar/feeds/CAP/xml_generados/CAP_1_Viento.xml"]
    ahora = datetime(2026, 12, 29, 12, tzinfo=AR)
    vieja = {"identifier": "urn:oid:x.2026.12.27.09.23.00.4", "msg_type": "Alert", "referencias": [],
             "onset": ahora - timedelta(hours=3), "expires": ahora + timedelta(hours=3)}
    nueva = {"identifier": "urn:oid:x.2026.12.27.12.27.27.4", "msg_type": "Update", "referencias": ["urn:oid:x.2026.12.27.09.23.00"],
             "onset": ahora - timedelta(hours=3), "expires": ahora + timedelta(hours=3)}
    otra = {**nueva, "identifier": "urn:oid:y.1", "referencias": [], "expires": ahora - timedelta(hours=1)}
    al.estados([vieja, nueva, otra], ahora)
    assert (vieja["estado"], nueva["estado"], otra["estado"]) == ("reemplazada", "vigente", "vencida")


DSN = os.environ.get("TEST_DATABASE_URL")


class Sesion:
    def __init__(self, paginas):
        self.paginas, self.pedidos = paginas, []

    def get(self, url, timeout=None):
        self.pedidos.append(url)
        cuerpo = self.paginas.get(url)

        class R:
            status_code = 200 if cuerpo is not None else 404
            content = cuerpo if isinstance(cuerpo, bytes) else (cuerpo or "").encode()
            text = content.decode()

            def raise_for_status(self):
                if self.status_code != 200:
                    raise RuntimeError(f"HTTP {self.status_code}")
        return R()


@pytest.mark.skipif(not DSN, reason="sin TEST_DATABASE_URL")
def test_ingesta_y_que_paso(tmp_path):
    from meteo.ingesta.fuentes import alertas_smn as fuente
    u1 = "https://ssl.smn.gob.ar/feeds/CAP/xml_generados/CAP_T_1.xml"
    u2 = "https://ssl.smn.gob.ar/feeds/CAP/xml_generados/CAP_T_2.xml"
    malo = "https://ssl.smn.gob.ar/feeds/CAP/xml_generados/CAP_T_roto.xml"
    lista = f'<a href="{u1}">Ver XML CAP</a><a href="{u2}">Ver XML CAP</a><a href="{malo}">x</a>'
    s = Sesion({al.LISTA: lista, al.RSS_CORTO_PLAZO: "<rss></rss>", u1: cap(901), u2: cap(902), malo: b"<html>"})
    with psycopg.connect(DSN) as conn:
        conn.execute(al.ESQUEMA)
        conn.execute("DELETE FROM alerta_smn WHERE identifier LIKE %s", ("%.27.27.90%",))
        conn.execute("DELETE FROM observacion WHERE estacion_id LIKE 'alertest%'")
        conn.execute("DELETE FROM estacion WHERE id LIKE 'alertest%'")
        conn.commit()
        try:
            assert fuente.correr(conn, s, pausa=0) == {"listadas": 3, "nuevas": 2, "errores": 1}
            s.pedidos.clear()
            assert fuente.correr(conn, s, pausa=0)["nuevas"] == 0
            assert u1 not in s.pedidos                         # lo guardado no se vuelve a bajar
            # Una estación adentro (con lluvia, ráfaga y tormenta en el SYNOP) y otra afuera.
            for id_, la, lo in (("alertest_a", -40.5, -69.5), ("alertest_b", -39.5, -69.5)):
                conn.execute("INSERT INTO estacion (id, nombre, tipo, red, fuente, lat, lon) VALUES (%s, %s, 'sinoptica', 'prueba', 'manual', %s, %s)",
                             (id_, id_, la, lo))
            t = datetime(2026, 12, 29, 11, tzinfo=AR)
            for var, v in (("precip_1h", 20.0), ("racha", 27.0), ("ww", 95.0)):
                conn.execute("INSERT INTO observacion (ts, estacion_id, variable, valor) VALUES (%s, 'alertest_a', %s, %s)", (t, var, v))
            conn.execute("INSERT INTO observacion (ts, estacion_id, variable, valor) VALUES (%s, 'alertest_a', 'precip_1h', 15)", (t + timedelta(hours=1),))
            conn.execute("INSERT INTO observacion (ts, estacion_id, variable, valor) VALUES (%s, 'alertest_b', 'precip_1h', 80)", (t,))
            # Destellos guardados del mapa de rayos de las 15 UTC (12 hora argentina): uno adentro, uno afuera.
            d = tmp_path / "cartas" / "_rayos" / al.PRODUCTO_RAYOS / "2026" / "12"
            d.mkdir(parents=True)
            (d / f"{al.PRODUCTO_RAYOS}_2026122915.csv").write_text(
                "ts_utc,lat,lon,energia_J\n2026-12-29T14:30:00Z,-40.5,-69.6,1e-15\n2026-12-29T14:31:00Z,-38.0,-69.6,1e-15\n")
            a = conn.execute("SELECT * FROM alerta_smn WHERE identifier LIKE '%.27.27.901'").fetchone()
            cols = [c.name for c in conn.execute("SELECT * FROM alerta_smn LIMIT 0").description]
            r = al.analizar(conn, dict(zip(cols, a)), tmp_path, ahora=datetime(2026, 12, 30, tzinfo=AR))
            [e] = r["estaciones"]
            assert e["id"] == "alertest_a" and e["lluvia_mm"] == 35.0 and e["rafaga_kmh"] == 97 and len(e["tormenta"]) == 1
            assert r["rayos"] == {"horas_con_archivo": 1, "destellos": 1, "primero": "2026-12-29T14:30:00+00:00", "ultimo": "2026-12-29T14:30:00+00:00"}
            assert {i["que"]: i["resultado"] for i in r["indicios"]} == {"lluvia": "se alcanzó", "ráfagas": "se alcanzó", "tormentas": "hubo"}
        finally:
            conn.rollback()
            conn.execute("DELETE FROM alerta_smn WHERE identifier LIKE %s", ("%.27.27.90%",))
            conn.execute("DELETE FROM observacion WHERE estacion_id LIKE 'alertest%'")
            conn.execute("DELETE FROM estacion WHERE id LIKE 'alertest%'")
            conn.commit()


@pytest.mark.skipif(not DSN, reason="sin TEST_DATABASE_URL")
def test_api_alertas(cliente, cuentas, monkeypatch):
    from meteo.ingesta.fuentes import alertas_smn as fuente
    from test_cuentas import ingresar
    cliente.cookies.clear()
    assert cliente.get("/api/yo/alertas-smn").status_code == 401
    assert cliente.get("/api/yo/alertas-smn/1/analisis").status_code == 401
    with psycopg.connect(DSN) as conn:
        conn.execute(al.ESQUEMA)
        conn.execute("DELETE FROM alerta_smn WHERE identifier LIKE %s", ("%.27.27.90%",))
        refs = "<references>smn@smn.gob.ar,urn:oid:2.49.0.1.32.0.2026.12.27.12.27.27,2026-12-27T12:27:27-03:00</references>"
        for n, xml in ((903, cap(903)), (904, cap(904, "Update", refs).replace(b".27.27.904", b".27.28.904"))):
            fuente.guardar(conn, al.leer_cap(xml), f"https://ssl.smn.gob.ar/feeds/CAP/x_{n}.xml", "alerta", xml.decode())
        conn.commit()
    try:
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        d = cliente.get("/api/yo/alertas-smn", params={"desde": "2026-12-28", "hasta": "2026-12-30"}).json()
        est = {a["identifier"][-3:]: a["estado"] for a in d["alertas"]}
        assert est["903"] == "reemplazada" and est["904"] in ("vencida", "vigente", "futura")
        id_ = next(a["id"] for a in d["alertas"] if a["identifier"].endswith("904"))
        r = cliente.get(f"/api/yo/alertas-smn/{id_}/analisis").json()
        assert r["alerta"]["evento"] == "Tormentas" and "indicios" in r["analisis"] or "aviso" in r["analisis"]
        x = cliente.get(f"/api/yo/alertas-smn/{id_}/xml")
        assert x.status_code == 200 and b"<alert" in x.content
        assert cliente.get("/api/yo/alertas-smn", params={"desde": "2026-12-30", "hasta": "2026-01-01"}).status_code == 400
    finally:
        with psycopg.connect(DSN) as conn:
            conn.execute("DELETE FROM alerta_smn WHERE identifier LIKE %s", ("%.27.2_.90%",))
            conn.commit()
