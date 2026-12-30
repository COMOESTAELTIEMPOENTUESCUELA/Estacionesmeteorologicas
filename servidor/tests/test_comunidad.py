"""Reportes de la comunidad que llegan al servidor: el buzón público (con sus
límites), lo que ve la página (solo lo aprobado, sin datos personales) y la
moderación de los coordinadores."""
import base64
import io
from pathlib import Path

import psycopg
import pytest

from test_cuentas import DSN, X, cuentas, ingresar  # noqa: F401  (fixture)

pytestmark = pytest.mark.skipif(not DSN, reason="sin TEST_DATABASE_URL")
ORIGEN = {"Origin": "https://comoestaeltiempoentuescuela.github.io"}
CONFIG = Path(__file__).resolve().parents[1] / "config" / "estaciones.yaml"
CIELO = {"tipo": "cielo", "escuela": "ep23_bavio", "grado": "4.º grado", "reportero": "Juana Pérez",
         "cielo": {"nubes": ["cirrus", "cumulus"], "octas": 5, "sol": "parcial", "extras": []}}


@pytest.fixture
def buzon(cliente, tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHIVO_DIR", str(tmp_path))
    monkeypatch.setenv("ESTACIONES_CONFIG", str(CONFIG))
    with psycopg.connect(DSN) as conn:
        conn.execute("DELETE FROM reporte_comunidad")
        conn.commit()
    yield cliente
    with psycopg.connect(DSN) as conn:
        conn.execute("DELETE FROM reporte_comunidad")
        conn.commit()


def _foto_con_gps():
    from PIL import Image
    img = Image.new("RGB", (3000, 2000), (90, 160, 230))
    exif = Image.Exif()
    exif[0x8825] = {2: (34.0, 55.0, 12.0)}         # GPS: lo que NO tiene que quedar
    exif[0x0110] = "Celular de prueba"
    b = io.BytesIO()
    img.save(b, "JPEG", exif=exif)
    return base64.b64encode(b.getvalue()).decode()


def test_enviar_y_publicar(buzon, cuentas, monkeypatch):  # noqa: F811
    c = buzon
    # Sin la página de origen, no; con la trampa llena, «sale bien» pero no se guarda.
    assert c.post("/api/comunidad/reporte", json=CIELO).status_code == 403
    assert c.post("/api/comunidad/reporte", json={**CIELO, "sitio_web": "http://spam"}, headers=ORIGEN).json() == {"ok": True, "id": 0}
    # Datos inválidos.
    for malo in ({**CIELO, "tipo": "tornado"}, {**CIELO, "escuela": "inventada"},
                 {**CIELO, "cielo": {"nubes": [], "octas": 5}}, {**CIELO, "cielo": {"nubes": ["dragones"], "octas": 2}},
                 {**CIELO, "cielo": {"nubes": ["cirros"], "octas": 9}}, {"tipo": "lluvia", "escuela": "ep23_bavio"},
                 {"tipo": "otro", "escuela": "otro", "lat": 40, "lon": 3}):
        assert c.post("/api/comunidad/reporte", json=malo, headers=ORIGEN).status_code == 400, malo
    # Uno bueno, con foto: llega pendiente y no se publica.
    r = c.post("/api/comunidad/reporte", json={**CIELO, "foto": "data:image/jpeg;base64," + _foto_con_gps()}, headers=ORIGEN)
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == ORIGEN["Origin"]
    id_ = r.json()["id"]
    assert c.get("/api/comunidad/reportes").json() == []
    assert c.get(f"/api/comunidad/fotos/{id_}.jpg").status_code == 404
    # La foto quedó achicada y SIN los datos EXIF (GPS, modelo del celular).
    from PIL import Image
    archivo = next((Path(__import__("os").environ["ARCHIVO_DIR"]) / "privado" / "comunidad" / "fotos").glob("*.jpg"))
    img = Image.open(archivo)
    assert max(img.size) == 1600 and len(img.getexif()) == 0
    # Moderación: solo coordinadores.
    c.cookies.clear()
    assert c.get("/api/yo/comunidad/reportes").status_code == 401
    ingresar(c, cuentas, monkeypatch, "beto@gmail.com")
    assert c.get("/api/yo/comunidad/reportes").status_code == 403
    c.cookies.clear()
    ingresar(c, cuentas, monkeypatch, "coord@gmail.com")
    assert c.get("/api/yo/comunidad/reportes").status_code == 403      # coordinador del grupo, sin el permiso
    with psycopg.connect(DSN) as conn:
        conn.execute("UPDATE usuario SET escuelas = true WHERE email = 'coord@gmail.com'")
        conn.commit()
    pend = c.get("/api/yo/comunidad/reportes").json()
    assert [p["id"] for p in pend] == [id_] and pend[0]["reportero"] == "Juana Pérez"
    assert c.get(pend[0]["foto_url"]).status_code == 200
    assert c.post(f"/api/yo/comunidad/reportes/{id_}/estado", json={"estado": "aprobado"}).status_code == 403   # sin X-Pedido
    assert c.post(f"/api/yo/comunidad/reportes/{id_}/estado", json={"estado": "aprobado"}, headers=X).json()["estado"] == "aprobado"
    # Publicado: con las coordenadas de la escuela, sin el nombre de quien lo mandó.
    c.cookies.clear()
    pub = c.get("/api/comunidad/reportes").json()
    assert len(pub) == 1 and "reportero" not in pub[0] and "grado" not in pub[0]
    assert pub[0]["escuela_nombre"] == "EP N°23 (Bavío)" and pub[0]["lat"] == -35.0254
    assert pub[0]["cielo"]["octas"] == 5 and pub[0]["cielo"]["nubes"] == ["cumulus", "cirrus"]
    assert c.get(pub[0]["foto_url"]).headers["content-type"] == "image/jpeg"
    # Filtros de la cronología: por tipo, escuela y período (días argentinos).
    from datetime import datetime, timedelta
    from meteo.ingesta.base import HORA_ARG
    hoy = datetime.now(HORA_ARG).date()
    assert len(c.get("/api/comunidad/reportes?tipo=cielo,niebla&escuela=ep23_bavio").json()) == 1
    assert c.get("/api/comunidad/reportes?tipo=niebla").json() == []
    assert c.get("/api/comunidad/reportes?escuela=ep34_malagamba").json() == []
    assert len(c.get(f"/api/comunidad/reportes?desde={hoy}&hasta={hoy}").json()) == 1
    assert c.get(f"/api/comunidad/reportes?desde={hoy - timedelta(days=9)}&hasta={hoy - timedelta(days=8)}").json() == []
    assert c.get(f"/api/comunidad/reportes?desde={hoy}&hasta={hoy - timedelta(days=1)}").status_code == 400
    assert any(e["id"] == "ep23_bavio" for e in c.get("/api/comunidad/escuelas").json())


def test_otro_lugar_redondeado_y_limite(buzon):
    c = buzon
    r = c.post("/api/comunidad/reporte", json={"tipo": "niebla", "escuela": "otro", "lugar": "Ruta 11",
                                                "lat": -35.123456, "lon": -57.654321}, headers=ORIGEN)
    assert r.status_code == 200
    with psycopg.connect(DSN) as conn:
        assert conn.execute("SELECT lat, lon, estado, qc FROM reporte_comunidad").fetchone() == (-35.12, -57.65, "pendiente", 4)
    # Límite por IP: 5 cada 10 minutos (contando el de arriba).
    estados = [c.post("/api/comunidad/reporte", json=CIELO, headers={**ORIGEN, "X-Forwarded-For": "1.2.3.4"}).status_code
               for _ in range(6)]
    assert estados == [200] * 5 + [429]
    # Otra IP sigue pudiendo.
    assert c.post("/api/comunidad/reporte", json=CIELO, headers={**ORIGEN, "X-Forwarded-For": "5.6.7.8"}).status_code == 200


def test_cors_y_copia_publica(buzon, monkeypatch):
    from meteo.web import app as web
    c = buzon
    pre = c.options("/api/comunidad/reporte", headers={**ORIGEN, "Access-Control-Request-Method": "POST",
                                                        "Access-Control-Request-Headers": "content-type"})
    assert pre.status_code == 204 and "POST" in pre.headers["access-control-allow-methods"]
    assert c.options("/api/comunidad/reporte", headers={"Origin": "https://otro.sitio"}).status_code == 403
    monkeypatch.setattr(web, "WEB_MODO", "cartas")
    assert c.post("/api/comunidad/reporte", json=CIELO, headers=ORIGEN).status_code == 200     # el buzón sí
    assert c.get("/api/comunidad/reportes").status_code == 200
    assert c.post("/api/comunidad/escuelas", headers=ORIGEN).status_code == 405                # nada más
    assert c.post("/api/dibujos", json={}, headers=ORIGEN).status_code in (404, 405)


def test_planilla_con_estados(buzon):
    from meteo.ingesta.fuentes import comunidad
    cfg = __import__("yaml").safe_load(CONFIG.read_text(encoding="utf-8"))["comunidad"]
    csv = ("Fecha,Tipo,Escuela,Reportero,Lluvia_mm,Estado_Camino,Resumen,Imagen_URL,Lat,Lon,Instrumento,Periodo,Estado\n"
           "10/10/2026 10:00:00,lluvia,EP 23 Bavio,Ana,12,,Llovió,,,,,,Aprobado\n"
           "11/10/2026 10:00:00,granizo,EP 23 Bavio,Leo,,,Piedras,,,,,,Rechazado\n"
           "12/10/2026 10:00:00,niebla,EP 34,Sol,,,Mucha,,,,,,\n")
    pend = comunidad.parsear_csv(csv, cfg["escuela_a_estacion"],
                                 {e["planilla"]: e["id"] for e in cfg["escuelas"]})
    assert [p["estado"] for p in pend] == ["aprobado", "rechazado", "pendiente"]
    assert pend[0]["escuela_id"] == "ep23_bavio"
    publicada = [dict(pend[0], estado="aprobado")]
    with psycopg.connect(DSN) as conn:
        for p in pend:
            p["estacion_id"] = None
        comunidad.guardar(conn, publicada[:1])                 # la ingesta de siempre
        comunidad.guardar(conn, pend, comunidad.SQL_PENDIENTES)  # la importación
        filas = conn.execute("SELECT tipo, estado, qc FROM reporte_comunidad ORDER BY ts").fetchall()
    assert filas == [("lluvia", "aprobado", 0), ("granizo", "rechazado", 4), ("niebla", "pendiente", 4)]
    assert [r["tipo"] for r in buzon.get("/api/comunidad/reportes?dias=400").json()] == ["lluvia"]
