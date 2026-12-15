#!/usr/bin/env python3
"""
Depósito: el programa donde los operarios ven qué pedidos tienen que preparar,
con la hoja en PDF, y marcan los que ya prepararon. La oficina elige qué pedidos
manda al depósito. Lee y escribe en Odoo (órdenes de entrega).

Uso
---
    python3 deposito.py                  # abre la pantalla del depósito
    python3 deposito.py --modo oficina   # abre la pantalla de la oficina
    python3 deposito.py --sin-ventana    # solo el servidor, sin abrir nada
    python3 deposito.py --detener        # cierra el programa
    python3 deposito.py --probar         # prueba la conexión con Odoo y sale
    python3 deposito.py --link-oficina   # muestra el link para la PC de la oficina (a mano)
    python3 deposito.py --pdf S00042     # genera la hoja de un pedido y sale
    python3 deposito.py --demo           # sin Odoo: pedidos inventados (demo_odoo.py)

Cómo funciona
-------------
Un servidor web chiquito corre en la PC (puerto 8765) y la pantalla se abre
como ventana propia del navegador: para el operario es un programa más. Cada 45
segundos baja de Odoo las órdenes de entrega abiertas (pedidos.py) y las guarda
en una base local (estado.py). Si se corta internet, sigue mostrando lo último
que bajó, con el aviso.

Se instala de dos maneras:
- Todo en una PC: las dos pantallas en la misma máquina, que escucha solo en 127.0.0.1.
- La PC del depósito como centro (Linux Mint, con linux/instalar.sh): el
  programa corre ahí como servicio, escucha en la red, e imprime directo en la
  impresora del depósito con `lp`. La oficina entra desde su PC con un link que
  lleva una clave (DEPOSITO_CLAVE). Desde la PC del depósito solo se abre la
  pantalla del depósito (DEPOSITO_PANTALLAS_LOCALES=deposito). La PC de la
  oficina se conecta con «Conectar Oficina» (windows/conectar-oficina.cmd):
  pide permiso por la red, alguien toca «Permitir» en el depósito y queda el
  ícono, sin pasar el link a mano (conectar.py).

Odoo: con DEPOSITO_ESCRIBIR_ODOO=1, lo que se marca (enviado, preparado) se
escribe en la orden de entrega: el campo «Depósito», la estrella de urgente y
una nota interna con quién lo hizo. Va por una cola: si se corta internet, el
depósito sigue y Odoo se pone al día solo. Y al revés: si alguien cambia el
campo en Odoo, el programa lo toma. Mientras el campo no exista en Odoo, o con
DEPOSITO_ESCRIBIR_ODOO=0, el programa solo lee. Nunca valida
entregas ni toca stock.

Configuración, en el .env (las DEPOSITO_* también como variable de entorno,
que manda sobre el .env):
    ODOO_URL ODOO_DB ODOO_API_KEY                 obligatorias
    DEPOSITO_PUERTO (8765)  DEPOSITO_SYNC_SEG (45)
    DEPOSITO_ESCUCHAR (127.0.0.1; 0.0.0.0 para que entren otras PCs de la red)
    DEPOSITO_CLAVE (obligatoria si escucha en la red: 12 caracteres o más)
    DEPOSITO_PANTALLAS_LOCALES (deposito,oficina)
    DEPOSITO_OPERARIOS y DEPOSITO_OFICINA: las primeras personas de cada
      lado. Se cargan una sola vez: después se agregan y se sacan desde «Ajustes».
    DEPOSITO_IMPRESORA (vacío = la predeterminada de la PC; «Ajustes» manda sobre esto)
    DEPOSITO_IMPRESION_OPCIONES (opciones de CUPS extra, «clave=valor» separadas por espacio)
    DEPOSITO_KIOSCO (1 = pantalla completa)  DEPOSITO_NAVEGADOR (comando propio, con {url})
    DEPOSITO_ESCRIBIR_ODOO (0; 1 = guardar en Odoo lo que se marca)
    DEPOSITO_EMPRESA (el nombre arriba de cada hoja)
    DEPOSITO_CAMPO_ODOO (x_studio_deposito) y DEPOSITO_CAMPO_SALIDA (x_studio_salida):
      los campos de la orden de entrega, si en tu Odoo se llaman distinto
    DEPOSITO_CAMPO_DIRECCION: un campo propio del pedido de venta con la dirección de entrega
    DEPOSITO_CODIGOS_A_MEDIDA: códigos de producto que necesitan una medida, separados por coma
    DEPOSITO_UTC_OFFSET (-3): la hora local del depósito
El .env se busca en --env, en DEPOSITO_ENV, en la carpeta de configuración, en la
raíz del repo y en la carpeta de datos.
    Windows: datos y configuración en %LOCALAPPDATA%\\deposito
    Linux:   datos en ~/.local/share/deposito, configuración en ~/.config/deposito
"""

import argparse
import hashlib
import hmac
import json
import logging
import logging.handlers
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from datetime import datetime, timedelta
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))

import conectar as con  # noqa: E402
import estado as est  # noqa: E402
import hoja_pdf  # noqa: E402
import pedidos as ped  # noqa: E402
from cliente_odoo import VALOR_SALIO, ErrorOdoo, Odoo, SinConexion  # noqa: E402

VERSION = "1.4.2"
ES_WINDOWS = os.name == "nt"
WEB = RAIZ / "web"
TIPOS = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml",
         ".png": "image/png", ".ico": "image/x-icon"}

PANTALLAS = ("deposito", "oficina")
COOKIE = "deposito"
SERVICIO = "deposito.service"
SIN_ACCESO = ("Esta PC no está conectada con el programa del depósito: "
              "abrí «Conectar Oficina», o pedíselo a quien lo instaló.")
# Qué pantalla hace falta para cada acción. Las demás rutas piden cualquiera.
# «Salió» y «No salió» los marca solo la oficina: el depósito los ve, pero no los toca.
PERMISO = {"/api/enviar": "oficina", "/api/quitar": "oficina", "/api/odoo/reintentar": "oficina",
           "/api/salida": "oficina", "/api/salio": "oficina", "/api/no-salio": "oficina",
           "/api/salio-directo": "oficina",
           "/api/hecho": "deposito", "/api/deshacer": "deposito", "/api/visto": "deposito",
           "/api/archivar": "deposito", "/api/tilde": "deposito", "/api/imprimir": "deposito",
           "/api/impresora": "deposito", "/api/imprimir-prueba": "deposito",
           "/api/conectar/responder": "deposito"}
# La impresora se toca, y una PC nueva se deja entrar, solo sentado frente a la PC del depósito.
SOLO_LOCAL = {"/api/impresora", "/api/imprimir-prueba", "/api/conectar/responder"}
# El conector para Windows, que la PC del depósito también ofrece para descargar (/conectar).
CONECTOR = RAIZ / "windows" / "conectar-oficina.cmd"
CONECTOR_NOMBRE = "Conectar Oficina.cmd"

