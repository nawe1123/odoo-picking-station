#!/usr/bin/env python3
"""
Los campos «Depósito» y «Salida» de las órdenes de entrega de Odoo: verlos, crearlos y sacarlos.

Es lo que necesita el programa del depósito para guardar en Odoo dónde está cada
pedido. Se corre una vez, desde la máquina de quien administra Odoo, con una clave que
pueda crear campos. NO lo corre la PC del depósito: su clave escribe solo
lo que permite cliente_odoo.py.

    python campo_odoo.py              # cómo está y qué se crearía (solo lee)
    python campo_odoo.py --crear      # PRODUCCIÓN: crea el campo y lo muestra en pantalla
    python campo_odoo.py --revertir   # PRODUCCIÓN: saca las vistas y el campo

Lo que crea:
- stock.picking.x_studio_deposito, de selección: «En el depósito» (enviado),
  «Preparado» (preparado) y, desde la 1.3, «Salió» (salio): ya se entregó o se lo
  llevaron, que es aparte de validar. Con seguimiento, así el historial de la orden dice
  quién lo cambió a mano. No se copia: la entrega parcial que queda pendiente
  arranca sin marcar, y el depósito la ve como nueva.
- stock.picking.x_studio_salida (1.3), una fecha: el día que sale el pedido, que
  elige la oficina al mandarlo al depósito. Con seguimiento y sin copiarse. No es
  la «Fecha programada» de Odoo, que es la que imprime el remito.
- Tres vistas que heredan de las de Inventario:
  · el formulario de la orden de entrega, debajo de «Documento origen»;
  · la lista, con la columna (se puede ocultar);
  · la búsqueda, con los filtros «En el depósito», «Preparado en el depósito»
    (solo órdenes abiertas) y «Salió del depósito».
  Si las vistas ya existen y están viejas, --crear las actualiza.
Nada de esto toca stock ni cambia cómo se valida una entrega.

--revertir se niega si hay órdenes con el campo cargado, salvo con --forzar:
borrar el campo borra lo que tenga.
"""

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))

from cliente_odoo import CAMPO_DEPOSITO, CAMPO_SALIDA, VALOR_SALIO, VALORES_DEPOSITO  # noqa: E402
from deposito import cargar_env  # noqa: E402

for _flujo in (sys.stdout, sys.stderr):
    try:
        _flujo.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

MODELO = "stock.picking"
ETIQUETAS = {"enviado": "En el depósito", "preparado": "Preparado", VALOR_SALIO: "Salió"}
AYUDA = ("Lo escribe el programa del depósito. «En el depósito»: la oficina lo mandó a preparar. "
         "«Preparado»: el depósito lo terminó. «Salió»: ya se entregó o se lo llevaron (es aparte de "
         "validar). Se puede cambiar a mano, y el programa del depósito lo toma.")
AYUDA_SALIDA = ("El día que sale el pedido. Lo elige la oficina al mandarlo al depósito, en el programa "
                "del depósito. No es la fecha programada (la que imprime el remito).")
ABIERTAS = "('state', 'not in', ('done', 'cancel'))"
VISTAS = [
    {"nombre": "Depósito: campo en el formulario de la orden de entrega",
     "base": "stock.view_picking_form",
     "arch": ("<data><xpath expr=\"//field[@name='origin']\" position=\"after\">"
              f"<field name=\"{CAMPO_DEPOSITO}\" readonly=\"state == 'cancel'\"/>"
              f"<field name=\"{CAMPO_SALIDA}\" readonly=\"state == 'cancel'\"/>"
              "</xpath></data>")},
    {"nombre": "Depósito: columna en la lista de órdenes de entrega",
     "base": "stock.vpicktree",
     "arch": ("<data><xpath expr=\"//field[@name='origin']\" position=\"after\">"
              f"<field name=\"{CAMPO_DEPOSITO}\" optional=\"show\" widget=\"badge\" "
              f"decoration-info=\"{CAMPO_DEPOSITO} == 'enviado'\" "
              f"decoration-success=\"{CAMPO_DEPOSITO} == 'preparado'\" "
              f"decoration-muted=\"{CAMPO_DEPOSITO} == '{VALOR_SALIO}'\"/>"
              f"<field name=\"{CAMPO_SALIDA}\" optional=\"show\"/>"
              "</xpath></data>")},
    {"nombre": "Depósito: filtros en la búsqueda de órdenes de entrega",
     "base": "stock.view_picking_internal_search",
     "arch": ("<data><xpath expr=\"//filter[@name='starred']\" position=\"after\">"
              "<separator/>"
              "<filter name=\"x_deposito_en_deposito\" string=\"En el depósito\" "
              f"domain=\"[('{CAMPO_DEPOSITO}', '=', 'enviado'), {ABIERTAS}]\"/>"
              "<filter name=\"x_deposito_preparado\" string=\"Preparado en el depósito\" "
              f"domain=\"[('{CAMPO_DEPOSITO}', '=', 'preparado'), {ABIERTAS}]\"/>"
              "<filter name=\"x_deposito_salio\" string=\"Salió del depósito\" "
              f"domain=\"[('{CAMPO_DEPOSITO}', '=', '{VALOR_SALIO}')]\"/>"
              "</xpath></data>")},
]


