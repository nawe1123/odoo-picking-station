"""Quién puede pedir entrar a la pantalla de la oficina."""
import conectar as con


def test_solo_la_red_local():
    for ip in ("192.168.0.20", "10.1.2.3", "172.16.5.4", "127.0.0.1", "::1"):
        assert con.es_red_local(ip), ip
    for ip in ("8.8.8.8", "200.45.1.1", "no-es-una-ip"):
        assert not con.es_red_local(ip), ip


def test_un_pedido_de_conexion_se_aprueba_desde_el_deposito():
    c = con.Conexiones()
    r = c.pedir("192.168.0.20", "PC-OFICINA", "usuario")
    assert len(r["codigo"]) == 4
    assert not c.consultar(r["id"], "192.168.0.20", "clave-larga-de-prueba").get("clave")
    ref = c.esperando()[0]["ref"]
    c.responder(ref, True, "Ana")
    assert c.consultar(r["id"], "192.168.0.20", "clave-larga-de-prueba")["clave"] == "clave-larga-de-prueba"
