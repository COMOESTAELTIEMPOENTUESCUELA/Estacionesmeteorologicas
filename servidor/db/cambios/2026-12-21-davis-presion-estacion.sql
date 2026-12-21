-- La presión de la Davis del Observatorio (observatorio_davis) estaba guardada
-- como presión a nivel del mar ("pnm"), pero es a nivel de estación (ver
-- config/estaciones.yaml, presion_es). Se reclasifica lo ya guardado: los
-- valores NO cambian, solo la variable.
--
-- Correr UNA vez, DESPUÉS de actualizar la configuración (git pull + docker compose up -d):
--   docker compose exec -T db psql -U meteo -d meteo < db/cambios/2026-12-21-davis-presion-estacion.sql
-- Se puede repetir sin problema (la segunda vez no encuentra nada que mover).
BEGIN;
-- 1) Los horarios que la ingesta ya volvió a guardar como pres_est (el archivo de
--    la Davis trae las últimas horas): la copia vieja "pnm" sobra.
DELETE FROM observacion o
 WHERE o.estacion_id = 'observatorio_davis' AND o.variable = 'pnm'
   AND EXISTS (SELECT 1 FROM observacion n WHERE n.estacion_id = o.estacion_id
                  AND n.variable = 'pres_est' AND n.ts = o.ts);
-- 2) El resto pasa a pres_est.
UPDATE observacion SET variable = 'pres_est'
 WHERE estacion_id = 'observatorio_davis' AND variable = 'pnm';
-- 3) Control: tiene que quedar 0 en pnm.
SELECT variable, count(*), min(ts)::date AS desde, max(ts)::date AS hasta
  FROM observacion WHERE estacion_id = 'observatorio_davis' AND variable IN ('pnm', 'pres_est')
 GROUP BY 1;
COMMIT;
