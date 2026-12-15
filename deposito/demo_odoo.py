"""
Un Odoo de mentira, en memoria, para probar el programa sin un Odoo de verdad.

    python3 deposito.py --demo

Contesta las mismas llamadas que el programa le hace al Odoo real (search_read,
read, fields_get, write, message_post) con datos inventados: una distribuidora
de materiales con clientes, productos y pedidos de venta que no existen. Nada de
lo que se marca sale de la memoria: al cerrar el programa, la demo vuelve a empezar.

Las escrituras pasan por el mismo control que con el Odoo real
(Odoo._exigir_permitida): si el programa intentara escribir algo fuera de la
lista, la demo lo rechaza igual que el cliente de verdad.

Para que se vea cómo trabaja el depósito, cada tanto entra un pedido nuevo
(DEMO_PEDIDO_NUEVO_SEG, 120 segundos), y los que la oficina marcó como
«Salió» se validan solos un rato después, como haría la oficina en Odoo.
"""

import itertools
import os
import random
import threading
import time
from datetime import datetime, timedelta, timezone

from cliente_odoo import CAMPO_DEPOSITO, CAMPO_SALIDA, LECTURA, ErrorOdoo, Odoo

UTC = timezone.utc
SEMILLA = 6  # con esta salen todos los casos: medida faltante, secciones, entrega parcial

CLIENTES = [
    ("Constructora Delta", "Calle de los Álamos 1520", "Villa Norte"),
    ("Cubiertas del Sur", "Ruta 9 km 41", "Puerto Claro"),
    ("Obra Las Lomas", "Los Paraísos 233", "Las Lomas"),
    ("Herrería Montes", "Pasaje Sol 88", "Pueblo Nuevo"),
    ("Arq. Valeria Ríos", "Calle 14 n.º 1170", "Villa Sur"),
    ("Galpones Centauro", "Parque Industrial, lote 12", "Puerto Claro"),
    ("Familia Ibarra", "Las Acacias 905", "Pueblo Nuevo"),
    ("Metalúrgica Orión", "Av. del Trabajo 3300", "Villa Norte"),
]
VENDEDORES = ["Lucía", "Martín", "Sofía"]
OFICINA = "Carla"

# (código, nombre, unidad, stock)
PRODUCTOS = [
    ("100101", "Chapa acanalada galvanizada C25 x 3,00 m", "Unidades", 140),
    ("100102", "Chapa acanalada galvanizada C25 x 4,00 m", "Unidades", 85),
    ("100103", "Chapa trapezoidal prepintada negra x 6,00 m", "Unidades", 22),
    ("100110", "Cumbrera galvanizada x 2,00 m", "Unidades", 60),
    ("100120", "Perfil C 100 x 50 x 2,0 mm x 12 m", "Unidades", 34),
    ("100121", "Perfil C 120 x 50 x 2,0 mm x 12 m", "Unidades", 18),
    ("100130", "Tubo estructural 40 x 40 x 1,6 mm x 6 m", "Unidades", 75),
    ("100131", "Tubo estructural 60 x 40 x 2,0 mm x 6 m", "Unidades", 9),
    ("100140", "Hierro aletado 8 mm x 12 m", "Unidades", 400),
    ("100141", "Hierro aletado 10 mm x 12 m", "Unidades", 260),
    ("100142", "Hierro aletado 12 mm x 12 m", "Unidades", 0),
    ("100150", "Malla electrosoldada 15 x 15 cm, 4,2 mm", "Unidades", 48),
    ("100160", "Tornillo autoperforante 14 x 2\" con arandela", "Cajas", 31),
    ("100161", "Tornillo T2 punta mecha 10 x 3/4\"", "Cajas", 54),
    ("100170", "Aislante doble aluminio con espuma 10 mm", "Rollos", 16),
    ("100171", "Membrana hidrófuga para techo", "Rollos", 12),
    ("100180", "Canaleta galvanizada a medida", "Metros", 0),
    ("100181", "Babeta a medida", "Metros", 0),
    ("100190", "Alambre de atar n.º 16", "Kilos", 120),
    ("100191", "Clavo punta París 2 1/2\"", "Kilos", 45),
]

