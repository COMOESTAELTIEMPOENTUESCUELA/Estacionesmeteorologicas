-- Administración de la página de las escuelas («¿Cómo está el tiempo en tu
-- escuela?»): quién la puede editar, las noticias y la galería. Ver pagina.py.

-- Son dos proyectos con una sola lista de cuentas: el grupo de pronóstico y el
-- proyecto de extensión de las escuelas. Hay gente en los dos y gente en uno solo.
--   grupo:    está en el grupo de pronóstico (todas las cuentas de antes: sí).
--   escuelas: puede administrar la página de las escuelas (/escuelas).
-- Una cuenta con grupo = false solo puede usar /escuelas: el servidor le niega
-- todo lo del grupo (ver app.py, solo_su_proyecto) y no aparece en sus listas.
ALTER TABLE usuario ADD COLUMN IF NOT EXISTS escuelas boolean NOT NULL DEFAULT false;
ALTER TABLE usuario ADD COLUMN IF NOT EXISTS grupo boolean NOT NULL DEFAULT true;

CREATE TABLE IF NOT EXISTS pagina_noticia (
    id         serial PRIMARY KEY,
    titulo     text NOT NULL,
    cuerpo     text NOT NULL DEFAULT '',     -- texto plano: los párrafos se separan con una línea en blanco
    imagen     text,                         -- archivo en privado/comunidad/pagina
    fecha      date NOT NULL DEFAULT current_date,
    publicada  boolean NOT NULL DEFAULT false,
    autor_id   int REFERENCES usuario(id) ON DELETE SET NULL,
    creada     timestamptz NOT NULL DEFAULT now(),
    editada    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS pagina_galeria (
    id          serial PRIMARY KEY,
    tipo        text NOT NULL CHECK (tipo IN ('imagen', 'video')),
    titulo      text NOT NULL,
    descripcion text NOT NULL DEFAULT '',
    imagen      text,                        -- si es imagen: archivo en privado/comunidad/pagina
    video_id    text,                        -- si es video: el id de YouTube (el video vive allá)
    escuela_id  text,                        -- opcional (config/estaciones.yaml, comunidad.escuelas)
    fecha       date NOT NULL DEFAULT current_date,
    publicada   boolean NOT NULL DEFAULT false,
    autor_id    int REFERENCES usuario(id) ON DELETE SET NULL,
    creada      timestamptz NOT NULL DEFAULT now(),
    editada     timestamptz NOT NULL DEFAULT now()
);
