"""Carta de ploteo de superficie (app/meteo/cartas/ploteo.py): decodificar el
modelo de estación del SYNOP, las capas del mismo tamaño, la vuelta que baja y
dibuja (sin Ogimet: simulado), y lo que la web le da al visor."""
import io
import math
from datetime import datetime, timedelta, timezone

import pytest

from meteo.cartas import archivo, descarga, ploteo

UTC = timezone.utc
TS = datetime(2026, 12, 9, 12, tzinfo=UTC)


def test_modelo_decodifica_la_plata():
    """El ejemplo de ingesta/synop.py, grupo por grupo."""
    m = ploteo.modelo("AAXX 10121 87593 32970 72106 10142 20118 30138 40220 52010 60001 78082 83530 "
                      "333 10187 20089 56999 82630=")
    assert m["N"] == 7                                   # 72106: 7 octas
    assert m["viento"][0] == 210 and abs(m["viento"][1] - 6 / 0.514444) < 0.01   # iw=1: m/s -> nudos
    assert (m["T"], m["Td"], m["pnm"]) == (14.2, 11.8, 1022.0)
    assert (m["tend_a"], m["tend"]) == (2, 1.0)          # 52010: subió 1,0 hPa
    assert (m["ww"], m["W1"], m["W2"]) == (80, 8, 2)     # chaparrones
    assert (m["Nh"], m["CL"], m["CM"], m["CH"]) == (3, 5, 3, 0)
    assert "T" in m and m["T"] != 18.7                   # la sección 333 (máxima 18,7) no pisa la temperatura


def test_modelo_casos_especiales():
    # Estación alta: 4a3hhh (altura de 700 hPa) NO es presión al nivel del mar.
    alta = ploteo.modelo("AAXX 10124 87047 21/58 82599 00105 10250 20150 39880 47758 58012=")
    assert "pnm" not in alta
    assert alta["viento"] == (250, 105.0)                 # ff=99 -> grupo 00fff, iw=4: nudos
    assert alta["tend"] == -1.2                           # a=8: bajó
    assert ploteo.modelo("AAXX 10124 87047 21/58 80000 10250=")["viento"] == (0.0, 0.0)    # calma
    assert "viento" not in ploteo.modelo("AAXX 10124 87047 21/58 89910 10250=")           # dd 99: variable
    assert ploteo.modelo("AAXX 10121 87593 NIL=") is None
    assert "pnm" not in ploteo.modelo("AAXX 10121 87593 32970 72106 10142 49200=")         # 920 hPa: mal transmitida
    assert ploteo.modelo("AAXX 10121 87593 32970 72106 49990=")["pnm"] == 999.0


def _mensaje(omm, pnm, t=20.0):
    s = lambda v: f"{0 if v >= 0 else 1}{abs(round(v * 10)):03d}"
    return f"AAXX 09124 {omm} 11/70 52010 1{s(t)} 2{s(t - 5)} 3{int(pnm * 10) % 10000:04d} 4{int(pnm * 10) % 10000:04d} 52010 70282 85300="


def _texto(n=40, ts=TS, base=1010.0):
    """n estaciones reales de Argentina con una baja en el centro."""
    lineas = []
    for omm, (lat, lon, _) in list((k, v) for k, v in ploteo.ubicaciones().items() if k.startswith("87"))[:n]:
        pnm = base - 12 * math.exp(-((lat + 35) ** 2 + (lon + 62) ** 2) / 20)
        lineas.append(f"{omm},{ts:%Y,%m,%d,%H,%M},{_mensaje(omm, pnm)}")
    return "\n".join(lineas) + "\n"


def test_estaciones_hora_y_ubicacion():
    texto = _texto(5) + "87593,2026,12,09,09,00," + _mensaje("87593", 1000) + "\n" \
        + "99999,2026,12,09,12,00," + _mensaje("99999", 1000) + "\n"     # sin ubicación conocida
    lista = ploteo.estaciones(texto, TS)
    assert len(lista) == 5 and all(e["lat"] < -20 for e in lista)


@pytest.fixture
def region():
    pytest.importorskip("metpy")
    return (-66.0, -53.0, -40.0, -29.0)


