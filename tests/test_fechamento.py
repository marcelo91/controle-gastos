from datetime import date

import pytest
from test_regras import conta, lancar

from gastos.extrato import ErroExtrato, importar
from gastos.mes import (
    ajustar_conta,
    conferir_fechamento,
    fechar_mes,
    mes_seguinte,
    painel,
    pendencias_anteriores,
    reabrir_mes,
)

FIM = date(2030, 11, 30)


def pagar(con, nome, valor, mes="2030-11"):
    id_ = lancar(con, "PAGAMENTO", -valor, mes=mes)
    con.execute("UPDATE lancamentos SET conta_id = ?, classificado_por = 'manual' WHERE id = ?",
                (conta(con, nome), id_))


def item(con, nome, mes="2030-11", hoje=FIM):
    return next(i for i in painel(con, mes, hoje).itens if i.nome == nome)


def retrato(con):
    return {t: [tuple(x) for x in con.execute(f"SELECT * FROM {t} ORDER BY 1, 2")]
            for t in ("meses", "contas_mes", "lancamentos", "contas")}


def test_mes_seguinte():
    assert [mes_seguinte(m) for m in ("2030-01", "2030-11", "2030-12")] == [
        "2030-02", "2030-12", "2031-01"]


def test_fechar_grava_valores_finais_e_abre_o_seguinte(con_carregado):
    con = con_carregado
    pagar(con, "FATURA A", 1000)
    assert fechar_mes(con, "2030-11", FIM) == "2030-12"
    gravado = {x["nome"]: (x["previsto"], x["pago"], x["status"]) for x in con.execute(
        "SELECT c.nome, cm.* FROM contas_mes cm JOIN contas c ON c.id = cm.conta_id "
        "WHERE mes = '2030-11'")}
    assert gravado["FATURA A"] == (1230, 1000, "Parcial")
    assert gravado["CONTA A"] == (20000, 0, "Atrasada")  # venceu dia 10
    assert [tuple(m) for m in con.execute("SELECT * FROM meses ORDER BY mes")] == [
        ("2030-11", "fechado", "2030-11-30"), ("2030-12", "aberto", None)]
    dezembro = painel(con, "2030-12", FIM)
    assert (dezembro.saiu, item(con, "CONTA A", "2030-12").previsto) == (0, 20000)


def test_mes_fechado_nao_muda_com_o_cadastro(con_carregado):
    con = con_carregado
    fechar_mes(con, "2030-11", FIM)
    antes = painel(con, "2030-11", FIM)
    con.execute("UPDATE contas SET valor_padrao = 1, dia_vencimento = 1 WHERE nome = 'CONTA A'")
    con.execute("UPDATE parcelas SET valor = 1")
    depois = painel(con, "2030-11", date(2031, 5, 1))
    assert (depois.falta_pagar, depois.sobra_prevista) == (antes.falta_pagar, antes.sobra_prevista)
    assert [i.status for i in depois.itens] == [i.status for i in antes.itens]


def test_reabrir_devolve_o_mes_como_estava(con_carregado):
    con = con_carregado
    pagar(con, "FATURA A", 1000)
    ajustar_conta(con, "2030-11", conta(con, "CONTA A"), 10, 500)
    antes = retrato(con)
    fechar_mes(con, "2030-11", FIM)
    reabrir_mes(con, "2030-11")
    depois = retrato(con)
    # O mês seguinte continua criado; o resto volta ao que era.
    depois["meses"] = [m for m in depois["meses"] if m[0] == "2030-11"]
    depois["contas_mes"] = [m for m in depois["contas_mes"] if m[0] == "2030-11"]
    assert depois == antes


def test_fechar_de_novo_preserva_o_mes_seguinte(con_carregado):
    con = con_carregado
    fechar_mes(con, "2030-11", FIM)
    ajustar_conta(con, "2030-12", conta(con, "CONTA A"), None, 777)
    reabrir_mes(con, "2030-11")
    pagar(con, "CONTA A", 20000)
    fechar_mes(con, "2030-11", FIM)
    assert item(con, "CONTA A").status == "Paga"
    assert item(con, "CONTA A", "2030-12").pago_manual == 777


def test_fechamento_e_tudo_ou_nada(con_carregado):
    con = con_carregado
    con.execute("CREATE TRIGGER falha BEFORE INSERT ON meses BEGIN SELECT raise(ABORT, 'x'); END")
    antes = retrato(con)
    with pytest.raises(Exception, match="x"):
        fechar_mes(con, "2030-11", FIM)
    assert retrato(con) == antes


def test_ordem_e_status_exigidos(con_carregado):
    con = con_carregado
    with pytest.raises(ValueError, match="não está fechado"):
        reabrir_mes(con, "2030-11")
    fechar_mes(con, "2030-11", FIM)
    with pytest.raises(ValueError, match="não está aberto"):
        fechar_mes(con, "2030-11", FIM)
    reabrir_mes(con, "2030-11")
    with pytest.raises(ValueError, match="Feche antes o mês 2030-11"):
        fechar_mes(con, "2030-12", FIM)


def test_mes_fechado_recusa_extrato_novo(con_carregado):
    from test_extrato import CSV
    fechar_mes(con_carregado, "2030-11", FIM)
    with pytest.raises(ErroExtrato, match="fechado"):
        importar(con_carregado, CSV, "x.csv")


def test_conferencia(con_carregado):
    con = con_carregado
    c = conferir_fechamento(con, "2030-11", FIM)
    assert (c.ultimo_lancamento, c.extrato_incompleto) == (None, True)
    assert [i.nome for i in c.pendentes] == ["CONTA A", "FATURA A"]
    lancar(con, "X", -1)  # dia 5
    c = conferir_fechamento(con, "2030-11", FIM)
    assert (c.a_classificar, c.extrato_incompleto) == (1, True)
    con.execute("UPDATE lancamentos SET data = '2030-11-30'")
    assert not conferir_fechamento(con, "2030-11", FIM).extrato_incompleto


def test_pendencia_segue_ate_ser_paga(con_carregado):
    con = con_carregado
    con.execute("UPDATE contas SET valor_varia = 0")
    pagar(con, "FATURA A", 1230)
    pagar(con, "CONTA A", 5000)
    assert pendencias_anteriores(con, "2030-11", FIM) == {}
    fechar_mes(con, "2030-11", FIM)
    assert pendencias_anteriores(con, "2030-12", FIM) == {"CONTA A": 15000}
    pagar(con, "CONTA A", 20000, mes="2030-12")  # só a conta do próprio mês
    assert pendencias_anteriores(con, "2030-12", FIM) == {"CONTA A": 15000}
    pagar(con, "CONTA A", 10000, mes="2030-12")  # parte da dívida
    pagar(con, "FATURA A", 1000, mes="2030-12")
    pagar(con, "DEBITO A", 230, mes="2030-12")
    assert pendencias_anteriores(con, "2030-12", FIM) == {"CONTA A": 5000}
    fechar_mes(con, "2030-12", date(2030, 12, 31))
    assert pendencias_anteriores(con, "2031-01", FIM) == {"CONTA A": 5000}
