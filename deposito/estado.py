"""
Estado local del programa del depósito (SQLite, en la carpeta de datos de la PC).

Guarda dos cosas distintas:

1. Una copia de lo último que se bajó de Odoo (`pedido`). Si se corta internet,
   el depósito sigue viendo lo que tenía, con el aviso de desde cuándo.
2. Lo que pasa en el depósito: qué mandó la oficina (`envio`), qué se preparó
   (`hecho`), los tildes de cada renglón (`tilde`) y un registro de todo
   (`evento`).

Desde la 1.0, lo del punto 2 también se escribe en Odoo, si el programa está
configurado para eso (DEPOSITO_ESCRIBIR_ODOO=1) y el campo «Depósito» existe
allá. Cada evento lleva, en `odoo`, las llamadas exactas que le tocan. El evento
es a la vez el registro y la cola: queda «pendiente» hasta que Odoo contesta que
sí. Así, si se corta internet, el depósito sigue trabajando y Odoo se pone al
día solo, en el mismo orden, cuando vuelve.

Con la escritura apagada (o sin el campo en Odoo) los eventos guardan igual las
llamadas que se habrían hecho, pero no se mandan: es lo que hacía la beta.
"""

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta

from cliente_odoo import CAMPO_DEPOSITO, CAMPO_SALIDA, NOTA_INTERNA, VALOR_SALIO
from pedidos import AR

CERRADOS = ("done", "cancel", "borrado")
# Un pedido que la oficina validó en Odoo antes de que el depósito lo marcara
# sigue en «Para preparar» estos días. Después pasa a «Ya preparados».
DIAS_PARA_PREPARAR_VALIDADO = 7

ESQUEMA = """
CREATE TABLE IF NOT EXISTS pedido (
    picking_id  INTEGER PRIMARY KEY,
    datos       TEXT NOT NULL,
    huella      TEXT NOT NULL,
    estado_odoo TEXT NOT NULL,
    visto_en    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS envio (
    picking_id INTEGER PRIMARY KEY,
    por        TEXT,
    en         TEXT,
    urgente    INTEGER NOT NULL DEFAULT 0,
    entrega    TEXT,
    nota       TEXT,
    huella     TEXT,
    activo     INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS hecho (
    picking_id INTEGER PRIMARY KEY,
    por        TEXT,
    en         TEXT,
    faltantes  TEXT
);
-- Desde la 1.3: el pedido salió (se entregó o se lo llevaron). Es aparte de validar,
-- porque la oficina valida para imprimir el remito, antes de que salga.
CREATE TABLE IF NOT EXISTS salida (
    picking_id INTEGER PRIMARY KEY,
    por        TEXT,
    en         TEXT
);
-- El último valor del campo «Salida» que el programa vio en Odoo o escribió allá.
CREATE TABLE IF NOT EXISTS odoo_visto_salida (
    picking_id INTEGER PRIMARY KEY,
    valor      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tilde (
    picking_id INTEGER NOT NULL,
    move_id    INTEGER NOT NULL,
    PRIMARY KEY (picking_id, move_id)
);
CREATE TABLE IF NOT EXISTS evento (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    en         TEXT NOT NULL,
    por        TEXT,
    accion     TEXT NOT NULL,
    picking_id INTEGER,
    pedido     TEXT,
    detalle    TEXT,
    odoo       TEXT
);
CREATE TABLE IF NOT EXISTS sincronizacion (
    id             INTEGER PRIMARY KEY CHECK (id = 1),
    ultimo_ok      TEXT,
    ultimo_intento TEXT,
    error          TEXT,
    abiertos       INTEGER,
    segundos       REAL
);
-- Quién trabaja en cada lado. Se cargan desde la pantalla, sin reinstalar: el
-- .env solo pone las primeras (DEPOSITO_OPERARIOS y DEPOSITO_OFICINA).
CREATE TABLE IF NOT EXISTS persona (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    rol       TEXT NOT NULL,
    nombre    TEXT NOT NULL COLLATE NOCASE,
    activo    INTEGER NOT NULL DEFAULT 1,
    creado_en TEXT NOT NULL,
    UNIQUE (rol, nombre)
);
-- Lo que se ajusta desde la pantalla (la impresora) y manda sobre el .env.
CREATE TABLE IF NOT EXISTS ajuste (
    clave TEXT PRIMARY KEY,
    valor TEXT
);
-- El último valor del campo «Depósito» que el programa vio en Odoo o escribió
-- allá. Si Odoo muestra otro, es que alguien lo cambió en Odoo.
CREATE TABLE IF NOT EXISTS odoo_visto (
    picking_id INTEGER PRIMARY KEY,
    valor      TEXT NOT NULL
);
"""

# Columnas que la 1.0 le agrega a `evento`: la cola de lo que se escribe en Odoo.
# odoo_estado: NULL (no se escribe) · 'pendiente' · 'ok' · 'error' (Odoo no lo aceptó).
COLUMNAS_EVENTO = {
    "odoo_estado": "TEXT",
    "odoo_hechas": "INTEGER NOT NULL DEFAULT 0",
    "odoo_intentos": "INTEGER NOT NULL DEFAULT 0",
    "odoo_error": "TEXT",
    "odoo_en": "TEXT",
}

# Columnas que la 1.3 le agrega a `envio`: el día que sale («2026-10-16»), elegido por la oficina.
COLUMNAS_ENVIO = {"sale": "TEXT"}

ROLES = ("deposito", "oficina")
MAX_PERSONAS = 40
# Qué valor del campo «Depósito» corresponde a cada situación del programa.
VALOR_LOCAL = {"en_deposito": "enviado", "preparado": "preparado", "sin_enviar": "", "salio": VALOR_SALIO}
# La nota que queda en el envío cuando la oficina lo autoriza sin pasar por el depósito (1.4.1).
NOTA_DIRECTO = "Salió sin pasar por el depósito."
DIAS_SEMANA = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


