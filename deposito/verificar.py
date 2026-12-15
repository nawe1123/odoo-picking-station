#!/usr/bin/env python3
"""
Verifica que la hoja del depósito diga exactamente lo que dice Odoo. Solo lee.

Para cada orden de entrega abierta, consulta Odoo por su cuenta (sin pasar por
pedidos.py) y compara contra el PDF generado:

1. Cada movimiento de stock vivo está en la hoja, con su código y su cantidad.
2. La hoja no tiene renglones de más.
3. Cada línea de nota del pedido de venta aparece en la hoja: en su lugar, en
   «Datos de entrega» o en «Otras notas». Ninguna nota se pierde.

El texto se saca del PDF mismo (los flujos de cada página), no de los datos con
que se armó: así se prueba lo que el operario va a leer.

    python deposito/verificar.py
    python deposito/verificar.py --env ruta\\al\\.env
"""

import argparse
import base64
import re
import sys
import tempfile
import zlib
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))

import hoja_pdf  # noqa: E402
import pedidos as ped  # noqa: E402
from cliente_odoo import Odoo  # noqa: E402
from deposito import buscar_env, cargar_env, carpeta_datos  # noqa: E402

for _flujo in (sys.stdout, sys.stderr):
    try:
        _flujo.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def texto_del_pdf(ruta):
    """El texto de todas las páginas, tal como lo escribió reportlab."""
    datos = Path(ruta).read_bytes()
    partes = []
    # reportlab escribe cada página con /Filter [ /ASCII85Decode /FlateDecode ]:
    # primero se saca el ASCII85 y después se descomprime.
    for m in re.finditer(rb"stream\r?\n(.*?)\s*endstream", datos, re.S):
        flujo = m.group(1).strip()
        if flujo.endswith(b"~>"):
            try:
                flujo = base64.a85decode(flujo, adobe=True)  # termina en ~>; el <~ es opcional
            except ValueError:
                continue
        try:
            flujo = zlib.decompress(flujo)
        except zlib.error:
            continue
        for t in re.finditer(rb"\(((?:\\.|[^\\)])*)\)\s*Tj", flujo):
            partes.append(_cadena_pdf(t.group(1)).decode("cp1252", errors="replace"))
    return " ".join(" ".join(partes).split())


def _cadena_pdf(crudo):
    """Deshace los escapes de una cadena PDF. Las letras fuera de ASCII (la ñ de
    «caño») vienen como octal: «ca\\361o»."""
    simples = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}

    def uno(m):
        s = m.group(1)
        if s[:1].isdigit():
            return bytes([int(s, 8) & 0xFF])
        return simples.get(s, s)

    return re.sub(rb"\\([0-7]{1,3}|.)", uno, crudo, flags=re.S)


def normal(s):
    return " ".join(hoja_pdf._t_plano(s).split())


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--env")
    args = ap.parse_args()
    env = cargar_env(buscar_env(args.env, carpeta_datos()))
    odoo = Odoo(env["ODOO_URL"], env["ODOO_DB"], env["ODOO_API_KEY"])

    # Lo que arma la app
    lista = ped.bajar(odoo, [])

    # Odoo consultado por separado
    tipos = [t["id"] for t in ped.tipos_de_salida(odoo)]
    picks = {p["id"]: p for p in odoo.buscar(
        "stock.picking", [["picking_type_id", "in", tipos], ["state", "in", list(ped.ABIERTOS)]],
        ["name", "move_ids", "sale_id"])}
    moves = odoo.leer("stock.move", [m for p in picks.values() for m in p["move_ids"]],
                      ["picking_id", "product_id", "product_uom_qty", "state"])
    codigos = {p["id"]: p.get("default_code") or "" for p in odoo.leer(
        "product.product", [m["product_id"][0] for m in moves], ["default_code"])}
    ventas = [p["sale_id"][0] for p in picks.values() if p["sale_id"]]
    notas_venta = odoo.buscar("sale.order.line", [["order_id", "in", ventas],
                                                  ["display_type", "=", "line_note"]], ["order_id", "name"])

    esperado = {}
    for m in moves:
        if m["state"] != "cancel" and m["product_uom_qty"]:
            esperado.setdefault(m["picking_id"][0], Counter())[
                (codigos[m["product_id"][0]], m["product_uom_qty"])] += 1
    notas_por_venta = {}
    for n in notas_venta:
        texto = " ".join((n["name"] or "").split())
        if texto:
            notas_por_venta.setdefault(n["order_id"][0], []).append(texto)

    problemas, revisados, renglones, notas_vistas = [], 0, 0, 0
    with tempfile.TemporaryDirectory() as tmp:
        for p in lista:
            if p["id"] not in picks:
                problemas.append(f"{p['ref']}: la app la muestra y Odoo no la tiene abierta")
                continue
            p.update(envio=None, hecho=None, tildes=[], cambio=False)
            ruta = hoja_pdf.generar(p, Path(tmp) / f"{p['id']}.pdf")
            texto = texto_del_pdf(ruta)
            revisados += 1

            en_hoja = Counter((f["codigo"], f["cantidad"]) for f in p["filas"] if f["tipo"] == "producto")
            if en_hoja != esperado.get(p["id"], Counter()):
                problemas.append(f"{p['ref']}: renglones distintos. Odoo {dict(esperado.get(p['id'], {}))}"
                                 f" · hoja {dict(en_hoja)}")
            for (codigo, cantidad), n in esperado.get(p["id"], Counter()).items():
                renglones += n
                if codigo and codigo not in texto:
                    problemas.append(f"{p['ref']}: el código {codigo} no aparece en el PDF")
                if hoja_pdf.cantidad(cantidad) not in texto:
                    problemas.append(f"{p['ref']}: la cantidad {cantidad} de {codigo} no aparece en el PDF")

            venta = picks[p["id"]]["sale_id"]
            for nota in notas_por_venta.get(venta[0] if venta else None, []):
                notas_vistas += 1
                if normal(nota) not in texto:
                    problemas.append(f"{p['ref']}: la nota «{nota[:60]}» no aparece en el PDF")

    faltan = set(picks) - {p["id"] for p in lista}
    for pid in sorted(faltan):
        problemas.append(f"{picks[pid]['name']}: está abierta en Odoo y la app no la muestra")

    print(f"Órdenes de entrega abiertas en Odoo: {len(picks)} · revisadas en PDF: {revisados}")
    print(f"Renglones comparados: {renglones} · notas del pedido de venta buscadas: {notas_vistas}")
    if problemas:
        print(f"\n{len(problemas)} PROBLEMAS:")
        for x in problemas:
            print("  -", x)
        sys.exit(1)
    print("OK: cada renglón, cantidad, código y nota de Odoo está en la hoja, y nada de más.")


if __name__ == "__main__":
    main()
