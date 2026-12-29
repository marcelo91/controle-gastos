import json
from contextlib import closing
from pathlib import Path

import pytest

from gastos.carga import carregar
from gastos.db import conectar, migrar

FICTICIOS = Path(__file__).parent / "fixtures" / "dados_ficticios.json"


@pytest.fixture
def con(tmp_path):
    """Banco vazio, já migrado."""
    with closing(conectar(tmp_path / "teste.db")) as conexao:
        migrar(conexao)
        yield conexao


@pytest.fixture
def con_carregado(con):
    carregar(con, FICTICIOS)
    return con


@pytest.fixture
def dados():
    return json.loads(FICTICIOS.read_text(encoding="utf-8"))