# Notas que el vendedor escribe debajo de un producto a medida.
CORTES = ["DESARROLLO 33 CM - 12 MTS LINEALES", "CORTE A 4,20 MTS", "DESARROLLO 50 CM - 8 MTS",
          "CORTAR EN 3 PARTES IGUALES"]
ENTREGAS = ["Recibe el capataz, de 8 a 16 h", "Llamar al llegar, portón verde",
            "Descargar en el fondo, entrada por la calle lateral"]


def _fecha(dt):
    """Odoo guarda las fechas en UTC, sin zona."""
    return dt.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _m2o(registro):
    return [registro["id"], registro["display_name"]] if registro else False


class _Base:
    """Los modelos de la demo: {modelo: {id: registro}}."""

    def __init__(self):
        self.tablas = {}
        self._ids = itertools.count(1)

    def crear(self, modelo, **valores):
        rid = next(self._ids)
        valores["id"] = rid
        valores.setdefault("display_name", valores.get("name", f"{modelo},{rid}"))
        self.tablas.setdefault(modelo, {})[rid] = valores
        return valores

    def todos(self, modelo):
        return list(self.tablas.get(modelo, {}).values())


def _cumple(registro, dominio):
    """Un dominio de Odoo en notación polaca: '|', '&', '!' y condiciones [campo, op, valor]."""
    pila = []
    for elemento in reversed(dominio):
        if elemento == "!":
            pila.append(not pila.pop())
        elif elemento in ("|", "&"):
            a, b = pila.pop(), pila.pop()
            pila.append((a or b) if elemento == "|" else (a and b))
        else:
            pila.append(_condicion(registro, *elemento))
    return all(pila)


def _condicion(registro, campo, op, valor):
    actual = registro.get(campo)
    if isinstance(actual, list) and len(actual) == 2 and isinstance(actual[0], int) \
            and isinstance(actual[1], str):
        actual = actual[0]  # many2one: se compara por id
    if op == "=":
        return actual == valor
    if op == "!=":
        return actual != valor
    if op == "in":
        return actual in valor
    if op == "not in":
        return actual not in valor
    if actual in (None, False):
        return False
    return {">=": actual >= valor, "<=": actual <= valor, ">": actual > valor, "<": actual < valor}[op]


