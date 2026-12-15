"""
Baja de Odoo las órdenes de entrega y las arma como pedidos para el depósito.

Lo que se aprendió mirando un Odoo real, y que explica cómo se arma cada hoja:

- Al confirmar un pedido de venta, Odoo crea solo una orden de entrega
  (`stock.picking`). Puede haber más de un tipo de salida: todos los de código
  `outgoing` le sirven al depósito, menos el del punto de venta.
- Muchas órdenes abiertas quedan «En espera» (`confirmed`) y no «Listo», porque
  el stock de Odoo no siempre está al día. Por eso NO se filtra por
  disponibilidad: el depósito ve lo que la oficina le manda, no lo que Odoo cree
  que hay.
- LA MEDIDA NO SIEMPRE ESTÁ EN EL PRODUCTO. Un producto «a medida» puede ser un
  solo código, con la medida en una línea de nota del pedido de venta, justo
  debajo («CORTE A 4.20 MTS»). Sin esas notas la hoja no sirve para preparar.
- Las notas NO se pegan al renglón de arriba: van en su lugar, en el mismo
  orden que el pedido de venta, como en el presupuesto de Odoo. Una nota de
  corte puede estar debajo de un tornillo y hablar de los perfiles: pegarla al
  tornillo la pondría en el renglón equivocado.
- Las notas que siguen al renglón de costo de envío son los datos de entrega
  (dirección, quién recibe): van arriba, en «Entrega».
- Una orden de entrega puede ser la parte pendiente de un pedido (una orden
  parcial). Las notas que en el pedido están debajo de renglones que salieron
  en otra entrega NO se descartan: van aparte, en «Otras notas del pedido».
- La nota general del pedido (`sale.order.note`) suele ser una plantilla
  (medios de pago): no se muestra.
"""

import hashlib
import html
import json
import os
import re
from datetime import datetime, timedelta, timezone

from cliente_odoo import CAMPO_DEPOSITO, CAMPO_SALIDA

UTC = timezone.utc
# La hora local del depósito, como offset fijo (sin tzdata). Por defecto -3
# (Argentina, sin horario de verano desde 2009); se cambia con DEPOSITO_UTC_OFFSET.
AR = timezone(timedelta(hours=float(os.getenv("DEPOSITO_UTC_OFFSET") or -3)))

ABIERTOS = ("draft", "waiting", "confirmed", "assigned")
# Las validadas en Odoo en estos días también se bajan, aunque nunca hayan
# pasado por el programa: la oficina las puede mandar igual al depósito.
DIAS_VALIDADAS = 7

CAMPOS_PICKING = [
    "name", "state", "origin", "sale_id", "partner_id", "picking_type_id",
    "scheduled_date", "create_date", "write_date", "date_done", "priority",
    "note", "move_ids", "write_uid",
    # «Depósito» y «Salida»: si todavía no existen en Odoo, el cliente los saca de la consulta solo.
    CAMPO_DEPOSITO, CAMPO_SALIDA,
]
CAMPOS_MOVE = [
    "picking_id", "product_id", "product_uom_qty", "quantity", "uom_id",
    "sale_line_id", "state", "picked", "sequence", "location_id",
]
CAMPOS_VENTA = [
    "name", "partner_id", "partner_shipping_id", "user_id", "commitment_date",
    "order_line", "date_order",
]
# Si el pedido de venta tiene un campo propio con la dirección de entrega (uno de
# Studio, por ejemplo), DEPOSITO_CAMPO_DIRECCION lo nombra y manda sobre la ficha.
CAMPO_DIRECCION = os.getenv("DEPOSITO_CAMPO_DIRECCION") or ""
if CAMPO_DIRECCION:
    CAMPOS_VENTA.append(CAMPO_DIRECCION)
CAMPOS_LINEA_VENTA = [
    "order_id", "sequence", "display_type", "name", "product_id",
    "product_uom_qty", "move_ids",
]

# Códigos que se fabrican a medida: si no traen nota, falta la medida.
# DEPOSITO_CODIGOS_A_MEDIDA, separados por coma. Los que dicen «a medida» en el
# nombre ya cuentan solos.
CODIGOS_A_MEDIDA = {c.strip() for c in (os.getenv("DEPOSITO_CODIGOS_A_MEDIDA") or "").split(",") if c.strip()}
RE_A_MEDIDA = re.compile(r"\ba\s+medida\b", re.I)
RE_ENVIO = re.compile(r"env[ií]o|flete", re.I)