def ahora():
    return datetime.now(AR).isoformat(timespec="seconds")


def _corto(iso):
    """«21/09 10:32», para las notas de Odoo."""
    try:
        return datetime.fromisoformat(iso).strftime("%d/%m %H:%M")
    except (TypeError, ValueError):
        return ""


def _dia(fecha):
    """«jueves 16/10», para las notas de Odoo."""
    try:
        d = datetime.strptime(fecha, "%Y-%m-%d")
    except (TypeError, ValueError):
        return fecha or ""
    return f"{DIAS_SEMANA[d.weekday()]} {d:%d/%m}"


def fecha_valida(fecha):
    """«2026-10-16» o vacío. Cualquier otra cosa es un error."""
    fecha = (fecha or "").strip()
    if not fecha:
        return ""
    try:
        datetime.strptime(fecha, "%Y-%m-%d")
    except ValueError:
        raise ErrorEstado("La fecha de salida no se entiende: elegila en el calendario.") from None
    return fecha


def _hace_dias(dias):
    return (datetime.now(AR) - timedelta(days=dias)).isoformat(timespec="seconds")


def _nombre_persona(nombre):
    """Sin espacios de más ni comillas, y como mucho 40 letras."""
    limpio = " ".join(str(nombre or "").replace('"', "").replace("'", "").split())
    return limpio[:40]


class ErrorEstado(Exception):
    """Una acción que no se puede hacer (el pedido no existe, ya se cerró...)."""


def _no_si_validado(p, que):
    """Lo validado en Odoo queda fijo en el programa: se ve, pero no se cambia."""
    if p["estado_odoo"] == "done":
        raise ErrorEstado(f"{p['pedido']} ya está validado en Odoo: no se puede {que}.")


