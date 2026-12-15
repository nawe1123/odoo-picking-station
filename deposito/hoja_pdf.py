"""
La hoja que el operario tiene en la mano: la orden de preparación en PDF.

Pensada para leerse parado, con guantes y a un metro: cantidades grandes,
casilla para tildar cada renglón, las notas del pedido en su lugar (ahí están
las medidas y los cortes) y sin precios.

Alto contraste, para una láser blanco y negro (cambio del 2026-09-21):
- Todo en negro puro. Los grises y los colores la impresora los imprime
  tramados, con puntitos, y salen más claros que el texto.
- Sin bloques llenos. La franja de color de arriba y el encabezado oscuro de la
  tabla eran lo que más «fantasma» dejaba más abajo en la hoja: una copia clara
  que la impresora repite una vuelta de tambor o de fusor después.
- Lo urgente se marca con un recuadro de borde grueso, no con color.

Usa las fuentes estándar del PDF (Helvetica): no hay que instalar ni embeber
nada, y cubren todo el castellano. Lo que no entra en esa tabla se reemplaza
antes de escribir, para que nunca salga un cuadradito negro en lugar de una
letra.
"""

import os
from datetime import datetime
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    KeepTogether,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

NEGRO = colors.black
# El nombre que va arriba de cada hoja (DEPOSITO_EMPRESA).
EMPRESA = os.getenv("DEPOSITO_EMPRESA") or "Depósito"
# Cambia con cada rediseño de la hoja: el programa lo usa para no servir PDF viejos guardados.
DISENO = "2026-12-15 nombre de la empresa"

ANCHO, ALTO = A4
MARGEN = 12 * mm

# Lo que Helvetica no tiene, reemplazado por algo que sí (escrito con chr() para
# que ningún editor lo convierta en un carácter invisible).
REEMPLAZOS = {
    chr(0x2033): '"', chr(0x2032): "'", chr(0x2300): chr(0xD8), chr(0x21B3): chr(0xBB),
    chr(0x2192): "->", chr(0x2713): "", chr(0x2714): "", chr(0x2248): "~",
    chr(0x2264): "<=", chr(0x2265): ">=", chr(0xA0): " ", chr(0x200B): "",
}


def _t_plano(texto):
    s = str(texto or "")
    for a, b in REEMPLAZOS.items():
        s = s.replace(a, b)
    return s.encode("cp1252", errors="replace").decode("cp1252")


def _t(texto):
    """Texto seguro para Helvetica (tabla WinAnsi) y para el XML de Paragraph."""
    return escape(_t_plano(texto))


def cantidad(x):
    """8 -> «8», 8.5 -> «8,5», 1234 -> «1.234». Como se escribe acá."""
    x = float(x or 0)
    if abs(x - round(x)) < 1e-9:
        s = f"{int(round(x)):,}"
    else:
        s = f"{x:,.3f}".rstrip("0").rstrip(".")
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def fecha(iso, con_hora=True):
    if not iso:
        return ""
    d = datetime.fromisoformat(iso)
    return d.strftime("%d/%m/%Y %H:%M" if con_hora else "%d/%m/%Y")


DIAS = ("LUNES", "MARTES", "MIÉRCOLES", "JUEVES", "VIERNES", "SÁBADO", "DOMINGO")