class DemoOdoo(Odoo):
    def __init__(self, semilla=SEMILLA, cada_nuevo=None):
        super().__init__("http://odoo.demo", "demo", "demo", escribir=True)
        self.url = "http://odoo.demo"
        self._lock = threading.Lock()
        self._azar = random.Random(semilla)
        self._b = _Base()
        self._numero = itertools.count(41)
        self.notas = []  # lo que el programa dejó en el historial de las órdenes
        self._cada_nuevo = cada_nuevo if cada_nuevo is not None else int(os.getenv("DEMO_PEDIDO_NUEVO_SEG") or 120)
        self._ultimo_nuevo = time.monotonic()
        self._sembrar()

    # -- datos inventados

    def _sembrar(self):
        b = self._b
        self.salida = b.crear("stock.picking.type", name="Órdenes de entrega", code="outgoing",
                              sequence_code="OUT")
        b.crear("stock.picking.type", name="Punto de venta", code="outgoing", sequence_code="POS")
        self.stock_ubicacion = b.crear("stock.location", name="DEP/Stock")
        self.usuarios = {n: b.crear("res.users", name=n) for n in VENDEDORES + [OFICINA]}
        self.unidades = {}
        for _, _, unidad, _ in PRODUCTOS:
            if unidad not in self.unidades:
                self.unidades[unidad] = b.crear("uom.uom", name=unidad)
        self.productos = [b.crear("product.product", default_code=c, name=n,
                                  display_name=f"[{c}] {n}", uom_id=_m2o(self.unidades[u]),
                                  qty_available=float(s))
                          for c, n, u, s in PRODUCTOS]
        self.envio = b.crear("product.product", default_code="ENV", name="Costo de envío",
                             display_name="[ENV] Costo de envío", uom_id=_m2o(self.unidades["Unidades"]),
                             qty_available=0.0)
        self.provincia = b.crear("res.country.state", name="Provincia Demo (AR)")
        self.clientes = [b.crear("res.partner", name=n, street=calle, street2=False, city=ciudad,
                                 state_id=_m2o(self.provincia))
                         for n, calle, ciudad in CLIENTES]
        ahora = datetime.now(UTC)
        # Doce pedidos de los últimos días: casi todos abiertos, dos ya entregados.
        for i in range(12):
            creado = ahora - timedelta(hours=6 * (12 - i) + self._azar.randint(0, 5))
            self._pedido(creado, validado=i < 2)
        # Uno con entrega parcial: la mitad ya salió, la otra mitad queda pendiente.
        self._pedido(ahora - timedelta(hours=3), parcial=True)

    def _lineas_al_azar(self):
        cuantas = self._azar.randint(2, 6)
        elegidos = self._azar.sample(self.productos, cuantas)
        lineas = []
        for prod in elegidos:
            cantidad = float(self._azar.choice([1, 2, 4, 6, 10, 12, 20, 25, 50]))
            lineas.append(("producto", prod, cantidad))
            if "a medida" in prod["name"]:
                # Casi siempre el vendedor escribe la medida debajo; a veces se olvida,
                # y la hoja avisa que falta.
                if self._azar.random() < 0.75:
                    lineas.append(("nota", self._azar.choice(CORTES), None))
        return lineas

    def _pedido(self, creado, validado=False, parcial=False):
        b = self._b
        cliente = self._azar.choice(self.clientes)
        vendedor = self.usuarios[self._azar.choice(VENDEDORES)]
        nombre = f"S{next(self._numero):05d}"
        lineas = self._lineas_al_azar()
        if self._azar.random() < 0.3:
            lineas.insert(0, ("seccion", "PARA LA PRIMERA ETAPA DE LA OBRA", None))
        con_envio = self._azar.random() < 0.6
        if con_envio:
            lineas.append(("envio", self.envio, 1.0))
            lineas.append(("nota", self._azar.choice(ENTREGAS), None))
        venta = b.crear("sale.order", name=nombre, partner_id=_m2o(cliente),
                        partner_shipping_id=_m2o(cliente), user_id=_m2o(vendedor),
                        commitment_date=_fecha(creado + timedelta(days=2)) if con_envio else False,
                        order_line=[], date_order=_fecha(creado))
        registros = []
        for secuencia, (tipo, cosa, cantidad) in enumerate(lineas, start=1):
            if tipo == "producto" or tipo == "envio":
                linea = b.crear("sale.order.line", order_id=_m2o(venta), sequence=secuencia * 10,
                                display_type=False, name=cosa["display_name"], product_id=_m2o(cosa),
                                product_uom_qty=cantidad, move_ids=[])
            else:
                linea = b.crear("sale.order.line", order_id=_m2o(venta), sequence=secuencia * 10,
                                display_type="line_note" if tipo == "nota" else "line_section",
                                name=cosa, product_id=False, product_uom_qty=0.0, move_ids=[])
            venta["order_line"].append(linea["id"])
            registros.append((tipo, cosa, cantidad, linea))

        productos = [(cosa, cantidad, linea) for tipo, cosa, cantidad, linea in registros if tipo == "producto"]
        if parcial and len(productos) >= 2:
            mitad = len(productos) // 2
            self._entrega(venta, cliente, productos[:mitad], creado, "done")
            self._entrega(venta, cliente, productos[mitad:], creado, "confirmed")
        else:
            self._entrega(venta, cliente, productos, creado, "done" if validado else "confirmed")
        return venta

    def _entrega(self, venta, cliente, productos, creado, estado):
        b = self._b
        numero = len(b.todos("stock.picking")) + 1
        pick = b.crear("stock.picking", name=f"DEP/OUT/{numero:05d}", state=estado, origin=venta["name"],
                       sale_id=_m2o(venta), partner_id=_m2o(cliente), picking_type_id=_m2o(self.salida),
                       scheduled_date=_fecha(creado + timedelta(days=1)), create_date=_fecha(creado),
                       write_date=_fecha(creado), priority="0", note=False, move_ids=[],
                       write_uid=_m2o(self.usuarios[OFICINA]),
                       date_done=_fecha(creado + timedelta(hours=5)) if estado == "done" else False,
                       **{CAMPO_DEPOSITO: False, CAMPO_SALIDA: False})
        for secuencia, (prod, cantidad, linea) in enumerate(productos, start=1):
            move = b.crear("stock.move", picking_id=_m2o(pick), product_id=_m2o(prod),
                           product_uom_qty=cantidad, quantity=cantidad if estado == "done" else 0.0,
                           uom_id=prod["uom_id"], sale_line_id=_m2o(linea), state=estado,
                           picked=estado == "done", sequence=secuencia,
                           location_id=_m2o(self.stock_ubicacion))
            pick["move_ids"].append(move["id"])
            linea["move_ids"].append(move["id"])
        return pick

    def _vida(self):
        """Lo que pasa solo entre una sincronización y la otra."""
        ahora = time.monotonic()
        if self._cada_nuevo and ahora - self._ultimo_nuevo >= self._cada_nuevo:
            self._ultimo_nuevo = ahora
            self._pedido(datetime.now(UTC))
        # Lo que salió hace más de un minuto, la oficina lo valida en Odoo.
        for pick in self._b.todos("stock.picking"):
            salio = pick.get("_salio_en")
            if salio and pick["state"] != "done" and ahora - salio > 60:
                pick.update(state="done", date_done=_fecha(datetime.now(UTC)),
                            write_uid=_m2o(self.usuarios[OFICINA]))

    def cuantas(self):
        return sum(1 for p in self._b.todos("stock.picking") if p["state"] != "done")

    # -- la API

    def llamar(self, modelo, metodo, **kw):
        if metodo not in LECTURA:
            self._exigir_permitida(modelo, metodo, kw)
        with self._lock:
            if metodo == "search_read":
                self._vida()
            return getattr(self, "_" + metodo)(modelo, **kw)

    def _registros(self, modelo, dominio):
        return [r for r in self._b.todos(modelo) if _cumple(r, dominio or [])]

    @staticmethod
    def _campos_de(registro, campos):
        return {c: registro.get(c, False) for c in ["id", *(campos or registro.keys())]
                if not c.startswith("_")}

    def _search_read(self, modelo, domain=None, fields=None, order=None, limit=None, context=None):
        filas = self._registros(modelo, domain)
        if order:
            campo, _, sentido = order.partition(" ")
            filas.sort(key=lambda r: r.get(campo) or "", reverse=sentido.strip().lower() == "desc")
        if limit:
            filas = filas[:limit]
        return [self._campos_de(r, fields) for r in filas]

    def _search_count(self, modelo, domain=None, context=None):
        return len(self._registros(modelo, domain))

    def _read(self, modelo, ids=(), fields=None, context=None):
        tabla = self._b.tablas.get(modelo, {})
        faltan = [i for i in ids if i not in tabla]
        if faltan:
            raise ErrorOdoo(f"{modelo}.read: no existen {faltan}", 404)
        return [self._campos_de(tabla[i], fields) for i in ids]

    def _fields_get(self, modelo, allfields=None, attributes=None, context=None):
        muestra = next(iter(self._b.tablas.get(modelo, {}).values()), {})
        campos = {c: {"type": "char"} for c in muestra if not c.startswith("_")}
        if modelo == "stock.picking":
            campos[CAMPO_DEPOSITO] = {"type": "selection", "selection": [
                ["enviado", "En el depósito"], ["preparado", "Preparado"], ["salio", "Salió"]]}
            campos[CAMPO_SALIDA] = {"type": "date"}
        if allfields:
            return {c: campos[c] for c in allfields if c in campos}
        return campos

    def _context_get(self, modelo, context=None):
        return dict(self.contexto)

    def _write(self, modelo, ids=(), vals=None, context=None):
        tabla = self._b.tablas.get(modelo, {})
        for i in ids:
            if i not in tabla:
                raise ErrorOdoo(f"{modelo}.write: no existe {i}", 404, definitivo=True)
            tabla[i].update(vals or {})
            tabla[i]["write_date"] = _fecha(datetime.now(UTC))
            if (vals or {}).get(CAMPO_DEPOSITO) == "salio":
                tabla[i]["_salio_en"] = time.monotonic()
        return True

    def _message_post(self, modelo, ids=(), body="", subtype_xmlid=None, message_type=None, context=None):
        for i in ids:
            self.notas.append({"modelo": modelo, "id": i, "texto": body})
        return [len(self.notas)]
