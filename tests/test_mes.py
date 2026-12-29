import pytest

from gastos.db import transacao
from gastos.mes import (
    assinaturas_debito,
    compromissos,
    criar_mes,
    fatura_prevista,
    parcela_ativa,
    resumo_previsto,
)


@pytest.mark.parametrize("mes, total, ativa", [
    ("2030-10", 3, False),
    ("2030-11", 3, True),
    ("2031-01", 3, True),
    ("2031-02", 3, False),
    ("2030-11", 1, True),
    ("2030-12", 1, False),
    ("2030-10", None, False),
    ("2050-01", None, True),
])
def test_parcela_ativa(mes, total, ativa):
    parcela = {"primeira_cobranca": "2030-11", "total_parcelas": total,
               "cancelada_a_partir_de": None}
    assert parcela_ativa(parcela, mes) is ativa


@pytest.mark.parametrize("mes", ["2030-13", "2030-00", "2030-1", "11/2030", ""])
def test_mes_invalido(mes):
    with pytest.raises(ValueError):
        parcela_ativa({"primeira_cobranca": "2030-11", "total_parcelas": None,
                       "cancelada_a_partir_de": None}, mes)


@pytest.mark.parametrize("mes, fatura, debito", [
    ("2030-10", 0, 0),
    ("2030-11", 1230, 0),    # tudo no crédito
    ("2030-12", 1000, 230),  # assinatura e item com fim migraram
    ("2031-01", 1000, 200),  # o item com fim terminou, já no débito
    ("2031-02", 0, 200),     # o parcelado terminou
])
def test_fatura_e_debito(con_carregado, mes, fatura, debito):
    assert fatura_prevista(con_carregado, mes) == fatura
    assert assinaturas_debito(con_carregado, mes) == debito


def test_resumo(con_carregado):
    resumo = resumo_previsto(con_carregado, "2030-11")
    assert (resumo.entradas, resumo.contas, resumo.dia_a_dia, resumo.sobra_prevista) == (
        100000, 21230, 5000, 73770)


def test_resumo_acompanha_parcela_nova_no_mes_aberto(con_carregado):
    con_carregado.execute(
        "INSERT INTO parcelas (item, valor, primeira_cobranca) VALUES ('NOVA', 70, '2030-11')")
    assert resumo_previsto(con_carregado, "2030-11").contas == 21300


def test_criar_mes_ignora_conta_inativa(con_carregado):
    con_carregado.execute("UPDATE contas SET ativa = 0 WHERE nome = 'CONTA A'")
    with transacao(con_carregado):
        criar_mes(con_carregado, "2030-12")
    assert resumo_previsto(con_carregado, "2030-12").contas == 1230
    assert resumo_previsto(con_carregado, "2030-11").contas == 21230


def test_resumo_de_mes_inexistente(con):
    with pytest.raises(ValueError, match="não existe"):
        resumo_previsto(con, "2030-11")


@pytest.mark.parametrize("mes, esperado", [
    # item, restantes, término, já no débito
    ("2030-10", {("PARCELADO", 3, "2031-01", False), ("ASSINATURA", None, None, False),
                 ("DEBITO COM FIM", 2, "2030-12", False)}),
    ("2030-12", {("PARCELADO", 2, "2031-01", False), ("ASSINATURA", None, None, True),
                 ("DEBITO COM FIM", 1, "2030-12", True)}),
    ("2031-01", {("PARCELADO", 1, "2031-01", False), ("ASSINATURA", None, None, True)}),
    ("2031-02", {("ASSINATURA", None, None, True)}),
])
def test_compromissos(con_carregado, mes, esperado):
    assert {(c.item, c.restantes, c.termina, c.no_debito)
            for c in compromissos(con_carregado, mes)} == esperado


def test_compromisso_futuro_que_ja_nasce_no_debito(con_carregado):
    con_carregado.execute(
        "INSERT INTO parcelas (item, valor, primeira_cobranca, total_parcelas, debito_a_partir_de) "
        "VALUES ('FUTURO', 10, '2030-12', 2, '2030-12')")
    futuro = next(c for c in compromissos(con_carregado, "2030-11") if c.item == "FUTURO")
    assert (futuro.no_debito, futuro.comeca, futuro.restantes) == (True, "2030-12", 2)