def a_local(texto_utc):
    """Odoo entrega fechas sin zona, en UTC. Se devuelven en hora argentina."""
    if not texto_utc:
        return None
    return (datetime.fromisoformat(texto_utc).replace(tzinfo=UTC)
            .astimezone(AR).isoformat(timespec="seconds"))


def texto_de_html(h):
    if not h:
        return ""
    t = re.sub(r"<br\s*/?>|</p>|</div>|</li>", "\n", h, flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    lineas = (" ".join(l.split()) for l in t.splitlines())
    return "\n".join(l for l in lineas if l)


def _normal(s):
    return " ".join((s or "").lower().split())


def _nombre(valor):
    """Un many2one llega como [id, "nombre"] o False."""
    return valor[1] if valor else ""


def _id(valor):
    return valor[0] if valor else None


def _extras_de_descripcion(linea, producto):
    """Lo que el vendedor le agregó a la descripción del renglón.

    La descripción de una línea de venta arranca con «[código] Producto». Si
    abajo agregaron algo («Desarrollo 990 mm»), eso es una indicación para el
    depósito. Si la reescribieron entera, se muestra entera.
    """
    renglones = [r.strip() for r in (linea or {}).get("name", "").splitlines() if r.strip()]
    if not renglones:
        return []
    codigo = producto.get("default_code") or ""
    base = {_normal(producto.get("display_name")), _normal(producto.get("name")),
            _normal(f"[{codigo}] {producto.get('name', '')}")}
    if _normal(renglones[0]) in base:
        return renglones[1:]
    return renglones


def _texto_nota(linea):
    return " ".join((linea.get("name") or "").split())


def _direccion(venta, partner):
    studio = ((venta or {}).get(CAMPO_DIRECCION) or "") if CAMPO_DIRECCION else ""
    if studio.strip():
        return " ".join(studio.split())
    if not partner:
        return ""
    # La provincia llega como «Buenos Aires (AR)»: el país sobra.
    provincia = re.sub(r"\s*\([A-Z]{2}\)$", "", _nombre(partner.get("state_id")))
    partes = [partner.get("street"), partner.get("street2"), partner.get("city"), provincia]
    return ", ".join(p.strip() for p in partes if p and p.strip())


def huella(filas, notas):
    """Cambia si cambia algo que el depósito tiene que preparar."""
    clave = [[f["tipo"], f.get("codigo"), f.get("producto"), f.get("cantidad"),
              f.get("unidad"), f.get("detalle"), f.get("texto")] for f in filas]
    clave.append(notas)
    return hashlib.sha1(json.dumps(clave, ensure_ascii=False).encode("utf-8")).hexdigest()[:10]


def stock_al_imprimir(odoo, p):
    """Lo que Odoo dice que hay de cada producto de la hoja, en este momento.

    `{producto_id: {"hay": cantidad, "unidad": "..."}}`, leído en la ubicación de
    donde sale cada renglón. Es el stock físico (`qty_available`), no lo libre
    de reservas: si en Odoo casi nada se reserva, lo libre engaña.
    Lee siempre de nuevo, porque lo que vale es el momento de imprimir; si Odoo
    no contesta, la excepción la maneja quien llama y la hoja sale sin la columna llena.
    """
    por_ubicacion = {}
    for f in p.get("filas") or []:
        if f.get("tipo") == "producto" and f.get("producto_id"):
            por_ubicacion.setdefault(f.get("ubicacion_id"), set()).add(f["producto_id"])
    stock = {}
    for ubicacion, ids in por_ubicacion.items():
        contexto = dict(odoo.contexto, **({"location": ubicacion} if ubicacion else {}))
        for prod in odoo.llamar("product.product", "read", ids=sorted(ids),
                                fields=["qty_available", "uom_id"], context=contexto):
            stock[prod["id"]] = {"hay": prod.get("qty_available") or 0.0, "unidad": _nombre(prod.get("uom_id"))}
    return stock


def tipos_de_salida(odoo):
    tipos = odoo.buscar("stock.picking.type", [["code", "=", "outgoing"]],
                        ["id", "name", "sequence_code"])
    # El punto de venta también es una salida, pero no pasa por el depósito.
    return [t for t in tipos if "POS" not in (t.get("sequence_code") or "").upper()]


def bajar(odoo, ids_seguidos=(), dias_validadas=DIAS_VALIDADAS):
    """Todas las órdenes de entrega abiertas, más las que la app sigue aunque
    ya se hayan cerrado en Odoo (para enterarse de que se validaron o se
    cancelaron), más las validadas en los últimos `dias_validadas` días: a
    veces la oficina hace el remito (y valida) antes de que el depósito
    prepare, y el depósito igual tiene que juntar el pedido. Devuelve una
    lista de pedidos listos para mostrar."""
    tipos = [t["id"] for t in tipos_de_salida(odoo)]
    desde = (datetime.now(UTC) - timedelta(days=dias_validadas)).strftime("%Y-%m-%d %H:%M:%S")
    dominio = [["picking_type_id", "in", tipos],
               "|", ["state", "in", list(ABIERTOS)],
               "|", ["id", "in", sorted(ids_seguidos)],
               "&", ["state", "=", "done"], ["date_done", ">=", desde]]
    picks = odoo.buscar("stock.picking", dominio, CAMPOS_PICKING, orden="create_date desc")

    moves = odoo.leer("stock.move", [m for p in picks for m in p["move_ids"]], CAMPOS_MOVE)
    ventas = {v["id"]: v for v in odoo.leer(
        "sale.order", [_id(p.get("sale_id")) for p in picks if p.get("sale_id")], CAMPOS_VENTA)}
    lineas_venta = odoo.leer("sale.order.line",
                             [l for v in ventas.values() for l in v["order_line"]],
                             CAMPOS_LINEA_VENTA)
    productos = {p["id"]: p for p in odoo.leer(
        "product.product", [_id(m.get("product_id")) for m in moves if m.get("product_id")],
        ["default_code", "name", "display_name"])}
    partners = {p["id"]: p for p in odoo.leer(
        "res.partner", [_id(v.get("partner_shipping_id")) for v in ventas.values()
                        if v.get("partner_shipping_id")],
        ["name", "street", "street2", "city", "state_id"])}

    por_pedido = {}
    for l in sorted(lineas_venta, key=lambda l: (l.get("sequence") or 0, l["id"])):
        por_pedido.setdefault(_id(l["order_id"]), []).append(l)
    moves_por_picking = {}
    for m in moves:
        moves_por_picking.setdefault(_id(m["picking_id"]), []).append(m)

    return [_armar(p, moves_por_picking.get(p["id"], []), ventas, por_pedido,
                   productos, partners, odoo) for p in picks]


def _fila_producto(m, linea_venta, productos):
    prod = productos.get(_id(m.get("product_id")), {})
    a_medida = (prod.get("default_code") in CODIGOS_A_MEDIDA
                or bool(RE_A_MEDIDA.search(prod.get("name") or "")))
    return {
        "tipo": "producto",
        "move_id": m["id"],
        # Para leer el stock al imprimir (stock_al_imprimir). No entran en la huella.
        "producto_id": _id(m.get("product_id")),
        "ubicacion_id": _id(m.get("location_id")),
        "codigo": prod.get("default_code") or "",
        "producto": prod.get("name") or _nombre(m.get("product_id")),
        "cantidad": m["product_uom_qty"],
        "unidad": _nombre(m.get("uom_id")),
        "detalle": _extras_de_descripcion(linea_venta, prod),
        "a_medida": a_medida,
        "falta_medida": False,  # se decide cuando están todas las filas
    }


def _filas(moves, lineas_pedido, productos):
    """Los renglones de ESTA orden de entrega, en el orden del pedido de venta,
    con las notas en su lugar.

    Devuelve (filas, notas_entrega, notas_generales, notas_otras)."""
    vivos = [m for m in moves if m.get("state") != "cancel" and m.get("product_uom_qty")]
    por_linea = {}
    for m in sorted(vivos, key=lambda m: (m.get("sequence") or 0, m["id"])):
        por_linea.setdefault(_id(m.get("sale_line_id")), []).append(m)

    filas, notas_entrega, notas_generales, notas_otras = [], [], [], []
    # Qué fue el último renglón que no era nota: decide dónde va cada nota.
    anterior = "inicio"
    for l in lineas_pedido:
        tipo = l.get("display_type")
        if tipo == "line_note":
            texto = _texto_nota(l)
            if not texto:
                continue
            if anterior == "incluido":
                filas.append({"tipo": "nota", "texto": texto})
            elif anterior == "envio":
                notas_entrega.append(texto)
            elif anterior in ("inicio", "servicio"):
                notas_generales.append(texto)
            else:  # debajo de algo que sale en otra orden de entrega
                notas_otras.append(texto)
            continue
        if tipo == "line_section":
            texto = _texto_nota(l)
            if texto:
                filas.append({"tipo": "seccion", "texto": texto})
            anterior = "incluido"
            continue
        propios = por_linea.pop(l["id"], [])
        if propios:
            filas.extend(_fila_producto(m, l, productos) for m in propios)
            anterior = "incluido"
        elif RE_ENVIO.search(l.get("name") or ""):
            anterior = "envio"
        elif not l.get("move_ids"):
            anterior = "servicio"
        else:
            anterior = "otra_entrega"

    # Movimientos agregados a mano en la orden de entrega, sin renglón de venta.
    for sueltos in por_linea.values():
        filas.extend(_fila_producto(m, None, productos) for m in sueltos)

    # Un producto a medida tiene medida si trae detalle o si la sigue una nota.
    for i, f in enumerate(filas):
        if f["tipo"] == "producto" and f["a_medida"] and not f["detalle"]:
            siguiente = filas[i + 1] if i + 1 < len(filas) else None
            f["falta_medida"] = not (siguiente and siguiente["tipo"] == "nota")
    return filas, notas_entrega, notas_generales, notas_otras


def _armar(p, moves, ventas, por_pedido, productos, partners, odoo):
    venta = ventas.get(_id(p.get("sale_id")))
    lineas_pedido = por_pedido.get(venta["id"], []) if venta else []
    filas, notas_entrega, notas_generales, notas_otras = _filas(moves, lineas_pedido, productos)
    productos_fila = [f for f in filas if f["tipo"] == "producto"]

    alertas = []
    faltan = sum(1 for f in productos_fila if f["falta_medida"])
    if faltan == 1:
        alertas.append("Falta la medida en 1 renglón a medida")
    elif faltan:
        alertas.append(f"Falta la medida en {faltan} renglones a medida")

    tiene_envio = any(RE_ENVIO.search(l.get("name") or "") for l in lineas_pedido
                      if not l.get("display_type"))
    partner_envio = partners.get(_id(venta.get("partner_shipping_id"))) if venta else None

    return {
        "id": p["id"],
        "ref": p["name"],
        "pedido": venta["name"] if venta else (p.get("origin") or p["name"]),
        "estado_odoo": p["state"],
        "cliente": _nombre(venta.get("partner_id")) if venta else _nombre(p.get("partner_id")),
        "vendedor": _nombre(venta.get("user_id")) if venta else "",
        "direccion": _direccion(venta, partner_envio),
        "entrega_prometida": a_local(venta.get("commitment_date")) if venta else None,
        "creado": a_local(p.get("create_date")),
        "programado": a_local(p.get("scheduled_date")),
        "cerrado": a_local(p.get("date_done")),
        "cerrado_por": _nombre(p.get("write_uid")) if p["state"] in ("done", "cancel") else "",
        "urgente_odoo": p.get("priority") == "1",
        # Lo que dice el campo «Depósito» en Odoo, y quién tocó la orden por última vez
        # (si alguien la mandó al depósito desde Odoo, es esa persona).
        "deposito_odoo": p.get(CAMPO_DEPOSITO) or "",
        # El día que sale («2026-10-16»), si está cargado en Odoo.
        "salida_odoo": p.get(CAMPO_SALIDA) or "",
        "modificado_por": _nombre(p.get("write_uid")),
        "nota_odoo": texto_de_html(p.get("note")),
        "tiene_costo_envio": tiene_envio,
        "notas_entrega": notas_entrega,
        "notas_generales": notas_generales,
        "notas_otras": notas_otras,
        "filas": filas,
        "renglones": len(productos_fila),
        "alertas": alertas,
        "huella": huella(filas, notas_entrega + notas_generales + notas_otras),
        "link_odoo": odoo.link("stock.picking", p["id"]),
    }