class Estado:
    def __init__(self, ruta):
        self.ruta = str(ruta)
        self._lock = threading.RLock()
        # Lo decide el programa según el .env y el campo en Odoo: si es True, cada
        # acción queda en la cola para escribirse en Odoo.
        self.escribe = False
        # Lo que la 1.3 escribe solo si existe en Odoo: el valor «Salió» y el campo «Salida».
        # Mientras no existan, queda en el programa y en la nota interna.
        self.extras = {"salio": False, "salida": False}
        with self._con() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(ESQUEMA)
            for tabla, columnas in (("evento", COLUMNAS_EVENTO), ("envio", COLUMNAS_ENVIO)):
                existentes = {f[1] for f in c.execute(f"PRAGMA table_info({tabla})")}
                for columna, tipo in columnas.items():
                    if columna not in existentes:  # una base de una versión anterior
                        c.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}")

    @contextmanager
    def _con(self):
        with self._lock:
            con = sqlite3.connect(self.ruta, timeout=10)
            con.row_factory = sqlite3.Row
            try:
                yield con
                con.commit()
            except Exception:
                con.rollback()
                raise
            finally:
                con.close()

    # ------------------------------------------------------------ Odoo -> acá

    def ids_seguidos(self):
        """Pedidos que la app tiene que seguir aunque se cierren en Odoo."""
        with self._con() as c:
            filas = c.execute("SELECT picking_id FROM envio UNION SELECT picking_id FROM hecho")
            return [f[0] for f in filas]

    def guardar_pedidos(self, pedidos, ids_seguidos):
        """Reemplaza la copia local con lo que acaba de bajar de Odoo."""
        visto = ahora()
        vivos = {p["id"] for p in pedidos}
        with self._con() as c:
            for p in pedidos:
                c.execute(
                    "INSERT INTO pedido (picking_id, datos, huella, estado_odoo, visto_en) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT(picking_id) DO UPDATE SET "
                    "datos=excluded.datos, huella=excluded.huella, "
                    "estado_odoo=excluded.estado_odoo, visto_en=excluded.visto_en",
                    (p["id"], json.dumps(p, ensure_ascii=False), p["huella"], p["estado_odoo"], visto))
            locales = [f[0] for f in c.execute("SELECT picking_id FROM pedido")]
            seguidos = set(ids_seguidos)
            for pid in locales:
                if pid in vivos:
                    continue
                if pid in seguidos:
                    # Se pidió por id y Odoo no lo devolvió: lo borraron.
                    c.execute("UPDATE pedido SET estado_odoo='borrado' WHERE picking_id=?", (pid,))
                else:
                    c.execute("DELETE FROM pedido WHERE picking_id=?", (pid,))

    def conciliar_con_odoo(self, pedidos):
        """El campo «Depósito» de Odoo contra lo que sabe el programa. Devuelve
        lo que cambió acá: [(pedido, antes, ahora)].

        - Si coinciden, nada.
        - Si lo cambiaron en Odoo (Odoo muestra otra cosa que lo último que el
          programa vio o escribió allá), manda Odoo. Así la oficina también puede
          mandar un pedido al depósito desde Odoo, sin abrir el programa.
        - Si Odoo no cambió y el programa sí, el programa se lo escribe a Odoo.
          Pasa con lo que se marcó cuando el programa todavía no escribía.
        - La primera vez que se mira un pedido, Odoo manda solo si el programa no
          tenía nada: lo que se marcó en la beta no se pierde.
        Los pedidos con algo en la cola no se tocan: Odoo todavía no está al día.
        """
        cambios = []
        with self._con() as c:
            en_cola = {f[0] for f in c.execute(
                "SELECT DISTINCT picking_id FROM evento WHERE odoo_estado IN ('pendiente', 'error')")}
            visto = {f[0]: f[1] for f in c.execute("SELECT picking_id, valor FROM odoo_visto")}
            if self.extras["salida"]:
                cambios += self._conciliar_salida(c, pedidos, en_cola)
            for fresco in pedidos:
                if fresco["id"] in en_cola or fresco["estado_odoo"] in CERRADOS:
                    continue
                p = self._con_estado(c, dict(fresco))
                local = VALOR_LOCAL.get(p["situacion"])
                if local == VALOR_SALIO and not self.extras["salio"]:
                    local = "preparado"  # sin el valor en Odoo, allá queda «Preparado»
                if local is None:
                    continue
                odoo = fresco.get("deposito_odoo") or ""
                antes = visto.get(p["id"])
                if odoo != local:
                    if (antes is None and not local) or (antes is not None and odoo != antes):
                        self._tomar_de_odoo(c, p, odoo, local)
                        cambios.append((p["pedido"], local, odoo))
                    else:
                        self._evento(c, "conciliar", p, "Programa del depósito", {"valor": local},
                                     llamadas_odoo("conciliar", p, "", valor=local))
                if antes != odoo:
                    c.execute("INSERT INTO odoo_visto (picking_id, valor) VALUES (?, ?) "
                              "ON CONFLICT(picking_id) DO UPDATE SET valor=excluded.valor", (p["id"], odoo))
        return cambios

    def _conciliar_salida(self, c, pedidos, en_cola):
        """El campo «Salida» de Odoo contra el día que tiene el programa, con la
        misma regla que el campo «Depósito»: si lo cambiaron en Odoo, manda Odoo."""
        cambios = []
        visto = {f[0]: f[1] for f in c.execute("SELECT picking_id, valor FROM odoo_visto_salida")}
        for fresco in pedidos:
            if fresco["id"] in en_cola or fresco["estado_odoo"] in ("cancel", "borrado"):
                continue
            env = c.execute("SELECT sale, activo FROM envio WHERE picking_id=?", (fresco["id"],)).fetchone()
            if not env or not env["activo"]:
                continue
            odoo, local, antes = fresco.get("salida_odoo") or "", env["sale"] or "", visto.get(fresco["id"])
            if odoo != local:
                if (antes is None and odoo and not local) or (antes is not None and odoo != antes):
                    c.execute("UPDATE envio SET sale=? WHERE picking_id=?", (odoo or None, fresco["id"]))
                    por = f"{fresco.get('modificado_por') or 'Alguien'} (en Odoo)"
                    self._evento(c, "salida_desde_odoo", fresco, por, {"sale": odoo, "antes": local}, [])
                    cambios.append((fresco["pedido"], f"sale {local or '-'}", f"sale {odoo or '-'}"))
                else:
                    self._evento(c, "conciliar_salida", fresco, "Programa del depósito", {"sale": local},
                                 llamadas_odoo("salida", fresco, "", sale=local, extras=self.extras))
            if antes != odoo:
                c.execute("INSERT INTO odoo_visto_salida (picking_id, valor) VALUES (?, ?) "
                          "ON CONFLICT(picking_id) DO UPDATE SET valor=excluded.valor", (fresco["id"], odoo))
        return cambios

    def _tomar_de_odoo(self, c, p, valor, antes):
        """Lo que alguien cambió en Odoo, pasado al programa."""
        pid = p["id"]
        por = f"{p.get('modificado_por') or 'Alguien'} (en Odoo)"
        if valor == VALOR_SALIO:
            if not p.get("envio"):
                c.execute("INSERT INTO envio (picking_id, por, en, urgente, entrega, nota, huella, activo) "
                          "VALUES (?, ?, ?, 0, '', '', ?, 1) ON CONFLICT(picking_id) DO UPDATE SET activo=1",
                          (pid, por, ahora(), p["huella"]))
            c.execute("INSERT OR IGNORE INTO hecho (picking_id, por, en, faltantes) VALUES (?, ?, ?, '')",
                      (pid, por, ahora()))
            c.execute("INSERT OR IGNORE INTO salida (picking_id, por, en) VALUES (?, ?, ?)", (pid, por, ahora()))
            self._evento(c, "desde_odoo", p, por, {"valor": valor, "antes": antes}, [])
            return
        c.execute("DELETE FROM salida WHERE picking_id=?", (pid,))
        if valor in ("enviado", "preparado") and not p.get("envio"):
            c.execute(
                "INSERT INTO envio (picking_id, por, en, urgente, entrega, nota, huella, activo) "
                "VALUES (?, ?, ?, 0, '', '', ?, 1) ON CONFLICT(picking_id) DO UPDATE SET "
                "por=excluded.por, en=excluded.en, urgente=0, entrega='', nota='', "
                "huella=excluded.huella, activo=1", (pid, por, ahora(), p["huella"]))
            c.execute("DELETE FROM tilde WHERE picking_id=?", (pid,))
        if valor == "enviado":
            c.execute("DELETE FROM hecho WHERE picking_id=?", (pid,))
        elif valor == "preparado":
            c.execute("INSERT INTO hecho (picking_id, por, en, faltantes) VALUES (?, ?, ?, '') "
                      "ON CONFLICT(picking_id) DO UPDATE SET por=excluded.por, en=excluded.en, "
                      "faltantes=''", (pid, por, ahora()))
        else:
            c.execute("UPDATE envio SET activo=0 WHERE picking_id=?", (pid,))
            c.execute("DELETE FROM hecho WHERE picking_id=?", (pid,))
            c.execute("DELETE FROM tilde WHERE picking_id=?", (pid,))
        self._evento(c, "desde_odoo", p, por, {"valor": valor, "antes": antes}, [])

    def marcar_sync(self, ok, error=None, abiertos=None, segundos=None):
        with self._con() as c:
            c.execute("INSERT OR IGNORE INTO sincronizacion (id) VALUES (1)")
            if ok:
                c.execute("UPDATE sincronizacion SET ultimo_ok=?, ultimo_intento=?, error=NULL, "
                          "abiertos=?, segundos=? WHERE id=1", (ahora(), ahora(), abiertos, segundos))
            else:
                c.execute("UPDATE sincronizacion SET ultimo_intento=?, error=? WHERE id=1",
                          (ahora(), error))

    def sync(self):
        with self._con() as c:
            f = c.execute("SELECT * FROM sincronizacion WHERE id=1").fetchone()
            return dict(f) if f else {}

    # ------------------------------------------------------------ acá -> Odoo

    def pendientes_odoo(self):
        """La cola: lo que falta escribir en Odoo, en el orden en que pasó."""
        with self._con() as c:
            return [{"id": f["id"], "accion": f["accion"], "picking_id": f["picking_id"], "pedido": f["pedido"],
                     "odoo": json.loads(f["odoo"] or "[]"), "odoo_hechas": f["odoo_hechas"],
                     "odoo_intentos": f["odoo_intentos"]}
                    for f in c.execute("SELECT id, accion, picking_id, pedido, odoo, odoo_hechas, odoo_intentos "
                                       "FROM evento WHERE odoo_estado='pendiente' ORDER BY id")]

    def avance_odoo(self, evento_id, hechas):
        """Cuántas llamadas del evento ya llegaron: si se corta, se sigue desde ahí."""
        with self._con() as c:
            c.execute("UPDATE evento SET odoo_hechas=? WHERE id=?", (hechas, evento_id))

    def odoo_listo(self, evento_id):
        with self._con() as c:
            f = c.execute("SELECT picking_id, odoo FROM evento WHERE id=?", (evento_id,)).fetchone()
            c.execute("UPDATE evento SET odoo_estado='ok', odoo_error=NULL, odoo_en=? WHERE id=?",
                      (ahora(), evento_id))
            for llamada in json.loads(f["odoo"] or "[]"):
                valores = llamada.get("valores") or {}
                if llamada.get("metodo") == "write" and CAMPO_DEPOSITO in valores:
                    c.execute("INSERT INTO odoo_visto (picking_id, valor) VALUES (?, ?) "
                              "ON CONFLICT(picking_id) DO UPDATE SET valor=excluded.valor",
                              (f["picking_id"], valores[CAMPO_DEPOSITO] or ""))
                if llamada.get("metodo") == "write" and CAMPO_SALIDA in valores:
                    c.execute("INSERT INTO odoo_visto_salida (picking_id, valor) VALUES (?, ?) "
                              "ON CONFLICT(picking_id) DO UPDATE SET valor=excluded.valor",
                              (f["picking_id"], valores[CAMPO_SALIDA] or ""))

    def odoo_fallo(self, evento_id, error, definitivo):
        """Si es definitivo, el evento sale de la cola con el error a la vista.
        Si no, queda pendiente y se reintenta en la próxima sincronización."""
        with self._con() as c:
            c.execute("UPDATE evento SET odoo_intentos=odoo_intentos+1, odoo_error=?, odoo_en=?, "
                      "odoo_estado=? WHERE id=?",
                      (str(error)[:300], ahora(), "error" if definitivo else "pendiente", evento_id))

    def reintentar_odoo(self):
        """Los que Odoo rechazó vuelven a la cola (la oficina toca «Reintentar»)."""
        with self._con() as c:
            return c.execute("UPDATE evento SET odoo_estado='pendiente', odoo_error=NULL, "
                             "odoo_intentos=0 WHERE odoo_estado='error'").rowcount

    def resumen_odoo(self):
        """Cuántas escrituras esperan, cuántas fallaron, el último error y cómo
        está cada pedido ('pendiente' o 'error')."""
        with self._con() as c:
            cuenta = {"pendiente": 0, "error": 0}
            por_pedido, error = {}, None
            for f in c.execute("SELECT picking_id, odoo_estado, odoo_error FROM evento "
                               "WHERE odoo_estado IN ('pendiente', 'error') ORDER BY id"):
                cuenta[f["odoo_estado"]] += 1
                if por_pedido.get(f["picking_id"]) != "error":
                    por_pedido[f["picking_id"]] = f["odoo_estado"]
                error = f["odoo_error"] or error
            return {"pendientes": cuenta["pendiente"], "errores": cuenta["error"],
                    "error": error, "por_pedido": por_pedido}

    # ------------------------------------------------------- lectura para la app

    def pedido(self, picking_id):
        with self._con() as c:
            f = c.execute("SELECT datos, estado_odoo FROM pedido WHERE picking_id=?",
                          (picking_id,)).fetchone()
            if not f:
                return None
            p = json.loads(f["datos"])
            p["estado_odoo"] = f["estado_odoo"]
            return self._con_estado(c, p)

    def pedidos(self):
        with self._con() as c:
            salida = []
            for f in c.execute("SELECT datos, estado_odoo FROM pedido"):
                p = json.loads(f["datos"])
                p["estado_odoo"] = f["estado_odoo"]
                salida.append(p)
            return [self._con_estado(c, p) for p in salida]

    def _con_estado(self, c, p):
        env = c.execute("SELECT * FROM envio WHERE picking_id=?", (p["id"],)).fetchone()
        hec = c.execute("SELECT * FROM hecho WHERE picking_id=?", (p["id"],)).fetchone()
        tildes = {f[0] for f in c.execute("SELECT move_id FROM tilde WHERE picking_id=?", (p["id"],))}
        sal = c.execute("SELECT * FROM salida WHERE picking_id=?", (p["id"],)).fetchone()
        p["envio"] = dict(env) if env and env["activo"] else None
        p["hecho"] = dict(hec) if hec else None
        p["salio"] = dict(sal) if sal and p["envio"] else None
        p["sale"] = (p["envio"] or {}).get("sale") or None
        p["tildes"] = sorted(tildes)
        cerrado = p["estado_odoo"] in CERRADOS
        if p["envio"] is None and p["hecho"] is None:
            if p["estado_odoo"] == "done":
                p["situacion"] = "validado_sin_enviar"
            else:
                p["situacion"] = "cerrado" if cerrado else "sin_enviar"
        elif p["salio"] and p["estado_odoo"] not in ("cancel", "borrado"):
            p["situacion"] = "salio"
        elif p["estado_odoo"] == "done":
            # La oficina validó (hizo el remito) antes de que el depósito lo marcara:
            # el depósito lo sigue viendo para prepararlo, unos días.
            reciente = (p.get("cerrado") or "") >= _hace_dias(DIAS_PARA_PREPARAR_VALIDADO)
            p["situacion"] = ("validado_sin_preparar" if p["envio"] and not p["hecho"] and reciente
                              else "validado")
        elif cerrado:
            p["situacion"] = "cancelado"
        elif p["hecho"]:
            p["situacion"] = "preparado"
        else:
            p["situacion"] = "en_deposito"
        p["cambio"] = bool(p["envio"] and p["envio"]["huella"] != p["huella"]
                           and p["situacion"] in ("en_deposito", "validado_sin_preparar"))
        return p

    def eventos(self, limite=150):
        with self._con() as c:
            filas = c.execute("SELECT * FROM evento ORDER BY id DESC LIMIT ?", (limite,))
            return [{**dict(f), "detalle": json.loads(f["detalle"] or "{}"),
                     "odoo": json.loads(f["odoo"] or "[]")} for f in filas]

    # -------------------------------------------------------- acciones de la app

    def _exigir(self, c, picking_id):
        f = c.execute("SELECT datos, estado_odoo FROM pedido WHERE picking_id=?",
                      (picking_id,)).fetchone()
        if not f:
            raise ErrorEstado("Ese pedido no está en la lista. Tocá «Actualizar» y probá de nuevo.")
        p = json.loads(f["datos"])
        p["estado_odoo"] = f["estado_odoo"]
        return p

    def _evento(self, c, accion, p, por, detalle, odoo):
        """Registra lo que pasó. Si el programa escribe en Odoo y el evento trae
        llamadas, queda en la cola («pendiente»); si no, solo queda anotado."""
        c.execute("INSERT INTO evento (en, por, accion, picking_id, pedido, detalle, odoo, odoo_estado) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                  (ahora(), por, accion, p["id"] if p else None, p["pedido"] if p else None,
                   json.dumps(detalle, ensure_ascii=False), json.dumps(odoo, ensure_ascii=False),
                   "pendiente" if odoo and self.escribe else None))

    # ------------------------------------------------------ personas y ajustes

    def sembrar_personas(self, iniciales):
        """La primera vez, carga las personas del .env. Después se manejan desde
        la pantalla: si alguien las borra todas, no vuelven a aparecer solas."""
        with self._con() as c:
            if c.execute("SELECT 1 FROM ajuste WHERE clave='personas_cargadas'").fetchone():
                return
            for rol, nombres in iniciales.items():
                for nombre in nombres:
                    nombre = _nombre_persona(nombre)
                    if rol in ROLES and nombre:
                        c.execute("INSERT OR IGNORE INTO persona (rol, nombre, creado_en) VALUES (?, ?, ?)",
                                  (rol, nombre, ahora()))
            c.execute("INSERT INTO ajuste (clave, valor) VALUES ('personas_cargadas', ?)", (ahora(),))

    def personas(self):
        with self._con() as c:
            salida = {rol: [] for rol in ROLES}
            for f in c.execute("SELECT rol, nombre FROM persona WHERE activo=1 ORDER BY nombre"):
                salida.setdefault(f["rol"], []).append(f["nombre"])
            return salida

    def agregar_persona(self, rol, nombre, por):
        nombre = _nombre_persona(nombre)
        if rol not in ROLES:
            raise ErrorEstado("Esa lista de personas no existe.")
        if not nombre:
            raise ErrorEstado("Falta el nombre.")
        with self._con() as c:
            activas = c.execute("SELECT COUNT(*) FROM persona WHERE rol=? AND activo=1", (rol,)).fetchone()[0]
            if activas >= MAX_PERSONAS:
                raise ErrorEstado(f"Ya hay {MAX_PERSONAS} personas en la lista: sacá alguna antes.")
            c.execute("INSERT INTO persona (rol, nombre, creado_en) VALUES (?, ?, ?) "
                      "ON CONFLICT(rol, nombre) DO UPDATE SET activo=1", (rol, nombre, ahora()))
            self._evento(c, "persona_agregar", None, por, {"rol": rol, "nombre": nombre}, [])
        return nombre

    def quitar_persona(self, rol, nombre, por):
        """No se borra: queda inactiva, así los pedidos viejos conservan el nombre."""
        with self._con() as c:
            hecho = c.execute("UPDATE persona SET activo=0 WHERE rol=? AND nombre=? AND activo=1",
                              (rol, _nombre_persona(nombre)))
            if not hecho.rowcount:
                raise ErrorEstado(f"{nombre} no está en la lista.")
            self._evento(c, "persona_quitar", None, por, {"rol": rol, "nombre": nombre}, [])

    def ajuste(self, clave, defecto=None):
        with self._con() as c:
            f = c.execute("SELECT valor FROM ajuste WHERE clave=?", (clave,)).fetchone()
            return f["valor"] if f else defecto

    def guardar_ajuste(self, clave, valor, por):
        with self._con() as c:
            c.execute("INSERT INTO ajuste (clave, valor) VALUES (?, ?) "
                      "ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor", (clave, valor))
            self._evento(c, "ajuste", None, por, {clave: valor}, [])

    def anotar(self, accion, por, detalle):
        """Un evento que no es de ningún pedido (una PC que se conectó, por ejemplo)."""
        with self._con() as c:
            self._evento(c, accion, None, por, detalle, [])

    def enviar(self, picking_id, por, urgente, entrega, nota, sale=""):
        sale = fecha_valida(sale)
        with self._con() as c:
            p = self._exigir(c, picking_id)
            # Validado sí se puede: la oficina a veces hace el remito antes de que se prepare.
            if p["estado_odoo"] in ("cancel", "borrado"):
                raise ErrorEstado(f"{p['pedido']} se canceló en Odoo: no se puede mandar al depósito.")
            env = c.execute("SELECT activo FROM envio WHERE picking_id=?", (picking_id,)).fetchone()
            if p["estado_odoo"] == "done" and env and env["activo"]:
                raise ErrorEstado(f"{p['pedido']} ya está validado en Odoo y en el depósito: no se puede cambiar.")
            c.execute(
                "INSERT INTO envio (picking_id, por, en, urgente, entrega, nota, huella, activo, sale) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?) ON CONFLICT(picking_id) DO UPDATE SET "
                "por=excluded.por, en=excluded.en, urgente=excluded.urgente, "
                "entrega=excluded.entrega, nota=excluded.nota, huella=excluded.huella, activo=1, "
                "sale=excluded.sale",
                (picking_id, por, ahora(), int(bool(urgente)), entrega, nota, p["huella"], sale or None))
            c.execute("DELETE FROM hecho WHERE picking_id=?", (picking_id,))
            c.execute("DELETE FROM tilde WHERE picking_id=?", (picking_id,))
            c.execute("DELETE FROM salida WHERE picking_id=?", (picking_id,))
            self._evento(c, "enviar", p, por,
                         {"urgente": bool(urgente), "entrega": entrega, "nota": nota, "sale": sale},
                         llamadas_odoo("enviar", p, por, urgente=urgente, entrega=entrega, nota=nota,
                                       sale=sale, extras=self.extras))

    def fijar_salida(self, picking_id, sale, por):
        """La oficina cambia el día que sale (o lo borra, con vacío)."""
        sale = fecha_valida(sale)
        with self._con() as c:
            p = self._exigir(c, picking_id)
            env = c.execute("SELECT activo, sale FROM envio WHERE picking_id=?", (picking_id,)).fetchone()
            if not env or not env["activo"]:
                raise ErrorEstado(f"{p['pedido']} no está en el depósito: primero mandalo.")
            if p["estado_odoo"] in ("cancel", "borrado"):
                raise ErrorEstado(f"{p['pedido']} se canceló en Odoo.")
            if c.execute("SELECT 1 FROM salida WHERE picking_id=?", (picking_id,)).fetchone():
                raise ErrorEstado(f"{p['pedido']} ya salió: no se le cambia la fecha.")
            if (env["sale"] or "") == sale:
                return
            c.execute("UPDATE envio SET sale=? WHERE picking_id=?", (sale or None, picking_id))
            self._evento(c, "salida", p, por, {"sale": sale, "antes": env["sale"] or ""},
                         llamadas_odoo("salida", p, por, sale=sale, extras=self.extras))

    def marcar_salio(self, picking_id, por):
        """Ya se entregó o se lo llevaron: sale de «Ya preparados» y pasa a «Salieron»."""
        with self._con() as c:
            p = self._exigir(c, picking_id)
            env = c.execute("SELECT activo FROM envio WHERE picking_id=?", (picking_id,)).fetchone()
            if not env or not env["activo"]:
                raise ErrorEstado(f"{p['pedido']} no está en la lista del depósito.")
            if p["estado_odoo"] in ("cancel", "borrado"):
                raise ErrorEstado(f"{p['pedido']} se canceló en Odoo: no salió.")
            if not c.execute("SELECT 1 FROM hecho WHERE picking_id=?", (picking_id,)).fetchone():
                raise ErrorEstado(f"{p['pedido']} todavía no está preparado: primero tocá «Listo, ya lo preparé».")
            if c.execute("SELECT 1 FROM salida WHERE picking_id=?", (picking_id,)).fetchone():
                raise ErrorEstado(f"{p['pedido']} ya figura como que salió.")
            c.execute("INSERT INTO salida (picking_id, por, en) VALUES (?, ?, ?)", (picking_id, por, ahora()))
            self._evento(c, "salio", p, por, {}, llamadas_odoo("salio", p, por, extras=self.extras))

    def salio_directo(self, picking_id, por, entrega):
        """La oficina autoriza que salga sin pasar por el depósito (1.4.1): lo que va
        directo del proveedor, o se arma en el mostrador. Pasa de
        «Para enviar» a «Salieron» sin que nadie lo marque preparado."""
        if entrega not in ("retira", "envio"):
            raise ErrorEstado("Elegí si lo retira el cliente o va con envío.")
        with self._con() as c:
            p = self._exigir(c, picking_id)
            if p["estado_odoo"] in ("cancel", "borrado"):
                raise ErrorEstado(f"{p['pedido']} se canceló en Odoo: no salió.")
            env = c.execute("SELECT activo FROM envio WHERE picking_id=?", (picking_id,)).fetchone()
            if env and env["activo"]:
                raise ErrorEstado(f"{p['pedido']} ya está en la lista del depósito: "
                                  "cuando lo preparen, tocá «Salió», o sacalo de la lista primero.")
            c.execute(
                "INSERT INTO envio (picking_id, por, en, urgente, entrega, nota, huella, activo, sale) "
                "VALUES (?, ?, ?, 0, ?, ?, ?, 1, NULL) ON CONFLICT(picking_id) DO UPDATE SET "
                "por=excluded.por, en=excluded.en, urgente=0, entrega=excluded.entrega, nota=excluded.nota, "
                "huella=excluded.huella, activo=1, sale=NULL",
                (picking_id, por, ahora(), entrega, NOTA_DIRECTO, p["huella"]))
            c.execute("DELETE FROM hecho WHERE picking_id=?", (picking_id,))
            c.execute("DELETE FROM tilde WHERE picking_id=?", (picking_id,))
            c.execute("INSERT INTO salida (picking_id, por, en) VALUES (?, ?, ?) "
                      "ON CONFLICT(picking_id) DO UPDATE SET por=excluded.por, en=excluded.en",
                      (picking_id, por, ahora()))
            self._evento(c, "salio_directo", p, por, {"entrega": entrega},
                         llamadas_odoo("salio_directo", p, por, entrega=entrega, extras=self.extras))

    def deshacer_salio(self, picking_id, por):
        """Se marcó «Salió» por error: vuelve a «Ya preparados». Si había salido sin pasar
        por el depósito (nadie lo preparó), vuelve a «Para enviar»."""
        with self._con() as c:
            p = self._exigir(c, picking_id)
            if not c.execute("DELETE FROM salida WHERE picking_id=?", (picking_id,)).rowcount:
                raise ErrorEstado(f"{p['pedido']} no figuraba como que salió.")
            if not c.execute("SELECT 1 FROM hecho WHERE picking_id=?", (picking_id,)).fetchone():
                c.execute("UPDATE envio SET activo=0, sale=NULL WHERE picking_id=?", (picking_id,))
                self._evento(c, "no_salio_directo", p, por, {},
                             llamadas_odoo("no_salio_directo", p, por, extras=self.extras))
                return
            self._evento(c, "no_salio", p, por, {}, llamadas_odoo("no_salio", p, por, extras=self.extras))

    def quitar(self, picking_id, por):
        with self._con() as c:
            p = self._exigir(c, picking_id)
            _no_si_validado(p, "sacar del depósito")
            c.execute("UPDATE envio SET activo=0, sale=NULL WHERE picking_id=?", (picking_id,))
            c.execute("DELETE FROM hecho WHERE picking_id=?", (picking_id,))
            c.execute("DELETE FROM tilde WHERE picking_id=?", (picking_id,))
            c.execute("DELETE FROM salida WHERE picking_id=?", (picking_id,))
            self._evento(c, "quitar", p, por, {}, llamadas_odoo("quitar", p, por, extras=self.extras))

    def marcar_hecho(self, picking_id, por, faltantes):
        with self._con() as c:
            p = self._exigir(c, picking_id)
            env = c.execute("SELECT activo FROM envio WHERE picking_id=?", (picking_id,)).fetchone()
            if not env or not env["activo"]:
                raise ErrorEstado(f"{p['pedido']} no está en la lista del depósito: "
                                  "la oficina no lo mandó o lo sacó.")
            if p["estado_odoo"] == "cancel":
                raise ErrorEstado(f"{p['pedido']} se canceló en Odoo: no hace falta prepararlo.")
            if p["estado_odoo"] == "done" and c.execute(
                    "SELECT 1 FROM hecho WHERE picking_id=?", (picking_id,)).fetchone():
                raise ErrorEstado(f"{p['pedido']} ya está preparado y validado en Odoo: no se puede cambiar.")
            c.execute("INSERT INTO hecho (picking_id, por, en, faltantes) VALUES (?, ?, ?, ?) "
                      "ON CONFLICT(picking_id) DO UPDATE SET por=excluded.por, en=excluded.en, "
                      "faltantes=excluded.faltantes", (picking_id, por, ahora(), faltantes))
            self._evento(c, "hecho", p, por, {"faltantes": faltantes},
                         llamadas_odoo("hecho", p, por, faltantes=faltantes))

    def deshacer(self, picking_id, por):
        with self._con() as c:
            p = self._exigir(c, picking_id)
            _no_si_validado(p, "deshacer")
            if c.execute("SELECT 1 FROM salida WHERE picking_id=?", (picking_id,)).fetchone():
                raise ErrorEstado(f"{p['pedido']} ya salió: primero tocá «No salió».")
            c.execute("DELETE FROM hecho WHERE picking_id=?", (picking_id,))
            self._evento(c, "deshacer", p, por, {}, llamadas_odoo("deshacer", p, por))

    def visto(self, picking_id, por):
        """El depósito vio que el pedido cambió en Odoo después de recibirlo."""
        with self._con() as c:
            p = self._exigir(c, picking_id)
            c.execute("UPDATE envio SET huella=? WHERE picking_id=?", (p["huella"], picking_id))
            self._evento(c, "visto", p, por, {"huella": p["huella"]}, [])

    def archivar(self, picking_id, por):
        """El depósito vio que el pedido se canceló en Odoo."""
        with self._con() as c:
            p = self._exigir(c, picking_id)
            c.execute("UPDATE envio SET activo=0 WHERE picking_id=?", (picking_id,))
            self._evento(c, "archivar", p, por, {}, [])

    def tildar(self, picking_id, move_id, marcado):
        with self._con() as c:
            if marcado:
                c.execute("INSERT OR IGNORE INTO tilde (picking_id, move_id) VALUES (?, ?)",
                          (picking_id, move_id))
            else:
                c.execute("DELETE FROM tilde WHERE picking_id=? AND move_id=?", (picking_id, move_id))

    def limpiar_viejos(self, dias=30):
        """Lo cerrado en Odoo hace más de `dias` días deja de seguirse."""
        limite = (datetime.now(AR) - timedelta(days=dias)).isoformat(timespec="seconds")
        with self._con() as c:
            viejos = [f[0] for f in c.execute(
                "SELECT e.picking_id FROM envio e JOIN pedido p USING (picking_id) "
                "WHERE p.estado_odoo IN ('done', 'cancel', 'borrado') AND e.en < ?", (limite,))]
            for pid in viejos:
                for tabla in ("envio", "hecho", "tilde", "pedido", "odoo_visto", "salida", "odoo_visto_salida"):
                    c.execute(f"DELETE FROM {tabla} WHERE picking_id=?", (pid,))
            # Lo que salió hace más de `dias` días, aunque nadie lo haya validado en Odoo.
            salidos = [f[0] for f in c.execute("SELECT picking_id FROM salida WHERE en < ?", (limite,))]
            for pid in salidos:
                for tabla in ("envio", "hecho", "tilde", "pedido", "odoo_visto", "salida", "odoo_visto_salida"):
                    c.execute(f"DELETE FROM {tabla} WHERE picking_id=?", (pid,))
            return len(viejos) + len(salidos)