def dia_salida(fecha_iso):
    """«2026-10-16» -> («JUEVES», «16/10»)."""
    try:
        d = datetime.strptime(fecha_iso, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    return DIAS[d.weekday()], d.strftime("%d/%m")


def unidad(u):
    return "unid." if (u or "").strip().lower() in ("unidades", "unidad", "units", "unit") else (u or "")


def _estilo(nombre, **kw):
    base = dict(fontName="Helvetica", fontSize=10.5, leading=13, textColor=NEGRO)
    base.update(kw)
    return ParagraphStyle(nombre, **base)


E = {
    "etiqueta": _estilo("etiqueta", fontName="Helvetica-Bold", fontSize=8.5, leading=10.5),
    "cliente": _estilo("cliente", fontName="Helvetica-Bold", fontSize=17, leading=20),
    "chico": _estilo("chico", fontSize=9.5, leading=12),
    "normal": _estilo("normal"),
    "negrita": _estilo("negrita", fontName="Helvetica-Bold", fontSize=11, leading=14),
    "badge": _estilo("badge", fontName="Helvetica-Bold", fontSize=11.5, leading=13.5, alignment=TA_CENTER),
    "sale_rotulo": _estilo("sale_rotulo", fontName="Helvetica-Bold", fontSize=8.5, leading=10, alignment=TA_CENTER),
    "sale_dia": _estilo("sale_dia", fontName="Helvetica-Bold", fontSize=20, leading=23, alignment=TA_CENTER),
    "nota_oficina": _estilo("nota_oficina", fontName="Helvetica-Bold", fontSize=13, leading=16.5),
    "alerta": _estilo("alerta", fontName="Helvetica-Bold", fontSize=11.5, leading=14.5),
    "th": _estilo("th", fontName="Helvetica-Bold", fontSize=9, leading=11),
    "th_der": _estilo("th_der", fontName="Helvetica-Bold", fontSize=9, leading=11, alignment=TA_RIGHT),
    "cant": _estilo("cant", fontName="Helvetica-Bold", fontSize=19, leading=21, alignment=TA_RIGHT),
    "unidad": _estilo("unidad", fontSize=9.5, leading=11.5),
    "codigo": _estilo("codigo", fontSize=9.5, leading=11.5),
    "producto": _estilo("producto", fontName="Helvetica-Bold", fontSize=12, leading=14.5),
    "detalle": _estilo("detalle", fontName="Helvetica-Bold", fontSize=11.5, leading=14.5),
    "falta": _estilo("falta", fontName="Helvetica-Bold", fontSize=11, leading=13.5),
    "nota_fila": _estilo("nota_fila", fontName="Helvetica-Bold", fontSize=12, leading=15),
    "seccion": _estilo("seccion", fontName="Helvetica-Bold", fontSize=11.5, leading=14),
    "firma": _estilo("firma", fontSize=9.5, leading=11.5),
    "th_centro": _estilo("th_centro", fontName="Helvetica-Bold", fontSize=9, leading=11, alignment=TA_CENTER),
    "stock": _estilo("stock", fontName="Helvetica-Bold", fontSize=14, leading=16, alignment=TA_CENTER),
    "stock_det": _estilo("stock_det", fontSize=8.5, leading=10, alignment=TA_CENTER),
}


def _celdas_stock(p):
    """Por renglón (move_id), lo que va en la columna STOCK: «SÍ» o «NO» y cuánto hay.

    Si un producto aparece en dos renglones, el segundo se compara contra lo que
    queda después del primero. Lo negativo de Odoo se muestra como 0: en la hoja
    no ayuda, y el dato malo se arregla en Odoo."""
    stock = p.get("stock")
    celdas, usado = {}, {}
    for f in p["filas"]:
        if f["tipo"] != "producto":
            continue
        dato = None if stock is None else stock.get(f.get("producto_id")) or stock.get(str(f.get("producto_id")))
        if dato is None:
            celdas[f["move_id"]] = [Paragraph("—", E["stock"])]
            continue
        hay = max(dato["hay"], 0.0)
        usado[f.get("producto_id")] = usado.get(f.get("producto_id"), 0.0) + f["cantidad"]
        alcanza = hay + 1e-9 >= usado[f.get("producto_id")]
        celdas[f["move_id"]] = [Paragraph("SÍ" if alcanza else "NO", E["stock"]),
                                Paragraph(_t(f"hay {cantidad(hay)}"), E["stock_det"])]
    return celdas


def _nota_stock(p, impreso):
    if p.get("stock") is None:
        return Paragraph(_t("Stock: no se pudo leer Odoo al imprimir."), E["chico"])
    return Paragraph(_t(f"Stock según Odoo al imprimir ({impreso}), en el depósito de donde sale."), E["chico"])


class Casilla(Flowable):
    """El cuadrado para tildar a mano."""

    def __init__(self, lado=7 * mm, marcada=False):
        super().__init__()
        self.lado = lado
        self.marcada = marcada

    def wrap(self, *_):
        return self.lado, self.lado

    def draw(self):
        c = self.canv
        c.setLineWidth(1.8)
        c.setStrokeColor(NEGRO)
        c.rect(0, 0, self.lado, self.lado)
        if self.marcada:
            c.setLineWidth(2.2)
            c.line(self.lado * 0.2, self.lado * 0.5, self.lado * 0.42, self.lado * 0.22)
            c.line(self.lado * 0.42, self.lado * 0.22, self.lado * 0.82, self.lado * 0.8)


def _canvas_numerado(pie_izq):
    """Canvas que sabe cuántas hojas tiene, para escribir «Hoja 1 de 2»."""

    class CanvasNumerado(rl_canvas.Canvas):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self._hojas = []

        def showPage(self):
            self._hojas.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._hojas)
            for estado in self._hojas:
                self.__dict__.update(estado)
                self.setFillColor(NEGRO)
                self.setFont("Helvetica", 8)
                self.drawString(MARGEN, 8 * mm, _t_plano(pie_izq))
                self.setFont("Helvetica-Bold", 9.5)
                self.drawRightString(ANCHO - MARGEN, 8 * mm, f"Hoja {self._pageNumber} de {total}")
                super().showPage()
            super().save()

    return CanvasNumerado


