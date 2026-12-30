"""
🧩 Secciones editables de la página de inicio de las escuelas (index.html),
como un WordPress chico: el panel /escuelas muestra un formulario por sección
y la página pública lee lo guardado. Si el servidor no contesta, la página
muestra el texto que trae escrito (por eso los valores por omisión de acá son
los mismos que tiene hoy index.html).

  GET /api/pagina/secciones                    lo guardado de todas (público)
  GET /api/yo/escuelas/secciones               esquema, valor y quién editó (con permiso)
  PUT /api/yo/escuelas/secciones/{clave}       guardar (queda la versión anterior)
  GET /api/yo/escuelas/secciones/{clave}/versiones   para deshacer

Cada campo tiene un tipo: texto (una línea), largo (párrafo), si_no, enlace,
emoji, o lista (de elementos con sus propios campos). Todo es texto plano:
la página lo muestra con textContent.
"""
import re
from copy import deepcopy

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb

from . import comunidad as com
from . import cuentas as c

router = APIRouter()


def T(k, etq, max_=120, ayuda=""):
    return {"k": k, "tipo": "texto", "etq": etq, "max": max_, "ayuda": ayuda}


def P(k, etq, max_=1500, ayuda=""):
    return {"k": k, "tipo": "largo", "etq": etq, "max": max_, "ayuda": ayuda}


def L(k, etq, campos, max_=6, min_=0, ayuda=""):
    return {"k": k, "tipo": "lista", "etq": etq, "campos": campos, "max": max_, "min": min_, "ayuda": ayuda}


SECCIONES = {
    "aviso": {
        "nombre": "📣 Aviso destacado", "color": "amber",
        "ayuda": "Una franja arriba de todo la página, para algo importante (una jornada, una suspensión, una novedad).",
        "campos": [{"k": "activo", "tipo": "si_no", "etq": "Mostrar el aviso"},
                   T("texto", "Texto del aviso", 200), {"k": "enlace", "tipo": "enlace", "etq": "Enlace (opcional)"}],
        "valor": {"activo": False, "texto": "", "enlace": ""},
    },
    "portada": {
        "nombre": "☀️ Portada", "color": "sky",
        "ayuda": "Lo primero que se ve: la etiqueta amarilla, el título grande y la frase de abajo.",
        "campos": [T("etiqueta", "Etiqueta amarilla", 40), T("titulo", "Título", 120),
                   T("resaltado", "Palabra resaltada", 40, "Va al final del título, en amarillo y subrayada."),
                   P("subtitulo", "Frase de abajo", 300)],
        "valor": {"etiqueta": "¡Ciencia para todos!", "titulo": "Todos podemos ser parte de la",
                  "resaltado": "meteorología",
                  "subtitulo": "Escuelas y Universidad juntos para compartir meteorología. ¡Descubrí los secretos de la atmosfera!"},
    },
    "contadores": {
        "nombre": "🔢 Contadores", "color": "emerald",
        "ayuda": "Las cuatro tarjetas de colores debajo de la portada.",
        "campos": [L("items", "Tarjetas", [T("numero", "Número o palabra", 14), T("texto", "Debajo", 50)], 4, 4)],
        "valor": {"items": [{"numero": "+10", "texto": "Escuelas"}, {"numero": "4", "texto": "Municipios"},
                            {"numero": "Talleres", "texto": "Experimentos y juegos didacticos"},
                            {"numero": "Reportes", "texto": "Fotos de la comunidad"}]},
    },
    "objetivos": {
        "nombre": "❤️ Por qué lo hacemos", "color": "rose",
        "ayuda": "La sección «¿Por qué es tan importante registrar la atmósfera?».",
        "campos": [T("etiqueta", "Etiqueta", 40), T("titulo", "Título", 140), P("texto", "Texto", 1500),
                   L("puntos", "Puntos (con ícono)", [T("titulo", "Título", 60), P("texto", "Texto", 300)], 4),
                   L("tarjetas", "Tarjetas", [T("titulo", "Título", 60), P("texto", "Texto", 400)], 4)],
        "valor": {"etiqueta": "Nuestro Corazón", "titulo": "¿Por qué es tan importante registrar la atmosfera?",
                  "texto": "Conocer en qué circunstancias va a llover o hacer mucho frío nos ayuda en muchas cosas que hacemos "
                           "en la vida cotidiana: cuidar las plantitas, ver cómo ir vestidos a la escuela, elegir qué caminos "
                           "tomar para dirigirnos hacia algún lugar.",
                  "puntos": [{"titulo": "Despertar la curiosidad",
                              "texto": "En este proyecto nos preguntamos todo lo que nos intriga de la atmósfera: ¿cómo se forman las nubes? ¿por qué es azul el cielo?"},
                             {"titulo": "Trabajar en equipo",
                              "texto": "Directivos y docentes, estudiantes y universitarios, todos juntos construyendo una red por la meteorología."}],
                  "tarjetas": [{"titulo": "Registrar nuestra atmósfera",
                                "texto": "Anotamos cómo son las nubes, si hay niebla o helada, medimos la cantidad de agua que llovió en nuestra escuela."},
                               {"titulo": "Tecnología",
                                "texto": "Con aparatitos llamados sensores electrónicos dentro de las Estaciones Meteorológicas Automáticas (EMAs) podemos medir las condiciones del aire desde la compu."}]},
    },
    "equipo": {
        "nombre": "🎓 El equipo", "color": "indigo",
        "ayuda": "La franja azul «El equipo de la Facu».",
        "campos": [T("etiqueta", "Etiqueta", 40), T("titulo", "Título", 100), P("texto", "Texto", 800),
                   L("grupos", "Grupos", [{"k": "emoji", "tipo": "emoji", "etq": "Emoji"}, T("titulo", "Título", 60),
                                          P("texto", "Texto", 300)], 6)],
        "valor": {"etiqueta": "¿Quiénes somos?", "titulo": "El equipo de la Facu",
                  "texto": "Somos estudiantes y docentes de la Facultad de Ciencias Astronómicas y Geofísicas (FCAG) de la "
                           "Universidad Nacional de La Plata (UNLP).",
                  "grupos": [{"emoji": "👨‍🏫", "titulo": "Los Profes",
                              "texto": "Nos guían y preparan los materiales para que aprender sea fácil y exacto."},
                             {"emoji": "🎒", "titulo": "Universitarios",
                              "texto": "Estudiantes de la carrera de meteorologia que preparamos los talleres y actividades para compartir juntos."}]},
    },
}
ENLACE = re.compile(r"(https?://[^\s<>\"']+|[A-Za-z0-9_./#?=&%-]+)")


