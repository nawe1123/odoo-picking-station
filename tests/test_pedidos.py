"""Cómo se arma cada pedido a partir de lo que devuelve Odoo."""
import pedidos as ped


def test_baja_las_entregas_abiertas_y_las_recien_validadas(demo):
    lista = ped.bajar(demo)
    abiertos = [p for p in lista if p["estado_odoo"] in ped.ABIERTOS]
    assert len(lista) == 14
    assert len(abiertos) == demo.cuantas() == 11


def test_las_notas_quedan_debajo_del_renglon_que_describen(demo):
    for p in ped.bajar(demo):
        filas = p["filas"]
        for i, f in enumerate(filas):
            if f["tipo"] == "nota":
                # una nota de corte nunca abre la hoja: siempre sigue a un renglón
                assert i > 0


def test_un_producto_a_medida_sin_nota_avisa_que_falta_la_medida(demo):
    lista = ped.bajar(demo)
    con_alerta = [p for p in lista if p["alertas"]]
    assert con_alerta
    for p in con_alerta:
        faltan = [f for f in p["filas"] if f.get("falta_medida")]
        assert faltan and all(f["a_medida"] for f in faltan)


def test_entrega_parcial_conserva_las_notas_de_lo_que_ya_salio(demo):
    lista = ped.bajar(demo)
    pedidos = {}
    for p in lista:
        pedidos.setdefault(p["pedido"], []).append(p)
    partidos = [ps for ps in pedidos.values() if len(ps) == 2]
    assert partidos, "la demo trae un pedido con dos entregas"
    assert any(p["notas_otras"] for ps in partidos for p in ps)


def test_los_datos_de_entrega_van_arriba_y_no_en_la_tabla(demo):
    for p in ped.bajar(demo):
        textos = [f["texto"] for f in p["filas"] if f["tipo"] == "nota"]
        assert not set(p["notas_entrega"]) & set(textos)


def test_la_huella_cambia_solo_si_cambia_lo_que_hay_que_preparar():
    filas = [{"tipo": "producto", "codigo": "1", "producto": "A", "cantidad": 2.0, "unidad": "u", "detalle": []}]
    base = ped.huella(filas, [])
    assert ped.huella([dict(filas[0])], []) == base
    assert ped.huella([dict(filas[0], cantidad=3.0)], []) != base
    assert ped.huella(filas, ["nota nueva"]) != base
