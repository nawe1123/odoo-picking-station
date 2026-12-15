-- Actualizaciones remotas del programa del depósito (desde la 1.1).
-- Se aplica en la base de Postgres que hace de origen (DEPOSITO_ACTUALIZAR_ORIGEN=postgres).
-- Se puede correr más de una vez.

SET lock_timeout = '5s';

CREATE SCHEMA IF NOT EXISTS deposito;

-- Lo que publica el responsable con publicar_version.py. La firma es lo que vale: esta tabla
-- es solo el transporte. Aun así, solo la escribe el dueño del esquema.
CREATE TABLE IF NOT EXISTS deposito.version (
    id           bigserial PRIMARY KEY,
    version      text        NOT NULL,
    manifiesto   bytea       NOT NULL,
    firma        bytea       NOT NULL,
    paquete      bytea       NOT NULL,
    nota         text,
    publicado_en timestamptz NOT NULL DEFAULT now(),
    publicado_por text       NOT NULL DEFAULT current_user
);

-- Lo que contesta la PC: instalada, rechazada (firma o paquete no cierran) o fallida
-- (no arrancó y volvió a la anterior). Lo puede leer un monitor para avisar.
CREATE TABLE IF NOT EXISTS deposito.instalacion (
    id         bigserial PRIMARY KEY,
    version_id bigint REFERENCES deposito.version (id),
    version    text,
    anterior   text,
    resultado  text NOT NULL CHECK (resultado IN ('instalada', 'rechazada', 'fallida')),
    detalle    text,
    firmante   text,
    host       text,
    en         timestamptz NOT NULL DEFAULT now()
);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'deposito_pc') THEN
        -- La clave se pone a mano después: ALTER ROLE deposito_pc PASSWORD '…' (no va en el repo).
        CREATE ROLE deposito_pc LOGIN;
    END IF;
END $$;

-- Con el que publica el responsable desde su máquina (publicar_version.py --postgres). Solo agrega
-- versiones y lee qué contestó la PC: no borra ni cambia nada.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'deposito_publica') THEN
        CREATE ROLE deposito_publica LOGIN;
    END IF;
END $$;

REVOKE ALL ON SCHEMA deposito FROM PUBLIC;
GRANT USAGE ON SCHEMA deposito TO deposito_pc, deposito_publica;
GRANT SELECT ON deposito.version TO deposito_pc;
GRANT INSERT ON deposito.instalacion TO deposito_pc;
GRANT USAGE ON SEQUENCE deposito.instalacion_id_seq TO deposito_pc;
GRANT SELECT, INSERT ON deposito.version TO deposito_publica;
GRANT USAGE ON SEQUENCE deposito.version_id_seq TO deposito_publica;
GRANT SELECT ON deposito.instalacion TO deposito_publica;
