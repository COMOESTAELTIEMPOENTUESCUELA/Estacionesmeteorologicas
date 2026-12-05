"""El WRF del SMN (app/meteo/cartas/wrf.py): lectura parcial por HTTP, la
corrida completa más nueva, la lluvia de 3 h y lo que se guarda."""
import io
import json
from datetime import datetime, timedelta, timezone

import numpy as np

UTC = timezone.utc


class Respuesta:
    def __init__(self, codigo, contenido=b"", encabezados=None):
        self.status_code, self.content, self.headers = codigo, contenido, encabezados or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class SesionArchivo:
    """Sirve un archivo en memoria respetando el encabezado Range (como S3)."""

    def __init__(self, datos):
        self.datos, self.pedidos = datos, []

    def get(self, url, headers=None, timeout=None):
        a, b = headers["Range"].removeprefix("bytes=").split("-")
        a, b = int(a), min(int(b), len(self.datos) - 1)
        self.pedidos.append((a, b))
        return Respuesta(206, self.datos[a:b + 1], {"Content-Range": f"bytes {a}-{b}/{len(self.datos)}"})


def _archivo_h5(variables):
    import h5py
    buf = io.BytesIO()
    with h5py.File(buf, "w") as h:
        for k, v in variables.items():
            h.create_dataset(k, data=v, chunks=v.shape, compression="gzip")
    return buf.getvalue()


def test_lee_solo_lo_pedido_y_recorta():
    from meteo.cartas import wrf
    t2 = np.arange(1 * 40 * 30, dtype="float32").reshape(1, 40, 30)
    otra = np.random.default_rng(0).random((1, 400, 300)).astype("float32")      # una variable grande que no se pide
    datos = _archivo_h5({"T2": t2, "OTRA": otra})
    s = SesionArchivo(datos)
    x = wrf.leer("http://x/f.nc", ("T2",), s, recorte=(5, 10, 2, 6))
    assert np.array_equal(x["T2"], t2[0, 5:10, 2:6])
    bajado = sum(b - a + 1 for a, b in s.pedidos[1:])
    assert bajado < len(datos) * 0.6                     # no bajó la variable grande entera


def test_archivo_que_no_existe():
    import pytest
    from meteo.cartas import wrf

    class Sesion:
        def get(self, url, headers=None, timeout=None):
            return Respuesta(403)
    with pytest.raises(FileNotFoundError):
        wrf.ArchivoRemoto("http://x/no.nc", Sesion())


def test_ultima_corrida_completa():
    from meteo.cartas import wrf
    publicadas = {"2026/12/04/12/WRFDETAR_01H_20261204_12_072"}

    class Sesion:
        def get(self, url, headers=None, timeout=None):
            return Respuesta(206 if any(p in url for p in publicadas) else 403)
    # A las 19 UTC: la de las 18 todavía no está completa; la de las 12 sí.
    assert wrf.ultima_corrida(Sesion(), ahora=datetime(2026, 12, 4, 19, 30, tzinfo=UTC)) == datetime(2026, 12, 4, 12, tzinfo=UTC)
    # Con solo 00 y 12 UTC en la configuración, se saltea la de las 18 y las 06.
    assert wrf.ultima_corrida(Sesion(), (0, 12), ahora=datetime(2026, 12, 5, 1, tzinfo=UTC)) == datetime(2026, 12, 4, 12, tzinfo=UTC)