def _encabezado(p, urgente):
    """Arriba de cada hoja: texto negro y una raya, sin franja llena."""
    def dibujar(c, _doc):
        c.saveState()
        c.setFillColor(NEGRO)
        c.setStrokeColor(NEGRO)
        base = ALTO - 11 * mm
        # El nombre y «ORDEN DE PREPARACIÓN» tienen que terminar antes del recuadro de
        # urgente, que va en la mitad de la hoja: un nombre largo se achica hasta entrar.
        empresa = _t_plano(EMPRESA.upper())
        titulo = _t_plano("ORDEN DE PREPARACIÓN")
        lugar = ANCHO / 2 - MARGEN - 3 * mm - c.stringWidth(titulo, "Helvetica-Bold", 10.5) - 4 * mm
        cuerpo = 13
        while cuerpo > 7 and c.stringWidth(empresa, "Helvetica-Bold", cuerpo) > lugar:
            cuerpo -= 0.5
        while len(empresa) > 3 and c.stringWidth(empresa, "Helvetica-Bold", cuerpo) > lugar:
            empresa = empresa[:-4] + "..."
        c.setFont("Helvetica-Bold", cuerpo)
        c.drawString(MARGEN, base, empresa)
        c.setFont("Helvetica-Bold", 10.5)
        c.drawString(MARGEN + c.stringWidth(empresa, "Helvetica-Bold", cuerpo) + 4 * mm, base, titulo)
        c.setFont("Helvetica-Bold", 18)
        c.drawRightString(ANCHO - MARGEN, base - 0.6 * mm, _t_plano(f"PEDIDO {p['pedido']}"))
        if urgente:
            ancho, alto = 34 * mm, 8 * mm
            x, y = ANCHO / 2 + 1 * mm, base - 2.2 * mm
            c.setLineWidth(2.4)
            c.rect(x, y, ancho, alto, stroke=1, fill=0)
            c.setFont("Helvetica-Bold", 14)
            c.drawCentredString(x + ancho / 2, y + 2.2 * mm, "URGENTE")
        c.setLineWidth(2)
        c.line(MARGEN, base - 4.5 * mm, ANCHO - MARGEN, base - 4.5 * mm)
        c.restoreState()
    return dibujar