def conectar(ruta_env):
    env = cargar_env(ruta_env)
    url, db, clave = env["ODOO_URL"].rstrip("/"), env["ODOO_DB"], env["ODOO_API_KEY"]

    def kw(modelo, metodo, **args):
        args.setdefault("context", {"lang": "es_AR"})
        pedido = urllib.request.Request(
            f"{url}/json/2/{modelo}/{metodo}", data=json.dumps(args).encode("utf-8"), method="POST",
            headers={"Authorization": f"bearer {clave}", "X-Odoo-Database": db,
                     "Content-Type": "application/json; charset=utf-8", "User-Agent": "deposito-campo"})
        try:
            with urllib.request.urlopen(pedido, timeout=60) as r:
                cuerpo = r.read()
        except urllib.error.HTTPError as e:
            try:
                mensaje = json.loads(e.read() or b"{}").get("message") or str(e)
            except ValueError:
                mensaje = str(e)
            raise SystemExit(f"{modelo}.{metodo}: HTTP {e.code} — {mensaje}") from None
        return json.loads(cuerpo) if cuerpo else None
    return kw


def campo(kw, nombre=CAMPO_DEPOSITO):
    r = kw("ir.model.fields", "search_read", domain=[["model", "=", MODELO], ["name", "=", nombre]],
           fields=["id", "field_description", "ttype", "tracking", "copied", "selection_ids"])
    return r[0] if r else None


def opciones(kw, f):
    return kw("ir.model.fields.selection", "search_read", domain=[["field_id", "=", f["id"]]],
              fields=["value", "name", "sequence"], order="sequence, id")


def vista(kw, nombre):
    r = kw("ir.ui.view", "search_read", domain=[["name", "=", nombre], ["active", "in", [True, False]]],
           fields=["id", "active", "inherit_id", "arch_base"])
    return r[0] if r else None


def id_de(kw, xmlid):
    modulo, nombre = xmlid.split(".")
    r = kw("ir.model.data", "search_read", domain=[["module", "=", modulo], ["name", "=", nombre]],
           fields=["res_id", "model"])
    if not r or r[0]["model"] != "ir.ui.view":
        raise SystemExit(f"No encuentro la vista {xmlid} en Odoo.")
    return r[0]["res_id"]


def ver(kw):
    f = campo(kw)
    if not f:
        print(f"Campo {MODELO}.{CAMPO_DEPOSITO}: NO EXISTE")
        print(f"  --crear lo crea: «Depósito», selección {', '.join(f'{v} = «{e}»' for v, e in ETIQUETAS.items())},"
              " con seguimiento y sin copiarse a las entregas parciales.")
    else:
        valores = [(o["value"], o["name"]) for o in opciones(kw, f)]
        print(f"Campo {MODELO}.{CAMPO_DEPOSITO} (id {f['id']}): «{f['field_description']}», {f['ttype']}, "
              f"seguimiento {'sí' if f['tracking'] else 'no'}, se copia: {'sí' if f['copied'] else 'no'}")
        print("  Valores: " + ", ".join(f"{v} = «{e}»" for v, e in valores))
        faltan = [v for v in VALORES_DEPOSITO if v not in dict(valores)]
        if faltan:
            print(f"  FALTAN los valores {faltan}: el programa del depósito no va a escribir.")
        for v, e in valores:
            n = kw(MODELO, "search_count", domain=[[CAMPO_DEPOSITO, "=", v]])
            print(f"  Órdenes en «{e}»: {n}")
        if VALOR_SALIO not in dict(valores):
            print(f"  Falta el valor {VALOR_SALIO} = «Salió»: --crear lo agrega.")
    fs = campo(kw, CAMPO_SALIDA)
    print(f"Campo {MODELO}.{CAMPO_SALIDA}: " + (f"id {fs['id']}, «{fs['field_description']}», {fs['ttype']}" if fs
          else "NO EXISTE (--crear lo crea: «Salida», fecha, con seguimiento)"))
    for v in VISTAS:
        existente = vista(kw, v["nombre"])
        estado = (f"id {existente['id']}" + ("" if existente["active"] else " (archivada)")
                  + ("" if _igual(existente["arch_base"], v["arch"]) else " — VIEJA: --crear la actualiza")) \
            if existente else f"NO EXISTE (--crear la agrega a {v['base']})"
        print(f"Vista «{v['nombre']}»: {estado}")