log = logging.getLogger("deposito")

for _flujo in (sys.stdout, sys.stderr):
    try:
        _flujo.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ------------------------------------------------------------------ config

def cargar_env(ruta):
    datos = {}
    for linea in Path(ruta).read_text(encoding="utf-8-sig").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        clave, _, valor = linea.partition("=")
        # Si una clave está dos veces, vale la última (como en el .env del servidor).
        datos[clave.strip()] = valor.strip().strip('"').strip("'")
    return datos


def ajuste(env, clave, defecto=""):
    """Las DEPOSITO_* se pueden pisar con una variable de entorno (para probar
    sin tocar el .env). Las ODOO_* salen solo del .env."""
    valor = os.environ.get(clave, "") if clave.startswith("DEPOSITO_") else ""
    return (valor or env.get(clave) or defecto).strip()


def carpeta_datos(arg=None):
    if arg:
        base = Path(arg)
    elif ES_WINDOWS:
        base = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "deposito"
    else:
        base = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "deposito"
    (base / "pdf").mkdir(parents=True, exist_ok=True)
    return base


def carpeta_config():
    if ES_WINDOWS:
        return carpeta_datos()
    return Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "deposito"


def buscar_env(arg, datos):
    candidatos = [arg, os.getenv("DEPOSITO_ENV"), carpeta_config() / ".env",
                  RAIZ.parent / ".env", RAIZ / ".env", datos / ".env"]
    for c in candidatos:
        if c and Path(c).is_file():
            return Path(c)
    raise SystemExit("No encontré el .env con ODOO_URL, ODOO_DB y ODOO_API_KEY. "
                     "Probé: " + ", ".join(str(c) for c in candidatos if c))


def configurar_log(datos):
    log.setLevel(logging.INFO)
    archivo = logging.handlers.RotatingFileHandler(datos / "deposito.log", maxBytes=1_000_000,
                                                   backupCount=3, encoding="utf-8")
    archivo.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(archivo)
    if sys.stderr:  # con pythonw no hay consola
        consola = logging.StreamHandler()
        consola.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
        log.addHandler(consola)


# --------------------------------------------------------------- impresión

class ErrorImpresion(Exception):
    """La hoja no pudo salir por la impresora."""