def test_capas_del_mismo_tamano_y_georef(region):
    """Las capas se apilan en el visor: si no miden lo mismo, no coinciden."""
    from PIL import Image
    lista = ploteo.estaciones(_texto(), TS)
    a = Image.open(io.BytesIO(ploteo.dibujar_estaciones(lista, region, 700, "prueba")))
    b = Image.open(io.BytesIO(ploteo.dibujar_isobaras(lista, region, 700)))
    assert a.size == b.size and a.size[0] == 700 and a.mode == "RGBA"
    assert b.getchannel("A").getextrema()[1] > 0          # hay isobaras dibujadas
    # La georreferencia del visor cae donde el dibujo pone cada lugar.
    import cartopy.crs as ccrs
    fig, ax = ploteo._figura(region, 700)
    fig.canvas.draw()
    g = ploteo.georef(region)
    for lon, lat in ((-57.9, -34.97), (-65, -39), (-54, -30)):
        x, y = ax.projection.transform_point(lon, lat, ccrs.PlateCarree())
        px, py = ax.transData.transform((x, y))
        merc = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
        assert abs(px / 700 - (g["ax"] * lon + g["bx"])) < 0.003
        assert abs(1 - py / a.size[1] - (g["ay"] * merc + g["by"])) < 0.003


def test_vuelta_baja_dibuja_y_redibuja(region, tmp_path, monkeypatch):
    pedidos = []
    respuesta = {"texto": _texto(30)}
    monkeypatch.setattr(ploteo, "bajar", lambda ts, bloques, sesion: pedidos.append((ts, tuple(bloques))) or respuesta["texto"])
    monkeypatch.setattr(ploteo, "dibujar_fondo", lambda region, ancho: _png_chico())   # sin Natural Earth
    monkeypatch.setattr(descarga.time, "sleep", lambda s: None)
    p = {"id": "plo", "nombre": "Ploteo", "fuente": "ploteo", "region": list(region), "horas_utc": [12],
         "bloques": [87, 86], "ancho_px": 500}
    ahora = TS + timedelta(hours=2)                       # ya pasaron los 90 min de espera
    assert descarga._correr_ploteo([p], tmp_path, None, desde=TS - timedelta(hours=1), ahora=ahora) == 1
    assert pedidos == [(TS, ("86", "87"))]
    assert archivo.existe(tmp_path, "plo", TS) and archivo.ruta_capa(tmp_path, "plo", TS, "isobaras").exists()
    assert ploteo.ruta_synop(tmp_path, TS).exists() and archivo.fondo(tmp_path, ploteo.nombre_fondo(p))
    # Otra vuelta antes de las 4 h: ya está, no pide nada.
    assert descarga._correr_ploteo([p], tmp_path, None, desde=TS - timedelta(hours=1), ahora=ahora + timedelta(hours=1)) == 0
    assert len(pedidos) == 1
    # A las 4 h se vuelve a bajar UNA vez; llegaron más estaciones: se redibuja.
    respuesta["texto"] = _texto(45)
    tarde = TS + timedelta(hours=5)
    assert descarga._correr_ploteo([p], tmp_path, None, desde=TS - timedelta(hours=1), ahora=tarde) == 1
    assert len(ploteo.estaciones(ploteo.ruta_synop(tmp_path, TS).read_text(), TS)) == 45
    # Y no más: el archivo ya es "de después de las 4 h".
    assert descarga._correr_ploteo([p], tmp_path, None, desde=TS - timedelta(hours=1), ahora=tarde + timedelta(hours=1)) == 0
    assert len(pedidos) == 2


def test_redibujo_con_menos_estaciones_se_queda_la_primera(region, tmp_path, monkeypatch):
    respuesta = {"texto": _texto(30)}
    monkeypatch.setattr(ploteo, "bajar", lambda ts, bloques, sesion: respuesta["texto"])
    monkeypatch.setattr(ploteo, "dibujar_fondo", lambda region, ancho: _png_chico())
    monkeypatch.setattr(descarga.time, "sleep", lambda s: None)
    p = {"id": "plo", "nombre": "Ploteo", "fuente": "ploteo", "region": list(region), "horas_utc": [12], "ancho_px": 500}
    descarga._correr_ploteo([p], tmp_path, None, desde=TS - timedelta(hours=1), ahora=TS + timedelta(hours=2))
    respuesta["texto"] = _texto(3)                        # Ogimet falló a medias
    assert descarga._correr_ploteo([p], tmp_path, None, desde=TS - timedelta(hours=1), ahora=TS + timedelta(hours=5)) == 0
    assert len(ploteo.estaciones(ploteo.ruta_synop(tmp_path, TS).read_text(), TS)) == 30


def _png_chico():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(b, format="PNG")
    return b.getvalue()


