from datetime import date

import pytest
from test_regras import conta, lancar

from gastos.mes import ajustar_conta, painel, status_conta

HOJE = date(2030, 11, 5)


@pytest.mark.parametrize("previsto, pago, varia, dia, hoje, status", [
    (0, 0, False, None, HOJE, "Sem cobrança"),
    (100, 100, False, 1, HOJE, "Paga"),
    (100, 150, False, 1, HOJE, "Paga"),
    (0, 50, False, None, HOJE, "Paga"),
    (100, 1, True, 1, HOJE, "Paga"),
    (100, 0, True, 4, HOJE, "Atrasada"),
    (100, 99, False, 4, HOJE, "Atrasada"),
    (100, 99, False, 5, HOJE, "Parcial"),  # no dia do vencimento ainda não atrasou
    (100, 0, False, 5, HOJE, "Pendente"),
    (100, 0, False, None, date(2030, 11, 30), "Pendente"),
    (100, 0, False, None, date(2030, 12, 1), "Atrasada"),
    (100, 0, False, 31, date(2030, 11, 30), "Pendente"),  # novembro não tem dia 31
])
def test_status(previsto, pago, varia, dia, hoje, status):
    assert status_conta(previsto, pago, varia, dia, "2030-11", hoje) == status


@pytest.fixture
def banco(con_carregado):
    con = con_carregado
    for nome, valor in (("Renda A", 90000), ("FATURA A", -1000), ("GASTO A", -7000)):
        id_ = lancar(con, "X", valor)
        con.execute("UPDATE lancamentos SET conta_id = ?, classificado_por = 'regra' WHERE id = ?",
                    (conta(con, nome), id_))
    lancar(con, "SEM CONTA", -300)
    ignorado = lancar(con, "IGNORADO", -99999)
    con.execute("UPDATE lancamentos SET classificado_por = 'regra' WHERE id = ?", (ignorado,))
    lancar(con, "OUTRO MES", -5, mes="2030-12")
    return con


def item(p, nome):
    return next(i for i in p.itens if i.nome == nome)


def test_totais_do_painel(banco):
    p = painel(banco, "2030-11", HOJE)
    assert (p.entrou, p.saiu, p.sobrou) == (90000, 8300, 81700)
    assert (p.a_classificar, p.saida_sem_conta) == (1, 300)
    assert p.gastos_extras == 2000 + 300
    assert p.sobra_prevista == 73770
    # A fatura prevista é 1230 e foi paga em parte; a CONTA A segue inteira.
    assert (item(p, "FATURA A").status, item(p, "FATURA A").falta) == ("Parcial", 230)
    assert p.falta_pagar == 20000 + 230


def test_pago_por_fora_quita_mas_nao_muda_o_que_sobrou(banco):
    ajustar_conta(banco, "2030-11", conta(banco, "CONTA A"), 15, 20000)
    p = painel(banco, "2030-11", HOJE)
    conta_a = item(p, "CONTA A")
    assert (conta_a.status, conta_a.pago, conta_a.dia_vencimento) == ("Paga", 20000, 15)
    assert p.sobrou == 81700
    assert p.falta_pagar == 230
    ajustar_conta(banco, "2030-11", conta(banco, "CONTA A"), None, 0)
    assert item(painel(banco, "2030-11", HOJE), "CONTA A").status == "Pendente"


def test_conta_inativa_com_movimento_aparece(banco):
    banco.execute("DELETE FROM contas_mes WHERE conta_id = ?", (conta(banco, "GASTO A"),))
    gasto = item(painel(banco, "2030-11", HOJE), "GASTO A")
    assert (gasto.previsto, gasto.pago) == (0, 7000)


def test_mes_fechado_nao_aceita_ajuste(banco):
    banco.execute("UPDATE meses SET status = 'fechado', fechado_em = '2030-12-01'")
    with pytest.raises(ValueError, match="aberto"):
        ajustar_conta(banco, "2030-11", conta(banco, "CONTA A"), 1, 1)