def _caja(contenido, borde=1.2, padding=7):
    t = Table([[contenido]], colWidths=[ANCHO - 2 * MARGEN])
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), borde, NEGRO),
        ("LEFTPADDING", (0, 0), (-1, -1), padding + 2),
        ("RIGHTPADDING", (0, 0), (-1, -1), padding + 2),
        ("TOPPADDING", (0, 0), (-1, -1), padding),
        ("BOTTOMPADDING", (0, 0), (-1, -1), padding),
    ]))
    return t


def _badge(texto, borde=1.8):
    t = Table([[Paragraph(_t(texto), E["badge"])]], colWidths=[54 * mm])
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), borde, NEGRO),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return t


def _badge_salida(sale):
    """El día que sale, grande: es lo primero que tiene que ver el depósito."""
    dia, fecha_corta = sale
    t = Table([[Paragraph("SALE EL", E["sale_rotulo"])],
               [Paragraph(_t(f"{dia} {fecha_corta}"), E["sale_dia"])]], colWidths=[54 * mm])
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 2.6, NEGRO),
        ("TOPPADDING", (0, 0), (-1, 0), 4),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 0),
        ("TOPPADDING", (0, 1), (-1, 1), 1),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 6),
    ]))
    return t


def _bloque_superior(p):
    env = p.get("envio")
    izq = [Paragraph("CLIENTE", E["etiqueta"]),
           Paragraph(_t(p.get("cliente") or "Sin cliente en Odoo"), E["cliente"])]
    datos = []
    if p.get("vendedor"):
        datos.append(f"Vendedor: {p['vendedor']}")
    if p.get("creado"):
        datos.append(f"Confirmado el {fecha(p['creado'])}")
    if p.get("entrega_prometida"):
        datos.append(f"Entrega prometida: {fecha(p['entrega_prometida'], con_hora=False)}")
    if datos:
        izq.append(Paragraph(_t("  ·  ".join(datos)), E["chico"]))

    der = []
    sale = dia_salida((env or {}).get("sale") or p.get("sale"))
    if sale:
        der += [_badge_salida(sale), Spacer(1, 2 * mm)]
    entrega = (env or {}).get("entrega")
    if entrega == "envio":
        der.append(_badge("ENVÍO A DOMICILIO", 2.2))
    elif entrega == "retira":
        der.append(_badge("RETIRA EN EL LOCAL", 2.2))
    if env:
        der.append(Spacer(1, 2 * mm))
        der.append(Paragraph(_t(f"Enviado: {fecha(env['en'])}"
                                + (f" · {env['por']}" if env.get("por") else "")), E["chico"]))
    else:
        der.append(_badge("VISTA PREVIA", 1))
        der.append(Spacer(1, 1.5 * mm))
        der.append(Paragraph(_t("Todavía no se mandó al depósito"), E["chico"]))

    t = Table([[izq, der]], colWidths=[ANCHO - 2 * MARGEN - 58 * mm, 58 * mm])
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("ALIGN", (1, 0), (1, 0), "RIGHT"),
    ]))
    return t


