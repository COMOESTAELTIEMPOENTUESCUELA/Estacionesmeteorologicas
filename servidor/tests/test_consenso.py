"""El consenso de los modelos (app/meteo/cartas/consenso.py): estadísticos,
posiciones, bifurcación, etiquetas, lectura de las fuentes y la API."""
import json
from datetime import date, datetime, timedelta, timezone

UTC = timezone.utc


def test_percentiles_y_posicion():
    from meteo.cartas import consenso as c
    xs = list(range(1, 32))                               # 31 miembros: 1..31
    r = c.resumen(xs)
    assert r == {"p10": 4.0, "p25": 8.5, "p50": 16.0, "p75": 23.5, "p90": 28.0, "n": 31}
    pct, z = c.posicion(16, xs)
    assert pct == 50 and z == 0.0
    pct, z = c.posicion(40, xs)                           # más que todos
    assert pct == 100 and z == round(24 / (15 / 1.349), 1)
    assert c.posicion(10, [1, 2]) == (None, None)         # pocos miembros
    assert c.frac_lluvia([0, 0.5, 1, 3]) == 50


def test_bifurcacion():
    from meteo.cartas import consenso as c
    assert c.bifurcado([20 + 0.1 * i for i in range(31)]) is None          # un solo grupo
    dos = [18 + 0.1 * i for i in range(12)] + [27 + 0.1 * i for i in range(19)]
    assert c.bifurcado(dos) == (19.1, 27.0)
    pocos = [18.0] * 3 + [27.0] * 28                                      # un grupo muy chico: no
    assert c.bifurcado(pocos) is None


