-- Administración de la página de las escuelas («¿Cómo está el tiempo en tu
-- escuela?»): quién la puede editar, las noticias y la galería. Ver pagina.py.

-- Permiso aparte del rol del grupo de pronóstico: lo da un administrador.
ALTER TABLE usuario ADD COLUMN IF NOT EXISTS escuelas boolean NOT NULL DEFAULT false;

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
