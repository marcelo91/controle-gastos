import json

import pytest
from conftest import FICTICIOS

from gastos.carga import ErroCarga, carregar, main, reais


def contagens(con):
    return {
        t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        for t in ("contas", "parcelas", "regras", "meses", "contas_mes")
    }


VAZIO = {"contas": 0, "parcelas": 0, "regras": 0, "meses": 0, "contas_mes": 0}
CARREGADO = {"contas": 5, "parcelas": 3, "regras": 3, "meses": 1, "contas_mes": 5}


def test_carrega_tudo_e_abre_o_mes_inicial(con_carregado):
    assert contagens(con_carregado) == CARREGADO
    assert tuple(con_carregado.execute("SELECT mes, status FROM meses").fetchone()) == (
        "2030-11", "aberto")


def test_campos_da_conta(con_carregado):
    conta = con_carregado.execute("SELECT * FROM contas WHERE nome = 'CONTA A'").fetchone()
    assert (conta["tipo"], conta["dia_vencimento"], conta["valor_padrao"],
            conta["valor_varia"], conta["ativa"]) == ("conta", 10, 20000, 1, 1)


def test_regras_apontam_para_a_conta_do_sinal_ou_ignoram(con_carregado):
    regras = con_carregado.execute(
        "SELECT r.palavra, r.sinal, c.nome, r.ignorar, r.origem "
        "FROM regras r LEFT JOIN contas c ON c.id = r.conta_id ORDER BY r.id"
    ).fetchall()
    assert [tuple(r) for r in regras] == [
        ("PALAVRA A", "saida", "CONTA A", 0, "inicial"),
        ("PALAVRA A", "entrada", "Renda A", 0, "inicial"),
        ("SALDO", "saida", None, 1, "inicial"),
    ]


def test_segunda_carga_e_recusada_sem_alterar(con_carregado):
    with pytest.raises(ErroCarga, match="já tem contas"):
        carregar(con_carregado, FICTICIOS)
    assert contagens(con_carregado) == CARREGADO


def conta_inexistente(d): d["regras"][0]["conta"] = "NAO EXISTE"
def conta_repetida(d): d["contas"].append(d["contas"][0])
def regra_repetida(d): d["regras"].append(d["regras"][0])
def parcela_sem_valor(d): d["parcelas"][0]["valor"] = None
def conta_sem_valor(d): d["contas"][1]["valor_padrao"] = None
def campo_faltando(d): del d["contas"][0]["nome"]
def categoria_faltando(d): del d["contas"][4]["categoria"]
def chave_faltando(d): del d["parcelas"]
def tipo_invalido(d): d["contas"][4]["tipo"] = "outro"
def mes_invalido(d): d["mes_inicial"] = "2030-13"


@pytest.mark.parametrize("estragar", [
    conta_inexistente, conta_repetida, regra_repetida, parcela_sem_valor, conta_sem_valor,
    campo_faltando, categoria_faltando, chave_faltando, tipo_invalido, mes_invalido,
])
def test_dado_invalido_nao_deixa_nada_gravado(con, dados, tmp_path, estragar):
    estragar(dados)
    arquivo = tmp_path / "ruim.json"
    arquivo.write_text(json.dumps(dados), encoding="utf-8")
    with pytest.raises(ErroCarga):
        carregar(con, arquivo)
    assert contagens(con) == VAZIO


def test_comando_mostra_resumo_e_recusa_a_segunda_vez(tmp_path, capsys):
    argumentos = ["--banco", str(tmp_path / "x.db"), "--json", str(FICTICIOS)]
    assert main(argumentos) == 0
    saida = capsys.readouterr().out
    assert "R$ 737,70" in saida
    assert "CONTA A: Pendência fictícia." in saida
    assert main(argumentos) == 1
    assert "só roda uma vez" in capsys.readouterr().err


@pytest.mark.parametrize("centavos, texto", [
    (0, "R$ 0,00"), (123456789, "R$ 1.234.567,89"), (-5, "-R$ 0,05"),
])
def test_reais(centavos, texto):
    assert reais(centavos) == texto