def _dia(tmax, tmin, lluvia, n=31):
    return {"tmax": [tmax + 3.1 / n * (i - n // 2) for i in range(n)],
            "tmin": [tmin + 3.1 / n * (i - n // 2) for i in range(n)],
            "lluvia": [lluvia] * n}


def test_etiquetas():
    from meteo.cartas import consenso as c
    ids = lambda s: {e["id"] for e in s["etiquetas"]}
    # Lluvia segura en los dos ensambles, todo coincide.
    s = c.sintesis({"gefs": _dia(25, 15, 12), "ecmwf": _dia(25.5, 15, 10, 50), "prob": {"lluvia1": 90, "lluvia20": 5}})
    assert ids(s) == {"robusta_lluvia"} and s["acuerdo"]["nivel"] == "coinciden" and s["dispersion"]["nivel"] == "alta"
    # El GFS determinista muy por encima; el WRF con un máximo local que el ECMWF no sostiene.
    s = c.sintesis({"gefs": _dia(25, 15, 0), "ecmwf": _dia(25, 15, 0, 50), "prob": {"lluvia1": 5, "lluvia20": 2, "rafagas54": 10},
                    "gfs": {"tmax": 31.0, "tmin": 15.0, "lluvia": 0.0}, "wrf": {"tmax": 25.0, "tmin": 15.0, "lluvia_max": 35.0, "viento_max": 70.0}})
    assert ids(s) == {"robusta_seco", "gfs_outlier", "local_sin_soporte", "rafagas"}
    assert s["gfs"]["pct_tmax"] == 100 and s["wrf"]["pct_tmax"] == 50
    # Los ensambles se contradicen y uno está partido en dos.
    gefs = _dia(25, 15, 0)
    gefs["tmax"] = [20.0] * 12 + [30.0] * 19
    s = c.sintesis({"gefs": gefs, "ecmwf": _dia(32, 15, 8, 50)})
    assert {"desacuerdo", "bifurcacion", "baja_previsibilidad"} <= ids(s)
    assert s["acuerdo"]["nivel"] == "difieren"
    # Umbrales propios.
    s = c.sintesis({"gefs": _dia(25, 15, 12), "ecmwf": _dia(25, 15, 12, 50)}, {**c.UMBRALES, "robusta_lluvia": 101})
    assert "robusta_lluvia" not in ids(s)


def _escribir(p, d):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d), encoding="utf-8")


def test_fuentes_y_api(tmp_path, monkeypatch, cliente):
    from meteo.cartas import consenso as c
    from meteo.web import app as web
    cartas = tmp_path / "cartas"
    inicio = datetime(2026, 12, 5, 0, tzinfo=UTC)
    # GEFS: ventanas de 6 h desde +6. La lluvia del 05/12 (de 9 a 9 hs) = las que terminan a las 18, 00, 06 y 12 UTC.
    fines = [(inicio + timedelta(hours=h)).isoformat() for h in range(6, 169, 6)]
    serie = lambda v: [[v] * len(fines) for _ in range(31)]
    _escribir(cartas / "_gefs" / "2026120500.json",
              {"inicio": inicio.isoformat(), "miembros": 31, "fin_6h": fines,
               "ciudades": {"La Plata": {"tmax": serie(24.0), "tmin": serie(14.0), "lluvia": serie(1.0)}}})
    _escribir(cartas / "_gefs" / "2026120418.json", {"roto": True})       # una vieja: no se usa
    fechas = [(date(2026, 12, 5) + timedelta(days=k)).isoformat() for k in range(7)]
    _escribir(cartas / "_ecmwf_plumas" / "2026120500.json",
              {"inicio": inicio.isoformat(), "fechas": fechas,
               "ciudades": {"La Plata": {k: [[v] * 7 for _ in range(50)] for k, v in (("tmax", 25.0), ("tmin", 14.0), ("lluvia", 6.0))}}})
    _escribir(cartas / "_ecmwf" / "_puntos" / "2026120500.json",
              {"inicio": inicio.isoformat(),
               "ventanas": [{"desde": (inicio + timedelta(hours=12 + 24 * k)).isoformat(),
                             "hasta": (inicio + timedelta(hours=36 + 24 * k)).isoformat()} for k in range(7)],
               "ciudades": {"La Plata": [{"lluvia1": 95, "lluvia20": 3, "rafagas54": 0}] * 7}})
    _escribir(cartas / "_pronostico" / "_puntos" / "gfs_2026120500.json",
              {"inicio": inicio.isoformat(),
               "plazos": {str(h): {"La Plata": {"sup": {"t": 20.0 + (h % 24) / 6}, "pp6": 2.0}} for h in range(0, 193, 6)}})
    _escribir(cartas / "_wrf" / "_diarias" / "2026120500.json",
              {"inicio": inicio.isoformat(), "ciudades": {"La Plata": {"2026-12-06": {"tmax": 26.0, "tmin": 13.0}}},
               "vecindad": {"La Plata": {"2026-12-06": {"lluvia": 4.0, "lluvia_max": 9.0, "viento": 30.0, "viento_max": 41.0}}}})
    fuentes, claves = c.leer_fuentes(tmp_path, datetime(2026, 12, 5, 15, tzinfo=UTC))
    assert claves == {n: "2026120500" for n in ("gefs", "ecmwf", "prob", "gfs", "wrf")}
    # Tres días después, todas son viejas: no se usa ninguna.
    assert c.leer_fuentes(tmp_path, datetime(2026, 12, 8, 15, tzinfo=UTC)) == ({}, {})
    g = fuentes["gefs"]["La Plata"]
    assert "2026-12-05" in g and len(g["2026-12-05"]["lluvia"]) == 31 and g["2026-12-05"]["lluvia"][0] == 4.0   # 4 ventanas de 1 mm
    gfs = fuentes["gfs"]["La Plata"]["2026-12-06"]
    assert (gfs["tmax"], gfs["tmin"], gfs["lluvia"]) == (23.0, 20.0, 8.0)
    assert fuentes["prob"]["La Plata"]["2026-12-05"]["lluvia1"] == 95

    monkeypatch.setattr(web, "ARCHIVO_DIR", str(tmp_path))
    monkeypatch.setattr(c, "datetime", type("F", (datetime,), {"now": staticmethod(lambda tz=None: datetime(2026, 12, 5, 15, tzinfo=UTC))}))
    d = cliente.get("/api/pronostico/consenso").json()
    assert d["fechas"][0] == "2026-12-05" and d["fuentes"]["wrf"] == "2026120500"
    dia = d["ciudades"]["La Plata"]["2026-12-06"]
    assert dia["gefs"]["tmax"]["p50"] == 24.0 and dia["ecmwf"]["lluvia"]["p50"] == 6.0
    assert dia["wrf"]["viento_max"] == 41.0 and dia["gfs"]["tmax"] == 23.0
    assert "robusta_lluvia" in {e["id"] for e in dia["etiquetas"]}