def _cups(*orden):
    """Corre un comando de CUPS en inglés, para leer la salida sin depender del idioma."""
    try:
        r = subprocess.run(list(orden), capture_output=True, text=True, timeout=5,
                           env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout if r.returncode == 0 else ""


def impresora_disponible(configurada=""):
    """La impresora donde va la hoja, o None si esta PC no imprime directo.

    Directo es con `lp` (CUPS), que viene en Linux Mint. En Windows no hay: la
    hoja se abre y se imprime desde el visor.
    """
    if not shutil.which("lp"):
        return None
    if configurada:
        return configurada
    # «system default destination: HP» (o en castellano, si el idioma se cuela:
    # «destino predeterminado del sistema: HP»). Sin predeterminada no hay dos puntos.
    m = re.search(r":\s*(\S+)\s*$", _cups("lpstat", "-d").strip())
    return m.group(1) if m else None


def impresoras_de_la_pc():
    """Las impresoras instaladas en esta PC. Linux Mint agrega solas las que
    encuentra en la red: puede aparecer la de la oficina. Por eso se elige a mano."""
    if not shutil.which("lpstat"):
        return []
    salida = _cups("lpstat", "-e")  # CUPS 2.2 en adelante
    if not salida.strip():
        salida = "\n".join(l.split()[0] for l in _cups("lpstat", "-a").splitlines() if l.strip())
    return [l.strip() for l in salida.splitlines() if l.strip()]


def opciones_impresion(texto):
    """DEPOSITO_IMPRESION_OPCIONES: opciones de CUPS extra, «clave=valor» separadas
    por espacio (las del driver para oscurecer o para el tipo de papel). Lo que no
    tenga esa forma se ignora: a `lp` no le llega nada más que opciones."""
    orden = []
    for par in shlex.split(texto or ""):
        if re.fullmatch(r"[A-Za-z0-9_.-]+=[A-Za-z0-9_.,-]+", par):
            orden += ["-o", par]
        else:
            log.warning("Opción de impresión ignorada: %s", par)
    return orden


# ------------------------------------------------------------ sincronización

class Sincronizador(threading.Thread):
    """Cada `cada` segundos, o cuando alguien toca «Actualizar» o marca algo:
    manda a Odoo lo que quedó en la cola y baja lo nuevo."""

    def __init__(self, app, cada):
        super().__init__(daemon=True, name="sincronizador")
        self.app, self.cada = app, cada
        self._despertar = threading.Event()
        self._lock = threading.Lock()

    def run(self):
        while True:
            self.sincronizar()
            self._despertar.wait(self.cada)
            self._despertar.clear()

    def pedir(self):
        self._despertar.set()

    def sincronizar(self):
        app, estado = self.app, self.app.estado
        with self._lock:
            t0 = time.monotonic()
            try:
                app.revisar_campo()
                app.mandar_a_odoo()
                seguidos = estado.ids_seguidos()
                lista = ped.bajar(app.odoo, seguidos)
                estado.guardar_pedidos(lista, seguidos)
                if app.escribe:
                    for pedido, antes, ahora in estado.conciliar_con_odoo(lista):
                        log.info("%s: lo cambiaron en Odoo («%s» -> «%s»)", pedido, antes or "-", ahora or "-")
                    app.mandar_a_odoo()  # lo que la conciliación dejó para escribir
                abiertos = sum(1 for p in lista if p["estado_odoo"] in ped.ABIERTOS)
                segundos = round(time.monotonic() - t0, 1)
                estado.marcar_sync(True, abiertos=abiertos, segundos=segundos)
                log.info("Odoo: %s órdenes de entrega abiertas (%.1f s)", abiertos, segundos)
                return True
            except SinConexion as e:
                estado.marcar_sync(False, error="Sin conexión con Odoo")
                log.warning("%s", e)
            except ErrorOdoo as e:
                estado.marcar_sync(False, error=str(e)[:300])
                log.error("Error de Odoo: %s", e)
            except Exception as e:  # que un error raro no mate la sincronización
                estado.marcar_sync(False, error=f"Error inesperado: {e}"[:300])
                log.exception("Error inesperado sincronizando")
            return False


# -------------------------------------------------------------------- la app

def _tarjeta(p, odoo=None):
    """Lo que necesita una lista: todo menos los renglones."""
    env = p.get("envio") or {}
    productos = [f for f in p["filas"] if f["tipo"] == "producto"]
    return {
        "id": p["id"], "pedido": p["pedido"], "ref": p["ref"], "cliente": p["cliente"],
        "vendedor": p["vendedor"], "creado": p["creado"], "renglones": p["renglones"],
        "alertas": p["alertas"], "situacion": p["situacion"], "cambio": p["cambio"],
        "estado_odoo": p["estado_odoo"], "cerrado": p["cerrado"], "cerrado_por": p["cerrado_por"],
        "link_odoo": p["link_odoo"], "tiene_costo_envio": p["tiene_costo_envio"],
        "urgente": bool(env.get("urgente")) or p["urgente_odoo"],
        "envio": p.get("envio"), "hecho": p.get("hecho"), "salio": p.get("salio"),
        "sale": p.get("sale"), "entrega_prometida": p.get("entrega_prometida"),
        "tildados": len([f for f in productos if f["move_id"] in set(p["tildes"])]),
        # Si lo último que se marcó todavía no llegó a Odoo: 'pendiente' o 'error'.
        "odoo": (odoo or {}).get(p["id"]),
    }


class App:
    def __init__(self, odoo, estado, datos, cada, impresora="", opciones="", escribir=False):
        self.odoo, self.estado, self.datos = odoo, estado, datos
        self.sync = Sincronizador(self, cada)
        self.cada = cada
        self.impresora_configurada = impresora  # la del .env
        self.opciones = opciones_impresion(opciones)
        self._impresora = (0.0, None)  # (cuándo se miró, cuál) — lpstat no se corre cada 5 s
        self._lock_pdf = threading.Lock()
        self.conexiones = con.Conexiones()
        # Lo que pide el .env (DEPOSITO_ESCRIBIR_ODOO) y lo que se puede de verdad:
        # «solo_lectura» · «verificando» (todavía no se miró el campo) · «falta_campo» · «escribe».
        self.escribir = escribir
        self.modo_odoo = "verificando" if escribir else "solo_lectura"
        self._campo_revisado = 0.0

    @property
    def escribe(self):
        return self.modo_odoo == "escribe"

    # -- Odoo: el campo y la cola

    def revisar_campo(self):
        """¿Está el campo «Depósito» en Odoo? Mientras falte se pregunta en cada
        sincronización: el programa empieza a escribir apenas alguien lo crea.
        Cuando está, cada 10 minutos, por si lo borran o le cambian los valores."""
        if not self.escribir:
            return
        if self.escribe and time.monotonic() - self._campo_revisado < 600:
            return
        valores = self.odoo.campo_deposito()
        self._campo_revisado = time.monotonic()
        # Lo de la 1.3 se escribe solo si existe: el valor «Salió» y el campo «Salida».
        extras = {"salio": bool(valores) and VALOR_SALIO in valores,
                  "salida": bool(valores) and self.odoo.campo_salida()}
        if extras != self.estado.extras:
            log.info("Odoo: valor «Salió» %s · campo «Salida» %s",
                     "sí" if extras["salio"] else "no", "sí" if extras["salida"] else "no")
            self.odoo.olvidar_campos("stock.picking")  # que la próxima consulta pida el campo nuevo
            self.estado.extras = extras
        nuevo = "escribe" if valores else "falta_campo"
        if nuevo != self.modo_odoo:
            log.info("Escritura en Odoo: %s", "prendida: el campo «Depósito» existe" if valores
                     else "en espera: falta el campo «Depósito» en Odoo")
            self.odoo.olvidar_campos("stock.picking")  # que la próxima consulta pida el campo
        self.modo_odoo = nuevo
        self.estado.escribe = nuevo == "escribe"

    def mandar_a_odoo(self):
        """La cola: lo que se marcó en el programa y falta escribir en Odoo, en el
        orden en que pasó.

        Sin conexión, con Odoo caído o sin permiso, la cola se corta ahí y se
        reintenta en la próxima vuelta: nada se pierde ni se adelanta. Si Odoo
        rechaza una escritura en particular (el pedido ya no existe, un dato
        inválido), esa queda marcada con el error, a la vista de la oficina, y la
        cola sigue con las demás."""
        if not self.escribe:
            return
        for ev in self.estado.pendientes_odoo():
            try:
                for i in range(ev["odoo_hechas"], len(ev["odoo"])):
                    self._llamar(ev["odoo"][i])
                    self.estado.avance_odoo(ev["id"], i + 1)
            except ErrorOdoo as e:
                # Un error del servidor que se repite 20 veces (unos 15 minutos) deja
                # de frenar la cola: queda como error, a la vista.
                definitivo = e.definitivo or (bool(e.codigo) and e.codigo >= 500
                                              and ev["odoo_intentos"] >= 19)
                self.estado.odoo_fallo(ev["id"], e, definitivo)
                log.warning("Odoo no tomó «%s» de %s: %s", ev["accion"], ev["pedido"], e)
                if not definitivo:
                    return
                continue
            self.estado.odoo_listo(ev["id"])
            log.info("Odoo: «%s» de %s guardado", ev["accion"], ev["pedido"])

    def _llamar(self, llamada):
        if llamada.get("metodo") == "write":
            return self.odoo.llamar(llamada["modelo"], "write", ids=llamada["ids"], vals=llamada["valores"])
        if llamada.get("metodo") == "message_post":
            return self.odoo.llamar(llamada["modelo"], "message_post", ids=llamada["ids"],
                                    body=llamada["body"], subtype_xmlid=llamada["subtype_xmlid"],
                                    message_type="comment")
        raise ErrorOdoo(f"Llamada desconocida: {llamada.get('metodo')}", definitivo=True)

    # -- impresión

    def impresora_elegida(self):
        """La que se eligió en «Ajustes»; si nunca se eligió, la del .env.
        Vacío quiere decir «la predeterminada de la PC»."""
        elegida = self.estado.ajuste("impresora")
        return self.impresora_configurada if elegida is None else elegida

    def impresora(self):
        cuando, cual = self._impresora
        if time.monotonic() - cuando > 60:
            cual = impresora_disponible(self.impresora_elegida())
            self._impresora = (time.monotonic(), cual)
        return cual

    def elegir_impresora(self, nombre, por):
        if nombre and nombre not in impresoras_de_la_pc():
            raise ErrorImpresion(f"La impresora {nombre} no está instalada en esta PC.")
        self.estado.guardar_ajuste("impresora", nombre, por)
        self._impresora = (0.0, None)

    def info_impresion(self):
        return {"disponible": bool(shutil.which("lp")), "impresoras": impresoras_de_la_pc(),
                "predeterminada": impresora_disponible("") or "", "elegida": self.impresora_elegida(),
                "en_uso": self.impresora() or ""}

    # -- lo que ve la pantalla

    def listas(self):
        """Los pedidos de cada lista, enteros."""
        todos = self.estado.pedidos()
        hace_7 = (datetime.now(ped.AR) - timedelta(days=7)).isoformat()

        def reciente(p):
            fecha = (p.get("hecho") or {}).get("en") or p.get("cerrado") or ""
            return fecha >= hace_7

        por = lambda s: [p for p in todos if p["situacion"] == s]  # noqa: E731
        cancelados_activos = [p for p in por("cancelado") if p.get("envio") and not p.get("hecho")]

        # Primero los cancelados (para que los saquen), después por el día que salen (los que
        # no tienen día, al final), los urgentes y los que llegaron antes.
        para_preparar = sorted(
            por("en_deposito") + por("validado_sin_preparar") + cancelados_activos,
            key=lambda p: (p["situacion"] != "cancelado", p.get("sale") or "9999-12-31",
                           not (p["envio"]["urgente"] or p["urgente_odoo"]), p["envio"]["en"]))
        cuando = lambda p: (p.get("hecho") or {}).get("en") or p.get("cerrado") or ""  # noqa: E731
        # Lo preparado queda acá, validado o no, hasta que alguien toca «Salió». Lo validado
        # hace más de 7 días sin marcar se da por salido (así venía antes de la 1.3).
        preparados = sorted(
            por("preparado") + [p for p in por("validado") if p.get("hecho") and reciente(p)],
            key=lambda p: (p.get("sale") or "9999-12-31", cuando(p)))
        cancelados = sorted([p for p in por("cancelado") if p not in cancelados_activos and reciente(p)],
                            key=cuando, reverse=True)
        salieron = sorted([p for p in por("salio") if (p["salio"]["en"] or "") >= hace_7],
                          key=lambda p: p["salio"]["en"], reverse=True)
        return {
            "para_preparar": para_preparar, "preparados": preparados, "cancelados": cancelados,
            "salieron": salieron,
            # Las validadas que nunca pasaron por el depósito van al final, aparte:
            # la oficina las puede mandar igual si el depósito todavía tiene que juntarlas.
            "para_enviar": sorted(por("sin_enviar"), key=lambda p: p["creado"] or "", reverse=True)
                           + sorted(por("validado_sin_enviar"), key=lambda p: p["cerrado"] or "", reverse=True),
        }

    def resumen(self):
        odoo = self.estado.resumen_odoo()
        estados = odoo.pop("por_pedido")
        listas = self.listas()

        def tarjetas(*claves):
            return [_tarjeta(p, estados) for clave in claves for p in listas[clave]]

        return {
            "version": VERSION, "beta": not self.escribe, "personas": self.estado.personas(),
            "sync": self._estado_sync(),
            "odoo": {"modo": self.modo_odoo, **odoo, **{"extras": self.estado.extras}},
            "deposito": {"para_preparar": tarjetas("para_preparar"),
                         "preparados": tarjetas("preparados", "cancelados"),
                         "salieron": tarjetas("salieron")},
            "oficina": {
                "para_enviar": tarjetas("para_enviar"),
                "en_deposito": tarjetas("para_preparar"),
                "preparados": tarjetas("preparados"),
                "salieron": tarjetas("salieron"),
            },
        }

    def _estado_sync(self):
        s = self.estado.sync()
        return {"ultimo_ok": s.get("ultimo_ok"), "ultimo_intento": s.get("ultimo_intento"),
                "error": s.get("error"), "abiertos": s.get("abiertos"),
                "segundos": s.get("segundos"), "cada": self.cada}

    def pdf(self, picking_id):
        """(ruta del PDF, nombre para descargar, pedido), o None si no existe."""
        p = self.estado.pedido(picking_id)
        if not p:
            return None
        p["tildes"] = []  # la hoja sale siempre con las casillas vacías
        # El stock se lee de Odoo cada vez que se arma la hoja: vale el momento de imprimir.
        try:
            p["stock"] = ped.stock_al_imprimir(self.odoo, p)
        except Exception as e:  # sin Odoo la hoja sale igual, con la columna en blanco
            log.warning("Hoja de %s sin stock: %s", p.get("pedido"), e)
            p["stock"] = None
        env = p.get("envio") or {}
        beta = not self.escribe
        # El diseño va en la clave: si la hoja cambia de diseño, no se sirve la vieja guardada.
        # El stock también: si cambió desde la última vez, sale una hoja nueva.
        clave = hashlib.sha1(json.dumps([hoja_pdf.DISENO, p["huella"], env.get("en"), env.get("urgente"),
                                         env.get("entrega"), env.get("nota"), p["cambio"], beta,
                                         sorted((p["stock"] or {}).items()) if p["stock"] is not None else None,
                                         time.strftime("%Y-%m-%d %H:%M")],
                                        ensure_ascii=False).encode()).hexdigest()[:8]
        nombre = re.sub(r"[^A-Za-z0-9_-]", "-", p["pedido"])
        ruta = self.datos / "pdf" / f"{nombre}_{p['huella']}_{clave}.pdf"
        with self._lock_pdf:
            if not ruta.exists():
                temporal = ruta.with_suffix(".tmp")
                hoja_pdf.generar(p, temporal, beta=beta)
                temporal.replace(ruta)
        return ruta, f"Orden-de-preparacion-{nombre}.pdf", p

    def _exigir_impresora(self):
        impresora = self.impresora()
        if not impresora:
            raise ErrorImpresion("Esta PC no tiene una impresora para imprimir directo: elegila en "
                                 "«Ajustes». Mientras, usá «Ver la hoja» e imprimí desde ahí.")
        return impresora

    def _lp(self, impresora, ruta, titulo):
        orden = [shutil.which("lp"), "-d", impresora, "-t", titulo, "-o", "fit-to-page",
                 *self.opciones, str(ruta)]
        try:
            r = subprocess.run(orden, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as e:
            raise ErrorImpresion(f"No pude mandar la hoja a la impresora: {e}") from None
        if r.returncode != 0:
            raise ErrorImpresion("La impresora no aceptó la hoja: "
                                 + (r.stderr or r.stdout).strip()[:200])
        log.info("%s a %s: %s", titulo, impresora, r.stdout.strip())
        return impresora

    def imprimir(self, picking_id):
        impresora = self._exigir_impresora()
        hecho = self.pdf(picking_id)
        if not hecho:
            raise est.ErrorEstado("Ese pedido no está en la lista. Tocá «Actualizar» y probá de nuevo.")
        ruta, _, p = hecho
        return self._lp(impresora, ruta, f"Pedido {p['pedido']}")

    def imprimir_prueba(self):
        """La hoja con la barra negra y la regla, para ver si la impresora deja fantasma."""
        impresora = self._exigir_impresora()
        ruta = self.datos / "pdf" / "prueba-impresora.pdf"
        with self._lock_pdf:
            hoja_pdf.generar_prueba(ruta, impresora)
        return self._lp(impresora, ruta, "Hoja de prueba")

    def limpiar_pdfs(self, dias=7):
        limite = time.time() - dias * 86400
        for f in (self.datos / "pdf").glob("*.pdf"):
            if f.stat().st_mtime < limite:
                f.unlink(missing_ok=True)


# --------------------------------------------------------------------- HTTP

def _nombre_host(encabezado):
    h = (encabezado or "").strip().lower()
    if h.startswith("["):  # [::1]:8765
        return h[1:h.find("]")] if "]" in h else h
    return h.split(":")[0]


class Manejador(BaseHTTPRequestHandler):
    server_version = "Deposito"

    def log_message(self, formato, *args):
        pass  # el log propio ya registra lo que importa

    @property
    def app(self):
        return self.server.app

    # -- respuestas
    def _enviar(self, codigo, cuerpo, tipo, extra=None):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(cuerpo)

    def _json(self, datos, codigo=200):
        self._enviar(codigo, json.dumps(datos, ensure_ascii=False).encode("utf-8"),
                     "application/json; charset=utf-8")

    def _error(self, codigo, mensaje):
        self._json({"error": mensaje}, codigo)

    def _redirigir(self, destino, extra=None):
        self.send_response(303)
        self.send_header("Location", destino)
        self.send_header("Content-Length", "0")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _pagina(self, codigo, titulo, texto):
        html = ('<!doctype html><html lang="es"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                f'<title>{titulo}</title><link rel="stylesheet" href="/static/app.css"></head>'
                f'<body><main class="contenido"><div class="vacio"><div class="grande">{titulo}</div>'
                f'{texto}</div></main></body></html>')
        self._enviar(codigo, html.encode("utf-8"), "text/html; charset=utf-8")

    # -- quién pregunta
    def _es_local(self):
        ip = self.client_address[0]
        return ip == "::1" or ip.startswith("127.") or ip.startswith("::ffff:127.")

    def _clave_ok(self):
        clave = self.server.clave
        if not clave:
            return False
        try:
            galleta = SimpleCookie(self.headers.get("Cookie") or "")
        except Exception:
            return False
        dada = galleta[COOKIE].value if COOKIE in galleta else ""
        return hmac.compare_digest(dada.encode(), clave.encode())

    def _pantallas(self):
        """Qué pantallas puede usar quien pregunta."""
        if self._es_local():
            # Desde esta misma PC, solo por 127.0.0.1 o localhost: corta el truco de
            # una página de internet que apunta un nombre propio a esta PC.
            if _nombre_host(self.headers.get("Host")) not in ("127.0.0.1", "localhost", "::1"):
                return ()
            return self.server.pantallas_locales
        return PANTALLAS if self._clave_ok() else ()

    def _entrar(self, ruta, clave):
        """El link de la oficina trae ?clave=…: queda en una cookie y se saca de la barra."""
        destino = ruta if ruta in ("/deposito", "/oficina") else "/oficina"
        if self.server.clave and hmac.compare_digest(clave.encode(), self.server.clave.encode()):
            log.info("Entrada con clave desde %s", self.client_address[0])
            return self._redirigir(destino, {"Set-Cookie": (
                f"{COOKIE}={self.server.clave}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax")})
        log.warning("Clave incorrecta desde %s", self.client_address[0])
        self._pagina(403, "La clave del link no es correcta",
                     "Volvé a conectar esta PC con «Conectar Oficina», o pedile ayuda a quien lo instaló.")

    def _no_puede_conectar(self):
        """Por qué esta PC no puede pedir entrar (None si puede). Ver conectar.py."""
        if not self.server.clave:
            return "Este programa no está abierto a la red: la oficina tiene que usar esta misma PC."
        if not con.es_red_local(self.client_address[0]):
            return "Solo se puede conectar una PC de la red local."
        if not con.host_confiable(self.headers.get("Host"), self.server.nombres):
            return "Entrá con la IP o con el nombre de la PC del depósito."
        return None

    # -- GET
    def do_GET(self):
        partes = urlsplit(self.path)
        ruta = partes.path
        try:
            if ruta.startswith("/static/"):
                return self._archivo(WEB / ruta[len("/static/"):])
            if ruta == "/api/ping":
                # Lo usa el conector de la oficina para reconocer la PC del depósito en la red.
                # segundos_sin_accion: el actualizador (desde la 1.1) espera a que nadie esté
                # tocando nada para reiniciar el programa con la versión nueva.
                return self._json({"app": "deposito", "version": VERSION,
                                   "nombre": socket.gethostname(), "conectar": bool(self.server.clave),
                                   "segundos_sin_accion": int(time.monotonic() - self.server.ultima_accion)})
            if ruta == "/conectar" or ruta.startswith(("/conectar/", "/api/conectar/")):
                return self._conectar_get(ruta)
            clave = parse_qs(partes.query).get("clave")
            if clave and ruta in ("/", "/deposito", "/oficina"):
                return self._entrar(ruta, clave[0])
            if ruta in ("/", ""):
                pantallas = self._pantallas()
                return self._redirigir("/" + (pantallas[0] if pantallas else "deposito"))
            if ruta in ("/deposito", "/oficina"):
                # La página no trae datos: es la API la que decide qué se ve.
                return self._archivo(WEB / "index.html")

            pantallas = self._pantallas()
            if not pantallas:
                return self._error(401, SIN_ACCESO)
            if ruta == "/api/estado":
                datos = self.app.resumen()
                local = self._es_local()
                # La impresora del depósito. Desde esa PC se imprime directo (`impresion`);
                # desde otra con la clave (la de la oficina), el visor ofrece «Imprimir en el depósito».
                impresora = self.app.impresora() if "deposito" in pantallas else None
                datos.update(pantallas=list(pantallas), local=local,
                             impresion=bool(impresora) and local, impresora=impresora or "")
                if local and "deposito" in pantallas:
                    # Las PCs que piden entrar: se contestan desde la pantalla del depósito.
                    datos["conexiones"] = self.app.conexiones.esperando()
                self._json(datos)
            elif ruta.startswith("/api/pedido/"):
                self.server.ultima_accion = time.monotonic()  # alguien tiene un pedido abierto
                p = self.app.estado.pedido(int(ruta.rsplit("/", 1)[1]))
                self._json(p) if p else self._error(404, "Ese pedido no está en la lista")
            elif ruta == "/api/eventos":
                self._json(self.app.estado.eventos())
            elif ruta == "/api/ajustes":
                datos = {"personas": self.app.estado.personas()}
                if self._es_local() and "deposito" in pantallas:
                    datos["impresion"] = self.app.info_impresion()
                    puerto = self.server.server_address[1]
                    datos["conectar"] = {"abierto": bool(self.server.clave),
                                         "direcciones": [f"{ip}:{puerto}" for ip in direcciones_lan()]}
                self._json(datos)
            elif ruta.startswith("/pdf/"):
                hecho = self.app.pdf(int(ruta.rsplit("/", 1)[1]))
                if not hecho:
                    return self._error(404, "Ese pedido no está en la lista")
                archivo, nombre, _ = hecho
                self._enviar(200, archivo.read_bytes(), "application/pdf",
                             {"Content-Disposition": f'inline; filename="{nombre}"'})
            else:
                self._error(404, "No existe")
        except ValueError:
            self._error(400, "Pedido inválido")
        except Exception:
            log.exception("Error atendiendo %s", ruta)
            self._error(500, "Error interno: está en el log del programa")

    def _archivo(self, ruta):
        ruta = ruta.resolve()
        if WEB.resolve() not in ruta.parents or not ruta.is_file():
            return self._error(404, "No existe")
        self._enviar(200, ruta.read_bytes(), TIPOS.get(ruta.suffix, "application/octet-stream"))

    def _conectar_get(self, ruta):
        """Lo que usa una PC de la oficina para conectarse (sin clave): la página
        /conectar, el conector para descargar, y cómo va su pedido."""
        problema = self._no_puede_conectar()
        if ruta.startswith("/api/conectar/"):
            if problema:
                return self._error(403, problema)
            try:
                r = self.app.conexiones.consultar(ruta.rsplit("/", 1)[1], self.client_address[0],
                                                  self.server.clave)
            except con.ErrorConexion as e:
                return self._error(404, str(e))
            if r.get("clave"):
                log.info("Clave entregada a %s: ya puede entrar a la oficina", self.client_address[0])
            return self._json(r)
        if problema:
            return self._pagina(403, "No se puede conectar desde acá", problema)
        if ruta in ("/conectar", "/conectar/"):
            return self._pagina(200, "Conectar esta PC con el depósito", (
                "<ol class=\"pasos\">"
                "<li>Descargá el conector:<br><a class=\"btn btn-azul\" href=\"/conectar/descargar\">"
                "Descargar «Conectar Oficina»</a></li>"
                "<li>Abrilo con doble clic. Si Windows o Edge avisan que no es un archivo habitual, "
                "tocá «Conservar» o «Más información › Ejecutar de todas formas».</li>"
                "<li>En la PC del depósito aparece un aviso con un código de 4 números: "
                "tocá «Permitir».</li></ol>"
                "<p>Al terminar queda el ícono «Oficina» en el escritorio de esta PC.</p>"))
        if ruta == "/conectar/descargar":
            return self._descargar_conector()
        return self._error(404, "No existe")

    def _descargar_conector(self):
        """El conector para Windows, con la dirección de esta PC ya puesta: el que
        se descarga desde acá no tiene que buscar nada en la red."""
        if not CONECTOR.is_file():
            return self._error(404, "Falta el conector en esta instalación")
        # La IP de esta PC en la red por la que llegó el pedido.
        aca = f"{self.connection.getsockname()[0]}:{self.server.server_address[1]}"
        datos = CONECTOR.read_bytes().replace(b"\r\n", b"\n")
        datos = datos.replace(b"$Conocida = ''", f"$Conocida = '{aca}'".encode("ascii"), 1)
        self._enviar(200, datos.replace(b"\n", b"\r\n"), "application/octet-stream",
                     {"Content-Disposition": f'attachment; filename="{CONECTOR_NOMBRE}"'})

    # -- POST
    def do_POST(self):
        # El cuerpo se lee siempre, antes de cualquier respuesta: si se contesta
        # sin leerlo, al cerrar la conexión con datos pendientes el sistema la
        # corta en seco y el navegador ve un error de red en vez del mensaje.
        try:
            largo = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._error(400, "Largo inválido")
        if largo > 64 * 1024:
            self.close_connection = True
            return self._error(413, "Demasiado grande")
        cuerpo = self.rfile.read(largo) if largo > 0 else b""

        # Una página de otro sitio no puede mandar este encabezado sin permiso
        # (CORS): es la protección contra que alguien apriete botones de afuera.
        if self.headers.get("X-Deposito") != "1":
            return self._error(403, "Falta el encabezado de la app")
        ruta = urlsplit(self.path).path
        try:
            datos = json.loads(cuerpo or b"{}")
            if not isinstance(datos, dict):
                raise ValueError
        except ValueError:
            return self._error(400, "JSON inválido")
        if ruta == "/api/conectar":
            return self._pedir_conexion(datos)
        pantallas = self._pantallas()
        if ruta == "/api/apagar":
            if not (self._es_local() and pantallas):
                return self._error(403, "Solo se apaga desde la PC donde corre el programa")
            self._json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if not pantallas:
            return self._error(401, SIN_ACCESO)
        necesita = PERMISO.get(ruta)
        if necesita and necesita not in pantallas:
            return self._error(403, "Esto se hace desde la pantalla " +
                               ("de la oficina" if necesita == "oficina" else "del depósito"))
        if ruta in SOLO_LOCAL and not self._es_local():
            return self._error(403, "Esto se hace sentado frente a la PC del depósito")

        if ruta != "/api/sincronizar":
            self.server.ultima_accion = time.monotonic()
        e = self.app.estado
        try:
            pid = int(datos.get("id") or 0)
            por = _texto(datos.get("por"), 60)
            if ruta == "/api/sincronizar":
                ok = self.app.sync.sincronizar()
                return self._json({"ok": ok, **self.app.resumen()})
            if ruta == "/api/tilde":
                e.tildar(pid, int(datos["move_id"]), bool(datos.get("marcado")))
                return self._json({"ok": True})
            if ruta == "/api/imprimir":
                return self._json({"ok": True, "impresora": self.app.imprimir(pid)})
            if ruta == "/api/impresora":
                self.app.elegir_impresora(_texto(datos.get("nombre"), 120), por or "Depósito")
                return self._json({"ok": True, "impresion": self.app.info_impresion()})
            if ruta == "/api/imprimir-prueba":
                return self._json({"ok": True, "impresora": self.app.imprimir_prueba()})
            if ruta == "/api/conectar/responder":
                s = self.app.conexiones.responder(_texto(datos.get("ref"), 20), bool(datos.get("permitir")),
                                                  por or "Depósito")
                permitido = s["estado"] == "aprobada"
                e.anotar("conectar_pc", por or "Depósito", {"pc": s["pc"], "ip": s["ip"], "permitido": permitido})
                log.info("PC %s (%s): %s por %s", s["pc"], s["ip"], "permitida" if permitido else "rechazada",
                         por or "Depósito")
                return self._json({"ok": True})
            if ruta == "/api/odoo/reintentar":
                n = e.reintentar_odoo()
                self.app.sync.pedir()
                log.info("Reintentar en Odoo: %s cambios vuelven a la cola", n)
                return self._json({"ok": True, "reintentados": n})
            if ruta == "/api/personas":
                rol = datos.get("rol")
                if rol not in est.ROLES or rol not in pantallas:
                    return self._error(403, "Esa lista se cambia desde la pantalla " +
                                       ("de la oficina" if rol == "oficina" else "del depósito"))
                nombre = _texto(datos.get("nombre"), 40)
                if datos.get("accion") == "quitar":
                    e.quitar_persona(rol, nombre, por or rol)
                else:
                    e.agregar_persona(rol, nombre, por or nombre)
                log.info("personas: %s %s en %s", datos.get("accion") or "agregar", nombre, rol)
                return self._json({"ok": True, "personas": e.personas()})
            if not por:
                return self._error(400, "Falta quién lo hace")
            if ruta == "/api/enviar":
                entrega = datos.get("entrega") if datos.get("entrega") in ("retira", "envio") else ""
                e.enviar(pid, por, bool(datos.get("urgente")), entrega, _texto(datos.get("nota"), 500),
                         _texto(datos.get("sale"), 10))
            elif ruta == "/api/salida":
                e.fijar_salida(pid, _texto(datos.get("sale"), 10), por)
            elif ruta == "/api/salio":
                e.marcar_salio(pid, por)
            elif ruta == "/api/salio-directo":
                e.salio_directo(pid, por, datos.get("entrega"))
            elif ruta == "/api/no-salio":
                e.deshacer_salio(pid, por)
            elif ruta == "/api/quitar":
                e.quitar(pid, por)
            elif ruta == "/api/hecho":
                e.marcar_hecho(pid, por, _texto(datos.get("faltantes"), 500))
            elif ruta == "/api/deshacer":
                e.deshacer(pid, por)
            elif ruta == "/api/visto":
                e.visto(pid, por)
            elif ruta == "/api/archivar":
                e.archivar(pid, por)
            else:
                return self._error(404, "No existe")
            log.info("%s: %s por %s", ruta.rsplit("/", 1)[1], pid, por)
            if self.app.escribe:
                self.app.sync.pedir()  # que llegue a Odoo ya, sin esperar la próxima vuelta
            self._json({"ok": True})
        except (est.ErrorEstado, con.ErrorConexion) as err:
            self._error(409, str(err))
        except ErrorImpresion as err:
            self._error(503, str(err))
        except (ValueError, KeyError, TypeError):
            self._error(400, "Datos inválidos")
        except Exception:
            log.exception("Error atendiendo %s", ruta)
            self._error(500, "Error interno: está en el log del programa")

    def _pedir_conexion(self, datos):
        """Una PC de la red pide entrar a la pantalla de la oficina (conectar.py)."""
        problema = self._no_puede_conectar()
        if problema:
            return self._error(403, problema)
        try:
            r = self.app.conexiones.pedir(self.client_address[0], datos.get("pc"), datos.get("usuario"))
        except con.ErrorConexion as err:
            return self._error(429, str(err))
        log.info("La PC %s (%s) pide entrar a la oficina: código %s",
                 _texto(datos.get("pc"), 40) or "sin nombre", self.client_address[0], r["codigo"])
        self._json(r)


def _texto(valor, largo):
    return " ".join(str(valor or "").split())[:largo]


# ------------------------------------------------------------------- ventana

def _lanzar(orden):
    """Abre el navegador suelto: si se cierra, el programa sigue."""
    opciones = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL}
    if not ES_WINDOWS:
        opciones["start_new_session"] = True
    subprocess.Popen(orden, **opciones)


def abrir_ventana(url, kiosco=False, navegador=""):
    """La pantalla como ventana propia, sin pestañas ni barra de direcciones.

    Windows: Edge en modo aplicación. Linux: un Chromium en modo aplicación si
    hay alguno; si no, Firefox (el que trae Linux Mint), en ventana nueva o en
    pantalla completa con DEPOSITO_KIOSCO=1.
    """
    if navegador:
        orden = shlex.split(navegador.replace("{url}", url))
        if "{url}" not in navegador:
            orden.append(url)
        return _lanzar(orden)
    if ES_WINDOWS:
        for base in (os.getenv("ProgramFiles(x86)"), os.getenv("ProgramFiles")):
            edge = Path(base or "") / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if base and edge.is_file():
                return _lanzar([str(edge), f"--app={url}", "--window-size=1280,900"])
        return webbrowser.open(url)
    for nombre in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable",
                   "brave-browser", "microsoft-edge"):
        cromo = shutil.which(nombre)
        if cromo:
            orden = [cromo, f"--app={url}", "--window-size=1280,900",
                     # que el aviso de pedido nuevo suene sin tener que tocar la pantalla antes
                     "--autoplay-policy=no-user-gesture-required"]
            if kiosco:
                orden.insert(1, "--kiosk")
            return _lanzar(orden)
    firefox = shutil.which("firefox")
    if firefox:
        return _lanzar([firefox, "--kiosk", url] if kiosco else [firefox, "--new-window", url])
    if shutil.which("xdg-open"):
        return _lanzar(["xdg-open", url])
    webbrowser.open(url)