def _campo(f, v):
    """El valor limpio de un campo (o 400 con el motivo)."""
    t = f["tipo"]
    if t == "si_no":
        return bool(v)
    if t == "lista":
        if not isinstance(v, list):
            v = []
        if len(v) > f["max"] or len(v) < f.get("min", 0):
            raise HTTPException(400, f"«{f['etq']}»: entre {f.get('min', 0)} y {f['max']} elementos")
        return [{g["k"]: _campo(g, (x or {}).get(g["k"]) if isinstance(x, dict) else None) for g in f["campos"]} for x in v]
    s = str(v or "").strip()
    if t == "enlace":
        if s and (len(s) > 300 or not ENLACE.fullmatch(s) or s.lower().startswith(("javascript:", "data:"))):
            raise HTTPException(400, f"«{f['etq']}»: el enlace no es válido (tiene que empezar con https:// o ser una página del sitio)")
        return s
    if t == "emoji":
        return s[:8]
    lim = f.get("max", 120)
    if len(s) > lim:
        raise HTTPException(400, f"«{f['etq']}»: hasta {lim} caracteres (tiene {len(s)})")
    return s if t == "largo" else " ".join(s.split())


def limpiar(clave, datos):
    if clave not in SECCIONES:
        raise HTTPException(404, "No existe esa sección")
    if not isinstance(datos, dict):
        raise HTTPException(400, "JSON inválido")
    return {f["k"]: _campo(f, datos.get(f["k"])) for f in SECCIONES[clave]["campos"]}


def _guardadas():
    return {f["clave"]: f for f in c._leer("""SELECT s.clave, s.contenido, s.editada, u.nombre AS autor
                                              FROM pagina_seccion s LEFT JOIN usuario u ON u.id = s.autor_id""")}


@router.get("/api/pagina/secciones")
def publicas():
    """Solo lo que alguien editó: lo demás la página ya lo trae escrito."""
    return JSONResponse({k: f["contenido"] for k, f in _guardadas().items() if k in SECCIONES},
                        headers={"Cache-Control": "public, max-age=60"})


@router.get("/api/yo/escuelas/secciones")
def listar(request: Request):
    _editor(request)
    g = _guardadas()
    return [{"clave": k, "nombre": s["nombre"], "color": s["color"], "ayuda": s["ayuda"], "campos": s["campos"],
             "valor": g[k]["contenido"] if k in g else deepcopy(s["valor"]), "editada": g[k]["editada"] if k in g else None,
             "autor": g[k]["autor"] if k in g else None} for k, s in SECCIONES.items()]


@router.put("/api/yo/escuelas/secciones/{clave}")
def guardar(request: Request, clave: str, cuerpo: dict):
    u = _editor(request)
    valor = limpiar(clave, cuerpo)
    antes = c._leer("SELECT contenido, autor_id FROM pagina_seccion WHERE clave = %s", (clave,))
    if antes:
        c._escribir("INSERT INTO pagina_seccion_version (clave, contenido, autor_id) VALUES (%s, %s, %s) RETURNING id",
                    (clave, Jsonb(antes[0]["contenido"]), antes[0]["autor_id"]))
    c._escribir("""INSERT INTO pagina_seccion (clave, contenido, autor_id, editada) VALUES (%s, %s, %s, now())
                   ON CONFLICT (clave) DO UPDATE SET contenido = EXCLUDED.contenido, autor_id = EXCLUDED.autor_id,
                       editada = now() RETURNING clave""", (clave, Jsonb(valor), u["id"]))
    return {"ok": True, "valor": valor}


@router.get("/api/yo/escuelas/secciones/{clave}/versiones")
def versiones(request: Request, clave: str):
    _editor(request)
    return c._leer("""SELECT v.id, v.contenido, v.guardada, u.nombre AS autor FROM pagina_seccion_version v
                      LEFT JOIN usuario u ON u.id = v.autor_id WHERE v.clave = %s ORDER BY v.guardada DESC LIMIT 20""", (clave,))


def _editor(request):
    u = c.requiere_usuario(request)
    if not com.puede_escuelas(u):
        raise HTTPException(403, "Hace falta el permiso para editar la página de las escuelas")
    return u