def _tabla(p, tildes):
    anchos = [12 * mm, 23 * mm, 17 * mm, 23 * mm]
    ancho_stock = 22 * mm
    anchos.append(ANCHO - 2 * MARGEN - sum(anchos) - ancho_stock)
    anchos.append(ancho_stock)
    stock = _celdas_stock(p)
    filas = [[Paragraph("", E["th"]), Paragraph("CANT.", E["th_der"]),
              Paragraph("UNIDAD", E["th"]), Paragraph("CÓDIGO", E["th"]),
              Paragraph("PRODUCTO Y MEDIDAS", E["th"]), Paragraph("STOCK", E["th_centro"])]]
    estilo = [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("VALIGN", (0, 1), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 1), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 7),
        ("LINEBELOW", (0, 0), (-1, 0), 1.6, NEGRO),
        ("BOX", (0, 0), (-1, -1), 1.2, NEGRO),
    ]
    for f in p["filas"]:
        r = len(filas)
        if f["tipo"] == "producto":
            celda = [Paragraph(_t(f["producto"]), E["producto"])]
            for d in f.get("detalle") or []:
                celda.append(Paragraph(_t(f"» {d}"), E["detalle"]))
            if f.get("falta_medida"):
                celda.append(Paragraph(_t("¡OJO! FALTA LA MEDIDA — consultar a la oficina antes de cortar"),
                                       E["falta"]))
            filas.append([Casilla(marcada=f["move_id"] in tildes),
                          Paragraph(_t(cantidad(f["cantidad"])), E["cant"]),
                          Paragraph(_t(unidad(f["unidad"])), E["unidad"]),
                          Paragraph(_t(f["codigo"]), E["codigo"]),
                          celda,
                          stock.get(f["move_id"], "")])
            if r > 1:
                estilo.append(("LINEABOVE", (0, r), (-1, r), 0.7, NEGRO))
        elif f["tipo"] == "nota":
            # Sin raya arriba: la nota queda pegada al renglón al que se refiere.
            filas.append(["", Paragraph(_t(f"NOTA: {f['texto']}"), E["nota_fila"]), "", "", "", ""])
            estilo.append(("SPAN", (1, r), (-1, r)))
        else:
            filas.append([Paragraph(_t(f["texto"].upper()), E["seccion"]), "", "", "", "", ""])
            estilo += [("SPAN", (0, r), (-1, r)), ("LINEABOVE", (0, r), (-1, r), 1.2, NEGRO)]
    t = Table(filas, colWidths=anchos, repeatRows=1)
    t.setStyle(TableStyle(estilo))
    return t


def _resumen(p):
    productos = [f for f in p["filas"] if f["tipo"] == "producto"]
    texto = f"{len(productos)} renglón" if len(productos) == 1 else f"{len(productos)} renglones"
    unidades = {unidad(f["unidad"]) for f in productos}
    if productos and len(unidades) == 1:
        total = sum(f["cantidad"] for f in productos)
        texto += f"  ·  {cantidad(total)} {unidades.pop()} en total"
    return Paragraph(_t(texto), E["negrita"])


def _firmas():
    # Tres líneas separadas por un hueco: con celdas pegadas salían como una sola.
    hueco = 8 * mm
    ancho = (ANCHO - 2 * MARGEN - 2 * hueco) / 3
    anchos = [ancho, hueco, ancho, hueco, ancho]
    linea = Table([[""] * 5], colWidths=anchos, rowHeights=[13 * mm])
    linea.setStyle(TableStyle([("LINEBELOW", (c, 0), (c, 0), 1, NEGRO) for c in (0, 2, 4)]))
    rotulos = Table([[Paragraph("Preparó", E["firma"]), "", Paragraph("Controló", E["firma"]), "",
                      Paragraph("Fecha y hora", E["firma"])]], colWidths=anchos)
    rotulos.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    obs = Table([[Paragraph("Faltantes u observaciones", E["firma"])], [""], [""], [""]],
                colWidths=[ANCHO - 2 * MARGEN], rowHeights=[6 * mm, 8 * mm, 8 * mm, 8 * mm])
    obs.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 1, NEGRO),
        ("LINEBELOW", (0, 1), (-1, 2), 0.5, NEGRO),
    ]))
    return KeepTogether([Spacer(1, 6 * mm), linea, rotulos, Spacer(1, 5 * mm), obs])