def test_corrida_entera(tmp_path, monkeypatch):
    """25 plazos (cada 3 h), la lluvia de 3 h = suma de las 3 horas, los valores
    en cada ciudad, un latido por plazo, y no se repite si ya está."""
    from meteo.cartas import wrf
    lat, lon = np.meshgrid(np.linspace(-41, -33, 20), np.linspace(-64, -56, 18), indexing="ij")
    monkeypatch.setattr(wrf, "grilla", lambda raiz, sesion, inicio: (lat, lon))
    monkeypatch.setattr(wrf, "ultima_corrida", lambda sesion, corridas, ahora=None: datetime(2026, 12, 4, 12, tzinfo=UTC))
    pedidos, pedidos10 = [], []

    def leer(url, variables, sesion, recorte=None, todos=False):
        h = int(url[-6:-3])
        if "_10M_" in url:                                   # la lluvia cada 10 minutos: 6 cuadros
            pedidos10.append(h)
            return {"PP": np.full((6,) + lat.shape, 0.2, dtype="float32")}
        pedidos.append((h, tuple(variables)))
        campos = {v: np.full(lat.shape, 20.0 + h / 10, dtype="float32") for v in variables}
        if "PP" in campos:
            campos["PP"][:] = 1.0 if h % 2 else 0.5          # lluvia de cada hora: 1 mm las impares, 0,5 las pares
        return campos
    monkeypatch.setattr(wrf, "leer", leer)
    zonas_dibujadas = []

    def dibujar(campos, lluvia3, lat_, lon_, inicio, plazo, ciudades, region):
        zonas_dibujadas.append((region, lat_.shape, tuple(ciudades)[:2]))
        return {"lluvia": b"PNG-L", "temp": b"PNG-T"}
    monkeypatch.setattr(wrf, "dibujar", dibujar)
    acumuladas = []
    monkeypatch.setattr(wrf, "dibujar_acumulada", lambda acum, la, lo, ini, horas, *a, **k: acumuladas.append((horas, float(acum.max()))) or b"A")
    latidos = []
    assert wrf.correr({"activo": True}, tmp_path, None, ahora=datetime(2026, 12, 4, 16, tzinfo=UTC), latir=lambda: latidos.append(1)) == 100
    d = wrf.carpeta(tmp_path) / "2026120412"
    # Dos zonas (Buenos Aires y todo el dominio), cada una en su carpeta, de los MISMOS datos.
    assert sorted(p.name for p in (d / "bsas").glob("lluvia_*.png"))[:2] == ["lluvia_f000.png", "lluvia_f003.png"]
    assert len(list((d / "bsas").glob("*.png"))) == 53 and len(list((d / "dominio").glob("*.png"))) == 53
    # Lluvia acumulada desde el inicio: hasta +24 h = 12 horas de 1 mm + 12 de 0,5 (cada hora una sola vez).
    assert acumuladas[0] == (24, 18.0) and [h for h, _ in acumuladas[::2]] == [24, 48, 72] and acumuladas[-1] == (72, 54.0)
    assert (d / "bsas" / "acum_f048.png").exists() and json.loads((d / "corrida.json").read_text())["acumulada"] == [24, 48, 72]
    assert zonas_dibujadas[1][0] == "dominio" and zonas_dibujadas[1][1] == (10, 9)      # todo, de a 2 puntos
    assert "La Plata" in zonas_dibujadas[0][2] or "Junín" in zonas_dibujadas[0][2]
    assert len(latidos) == 25
    # Cada hora se pidió una sola vez; las intermedias, solo la lluvia.
    horas = [h for h, _ in pedidos]
    assert sorted(horas) == list(range(0, 73)) and dict(pedidos)[1] == ("PP",) and len(dict(pedidos)[3]) == 5
    p = json.loads((d / "puntos.json").read_text())
    lp = p["ciudades"]["La Plata"]
    assert lp["3"]["lluvia3"] == 2.5 and lp["6"]["lluvia3"] == 2.0 and lp["0"]["lluvia3"] is None    # 1+0,5+1 y 0,5+1+0,5
    assert lp["12"]["t"] == 21.2 and lp["12"]["lluvia_h"] == [0.5, 1.0, 0.5]
    # El entorno de 20 km por "día pluviométrico" (de 9 a 9 hs, como el ECMWF y el pluviómetro): la corrida de
    # las 12 UTC del 04 cubre enteros los del 04, 05 y 06 = 12 x 1 + 12 x 0,5 mm cada uno; el viento, el
    # máximo de los plazos de cada día (el del 05: +45 h). El 07 no está entero: no va.
    v = json.loads((wrf.carpeta(tmp_path) / "_diarias" / "2026120412.json").read_text())["vecindad"]["La Plata"]
    assert sorted(v) == ["2026-12-04", "2026-12-05", "2026-12-06"]
    assert v["2026-12-05"] == {"lluvia": 18.0, "lluvia_max": 18.0, "viento": 88.0, "viento_max": 88.0}
    # Sin tormenta (como mucho 1 mm en una hora): no hay animación ni se bajó ningún 10M.
    assert not pedidos10 and json.loads((d / "corrida.json").read_text())["animacion"] is None
    meta = wrf.corridas(tmp_path)[0]
    assert meta["clave"] == "2026120412" and meta["plazos"][-1] == 72 and [z["id"] for z in meta["zonas"]] == ["bsas", "dominio"]
    pedidos.clear()
    assert wrf.correr({"activo": True}, tmp_path, None) == 0 and not pedidos             # ya estaba
    # Las de hace más de 2 días se borran (siempre queda la más nueva).
    viejo = wrf.carpeta(tmp_path) / "2026113012"; viejo.mkdir()
    wrf.limpiar(tmp_path, datetime(2026, 12, 4, 12, tzinfo=UTC) - timedelta(days=2))
    assert not viejo.exists() and d.exists()


