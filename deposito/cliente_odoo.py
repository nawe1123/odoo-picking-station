"""
Cliente de Odoo para el programa del depósito. API JSON-2 (Odoo 19 en adelante).

Por qué JSON-2 y no /jsonrpc: los errores vuelven con su código HTTP (404 si el
método no existe, 401 si la clave no sirve), en vez del «HTTP 200 con el error
adentro» de la API vieja. Y la API vieja se retira en una versión futura.

Lee siempre. ESCRIBE solo si se lo piden (`escribir=True`, que sale de
DEPOSITO_ESCRIBIR_ODOO=1) y solo lo que está en ESCRITURA: los campos «Depósito»
y «Salida», la estrella de urgente de la orden de entrega, y una nota interna en
su historial. Toda llamada pasa por Odoo.llamar(), que rechaza cualquier otra cosa
antes de mandarla. Nunca valida, nunca cancela, nunca toca stock: validar sigue
siendo de la oficina.
"""

import json
import os
import socket
import urllib.error
import urllib.request

# Lo que el programa puede pedirle a Odoo sin escribir nada.
LECTURA = frozenset({"search_read", "search_count", "read", "fields_get", "context_get"})

# El campo que guarda en Odoo dónde está cada orden de entrega: «En el depósito»
# (enviado) o «Preparado». Lo crea campo_odoo.py. El nombre se puede cambiar con
# DEPOSITO_CAMPO_ODOO, para un Odoo donde ya exista con otro nombre.
CAMPO_DEPOSITO = os.getenv("DEPOSITO_CAMPO_ODOO") or "x_studio_deposito"
VALORES_DEPOSITO = ("enviado", "preparado")
# «Salió» (desde la 1.3): el pedido ya se entregó o se lo llevaron. Es aparte de
# validar, porque la oficina valida para poder imprimir el remito, antes de que salga.
# Si el valor no existe en Odoo, el programa lo guarda igual y solo deja la nota.
VALOR_SALIO = "salio"
# El día que sale el pedido, elegido por la oficina (fecha, sin hora). También lo crea
# campo_odoo.py; mientras no exista, la fecha queda en el programa y en la nota.
CAMPO_SALIDA = os.getenv("DEPOSITO_CAMPO_SALIDA") or "x_studio_salida"

# Lo único que el programa puede escribir: (modelo, método) -> qué se puede mandar.
ESCRITURA = {
    ("stock.picking", "write"): frozenset({CAMPO_DEPOSITO, CAMPO_SALIDA, "priority"}),
    ("stock.picking", "message_post"): frozenset({"body", "subtype_xmlid", "message_type"}),
}
# La nota va siempre como nota interna: con otro tipo, Odoo se la puede mandar
# por mail a los seguidores de la orden, y entre ellos puede estar el cliente.
NOTA_INTERNA = "mail.mt_note"


class ErrorOdoo(Exception):
    """Odoo contestó, pero con un error (o la llamada no está permitida).

    `codigo` es el código HTTP, si lo hubo. `definitivo` dice si reintentar la
    misma llamada va a dar lo mismo: un dato rechazado o un pedido que ya no
    existe no se arreglan solos; la falta de conexión o un Odoo caído, sí.
    """

    def __init__(self, mensaje, codigo=None, definitivo=None):
        super().__init__(mensaje)
        self.codigo = codigo
        if definitivo is None:
            definitivo = codigo in (400, 404, 422)
        self.definitivo = definitivo


class SinConexion(ErrorOdoo):
    """No se pudo hablar con Odoo: red, DNS o tiempo agotado."""

    def __init__(self, mensaje):
        super().__init__(mensaje, None, False)


