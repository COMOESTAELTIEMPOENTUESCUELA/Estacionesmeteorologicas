-- Imágenes ORIGINALES de las placas del pronóstico (las que se mandaron al
-- grupo de WhatsApp o se publicaron), una fila por página de cada placa.
-- La placa redibujada no se guarda: se arma cada vez con el JSON de la emisión.
CREATE TABLE IF NOT EXISTS placa_imagen (
    id               bigserial PRIMARY KEY,
    ciudad           text        NOT NULL,
    fecha_pronostico date        NOT NULL,
    pagina           smallint    NOT NULL,           -- 1: días 1 y 2; 2: días 3 y 4
    tipo             text        NOT NULL,           -- image/jpeg, image/png...
    datos            bytea       NOT NULL,
    huella           text        NOT NULL UNIQUE,     -- sha256 de los bytes: la misma imagen no entra dos veces
    origen           text,                            -- ej. "imagen WhatsApp"
    archivo          text,                            -- nombre con que se subió
    subido           timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS placa_imagen_ciudad_fecha ON placa_imagen (ciudad, fecha_pronostico);