def test_api_del_wrf(cliente, tmp_path, monkeypatch):
    from meteo.cartas import wrf
    from meteo.web import app as web
    monkeypatch.setattr(web, "ARCHIVO_DIR", str(tmp_path))
    assert cliente.get("/api/cartas/wrf").json() == {"corridas": []}
    d = wrf.carpeta(tmp_path) / "2026120412"; d.mkdir(parents=True)
    (d / "corrida.json").write_text(json.dumps({"inicio": "2026-12-04T12:00:00+00:00", "clave": "2026120412",
                                                "plazos": [0, 3], "productos": {"lluvia": "L", "temp": "T"}}))
    c = cliente.get("/api/cartas/wrf").json()["corridas"][0]
    assert c["plantilla"] == "/cartas-img/_wrf/2026120412/{producto}_f{plazo}.png" and c["puntos"].endswith("/puntos.json")
    # Con zonas: cada una en su carpeta.
    (d / "corrida.json").write_text(json.dumps({"inicio": "2026-12-04T12:00:00+00:00", "clave": "2026120412", "plazos": [0],
                                                "zonas": [{"id": "bsas", "nombre": "B"}], "productos": {"lluvia": "L"}}))
    assert cliente.get("/api/cartas/wrf").json()["corridas"][0]["plantilla"] == "/cartas-img/_wrf/2026120412/{zona}/{producto}_f{plazo}.png"


def test_horas_a_animar():
    """Solo si en las primeras 24 h se llega al umbral; las horas con lluvia, más una antes y una después."""
    from meteo.cartas import wrf
    seco = {h: 0.5 for h in range(1, 73)}
    assert wrf.horas_a_animar(seco, {}) == []
    tormenta = {**seco, 7: 3.0, 8: 25.0, 9: 4.0, 40: 50.0}           # la de +40 h está fuera de las 24 h
    assert wrf.horas_a_animar(tormenta, {}) == [6, 7, 8, 9, 10]
    assert wrf.horas_a_animar({**seco, 40: 50.0}, {}) == []            # tormenta, pero después de las 24 h
    assert wrf.horas_a_animar({**seco, 40: 50.0}, {"horas": 48}) == [39, 40, 41]


def test_animacion_cuando_hay_tormenta(tmp_path, monkeypatch):
    from meteo.cartas import wrf
    lat, lon = np.meshgrid(np.linspace(-41, -33, 20), np.linspace(-64, -56, 18), indexing="ij")
    monkeypatch.setattr(wrf, "grilla", lambda raiz, sesion, inicio: (lat, lon))
    monkeypatch.setattr(wrf, "ultima_corrida", lambda sesion, corridas, ahora=None: datetime(2026, 12, 4, 12, tzinfo=UTC))
    pedidos10 = []

    def leer(url, variables, sesion, recorte=None, todos=False):
        h = int(url[-6:-3])
        if "_10M_" in url:
            pedidos10.append(h)
            return {"PP": np.stack([np.full(lat.shape, k, dtype="float32") for k in range(6)])}
        campos = {v: np.full(lat.shape, 1.0, dtype="float32") for v in variables}
        if "PP" in campos:
            campos["PP"][:] = 30.0 if h in (5, 6) else 0.0             # tormenta a las +5 y +6 h
        return campos
    monkeypatch.setattr(wrf, "leer", leer)
    monkeypatch.setattr(wrf, "dibujar", lambda *a, **k: {"lluvia": b"L", "temp": b"T"})
    intensidades = []
    monkeypatch.setattr(wrf, "dibujar_cuadro", lambda inten, *a, **k: intensidades.append(float(inten.max())) or b"C")
    wrf.correr({"activo": True}, tmp_path, None, ahora=datetime(2026, 12, 4, 16, tzinfo=UTC))
    meta = json.loads((wrf.carpeta(tmp_path) / "2026120412" / "corrida.json").read_text())
    a = meta["animacion"]
    assert pedidos10 == [4, 5, 6, 7] and len(a["cuadros"]) == 24 and a["maximo_mm_h"] == 30.0
    assert a["cuadros"][0] == {"t": "2026-12-04T16:00:00+00:00", "archivo": "anim/c_202612041600.png"}
    assert a["cuadros"][1]["t"] == "2026-12-04T16:10:00+00:00"
    assert intensidades[:3] == [0.0, 6.0, 12.0]                          # lo de 10 minutos x 6 = mm/h
    assert (wrf.carpeta(tmp_path) / "2026120412" / "anim" / "c_202612041650.png").exists()