def ya_corriendo(puerto):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{puerto}/api/ping", timeout=1.5) as r:
            return json.loads(r.read()).get("app") == "deposito"
    except Exception:
        return False


def arrancar_servicio(puerto):
    """En Linux, si está instalado el servicio de systemd, que arranque él: así
    hay un solo dueño del puerto, y si el programa se cae, systemd lo levanta."""
    unidad = (Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
              / "systemd" / "user" / SERVICIO)
    if ES_WINDOWS or not unidad.is_file() or not shutil.which("systemctl"):
        return False
    try:
        subprocess.run(["systemctl", "--user", "start", SERVICIO], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    for _ in range(40):
        if ya_corriendo(puerto):
            return True
        time.sleep(0.5)
    return False


def detener(puerto):
    pedido = urllib.request.Request(f"http://127.0.0.1:{puerto}/api/apagar", data=b"{}",
                                    headers={"X-Deposito": "1", "Content-Type": "application/json"},
                                    method="POST")
    try:
        urllib.request.urlopen(pedido, timeout=3)
        print("Programa del depósito detenido.")
    except Exception:
        print("No había ningún programa del depósito corriendo en el puerto", puerto)


def direcciones_lan():
    """La IP de esta PC en la red local (sin mandar nada: el UDP no conecta)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
        return [] if ip.startswith("127.") else [ip]
    except OSError:
        return []


def links_oficina(puerto, clave):
    nombre = socket.gethostname()
    equipos = ([nombre] if "." in nombre else [f"{nombre}.local"]) + direcciones_lan()
    return [f"http://{h}:{puerto}/oficina?clave={clave}" for h in equipos]


# ---------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description="Depósito: preparación de pedidos sobre Odoo")
    ap.add_argument("--modo", choices=list(PANTALLAS), default="deposito")
    ap.add_argument("--env", help="ruta del .env")
    ap.add_argument("--datos", help="carpeta de datos")
    ap.add_argument("--puerto", type=int)
    ap.add_argument("--host", help="dónde escucha: 127.0.0.1, o 0.0.0.0 para la red "
                                   "(pisa DEPOSITO_ESCUCHAR)")
    ap.add_argument("--sin-ventana", action="store_true", help="no abrir la pantalla")
    ap.add_argument("--detener", action="store_true", help="cerrar el programa que está corriendo")
    ap.add_argument("--probar", action="store_true", help="probar la conexión con Odoo y salir")
    ap.add_argument("--link-oficina", action="store_true",
                    help="mostrar el link para abrir la oficina desde otra PC")
    ap.add_argument("--pdf", metavar="PEDIDO", help="generar la hoja de un pedido (S00042) y salir")
    ap.add_argument("--demo", action="store_true",
                    help="sin Odoo: pedidos inventados en memoria (demo_odoo.py); escribe ahí, nunca afuera")
    args = ap.parse_args()
    if args.demo:
        # La demo usa su propia carpeta y su propio puerto, para no mezclarse con una instalación real.
        args.datos = args.datos or str(carpeta_datos().parent / "deposito-demo")
        args.puerto = args.puerto or 8766

    datos = carpeta_datos(args.datos)
    configurar_log(datos)
    env = {}
    try:
        if not args.demo:
            env = cargar_env(buscar_env(args.env, datos))
    except SystemExit:
        if not (args.detener or ya_corriendo(args.puerto or 8765)):
            raise
    puerto = args.puerto or int(ajuste(env, "DEPOSITO_PUERTO", "8765"))
    escuchar = args.host or ajuste(env, "DEPOSITO_ESCUCHAR", "127.0.0.1")
    clave = ajuste(env, "DEPOSITO_CLAVE")
    a_la_red = escuchar not in ("127.0.0.1", "localhost", "::1")
    kiosco = ajuste(env, "DEPOSITO_KIOSCO") in ("1", "si", "sí", "true")
    escribir = args.demo or ajuste(env, "DEPOSITO_ESCRIBIR_ODOO") in ("1", "si", "sí", "true")
    navegador = ajuste(env, "DEPOSITO_NAVEGADOR")
    url = f"http://127.0.0.1:{puerto}/{args.modo}"

    if args.detener:
        return detener(puerto)
    if args.link_oficina:
        if not (a_la_red and clave):
            raise SystemExit("Este programa no está abierto a la red (DEPOSITO_ESCUCHAR=127.0.0.1): "
                             "la oficina tiene que usar esta misma PC.")
        print("Link para la PC de la oficina (el primero que abra):")
        for link in links_oficina(puerto, clave):
            print("   ", link)
        return
    if a_la_red and len(clave) < 12:
        raise SystemExit("Para abrir el programa a la red hace falta DEPOSITO_CLAVE en el .env, "
                         "de 12 caracteres o más: sin clave, cualquiera de la red podría usarlo.")
    if ya_corriendo(puerto) and not (args.pdf or args.probar):
        log.info("Ya estaba corriendo: abro la ventana")
        if not args.sin_ventana:
            abrir_ventana(url, kiosco, navegador)
        return
    if not (args.sin_ventana or args.pdf or args.probar or args.demo) and arrancar_servicio(puerto):
        log.info("Arrancó el servicio %s: abro la ventana", SERVICIO)
        abrir_ventana(url, kiosco, navegador)
        return

    if args.demo:
        import demo_odoo
        odoo = demo_odoo.DemoOdoo()
        log.info("DEMO: Odoo inventado en memoria, con %s órdenes de entrega", odoo.cuantas())
    else:
        faltan = [k for k in ("ODOO_URL", "ODOO_DB", "ODOO_API_KEY") if not env.get(k)]
        if faltan:
            raise SystemExit("Faltan en el .env: " + ", ".join(faltan))
        odoo = Odoo(env["ODOO_URL"], env["ODOO_DB"], env["ODOO_API_KEY"], escribir=escribir)

    if args.probar:
        try:
            tipos = [t["id"] for t in ped.tipos_de_salida(odoo)]
            abiertas = odoo.llamar("stock.picking", "search_count", domain=[
                ["picking_type_id", "in", tipos], ["state", "in", list(ped.ABIERTOS)]])
            campo = odoo.campo_deposito()
        except ErrorOdoo as e:
            raise SystemExit(f"No pude leer Odoo: {e}")
        print(f"Odoo responde: {abiertas} órdenes de entrega abiertas.")
        if not escribir:
            print("Escritura en Odoo: apagada (DEPOSITO_ESCRIBIR_ODOO=0). El programa solo lee.")
        elif campo:
            print("Escritura en Odoo: prendida. El campo «Depósito» existe: lo que se marque se guarda en Odoo.")
        else:
            print("Escritura en Odoo: prendida, pero falta el campo «Depósito» en Odoo. "
                  "Hasta que alguien lo cree, el programa solo lee.")
        return

    estado = est.Estado(datos / "deposito.sqlite3")
    # Las personas del .env se cargan una sola vez; después se manejan desde «Ajustes».
    estado.sembrar_personas({
        "deposito": (ajuste(env, "DEPOSITO_OPERARIOS") or ("Ana,Luis" if args.demo else "")).split(","),
        "oficina": (ajuste(env, "DEPOSITO_OFICINA") or ("Carla" if args.demo else "")).split(","),
    })
    app = App(odoo, estado, datos, int(ajuste(env, "DEPOSITO_SYNC_SEG", "10" if args.demo else "45")),
              ajuste(env, "DEPOSITO_IMPRESORA"), ajuste(env, "DEPOSITO_IMPRESION_OPCIONES"), escribir)

    if args.pdf:
        if not app.sync.sincronizar():
            raise SystemExit("No pude bajar los pedidos de Odoo: " + (estado.sync().get("error") or ""))
        p = next((p for p in estado.pedidos() if p["pedido"] == args.pdf or p["ref"] == args.pdf), None)
        if not p:
            raise SystemExit(f"{args.pdf} no tiene una orden de entrega abierta.")
        print(app.pdf(p["id"])[0])
        return

    app.limpiar_pdfs()
    viejos = estado.limpiar_viejos()
    if viejos:
        log.info("Dejé de seguir %s pedidos cerrados hace más de 30 días", viejos)

    try:
        servidor = ThreadingHTTPServer((escuchar, puerto), Manejador)
    except OSError as e:
        log.error("No pude abrir el puerto %s en %s: %s. ¿Hay otro programa usándolo?",
                  puerto, escuchar, e)
        raise SystemExit(1)
    servidor.app = app
    servidor.ultima_accion = time.monotonic() - 86400  # al arrancar, nadie está tocando nada
    servidor.clave = clave if a_la_red else ""
    # Los nombres de esta PC: una PC de la oficina puede llamarla por ellos (conectar.py).
    servidor.nombres = [socket.gethostname(), socket.getfqdn()]
    servidor.pantallas_locales = tuple(
        p for p in (x.strip() for x in ajuste(env, "DEPOSITO_PANTALLAS_LOCALES",
                                                 "deposito,oficina").split(","))
        if p in PANTALLAS) or PANTALLAS
    app.sync.start()
    log.info("Depósito %s en %s (datos: %s)", VERSION, url, datos)
    if a_la_red:
        log.info("Abierto a la red (%s): la oficina se conecta con «Conectar Oficina»",
                 ", ".join(direcciones_lan()) or "sin IP de red")
    log.info("Odoo: %s", "escribe si existe el campo «Depósito»" if escribir
             else "solo lee (DEPOSITO_ESCRIBIR_ODOO=0)")
    impresora = app.impresora()
    log.info("Impresión directa: %s", impresora or "no (se imprime desde el visor)")
    if not args.sin_ventana:
        threading.Timer(1.0, abrir_ventana, [url, kiosco, navegador]).start()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
    log.info("Programa detenido")


if __name__ == "__main__":
    main()