def test_web_capas_fondo_y_georef(cliente, tmp_path, monkeypatch):
    from meteo.web import app as web
    cfg = tmp_path / "cartas.yaml"
    cfg.write_text("productos:\n  - {id: plo, nombre: Ploteo, nivel: Superficie, fuente: ploteo, "
                   "region: [-66, -53, -40, -29]}\n")
    monkeypatch.setattr(web, "CARTAS_CONFIG", str(cfg))
    monkeypatch.setattr(web, "ARCHIVO_DIR", str(tmp_path))
    # La carpeta de /cartas-img se fija al arrancar la app: se apunta a la del test.
    estaticos = next(r.app for r in web.app.routes if getattr(r, "path", "") == "/cartas-img")
    monkeypatch.setattr(estaticos, "directory", str(tmp_path / "cartas"))
    monkeypatch.setattr(estaticos, "all_directories", [str(tmp_path / "cartas")])
    png = _png_chico()
    p = {"id": "plo", "region": [-66, -53, -40, -29]}
    archivo.guardar(tmp_path, "plo", TS, png)
    archivo.guardar_fondo(tmp_path, ploteo.nombre_fondo(p), png)
    r = {x["id"]: x for x in cliente.get("/api/cartas", params={"ts": "2026-12-09T12:00Z"}).json()["productos"]}["plo"]
    assert r["url"].endswith("plo_2026120912.png") and r["fondo"].startswith("/cartas-img/_fondos/ploteo_plo_")
    assert r["capas"] == {}                               # sin isobaras guardadas: no se ofrece el botón
    archivo.guardar_capa(tmp_path, "plo", TS, "isobaras", png)
    r = {x["id"]: x for x in cliente.get("/api/cartas", params={"ts": "2026-12-09T12:00Z"}).json()["productos"]}["plo"]
    assert r["capas"]["isobaras"] == "/cartas-img/_capas/plo/2026/12/plo_2026120912_isobaras.png"
    assert cliente.get(r["capas"]["isobaras"]).status_code == 200
    g = cliente.get("/api/cartas/georef").json()["plo"]
    assert g["tipo"] == "lineal" and g["y"] == "merc"


# ---------------------------------------------------------------------------
# El cartel de cada estación y la leyenda (cartas/simbolos.py)
# ---------------------------------------------------------------------------
LA_PLATA = ("AAXX 10121 87593 32970 72106 10142 20118 30138 40220 52010 60001 78082 83530 "
            "333 10187 20089 56999 82630=")


def test_detalle_en_castellano():
    from meteo.cartas import simbolos
    d = {f["dato"]: f["valor"] for f in simbolos.detalle(ploteo.modelo(LA_PLATA))}
    assert d["Temperatura"] == "14,2 °C"
    assert d["Punto de rocío"].startswith("11,8 °C (humedad 85 %")
    assert d["Presión al nivel del mar"] == "1022,0 hPa → en la carta: 220"
    assert d["Tendencia en 3 h"].startswith("+1,0 hPa · Subió")
    assert d["Viento"].startswith("del SSO (210°), 12 kt")
    assert d["Tiempo presente"] == "80 · Chaparrón de lluvia débil"
    assert d["Nubes bajas"].startswith("Estratocúmulos")
    assert d["Visibilidad"] == "20 km"                          # VV 70 -> 70 - 50 km
    assert simbolos.visibilidad(15) == "1,5 km" and simbolos.visibilidad(93) == "500 m"


def test_grupos_explica_cada_grupo():
    from meteo.cartas import simbolos
    g = dict(simbolos.grupos(LA_PLATA))
    assert g["10121"].startswith("Día 10, 12 UTC; viento en m/s")
    assert "Argentina" in g["87593"]
    assert g["40220"] == "Presión al nivel del mar: 1022,0 hPa"
    assert g["333"].startswith("Comienza la sección 3")
    assert g["10187"] == "Temperatura máxima: 18,7 °C"           # en la sección 3, el 1 es la máxima
    alta = dict(simbolos.grupos("AAXX 10124 87047 21/58 82599 00105 47758="))
    assert alta["47758"].startswith("Estación de altura: el nivel de 700 hPa")


def test_leyenda_completa():
    pytest.importorskip("metpy")
    from meteo.cartas import simbolos
    tablas = {t["id"]: t for t in simbolos.leyenda()}
    assert len(tablas["ww"]["filas"]) == 100 and tablas["ww"]["filas"][95][1]   # con su símbolo
    assert [f[0] for f in tablas["nubosidad"]["filas"]] == [str(i) for i in range(10)]
    assert simbolos.ruta_fuente().exists()


