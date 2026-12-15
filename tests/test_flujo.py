"""Un pedido de punta a punta: la oficina lo manda, el depósito lo prepara, sale."""
import pytest

import estado as est
from cliente_odoo import CAMPO_DEPOSITO, SinConexion


def _primero_para_enviar(app):
    return app.resumen()["oficina"]["para_enviar"][0]["id"]


def test_de_punta_a_punta_queda_escrito_en_odoo(app, demo):
    pid = _primero_para_enviar(app)
    app.estado.enviar(pid, "Carla", urgente=True, entrega="envio", nota="Sale primero")
    app.sync.sincronizar()
    assert demo._b.tablas["stock.picking"][pid][CAMPO_DEPOSITO] == "enviado"
    assert demo._b.tablas["stock.picking"][pid]["priority"] == "1"
    assert [t["id"] for t in app.resumen()["deposito"]["para_preparar"]] == [pid]

    app.estado.marcar_hecho(pid, "Ana", "Falta una caja de tornillos")
    app.sync.sincronizar()
    assert demo._b.tablas["stock.picking"][pid][CAMPO_DEPOSITO] == "preparado"

    app.estado.marcar_salio(pid, "Carla")
    app.sync.sincronizar()
    assert demo._b.tablas["stock.picking"][pid][CAMPO_DEPOSITO] == "salio"
    assert [t["id"] for t in app.resumen()["oficina"]["salieron"]] == [pid]
    # cada paso deja una nota interna con quién lo hizo
    notas = [n["texto"] for n in demo.notas if n["id"] == pid]
    assert any("Carla" in n for n in notas) and any("Ana" in n for n in notas)
    assert app.estado.resumen_odoo()["pendientes"] == 0


def test_no_se_puede_marcar_salido_lo_que_no_se_preparo(app):
    pid = _primero_para_enviar(app)
    app.estado.enviar(pid, "Carla", urgente=False, entrega="retira", nota="")
    with pytest.raises(est.ErrorEstado):
        app.estado.marcar_salio(pid, "Carla")


def test_sin_internet_la_cola_espera_y_despues_se_pone_al_dia(app, demo, monkeypatch):
    pid = _primero_para_enviar(app)
    original = demo.llamar

    def cortado(modelo, metodo, **kw):
        if metodo in ("write", "message_post"):
            raise SinConexion("sin red")
        return original(modelo, metodo, **kw)

    monkeypatch.setattr(demo, "llamar", cortado)
    app.estado.enviar(pid, "Carla", urgente=False, entrega="envio", nota="")
    app.sync.sincronizar()
    assert app.estado.resumen_odoo()["pendientes"] == 1
    assert demo._b.tablas["stock.picking"][pid][CAMPO_DEPOSITO] is False
    # el depósito igual lo ve: no depende de Odoo para trabajar
    assert [t["id"] for t in app.resumen()["deposito"]["para_preparar"]] == [pid]

    monkeypatch.setattr(demo, "llamar", original)
    app.sync.sincronizar()
    assert app.estado.resumen_odoo()["pendientes"] == 0
    assert demo._b.tablas["stock.picking"][pid][CAMPO_DEPOSITO] == "enviado"


def test_si_lo_mandan_desde_odoo_el_programa_lo_toma(app, demo):
    pid = _primero_para_enviar(app)
    demo._b.tablas["stock.picking"][pid][CAMPO_DEPOSITO] = "enviado"
    app.sync.sincronizar()
    assert pid in [t["id"] for t in app.resumen()["deposito"]["para_preparar"]]


def test_la_hoja_dice_lo_que_dice_odoo(app):
    import pedidos as ped
    import verificar
    p = next(p for p in app.estado.pedidos() if p["estado_odoo"] in ped.ABIERTOS and p["notas_entrega"])
    ruta, _, _ = app.pdf(p["id"])
    texto = verificar.normal(verificar.texto_del_pdf(ruta))
    assert verificar.normal(p["pedido"]) in texto
    for f in p["filas"]:
        if f["tipo"] == "producto":
            assert verificar.normal(f["codigo"]) in texto
    for nota in p["notas_entrega"]:
        assert verificar.normal(nota) in texto