def crear(kw):
    f = campo(kw)
    if f:
        print(f"El campo ya existía (id {f['id']})")
        valores = {o["value"] for o in opciones(kw, f)}
        for i, (valor, etiqueta) in enumerate(ETIQUETAS.items(), 1):
            if valor not in valores:
                kw("ir.model.fields.selection", "create",
                   vals_list=[{"field_id": f["id"], "value": valor, "name": etiqueta, "sequence": i}])
                print(f"  Valor agregado: {valor} = «{etiqueta}»")
    else:
        modelo = kw("ir.model", "search_read", domain=[["model", "=", MODELO]], fields=["id"])[0]["id"]
        nuevo = kw("ir.model.fields", "create", vals_list=[{
            "model_id": modelo, "model": MODELO, "name": CAMPO_DEPOSITO, "field_description": "Depósito",
            "ttype": "selection", "state": "manual", "store": True, "copied": False, "tracking": 1,
            "help": AYUDA,
            "selection_ids": [[0, 0, {"value": v, "name": e, "sequence": i}]
                              for i, (v, e) in enumerate(ETIQUETAS.items(), 1)],
        }])
        print(f"Campo creado: {MODELO}.{CAMPO_DEPOSITO} (id {nuevo[0] if isinstance(nuevo, list) else nuevo})")
    fs = campo(kw, CAMPO_SALIDA)
    if fs:
        print(f"El campo {CAMPO_SALIDA} ya existía (id {fs['id']})")
    else:
        modelo = kw("ir.model", "search_read", domain=[["model", "=", MODELO]], fields=["id"])[0]["id"]
        nuevo = kw("ir.model.fields", "create", vals_list=[{
            "model_id": modelo, "model": MODELO, "name": CAMPO_SALIDA, "field_description": "Salida",
            "ttype": "date", "state": "manual", "store": True, "copied": False, "tracking": 1,
            "help": AYUDA_SALIDA}])
        print(f"Campo creado: {MODELO}.{CAMPO_SALIDA} (id {nuevo[0] if isinstance(nuevo, list) else nuevo})")
    for v in VISTAS:
        existente = vista(kw, v["nombre"])
        if existente and _igual(existente["arch_base"], v["arch"]):
            print(f"La vista «{v['nombre']}» ya estaba al día (id {existente['id']})")
            continue
        if existente:
            kw("ir.ui.view", "write", ids=[existente["id"]], vals={"arch_base": v["arch"]})
            print(f"Vista actualizada: «{v['nombre']}» (id {existente['id']})")
            continue
        nuevo = kw("ir.ui.view", "create", vals_list=[{
            "name": v["nombre"], "model": MODELO, "inherit_id": id_de(kw, v["base"]), "mode": "extension",
            "priority": 99, "arch_base": v["arch"]}])
        print(f"Vista creada: «{v['nombre']}» (id {nuevo[0] if isinstance(nuevo, list) else nuevo})")
    # Comprobar en Odoo mismo que el campo quedó en las tres pantallas.
    vistas = kw(MODELO, "get_views", views=[[False, "form"], [False, "list"], [False, "search"]])["views"]
    for tipo in ("form", "list", "search"):
        arch = vistas[tipo]["arch"]
        for nombre in (CAMPO_DEPOSITO, CAMPO_SALIDA) if tipo != "search" else (CAMPO_DEPOSITO,):
            adentro = f'name="{nombre}"' in arch or f"'{nombre}'" in arch
            print(f"  {tipo}, {nombre}: {'se ve' if adentro else 'NO APARECE'}")


def revertir(kw, forzar):
    f = campo(kw)
    if f:
        cargadas = kw(MODELO, "search_count", domain=["|", [CAMPO_DEPOSITO, "!=", False],
                                                     [CAMPO_SALIDA, "!=", False]]
                      if campo(kw, CAMPO_SALIDA) else [[CAMPO_DEPOSITO, "!=", False]])
        if cargadas and not forzar:
            raise SystemExit(f"Hay {cargadas} órdenes con el campo cargado: borrarlo borra ese dato. "
                             "Si es lo que querés, repetí con --forzar.")
    for v in VISTAS:
        existente = vista(kw, v["nombre"])
        if existente:
            kw("ir.ui.view", "unlink", ids=[existente["id"]])
            print(f"Vista borrada: «{v['nombre']}» (id {existente['id']})")
    for nombre in (CAMPO_SALIDA, CAMPO_DEPOSITO):
        f = campo(kw, nombre)
        if f:
            kw("ir.model.fields", "unlink", ids=[f["id"]])
            print(f"Campo borrado: {MODELO}.{nombre} (id {f['id']})")
        else:
            print(f"El campo {nombre} no existía")


def _igual(a, b):
    return " ".join((a or "").split()) == " ".join((b or "").split())


def main():
    ap = argparse.ArgumentParser(description="El campo «Depósito» de las órdenes de entrega de Odoo")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--crear", action="store_true", help="PRODUCCIÓN: crea el campo y las vistas")
    g.add_argument("--revertir", action="store_true", help="PRODUCCIÓN: borra las vistas y el campo")
    ap.add_argument("--forzar", action="store_true", help="con --revertir: borrar aunque haya órdenes cargadas")
    ap.add_argument("--env", default=str(RAIZ.parent / ".env"), help="el .env con la clave de Odoo")
    args = ap.parse_args()
    kw = conectar(args.env)
    if args.crear:
        crear(kw)
    elif args.revertir:
        revertir(kw, args.forzar)
    else:
        ver(kw)


if __name__ == "__main__":
    main()
