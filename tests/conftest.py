import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "deposito"))


@pytest.fixture
def demo():
    import demo_odoo
    return demo_odoo.DemoOdoo(cada_nuevo=0)


@pytest.fixture
def app(demo, tmp_path):
    import deposito
    import estado as est
    estado = est.Estado(tmp_path / "deposito.sqlite3")
    estado.sembrar_personas({"deposito": ["Ana"], "oficina": ["Carla"]})
    (tmp_path / "pdf").mkdir()
    a = deposito.App(demo, estado, tmp_path, cada=45, escribir=True)
    assert a.sync.sincronizar()
    return a