def test_zonas_caen_sobre_la_estacion(region):
    p = {"id": "plo", "region": list(region), "ancho_px": 700, "radio_km": 42}
    lista = ploteo.estaciones(_texto(), TS)
    z = ploteo.zonas(p, lista)
    assert 0 < len(z) <= len(lista)
    # Mismo cálculo que el dibujo: la caja de La Plata rodea su lugar en la imagen.
    import cartopy.crs as ccrs
    fig, ax = ploteo._figura(region, 700)
    fig.canvas.draw()
    alto = ploteo.alto_px(region, 700)
    assert alto == round(fig.get_size_inches()[1] * fig.dpi)
    for e in z[:5]:
        lat, lon, _ = ploteo.ubicaciones()[e["omm"]]
        x, y = ax.transData.transform(ax.projection.transform_point(lon, lat, ccrs.PlateCarree()))
        x1, y1, x2, y2 = e["caja"]
        assert x1 < x < x2 and y1 < alto - y < y2
        assert e["detalle"] and e["grupos"][0][0] == "AAXX" and e["enlace"].endswith(f"ind={e['omm']}&lang=es")


def test_vuelta_guarda_zonas_y_completa_las_viejas(region, tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(ploteo, "bajar", lambda ts, bloques, sesion: _texto(20))
    monkeypatch.setattr(ploteo, "dibujar_fondo", lambda region, ancho: _png_chico())
    monkeypatch.setattr(descarga.time, "sleep", lambda s: None)
    p = {"id": "plo", "nombre": "Ploteo", "fuente": "ploteo", "region": list(region), "horas_utc": [12], "ancho_px": 500}
    ahora = TS + timedelta(hours=2)
    descarga._correr_ploteo([p], tmp_path, None, desde=TS - timedelta(hours=1), ahora=ahora)
    zonas = archivo.ruta_areas(tmp_path, "plo", TS)
    assert json.loads(zonas.read_text())[0]["detalle"]
    # Una carta de antes (sin zonas): se agregan sin redibujar ni volver a pedir.
    zonas.unlink()
    monkeypatch.setattr(ploteo, "bajar", lambda *a: pytest.fail("no tenía que bajar"))
    monkeypatch.setattr(ploteo, "dibujar", lambda *a: pytest.fail("no tenía que redibujar"))
    assert descarga._correr_ploteo([p], tmp_path, None, desde=TS - timedelta(hours=1), ahora=ahora + timedelta(minutes=30)) == 0
    assert zonas.exists()


def test_web_leyenda_fuente_y_ejemplo(cliente):
    pytest.importorskip("metpy")
    assert {t["id"] for t in cliente.get("/api/cartas/ploteo/leyenda").json()} >= {"ww", "nubosidad", "CL", "tendencia"}
    f = cliente.get("/api/cartas/ploteo/simbolos.ttf")
    assert f.status_code == 200 and f.headers["content-type"] == "font/ttf"
    img = cliente.get("/api/cartas/ploteo/ejemplo.png")
    assert img.status_code == 200 and img.content[:4] == b"\x89PNG"


def _campo_prueba(n_faltan=0):
    """Estaciones reales (sin las de altura) con una baja en el centro del país."""
    lista = []
    for omm, (lat, lon, alt) in ploteo.ubicaciones().items():
        if omm[:2] in ("87", "86", "85", "83") and alt < 800:
            lista.append({"omm": omm, "lat": lat, "lon": lon,
                          "pnm": 1012 - 14 * math.exp(-((lat + 38) ** 2 + (lon + 64) ** 2) / 25)})
    return lista


def test_isobaras_cubren_la_patagonia_y_no_el_mar_abierto():
    pytest.importorskip("metpy")
    import numpy as np
    import cartopy.crs as ccrs
    region = (-76.0, -48.0, -56.0, -21.0)
    gx, gy, p, proy = ploteo.campo_presion(_campo_prueba(), region)
    ll = ccrs.PlateCarree().transform_points(proy, gx.ravel(), gy.ravel())
    def valor(lon, lat):
        i = np.argmin((ll[:, 0] - lon) ** 2 + (ll[:, 1] - lat) ** 2)
        return p.ravel()[i]
    assert np.isfinite(valor(-68, -47))           # Patagonia (estaciones ralas): antes quedaba vacía
    assert np.isfinite(valor(-60, -40))           # el golfo, cerca de la costa
    assert np.isnan(valor(-49, -54))              # mar abierto, lejos de todo
    assert abs(valor(-64, -38) - 998) < 2         # el centro de la baja (1012 - 14)


def test_control_de_calidad_descarta_una_presion_mal_transmitida():
    pytest.importorskip("metpy")
    import numpy as np
    import cartopy.crs as ccrs
    region = (-66.0, -53.0, -40.0, -29.0)
    bien = _campo_prueba()
    mal = bien + [{"omm": "x", "lat": -34.6, "lon": -60.9, "pnm": 1035.0}]
    _, _, p1, _ = ploteo.campo_presion(bien, region)
    gx, gy, p2, proy = ploteo.campo_presion(mal, region)
    assert np.nanmax(np.abs(p1 - p2)) < 0.5      # la de 1035 hPa no armó un "ojo de buey"
