"""Pronóstico determinístico del ECMWF con las cartas del GFS: índice, traducción
de nombres y unidades, descarga por partes y una corrida completa (2 plazos)."""
import json
from datetime import datetime, timezone

import numpy as np
import pytest

UTC = timezone.utc
INICIO = datetime(2026, 12, 27, 0, tzinfo=UTC)


def _grib(valor_fn, paso=2.0):
    """Un mensaje GRIB2 global (-180..180, de norte a sur) como los del ECMWF abierto."""
    eccodes = pytest.importorskip("eccodes")
    ni, nj = int(360 / paso), int(180 / paso) + 1
    gid = eccodes.codes_grib_new_from_samples("regular_ll_sfc_grib2")
    for k, v in {"Ni": ni, "Nj": nj, "latitudeOfFirstGridPointInDegrees": 90, "longitudeOfFirstGridPointInDegrees": -180,
                 "latitudeOfLastGridPointInDegrees": -90, "longitudeOfLastGridPointInDegrees": 180 - paso,
                 "iDirectionIncrementInDegrees": paso, "jDirectionIncrementInDegrees": paso, "jScansPositively": 0}.items():
        eccodes.codes_set(gid, k, v)
    lat = np.arange(90, -90.1, -paso)[:, None]
    lon = np.arange(-180, 180, paso)[None, :]
    eccodes.codes_set_values(gid, np.broadcast_to(valor_fn(lat, lon), (nj, ni)).ravel().astype(float))
    m = eccodes.codes_get_message(gid)
    eccodes.codes_release(gid)
    return m


def _valor(param, nivel, plazo):
    onda = lambda la, lo: np.sin(np.radians(lo * 3)) * np.cos(np.radians(la * 2))
    alt = {"1000": 100, "850": 1450, "700": 3000, "500": 5600}
    return {
        "msl": lambda la, lo: 101300 + 1500 * onda(la, lo), "sp": lambda la, lo: 100000 + 0 * la * lo,
        "10u": lambda la, lo: 5 * onda(la, lo), "10v": lambda la, lo: 3 * onda(la, lo),
        "tp": lambda la, lo: 0.002 * plazo / 6 + 0 * la * lo,          # 2 mm cada 6 h, acumulada (en metros)
        "t": lambda la, lo: 270 + 10 * onda(la, lo), "r": lambda la, lo: 60 + 30 * onda(la, lo),
        "vo": lambda la, lo: 0 * la * lo, "w": lambda la, lo: -1.0 * onda(la, lo),
        "gh": lambda la, lo: alt.get(nivel, 0) + 60 * onda(la, lo),
        "u": lambda la, lo: 20 + 30 * onda(la, lo), "v": lambda la, lo: 10 * onda(la, lo),
        "q": lambda la, lo: 0.008 + 0.004 * onda(la, lo),
    }[param]


class Sesion:
    """Sirve el .index y el .grib2 de cada plazo (con Range), como el bucket."""
    def __init__(self, plazos, con_ivt=False, sacar=(), con_503=0):
        from meteo.cartas import ecmwf_det
        self.archivos, self.pedidos, self.con_503 = {}, [], con_503
        for plazo in plazos:
            datos, lineas = b"", []
            for (param, lev, nivel) in ecmwf_det.pedidos(con_ivt):
                if param in sacar:
                    continue
                m = _grib(_valor(param, nivel, plazo))
                x = {"param": param, "levtype": lev, "step": str(plazo), "_offset": len(datos), "_length": len(m)}
                if nivel:
                    x["levelist"] = nivel
                lineas.append(json.dumps(x))
                datos += m
            self.archivos[ecmwf_det.url(INICIO, plazo, "index")] = "\n".join(lineas).encode()
            self.archivos[ecmwf_det.url(INICIO, plazo, "grib2")] = datos

    def get(self, url, headers=None, timeout=None):
        self.pedidos.append(url)
        url = url.replace("https://storage.googleapis.com/ecmwf-open-data", "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com")
        cuerpo = self.archivos.get(url)
        if self.con_503 and "amazonaws" in self.pedidos[-1]:     # Amazon pide "más despacio"
            self.con_503 -= 1
            return type("R", (), {"status_code": 503, "content": b"", "text": ""})()

        class R:
            pass
        r = R()
        r.status_code = 404 if cuerpo is None else 206 if headers else 200
        if cuerpo is not None and headers and headers.get("Range"):
            a, b = headers["Range"].split("=")[1].split("-")
            cuerpo = cuerpo[int(a):int(b) + 1]
        r.content = cuerpo or b""
        r.text = r.content.decode("latin-1")
        r.raise_for_status = lambda: None if r.status_code < 400 else (_ for _ in ()).throw(RuntimeError(r.status_code))
        return r