# ------------------------------------------------------------ lo que va a Odoo

def llamadas_odoo(accion, p, por, urgente=False, entrega="", nota="", faltantes="", valor=None,
                  sale="", extras=None):
    """Las llamadas exactas a Odoo que le tocan a cada acción, en orden.

    Primero el campo «Depósito» (y la estrella, si es urgente); después una nota
    interna en el historial de la orden de entrega que dice quién hizo qué. Las
    notas son una sola línea de texto: Odoo no interpreta HTML que llegue por API.

    La estrella solo se prende: sacarla podría borrar una que puso alguien en Odoo.

    `extras` dice qué de la 1.3 existe en Odoo: el valor «Salió» y el campo
    «Salida». Lo que no existe no se escribe; queda dicho en la nota.
    """
    extras = extras or {}
    ref = [p["id"]]

    def escribir(valores):
        return {"modelo": "stock.picking", "metodo": "write", "ids": ref, "valores": valores}

    def anotar(texto):
        return {"modelo": "stock.picking", "metodo": "message_post", "ids": ref,
                "body": "Programa del depósito: " + texto, "subtype_xmlid": NOTA_INTERNA}

    if accion == "enviar":
        valores = {CAMPO_DEPOSITO: "enviado"}
        texto = f"{por} lo mandó al depósito."
        if urgente:
            valores["priority"] = "1"
            texto += " URGENTE."
        if sale:
            texto += f" Sale el {_dia(sale)}."
            if extras.get("salida"):
                valores[CAMPO_SALIDA] = sale
        if entrega:
            texto += " Se entrega con envío." if entrega == "envio" else " Retira en el local."
        if nota:
            texto += f" Nota para el depósito: {nota}"
        return [escribir(valores), anotar(texto)]
    if accion == "hecho":
        texto = f"{por} lo preparó."
        texto += f" Faltó: {faltantes}" if faltantes else " Completo, no faltó nada."
        return [escribir({CAMPO_DEPOSITO: "preparado"}), anotar(texto)]
    if accion == "deshacer":
        return [escribir({CAMPO_DEPOSITO: "enviado"}),
                anotar(f"{por} marcó que todavía no está preparado.")]
    if accion == "quitar":
        valores = {CAMPO_DEPOSITO: False}
        if extras.get("salida"):
            valores[CAMPO_SALIDA] = False
        return [escribir(valores), anotar(f"{por} lo sacó de la lista del depósito.")]
    if accion == "salida":
        texto = f"sale el {_dia(sale)}." if sale else "sin fecha de salida."
        llamadas = [escribir({CAMPO_SALIDA: sale or False})] if extras.get("salida") else []
        return llamadas + [anotar((f"{por}: " if por else "") + texto)]
    if accion == "salio":
        llamadas = [escribir({CAMPO_DEPOSITO: VALOR_SALIO})] if extras.get("salio") else []
        return llamadas + [anotar(f"{por} marcó que salió del depósito.")]
    if accion == "salio_directo":
        llamadas = [escribir({CAMPO_DEPOSITO: VALOR_SALIO})] if extras.get("salio") else []
        como = " Se entregó con envío." if entrega == "envio" else " Lo retiró el cliente."
        return llamadas + [anotar(f"{por} autorizó que salga sin pasar por el depósito.{como}")]
    if accion == "no_salio_directo":
        llamadas = [escribir({CAMPO_DEPOSITO: False})] if extras.get("salio") else []
        return llamadas + [anotar(f"{por} marcó que todavía no salió (se había autorizado por error): "
                                  "vuelve a «Para enviar».")]
    if accion == "no_salio":
        llamadas = [escribir({CAMPO_DEPOSITO: "preparado"})] if extras.get("salio") else []
        return llamadas + [anotar(f"{por} marcó que todavía no salió (se había marcado por error).")]
    if accion == "conciliar":
        env, hecho = p.get("envio") or {}, p.get("hecho") or {}
        if valor == "enviado":
            valores = {CAMPO_DEPOSITO: "enviado"}
            if env.get("urgente"):
                valores["priority"] = "1"
            texto = f"está en el depósito desde el {_corto(env.get('en'))} (lo mandó {env.get('por') or '—'})."
        elif valor == VALOR_SALIO:
            sal = p.get("salio") or {}
            valores = {CAMPO_DEPOSITO: VALOR_SALIO}
            texto = f"salió del depósito el {_corto(sal.get('en'))} (lo marcó {sal.get('por') or '—'})."
        elif valor == "preparado":
            valores = {CAMPO_DEPOSITO: "preparado"}
            texto = f"lo preparó {hecho.get('por') or '—'} el {_corto(hecho.get('en'))}."
            texto += f" Faltó: {hecho['faltantes']}" if hecho.get("faltantes") else " Completo, no faltó nada."
        else:
            valores = {CAMPO_DEPOSITO: False}
            texto = "no está en la lista del depósito."
        return [escribir(valores), anotar(texto)]
    return []
