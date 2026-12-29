import pytest

from gastos.db import transacao
from gastos.regras import (
    Contagem,
    ErroRegra,
    classificar,
    corrigir,
    criar_regra,
    sugerir_palavra,
)


@pytest.fixture
def banco(con_carregado):
    con_carregado.execute(
        "INSERT INTO contas (nome, tipo, categoria, valor_padrao) "
        "VALUES ('Outras entradas', 'entrada', 'Entrada', 0)")
    return con_carregado


def lancar(con, descricao, valor, detalhe=None, mes="2030-11"):
    return con.execute(
        "INSERT INTO lancamentos (hash, data, mes_referencia, descricao, valor, arquivo_origem, "
        "detalhe) VALUES (hex(randomblob(8)), ?, ?, ?, ?, 'x', ?)",
        (f"{mes}-05", mes, descricao, valor, detalhe)).lastrowid


def rodar(con):
    with transacao(con):
        return classificar(con)


def situacao(con, id_):
    return tuple(con.execute(
        "SELECT c.nome, l.classificado_por FROM lancamentos l "
        "LEFT JOIN contas c ON c.id = l.conta_id WHERE l.id = ?", (id_,)).fetchone())


def conta(con, nome):
    return con.execute("SELECT id FROM contas WHERE nome = ?", (nome,)).fetchone()["id"]


def test_sinal_decide_a_conta_e_acento_nao_importa(banco):
    saida = lancar(banco, "Palávra  a", -100)
    entrada = lancar(banco, "PALAVRA A", 100)
    rodar(banco)
    assert situacao(banco, saida) == ("CONTA A", "regra")
    assert situacao(banco, entrada) == ("Renda A", "regra")


def test_regra_procura_tambem_no_detalhe(banco):
    id_ = lancar(banco, "PIX", -100, detalhe="DES: palavra a 05/11")
    rodar(banco)
    assert situacao(banco, id_) == ("CONTA A", "regra")


def test_sem_regra_e_linha_ignorada(banco):
    saida = lancar(banco, "DESCONHECIDO", -100)
    entrada = lancar(banco, "DESCONHECIDO", 100)
    ignorado = lancar(banco, "SALDO DO DIA", -100)
    assert rodar(banco) == Contagem(classificados=1, ignorados=1, a_classificar=1)
    assert situacao(banco, saida) == (None, None)
    assert situacao(banco, entrada) == ("Outras entradas", "regra")
    assert situacao(banco, ignorado) == (None, "regra")


def test_maior_prioridade_vence_na_mesma_origem(banco):
    banco.execute(
        "INSERT INTO regras (palavra, sinal, conta_id, prioridade, origem) "
        "VALUES ('PALAVRA', 'saida', ?, 9, 'inicial')", (conta(banco, "GASTO A"),))
    id_ = lancar(banco, "PALAVRA A", -100)
    rodar(banco)
    assert situacao(banco, id_) == ("GASTO A", "regra")


def test_regra_do_usuario_vence_a_inicial_e_a_mais_nova_vence(banco):
    id_ = lancar(banco, "PALAVRA A", -100)
    criar_regra(banco, "palavra", "saida", conta(banco, "GASTO A"))
    assert situacao(banco, id_) == ("GASTO A", "regra")
    criar_regra(banco, "PALAVRA A", "saida", None)
    assert situacao(banco, id_) == (None, "regra")
    criar_regra(banco, "Palavra", "saida", conta(banco, "FATURA A"))
    assert situacao(banco, id_) == ("FATURA A", "regra")
    assert banco.execute(
        "SELECT count(*) FROM regras WHERE origem = 'usuario'").fetchone()[0] == 2


def test_ajuste_manual_vence_tudo(banco):
    id_ = lancar(banco, "PALAVRA A", -100)
    corrigir(banco, id_, conta(banco, "GASTO A"))
    criar_regra(banco, "PALAVRA A", "saida", conta(banco, "FATURA A"))
    assert situacao(banco, id_) == ("GASTO A", "manual")
    corrigir(banco, id_, None)
    rodar(banco)
    assert situacao(banco, id_) == (None, "manual")


def test_mes_fechado_nunca_muda(banco):
    id_ = lancar(banco, "PALAVRA A", -100)
    banco.execute("UPDATE meses SET status = 'fechado', fechado_em = '2030-12-01'")
    criar_regra(banco, "PALAVRA A", "saida", conta(banco, "GASTO A"))
    assert situacao(banco, id_) == (None, None)
    with pytest.raises(ErroRegra, match="fechado"):
        corrigir(banco, id_, conta(banco, "GASTO A"))


def test_recusa_correcao_e_regra_invalidas(banco):
    id_ = lancar(banco, "X", -100)
    regras = banco.execute("SELECT count(*) FROM regras").fetchone()[0]
    for acao in (
        lambda: corrigir(banco, 999, None),
        lambda: corrigir(banco, id_, 999),
        lambda: criar_regra(banco, "PALAVRA", "saida", 999),
        lambda: criar_regra(banco, " a ", "saida", None),
        lambda: criar_regra(banco, "PALAVRA", "outro", None),
    ):
        with pytest.raises(ErroRegra):
            acao()
    assert situacao(banco, id_) == (None, None)
    assert banco.execute("SELECT count(*) FROM regras").fetchone()[0] == regras


@pytest.mark.parametrize("detalhe, palavra", [
    ("DES: Fulana de Tál 05/11", "FULANA DE TAL"),
    ("DES: 12.345.678 FULANA 05/11", "FULANA"),
    ("LOJA-SP-99999999999", "LOJA-SP"),
    ("LOJA 24", "LOJA 24"),
    ("123456", "123456"),
    (None, "HISTORICO"),
])
def test_sugerir_palavra(detalhe, palavra):
    assert sugerir_palavra({"descricao": "Histórico", "detalhe": detalhe}) == palavra