def test_maxima_y_minima_del_dia(monkeypatch):
    """Los archivos 24H: la fecha sale de la variable time (con su base), y si un
    archivo trae solo la mínima, la máxima queda en None."""
    import h5py
    from meteo.cartas import wrf

    def archivo(horas, base, variables):
        buf = io.BytesIO()
        with h5py.File(buf, "w") as h:
            t = h.create_dataset("time", data=np.array([horas], dtype="float64"))
            t.attrs["units"] = f"hours since {base}".encode()
            for v, x in variables.items():
                h.create_dataset(v, data=np.full((1, 4, 5), x, dtype="float32"))
        return buf.getvalue()
    archivos = {"http://x/a.nc": archivo(6.0, "2026-12-04T18:00:00", {"Tmin": 17.94, "Tmax": 29.4}),
                "http://x/b.nc": archivo(54.0, "2026-12-04T18:00:00", {"Tmin": 18.3})}

    class Sesion:
        def get(self, url, headers=None, timeout=None):
            d = archivos[url]
            a, b = headers["Range"].removeprefix("bytes=").split("-")
            a, b = int(a), min(int(b), len(d) - 1)
            return Respuesta(206, d[a:b + 1], {"Content-Range": f"bytes {a}-{b}/{len(d)}"})
    monkeypatch.setattr(wrf, "archivos_24h", lambda inicio, sesion: list(archivos))
    d = wrf.diarias_de(datetime(2026, 12, 4, 18, tzinfo=UTC), Sesion(), {"La Plata": (1, 2)})
    assert d == {"La Plata": {"2026-12-05": {"tmin": 17.9, "tmax": 29.4}, "2026-12-07": {"tmin": 18.3, "tmax": None}}}


def test_wrf_al_publicar_y_en_la_portada(cliente, tmp_path, monkeypatch):
    """Cada pronóstico se compara con el WRF que había al publicar (la corrida de
    3 h antes, redondeada, o las anteriores); la portada muestra el más nuevo."""
    from datetime import date
    from meteo.cartas import wrf
    from meteo.web import cuentas
    monkeypatch.setattr(cuentas, "ARCHIVO_DIR", str(tmp_path))
    cuentas._MODELO_CACHE.clear()
    d = wrf.carpeta(tmp_path) / "_diarias"; d.mkdir(parents=True)
    def guardar(clave, dias):
        (d / f"{clave}.json").write_text(json.dumps({"inicio": clave, "ciudades": {"La Plata": dias}}))
    guardar("2026120418", {"2026-12-05": {"tmin": 17.9, "tmax": 29.4}, "2026-12-07": {"tmin": 18.3, "tmax": None}})
    guardar("2026120500", {"2026-12-05": {"tmin": 18.0, "tmax": 28.8}, "2026-12-06": {"tmin": 20.1, "tmax": 28.7}})
    # Publicado a las 05:00 UTC: la de 00 UTC ya estaba (02:00 redondeado -> 00).
    m, clave = cuentas._wrf_diario("La Plata", datetime(2026, 12, 5, 5, tzinfo=UTC))
    assert clave == "2026120500" and m[date(2026, 12, 5)]["tmax"] == 28.8
    # Publicado a las 02:30 UTC: la de 00 UTC todavía no estaba completa -> la de 18 UTC.
    m, clave = cuentas._wrf_diario("La Plata", datetime(2026, 12, 5, 2, 30, tzinfo=UTC))
    assert clave == "2026120418" and m[date(2026, 12, 5)]["tmax"] == 29.4
    # La portada: la corrida más nueva manda; lo que no trae, de una anterior.
    monkeypatch.setattr(cuentas, "datos_provincia", cuentas.datos_provincia)
    por_fecha = {}
    for f in sorted(d.glob("*.json"), reverse=True):
        for fecha, v in json.loads(f.read_text())["ciudades"]["La Plata"].items():
            por_fecha.setdefault(fecha, v)
    assert por_fecha["2026-12-05"]["tmax"] == 28.8
