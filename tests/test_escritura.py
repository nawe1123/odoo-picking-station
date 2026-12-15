"""Lo que el programa puede escribir en Odoo, y lo que no."""
import pytest

from cliente_odoo import CAMPO_DEPOSITO, NOTA_INTERNA, ErrorOdoo, Odoo, SinConexion


@pytest.mark.parametrize("modelo, metodo, kw", [
    ("stock.picking", "write", {"ids": [1], "vals": {"state": "done"}}),          # validar
    ("stock.picking", "button_validate", {"ids": [1]}),                           # validar, otra vía
    ("stock.picking", "unlink", {"ids": [1]}),                                    # borrar
    ("stock.quant", "write", {"ids": [1], "vals": {"quantity": 0}}),              # tocar stock
    ("sale.order", "write", {"ids": [1], "vals": {"note": "x"}}),                 # otro modelo
    ("stock.picking", "write", {"ids": [1], "vals": {CAMPO_DEPOSITO: "enviado", "state": "done"}}),
    ("stock.picking", "message_post", {"ids": [1], "body": "x", "subtype_xmlid": "mail.mt_comment"}),
    ("stock.picking", "write", {"ids": "1", "vals": {CAMPO_DEPOSITO: "enviado"}}),
])
def test_lo_que_no_esta_en_la_lista_se_frena_antes_de_mandarlo(modelo, metodo, kw):
    # URL que no existe: si la llamada saliera, sería SinConexion, no ErrorOdoo definitivo.
    odoo = Odoo("http://127.0.0.1:9", "x", "x", timeout=1, escribir=True)
    with pytest.raises(ErrorOdoo) as e:
        odoo.llamar(modelo, metodo, **kw)
    assert e.value.definitivo and not isinstance(e.value, SinConexion)


def test_sin_permiso_de_escritura_no_escribe_nada():
    odoo = Odoo("http://127.0.0.1:9", "x", "x", timeout=1, escribir=False)
    with pytest.raises(ErrorOdoo, match="no escribir"):
        odoo.llamar("stock.picking", "write", ids=[1], vals={CAMPO_DEPOSITO: "enviado"})


def test_lo_permitido_si_sale(demo):
    pid = next(p["id"] for p in demo._b.todos("stock.picking") if p["state"] != "done")
    demo.llamar("stock.picking", "write", ids=[pid], vals={CAMPO_DEPOSITO: "enviado", "priority": "1"})
    demo.llamar("stock.picking", "message_post", ids=[pid], body="x", subtype_xmlid=NOTA_INTERNA,
                message_type="comment")
    assert demo._b.tablas["stock.picking"][pid][CAMPO_DEPOSITO] == "enviado"
    assert demo.notas[-1]["id"] == pid