def test_indice_pedidos_y_traduccion():
    from meteo.cartas import ecmwf_det
    from meteo.cartas.gfs import Campo
    idx = ('{"param": "msl", "levtype": "sfc", "_offset": 0, "_length": 10}\n'
           '{"param": "gh", "levtype": "pl", "levelist": "500", "_offset": 10, "_length": 20}\nbasura')
    assert ecmwf_det.leer_indice(idx) == {("msl", "sfc", None): (0, 10), ("gh", "pl", "500"): (10, 20)}
    assert len(ecmwf_det.pedidos()) == 20 and len(ecmwf_det.pedidos(con_ivt=True)) == 40    # el IVT: q, u y v en 8 niveles
    assert ecmwf_det.url(INICIO, 24, "index").endswith("/20261227/00z/ifs/0p25/oper/20261227000000-24h-oper-fc.index")
    lat, lon = np.array([-30.0, -60.0]), np.array([-60.0])
    crudos = {("VO", "500 mb"): Campo(lat, lon, np.zeros((2, 1))), ("TP", "acumulada"): Campo(lat, lon, np.full((2, 1), 0.010))}
    campos, tp = ecmwf_det.traducir(crudos, tp_anterior=Campo(lat, lon, np.full((2, 1), 0.004)))
    f = 2 * 7.2921e-5 * np.sin(np.radians(lat))
    assert np.allclose(campos[("ABSV", "500 mb")].valores[:, 0], f)      # relativa 0 -> absoluta = f
    assert np.allclose(campos[("APCP", "surface")].valores, 6.0)          # (10 - 4) mm en 6 h
    assert ("APCP", "surface") not in ecmwf_det.traducir(crudos)[0]       # plazo 0: sin lluvia


def test_bajar_avisa_si_faltan_campos():
    from meteo.cartas import ecmwf_det
    s = Sesion([0], sacar=("w",))
    with pytest.raises(KeyError, match="w"):
        ecmwf_det.bajar(INICIO, 0, s, (-125, 15, -70, 15))
    with pytest.raises(FileNotFoundError):
        ecmwf_det.bajar(INICIO, 6, s, (-125, 15, -70, 15))


def test_corrida_completa(tmp_path, monkeypatch):
    from meteo.cartas import ecmwf_det, pronostico
    monkeypatch.setattr(ecmwf_det, "PLAZOS", [0, 6])
    monkeypatch.setattr(ecmwf_det, "ESPERAS", (0, 0, 0))
    monkeypatch.setattr(ecmwf_det, "PAUSA_S", 0)
    s = Sesion([0, 6], con_503=3)            # los primeros pedidos a Amazon dan 503: se reintenta (y se usa la copia de Google)
    productos = [{"id": f"ecmwf_pro_{c}", "carta": c} for c in ("mslp_jet", "850_thetae", "ivt", "500_vort", "pcpn_850t")]
    n = ecmwf_det.correr({"ivt": False}, productos, tmp_path, s, ahora=datetime(2026, 12, 27, 10, tzinfo=UTC))
    assert n == 2 * 4                                        # sin la del IVT (apagada)
    d = pronostico.leer(tmp_path, "ecmwf_pro_pcpn_850t")
    assert d["inicio"] == INICIO.isoformat() and [c["plazo_h"] for c in d["cuadros"]] == [0, 6] and d["modelo"] == "ECMWF"
    png = (pronostico.carpeta(tmp_path, "ecmwf_pro_pcpn_850t") / d["cuadros"][1]["archivo"]).read_bytes()
    assert png[:4] == b"\x89PNG"
    assert pronostico.leer(tmp_path, "ecmwf_pro_ivt") is None
    assert any("googleapis" in u for u in s.pedidos)          # después del 503 se pidió a la copia de Google
    # Ya está al día: no baja nada más que el chequeo de la última corrida.
    s.pedidos.clear()
    assert ecmwf_det.correr({}, productos, tmp_path, s, ahora=datetime(2026, 12, 27, 10, tzinfo=UTC)) == 0
    assert all(".index" in u for u in s.pedidos)


def test_pedir_reintenta_y_se_rinde():
    from meteo.cartas import ecmwf_det
    with pytest.raises(RuntimeError, match="503"):
        ecmwf_det._pedir(type("S", (), {"get": lambda self, u, **k: type("R", (), {"status_code": 503})()})(),
                         ecmwf_det.url(INICIO, 0, "index"), esperas=(0, 0))
    r = ecmwf_det._pedir(Sesion([0], con_503=1), ecmwf_det.url(INICIO, 0, "index"), esperas=(0,))
    assert r.status_code == 200 and b"msl" in r.content


def test_api_elige_el_modelo(cliente):
    assert cliente.get("/api/cartas/pronostico", params={"modelo": "otro"}).status_code == 400
    d = cliente.get("/api/cartas/pronostico", params={"modelo": "ecmwf"}).json()
    assert d["modelo"] == "ecmwf" and set(d["modelos"]) == {"gfs", "ecmwf"}
    assert all(p["id"].startswith("ecmwf_") for p in d["productos"])