def _documento(ruta, titulo, encabezado):
    doc = BaseDocTemplate(str(ruta), pagesize=A4, leftMargin=MARGEN, rightMargin=MARGEN,
                          topMargin=19 * mm, bottomMargin=15 * mm, title=titulo, author=EMPRESA)
    marco = Frame(MARGEN, 15 * mm, ANCHO - 2 * MARGEN, ALTO - 34 * mm, id="cuerpo",
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="hoja", frames=[marco], onPage=encabezado)])
    return doc


def generar(p, ruta, beta=True, impreso=None):
    """Escribe la orden de preparación del pedido `p` (como lo arma estado.py)."""
    env = p.get("envio") or {}
    urgente = bool(env.get("urgente")) or bool(p.get("urgente_odoo"))
    tildes = set(p.get("tildes") or [])
    impreso = impreso or datetime.now().strftime("%d/%m/%Y %H:%M")
    pie = (f"Orden de entrega {p['ref']}  ·  versión {p['huella']}  ·  impreso {impreso}"
           + ("  ·  BETA" if beta else ""))
    doc = _documento(ruta, f"Orden de preparación {p['pedido']}", _encabezado(p, urgente))

    h = [_bloque_superior(p), Spacer(1, 4 * mm)]

    entrega = []
    if env.get("entrega") == "envio" and p.get("direccion"):
        entrega.append(f"Dirección: {p['direccion']}")
    entrega += p.get("notas_entrega") or []
    if entrega:
        h += [_caja([Paragraph("DATOS DE ENTREGA", E["etiqueta"])]
                    + [Paragraph(_t(x), E["negrita"]) for x in entrega]),
              Spacer(1, 3 * mm)]

    if env.get("nota"):
        h += [_caja([Paragraph("NOTA DE LA OFICINA", E["etiqueta"]),
                     Paragraph(_t(env["nota"]), E["nota_oficina"])], borde=2.2),
              Spacer(1, 3 * mm)]

    otras = []
    if p.get("nota_odoo"):
        otras.append(f"Nota en la orden de entrega: {p['nota_odoo']}")
    otras += p.get("notas_generales") or []
    if otras:
        h += [_caja([Paragraph(_t(x), E["normal"]) for x in otras]), Spacer(1, 3 * mm)]

    alertas = list(p.get("alertas") or [])
    if p.get("cambio"):
        alertas.insert(0, "Este pedido CAMBIÓ en Odoo después de mandarse al depósito. Esta es la versión nueva.")
    if alertas:
        texto = [Paragraph(_t("ATENCIÓN: " + a + ("" if a.endswith(".") else ".")), E["alerta"])
                 for a in alertas]
        h += [_caja(texto, borde=2.4), Spacer(1, 3 * mm)]

    h += [_tabla(p, tildes), Spacer(1, 2.5 * mm), _resumen(p)]
    if "stock" in p:
        h += [Spacer(1, 1.5 * mm), _nota_stock(p, impreso)]

    if p.get("notas_otras"):
        h += [Spacer(1, 4 * mm), _caja(
            [Paragraph(_t("OTRAS NOTAS DEL PEDIDO — en el pedido de venta están junto a productos "
                          "que salieron en otra entrega. Revisá si alguna aplica a lo que preparás:"),
                       E["etiqueta"])]
            + [Paragraph(_t(f"» {x}"), E["negrita"]) for x in p["notas_otras"]])]

    h.append(_firmas())
    doc.build(h, canvasmaker=_canvas_numerado(pie))
    return ruta


