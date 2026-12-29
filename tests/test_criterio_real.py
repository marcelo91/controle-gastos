"""Confere a carga real. Os valores ficam só em dados/, fora do git."""

import json

import pytest

from gastos.carga import CAMINHO_JSON, carregar
from gastos.db import RAIZ
from gastos.mes import assinaturas_debito, fatura_prevista, resumo_previsto

CRITERIO = RAIZ / "dados" / "criterio_etapa1.json"


@pytest.mark.skipif(
    not (CRITERIO.exists() and CAMINHO_JSON.exists()), reason="sem os dados reais")
def test_carga_real_bate_com_o_criterio(con):
    carregar(con, CAMINHO_JSON)
    calculado = {}
    esperado = json.loads(CRITERIO.read_text(encoding="utf-8"))
    for mes, totais in esperado.items():
        valores = {
            "fatura_prevista": fatura_prevista(con, mes),
            "assinaturas_debito": assinaturas_debito(con, mes),
        }
        if "sobra_prevista" in totais:
            resumo = resumo_previsto(con, mes)
            valores |= {c: getattr(resumo, c)
                        for c in ("entradas", "contas", "dia_a_dia", "sobra_prevista")}
        calculado[mes] = {c: valores[c] for c in totais}
    assert calculado == esperado
