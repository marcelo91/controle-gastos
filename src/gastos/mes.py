"""Previsto do mês: parcelas, fatura, assinaturas e resumo."""

import re
import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class ResumoPrevisto:
    entradas: int
    contas: int
    dia_a_dia: int

    @property
    def sobra_prevista(self) -> int:
        return self.entradas - self.contas - self.dia_a_dia


def _indice(mes: str) -> int:
    """Número sequencial do mês, para calcular distância entre meses."""
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", mes):
        raise ValueError(f"Mês inválido: {mes!r}. Use AAAA-MM.")
    ano, numero = mes.split("-")
    return int(ano) * 12 + int(numero) - 1


def parcela_ativa(parcela, mes: str) -> bool:
    """Indica se há cobrança no mês. Sem `total_parcelas`, a assinatura não tem fim."""
    decorridos = _indice(mes) - _indice(parcela["primeira_cobranca"])
    total = parcela["total_parcelas"]
    return decorridos >= 0 and (total is None or decorridos < total)


def _no_debito(parcela, mes: str) -> bool:
    inicio = parcela["debito_a_partir_de"]
    return inicio is not None and _indice(mes) >= _indice(inicio)


def _somar_parcelas(con: sqlite3.Connection, mes: str, no_debito: bool) -> int:
    return sum(
        p["valor"]
        for p in con.execute("SELECT * FROM parcelas")
        if parcela_ativa(p, mes) and _no_debito(p, mes) == no_debito
    )


def fatura_prevista(con: sqlite3.Connection, mes: str) -> int:
    """Soma do que ainda é cobrado no cartão de crédito."""
    return _somar_parcelas(con, mes, no_debito=False)


def assinaturas_debito(con: sqlite3.Connection, mes: str) -> int:
    """Soma do que já migrou para o débito."""
    return _somar_parcelas(con, mes, no_debito=True)


CALCULOS = {
    "fatura_prevista": fatura_prevista,
    "assinaturas_debito": assinaturas_debito,
}


def criar_mes(con: sqlite3.Connection, mes: str) -> None:
    """Abre o mês com os valores padrão das contas ativas. Chame dentro de uma transação."""
    con.execute("INSERT INTO meses (mes) VALUES (?)", (mes,))
    con.execute(
        "INSERT INTO contas_mes (mes, conta_id, previsto) "
        "SELECT ?, id, valor_padrao FROM contas WHERE ativa = 1",
        (mes,),
    )


def resumo_previsto(con: sqlite3.Connection, mes: str) -> ResumoPrevisto:
    """Totais previstos de um mês já criado."""
    if con.execute("SELECT 1 FROM meses WHERE mes = ?", (mes,)).fetchone() is None:
        raise ValueError(f"O mês {mes} não existe no banco.")
    totais = {"entrada": 0, "conta": 0, "dia_a_dia": 0}
    linhas = con.execute(
        "SELECT c.tipo, c.calculado, cm.previsto "
        "FROM contas_mes cm JOIN contas c ON c.id = cm.conta_id WHERE cm.mes = ?",
        (mes,),
    )
    for linha in linhas:
        previsto = linha["previsto"]
        # Nulo só em conta calculada de mês aberto; o fechamento grava o valor.
        if previsto is None:
            previsto = CALCULOS[linha["calculado"]](con, mes)
        totais[linha["tipo"]] += previsto
    return ResumoPrevisto(totais["entrada"], totais["conta"], totais["dia_a_dia"])
