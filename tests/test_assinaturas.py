import sqlite3
from datetime import date

import pytest

from gastos.assinaturas import ErroAssinatura, alterar, cancelar, incluir, ler_valor
from gastos.mes import assinaturas_debito, compromissos, fatura_prevista, fechar_mes, resumo_previsto


def linhas(con):
    return [tuple(x) for x in con.execute("SELECT * FROM parcelas ORDER BY id")]


def id_de(con, item):
    return con.execute("SELECT id FROM parcelas WHERE item = ?", (item,)).fetchone()["id"]


@pytest.mark.parametrize("texto, valor", [
    ("350", 35000), ("25,9", 2590), ("25,90", 2590), ("25.90", 2590), ("R$ 1.234,56", 123456),
    ("1.234", 123400), ("0,05", 5),
])
def test_ler_valor(texto, valor):
    assert ler_valor(texto) == valor


@pytest.mark.parametrize("texto", ["", "abc", "-5", "1,234", "12.34,5", "1.23.456"])
def test_ler_valor_recusa(texto):
    with pytest.raises(ErroAssinatura):
        ler_valor(texto)


def test_incluir_entra_no_previsto(con_carregado):
    con = con_carregado
    incluir(con, "  Nova   Assinatura ", 500, "2030-12", None, "2031-01")
    assert fatura_prevista(con, "2030-11") == 1230
    assert fatura_prevista(con, "2030-12") == 1000 + 500
    assert assinaturas_debito(con, "2031-01") == 200 + 500
    assert id_de(con, "Nova Assinatura")


def test_alterar(con_carregado):
    con = con_carregado
    alterar(con, id_de(con, "ASSINATURA"), "ASSINATURA", 300, "2030-11", None, None)
    assert fatura_prevista(con, "2030-11") == 1330
    assert (fatura_prevista(con, "2030-12"), assinaturas_debito(con, "2030-12")) == (1300, 30)


def test_cancelar_preserva_os_meses_anteriores_e_reativa(con_carregado):
    con = con_carregado
    antes = linhas(con)
    id_ = id_de(con, "ASSINATURA")
    cancelar(con, id_, "2030-12")
    assert (fatura_prevista(con, "2030-11"), assinaturas_debito(con, "2030-12")) == (1230, 30)
    assert "ASSINATURA" in {c.item for c in compromissos(con, "2030-11")}
    assert "ASSINATURA" not in {c.item for c in compromissos(con, "2030-12")}
    cancelar(con, id_, None)
    assert linhas(con) == antes


def test_mes_fechado_nao_muda(con_carregado):
    con = con_carregado
    fechar_mes(con, "2030-11", date(2030, 11, 30))
    antes = resumo_previsto(con, "2030-11")
    alterar(con, id_de(con, "ASSINATURA"), "ASSINATURA", 99999, "2030-11", None, None)
    cancelar(con, id_de(con, "PARCELADO"), "2030-11")
    assert resumo_previsto(con, "2030-11") == antes


@pytest.mark.parametrize("campos", [
    ("  ", 100, "2030-11", None, None),
    ("X", 0, "2030-11", None, None),
    ("X", 100, "2030-11", 0, None),
    ("assinatura", 100, "2030-11", None, None),  # já existe, só muda a caixa
])
def test_recusa_dados_invalidos(con_carregado, campos):
    antes = linhas(con_carregado)
    with pytest.raises(ErroAssinatura):
        incluir(con_carregado, *campos)
    with pytest.raises(ErroAssinatura):
        alterar(con_carregado, id_de(con_carregado, "PARCELADO"), *campos)
    assert linhas(con_carregado) == antes


def test_pode_assinar_de_novo_depois_de_cancelar(con_carregado):
    cancelar(con_carregado, id_de(con_carregado, "ASSINATURA"), "2030-12")
    incluir(con_carregado, "ASSINATURA", 900, "2031-02", None, None)
    assert fatura_prevista(con_carregado, "2031-02") == 900


def test_recusa_item_inexistente_e_mes_invalido(con_carregado):
    with pytest.raises(ErroAssinatura, match="não existe"):
        cancelar(con_carregado, 999, None)
    with pytest.raises(sqlite3.IntegrityError):
        cancelar(con_carregado, 1, "2030-13")