class Odoo:
    def __init__(self, url, db, api_key, timeout=30, escribir=False, idioma="es_AR",
                 zona="America/Argentina/Buenos_Aires"):
        self.url = url.rstrip("/")
        self.db = db
        self._clave = api_key
        self.timeout = timeout
        self.escribir = escribir
        # Sin idioma, Odoo devuelve los nombres en inglés («Units», «New»).
        self.contexto = {"lang": idioma, "tz": zona}
        self._campos = {}

    def llamar(self, modelo, metodo, **kw):
        if metodo not in LECTURA:
            self._exigir_permitida(modelo, metodo, kw)
        kw.setdefault("context", self.contexto)
        pedido = urllib.request.Request(
            f"{self.url}/json/2/{modelo}/{metodo}",
            data=json.dumps(kw).encode("utf-8"),
            headers={
                "Authorization": f"bearer {self._clave}",
                "X-Odoo-Database": self.db,
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": "deposito",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(pedido, timeout=self.timeout) as r:
                cuerpo = r.read()
        except urllib.error.HTTPError as e:
            raise ErrorOdoo(f"{modelo}.{metodo}: HTTP {e.code} — {_mensaje(e)}", e.code) from None
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as e:
            raise SinConexion(f"Sin conexión con Odoo: {getattr(e, 'reason', e)}") from None
        return json.loads(cuerpo) if cuerpo else None

    def _exigir_permitida(self, modelo, metodo, kw):
        """Frena, antes de mandarla, cualquier escritura que no sea exactamente
        una de las de ESCRITURA."""
        def rechazar(motivo):
            raise ErrorOdoo(f"{modelo}.{metodo} bloqueado: {motivo}", definitivo=True)

        if not self.escribir:
            rechazar("este programa está configurado para no escribir en Odoo")
        permitido = ESCRITURA.get((modelo, metodo))
        if permitido is None:
            rechazar("no está en la lista de lo que el programa puede escribir")
        ids = kw.get("ids")
        if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
            rechazar("falta la lista de ids")
        if metodo == "write":
            campos = set(kw.get("vals") or {})
            if set(kw) - {"ids", "vals", "context"} or not campos or not campos <= permitido:
                rechazar(f"solo puede escribir {', '.join(sorted(permitido))}")
        elif metodo == "message_post":
            if set(kw) - {"ids", "context"} - permitido:
                rechazar("la nota lleva solo el texto")
            if kw.get("subtype_xmlid") != NOTA_INTERNA or kw.get("message_type", "comment") != "comment":
                rechazar("solo notas internas, que no le llegan a nadie por mail")

    def campos(self, modelo):
        """Los campos que existen de verdad en este Odoo.

        Un campo inexistente no devuelve vacío: tira error y se lleva puesta la
        consulta entera. Entre versiones cambian de nombre sin aviso (en 19.3,
        `product_uom` de stock.move pasó a ser `uom_id`). Por eso se pregunta
        primero y se pide después.
        """
        if modelo not in self._campos:
            self._campos[modelo] = set(self.llamar(modelo, "fields_get", attributes=["type"]))
        return self._campos[modelo]

    def olvidar_campos(self, modelo):
        """Que la próxima consulta vuelva a preguntar qué campos hay (se creó uno)."""
        self._campos.pop(modelo, None)

    def _filtrar(self, modelo, campos):
        existentes = self.campos(modelo)
        return [c for c in campos if c in existentes]

    def leer(self, modelo, ids, campos):
        ids = sorted(set(ids))
        if not ids:
            return []
        return self.llamar(modelo, "read", ids=ids, fields=self._filtrar(modelo, campos))

    def buscar(self, modelo, dominio, campos, orden=None, limite=None):
        kw = {"domain": dominio, "fields": self._filtrar(modelo, campos)}
        if orden:
            kw["order"] = orden
        if limite:
            kw["limit"] = limite
        return self.llamar(modelo, "search_read", **kw)

    def campo_deposito(self):
        """None si el campo «Depósito» no está listo en Odoo; si no, sus valores.

        Tiene que existir y tener los dos valores que usa el programa. Si alguien
        lo borra o le cambia los valores, el programa deja de escribir solo."""
        info = self.llamar("stock.picking", "fields_get", allfields=[CAMPO_DEPOSITO],
                           attributes=["type", "selection"]) or {}
        campo = info.get(CAMPO_DEPOSITO)
        if not campo or campo.get("type") != "selection":
            return None
        valores = [v for v, _ in campo.get("selection") or []]
        return valores if set(VALORES_DEPOSITO) <= set(valores) else None

    def campo_salida(self):
        """¿Existe el campo «Salida» (una fecha) en las órdenes de entrega?"""
        info = self.llamar("stock.picking", "fields_get", allfields=[CAMPO_SALIDA],
                           attributes=["type"]) or {}
        return (info.get(CAMPO_SALIDA) or {}).get("type") == "date"

    def link(self, modelo, rec_id):
        """El link al formulario del registro en Odoo."""
        return f"{self.url}/web#id={rec_id}&model={modelo}&view_type=form"


def _mensaje(e):
    try:
        datos = json.loads(e.read() or b"{}")
        return datos.get("message") or datos.get("name") or str(e)
    except Exception:
        return str(e)
