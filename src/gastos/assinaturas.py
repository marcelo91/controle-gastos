"""Inclusão, alteração e cancelamento de assinaturas e parcelas."""

import re
import sqlite3

from gastos.db import transacao
from gastos.regras import normalizar


class ErroAssinatura(Exception):
    """Os dados foram recusados e nada foi gravado."""


def ler_valor(texto: str) -> int:
    """Converte o que a pessoa digita em centavos: '350', '25,9', '25.90' ou '1.234,56'."""
    limpo = texto.replace("R$", "").strip()
    if re.fullmatch(r"\d+\.\d{1,2}", limpo):
        limpo = limpo.replace(".", ",")
    partes = re.fullmatch(r"(\d+|\d{1,3}(?:\.\d{3})+)(?:,(\d{1,2}))?", limpo)
    if not partes:
        raise ErroAssinatura(f"Valor não reconhecido: {texto!r}. Use, por exemplo, 25,90.")
    return int(partes[1].replace(".", "")) * 100 + int((partes[2] or "0").ljust(2, "0"))


def incluir(
    con: sqlite3.Connection, item: str, valor: int, primeira_cobranca: str,
    total_parcelas: int | None, debito_a_partir_de: str | None,
) -> int:
    with transacao(con):
        item = _validar(con, item, valor, total_parcelas, None)
        return con.execute(
            "INSERT INTO parcelas (item, valor, primeira_cobranca, total_parcelas, "
            "debito_a_partir_de) VALUES (?, ?, ?, ?, ?)",
            (item, valor, primeira_cobranca, total_parcelas, debito_a_partir_de)).lastrowid


def alterar(
    con: sqlite3.Connection, parcela_id: int, item: str, valor: int, primeira_cobranca: str,
    total_parcelas: int | None, debito_a_partir_de: str | None,
) -> None:
    with transacao(con):
        item = _validar(con, item, valor, total_parcelas, parcela_id)
        _exigir_uma(con.execute(
            "UPDATE parcelas SET item = ?, valor = ?, primeira_cobranca = ?, total_parcelas = ?, "
            "debito_a_partir_de = ? WHERE id = ?",
            (item, valor, primeira_cobranca, total_parcelas, debito_a_partir_de, parcela_id)))


def cancelar(con: sqlite3.Connection, parcela_id: int, a_partir_de: str | None) -> None:
    """Encerra a cobrança do mês indicado em diante; nulo reativa."""
    with transacao(con):
        _exigir_uma(con.execute(
            "UPDATE parcelas SET cancelada_a_partir_de = ? WHERE id = ?",
            (a_partir_de, parcela_id)))


def _validar(con, item: str, valor: int, total: int | None, parcela_id: int | None) -> str:
    item = " ".join(item.split())
    if not item:
        raise ErroAssinatura("Informe o nome.")
    if valor <= 0:
        raise ErroAssinatura("O valor precisa ser maior que zero.")
    if total is not None and total < 1:
        raise ErroAssinatura("O número de parcelas precisa ser maior que zero.")
    outras = con.execute(
        "SELECT item FROM parcelas WHERE cancelada_a_partir_de IS NULL AND id IS NOT ?",
        (parcela_id,))
    if normalizar(item) in {normalizar(o["item"]) for o in outras}:
        raise ErroAssinatura(f"Já existe uma cobrança ativa chamada {item}.")
    return item


def _exigir_uma(cursor: sqlite3.Cursor) -> None:
    if cursor.rowcount != 1:
        raise ErroAssinatura("Esta assinatura não existe mais.")
