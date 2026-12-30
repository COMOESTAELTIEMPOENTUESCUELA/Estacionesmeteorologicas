-- Reportes de la comunidad recibidos por el servidor (ver web/comunidad.py).
-- La tabla reporte_comunidad ya existe (db/init/01-esquema.sql): acá se le
-- suman las columnas de la moderación y del reporte de cielo. Se puede
-- correr muchas veces (IF NOT EXISTS): lo corren la web al arrancar y la
-- ingesta antes de guardar lo de la planilla.

ALTER TABLE reporte_comunidad
    -- pendiente | aprobado | dudoso | rechazado. Lo que ya estaba en la base
    -- vino de la pestaña publicada de la planilla: era lo aprobado.
    ADD COLUMN IF NOT EXISTS estado        text NOT NULL DEFAULT 'aprobado',
    ADD COLUMN IF NOT EXISTS origen        text NOT NULL DEFAULT 'planilla',   -- planilla | web
    ADD COLUMN IF NOT EXISTS escuela_id    text,       -- id de config/estaciones.yaml (comunidad.escuelas)
    ADD COLUMN IF NOT EXISTS grado         text,       -- "4.º grado": nunca nombres de chicos
    ADD COLUMN IF NOT EXISTS cielo         jsonb,      -- {"nubes": [...], "octas": 0-8, "sol": ..., "extras": [...]}
    ADD COLUMN IF NOT EXISTS foto          text,       -- archivo propio (ARCHIVO_DIR/privado/comunidad/fotos)
    ADD COLUMN IF NOT EXISTS ip_huella     text,       -- hash de la IP con sal: solo para el límite de envíos
    ADD COLUMN IF NOT EXISTS revisado_por  bigint,
    ADD COLUMN IF NOT EXISTS revisado_el   timestamptz,
    ADD COLUMN IF NOT EXISTS nota_revision text;

DO $$ BEGIN
    ALTER TABLE reporte_comunidad ADD CONSTRAINT reporte_comunidad_estado_valido
        CHECK (estado IN ('pendiente', 'aprobado', 'dudoso', 'rechazado'));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE INDEX IF NOT EXISTS reporte_comunidad_estado ON reporte_comunidad (estado, ts DESC);
CREATE INDEX IF NOT EXISTS reporte_comunidad_ip ON reporte_comunidad (ip_huella, ingestado DESC)
    WHERE ip_huella IS NOT NULL;

-- Cada reporte de cielo comparado con el satélite (meteo/satelite/reportes.py,
-- lo llena la ingesta: tarea satelite_reportes).
CREATE TABLE IF NOT EXISTS reporte_satelite (
    reporte_id  bigint PRIMARY KEY REFERENCES reporte_comunidad(id) ON DELETE CASCADE,
    calculado   timestamptz NOT NULL DEFAULT now(),
    escaneo     timestamptz,
    resultado   jsonb,
    error       text
);
