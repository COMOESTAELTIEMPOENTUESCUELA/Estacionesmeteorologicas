-- Pronósticos PERSONALES: los de cada uno para practicar, aparte del grupo.
-- Solo los ve su autor (ni los admins en la página) y no entran en ninguna
-- estadística del grupo. Mismo formato que el formulario de Pronóstico-UNLP.
CREATE TABLE IF NOT EXISTS pron_personal (
    id               bigserial PRIMARY KEY,
    usuario_id       int         NOT NULL REFERENCES usuario(id) ON DELETE CASCADE,
    ciudad           text        NOT NULL,
    fecha_pronostico date        NOT NULL,           -- su "Día 1"
    contenido        jsonb       NOT NULL,           -- la última versión
    original         jsonb       NOT NULL,           -- la primera, por si se corrigió
    creado           timestamptz NOT NULL DEFAULT now(),
    guardado         timestamptz NOT NULL DEFAULT now(),   -- la última vez: cuenta como hora de publicación
    versiones        int         NOT NULL DEFAULT 1,
    UNIQUE (usuario_id, ciudad, fecha_pronostico)
);