def generar_prueba(ruta, impresora=""):
    """La hoja de prueba de la impresora del depósito.

    Arriba, una barra negra llena y, a la izquierda, una regla en centímetros
    que arranca en el borde de arriba de la barra. Si la impresora deja
    «fantasma», aparece una copia clara de la barra más abajo: la distancia
    entre las dos es la vuelta de la pieza que la causa (tambor, fusor o
    rodillo del tóner), y con el modelo de la impresora se sabe cuál es.
    Abajo, texto y cantidades como en la hoja real, para ver si se leen bien.
    """
    c = rl_canvas.Canvas(str(ruta), pagesize=A4)
    c.setTitle("Hoja de prueba de la impresora — Depósito")
    c.setAuthor(EMPRESA)
    c.setFillColor(NEGRO)
    c.setStrokeColor(NEGRO)

    c.setFont("Helvetica-Bold", 15)
    c.drawString(MARGEN, ALTO - 14 * mm, _t_plano("HOJA DE PRUEBA — IMPRESORA DEL DEPÓSITO"))
    c.setFont("Helvetica", 9.5)
    c.drawString(MARGEN, ALTO - 19.5 * mm, _t_plano(
        f"Impresora: {impresora or 'la predeterminada'}  ·  {datetime.now().strftime('%d/%m/%Y %H:%M')}"))

    # La barra negra de diagnóstico y la regla desde su borde de arriba.
    arriba = ALTO - 26 * mm
    alto_barra = 12 * mm
    x_regla = MARGEN + 4 * mm
    c.rect(MARGEN + 16 * mm, arriba - alto_barra, ANCHO - 2 * MARGEN - 16 * mm, alto_barra, stroke=0, fill=1)
    fondo_regla = 150  # mm: alcanza para una vuelta de tambor o de fusor, y un poco más
    c.setLineWidth(0.8)
    c.line(x_regla, arriba, x_regla, arriba - fondo_regla * mm)
    for n in range(fondo_regla + 1):
        y = arriba - n * mm
        largo = 6 * mm if n % 10 == 0 else (4 * mm if n % 5 == 0 else 2 * mm)
        c.setLineWidth(0.8 if n % 10 == 0 else 0.5)
        c.line(x_regla, y, x_regla + largo, y)
        if n % 10 == 0:
            c.setFont("Helvetica-Bold", 8)
            c.drawRightString(x_regla - 1 * mm, y - 1 * mm, f"{n // 10}")
    c.setFont("Helvetica-Bold", 7.5)
    c.drawString(x_regla - 3 * mm, arriba - fondo_regla * mm - 4 * mm, "cm")

    # Los 15 cm debajo de la barra quedan en blanco: ahí se ve el fantasma. Las
    # instrucciones van después de la regla.
    texto = c.beginText(MARGEN + 16 * mm, arriba - fondo_regla * mm - 12 * mm)
    texto.setFont("Helvetica-Bold", 10.5)
    for linea in (
        "Si más abajo de la barra negra aparece una copia más clara (una «impresión fantasma»):",
        "medí con la regla de la izquierda a cuántos cm está el borde de arriba de la copia.",
        "Esa distancia es la vuelta de la pieza que la causa. Pasale ese número y el modelo",
        "de la impresora a quien la arregla. Si no aparece ninguna copia, está bien.",
    ):
        texto.textLine(_t_plano(linea))
    c.drawText(texto)

    # Muestra de lo que va en la hoja real: ¿se lee bien de lejos?
    y = 38 * mm
    c.setLineWidth(1.8)
    c.rect(MARGEN + 16 * mm, y, 7 * mm, 7 * mm)
    c.setFont("Helvetica-Bold", 19)
    c.drawRightString(MARGEN + 46 * mm, y + 1 * mm, "12")
    c.setFont("Helvetica", 9.5)
    c.drawString(MARGEN + 48 * mm, y + 1.5 * mm, "unid.")
    c.setFont("Helvetica-Bold", 12)
    c.drawString(MARGEN + 62 * mm, y + 1.5 * mm, "Perfil a medida")
    c.setFont("Helvetica-Bold", 12)
    c.drawString(MARGEN + 62 * mm, y - 5.5 * mm, "NOTA: CORTE A 4.20 MTS")
    c.setFont("Helvetica", 8)
    c.drawString(MARGEN, 8 * mm, _t_plano(f"Hoja de prueba del programa del depósito — {EMPRESA}"))
    c.showPage()
    c.save()
    return ruta
