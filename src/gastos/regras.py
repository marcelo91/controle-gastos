"""Classificação dos lançamentos e regras que aprendem com as correções.

Situação de um lançamento:
- a classificar: sem conta e sem `classificado_por`;
- ignorado: sem conta, mas com `classificado_por`;
- classificado: com conta.
"""

import re
import sqlite3
import unicodedata
from dataclasses import dataclass

from gastos.db import transacao

ENTRADA_PADRAO = "Outras entradas"


class ErroRegra(Exception):
    """A correção ou a regra foi recusada e nada foi gravado."""


@dataclass(frozen=True)
class Contagem:
    classificados: int
    ignorados: int
    a_classificar: int


def normalizar(texto: str) -> str:
    """Maiúsculas, sem acentos e com espaços simples."""
    sem_acento = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c))
    return " ".join(sem_acento.upper().split())


def _texto(lancamento) -> str:
    return normalizar(f"{lancamento['descricao']} {lancamento['detalhe'] or ''}")


def _sinal(valor: int) -> str:
    return "entrada" if valor > 0 else "saida"


def classificar(con: sqlite3.Connection) -> Contagem:
    """Reaplica as regras aos meses não fechados, sem tocar em ajuste manual.

    Chame dentro de uma transação.
    """
    regras = [
        (normalizar(r["palavra"]), r["sinal"], r["conta_id"])
        for r in con.execute(
            "SELECT palavra, sinal, conta_id FROM regras "
            "ORDER BY origem = 'usuario' DESC, prioridade DESC, id DESC")
    ]
    padrao = con.execute(
        "SELECT id FROM contas WHERE nome = ? AND tipo = 'entrada'", (ENTRADA_PADRAO,)).fetchone()
    abertos = (
        "mes_referencia NOT IN (SELECT mes FROM meses WHERE status = 'fechado')"
    )
    lancamentos = con.execute(
        f"SELECT * FROM lancamentos WHERE classificado_por IS NOT 'manual' AND {abertos}"
    ).fetchall()
    for lancamento in lancamentos:
        texto, sinal = _texto(lancamento), _sinal(lancamento["valor"])
        conta_id, por = None, None
        for palavra, sinal_regra, conta_regra in regras:
            if sinal_regra == sinal and palavra in texto:
                conta_id, por = conta_regra, "regra"
                break
        else:
            if sinal == "entrada" and padrao:
                conta_id, por = padrao["id"], "regra"
        con.execute(
            "UPDATE lancamentos SET conta_id = ?, classificado_por = ? WHERE id = ?",
            (conta_id, por, lancamento["id"]))
    return Contagem(*con.execute(
        "SELECT count(conta_id), "
        "count(*) FILTER (WHERE conta_id IS NULL AND classificado_por IS NOT NULL), "
        "count(*) FILTER (WHERE conta_id IS NULL AND classificado_por IS NULL) "
        f"FROM lancamentos WHERE {abertos}").fetchone())


def corrigir(con: sqlite3.Connection, lancamento_id: int, conta_id: int | None) -> str:
    """Ajuste manual; `conta_id` nulo ignora. Devolve a palavra sugerida para uma regra."""
    with transacao(con):
        lancamento = con.execute(
            "SELECT l.*, m.status FROM lancamentos l LEFT JOIN meses m ON m.mes = l.mes_referencia "
            "WHERE l.id = ?", (lancamento_id,)).fetchone()
        if lancamento is None:
            raise ErroRegra(f"O lançamento {lancamento_id} não existe.")
        if lancamento["status"] == "fechado":
            raise ErroRegra(f"O mês {lancamento['mes_referencia']} está fechado. Reabra antes.")
        _exigir_conta(con, conta_id)
        con.execute(
            "UPDATE lancamentos SET conta_id = ?, classificado_por = 'manual' WHERE id = ?",
            (conta_id, lancamento_id))
    return sugerir_palavra(lancamento)


def sugerir_palavra(lancamento) -> str:
    """Tira do detalhe o que muda a cada vez: prefixo do PIX, data e números."""
    texto = normalizar(lancamento["detalhe"] or lancamento["descricao"])
    sugestao = re.sub(r"^(DES|REM|REMET)[:.]\s*", "", texto)
    sugestao = re.sub(r"\s+\d{2}/\d{2}$", "", sugestao)
    sugestao = re.sub(r"^[\d.\s]+", "", sugestao)
    sugestao = re.sub(r"[-\s]*\d{4,}$", "", sugestao)
    return sugestao or texto


def criar_regra(
    con: sqlite3.Connection, palavra: str, sinal: str, conta_id: int | None
) -> Contagem:
    """Cria ou troca uma regra do usuário e a aplica. `conta_id` nulo ignora a linha."""
    palavra = normalizar(palavra)
    if len(palavra) < 3:
        raise ErroRegra("Use uma palavra com pelo menos 3 letras.")
    if sinal not in ("saida", "entrada"):
        raise ErroRegra(f"Sinal inválido: {sinal!r}.")
    with transacao(con):
        _exigir_conta(con, conta_id)
        # A regra mais recente vence as anteriores do usuário.
        con.execute(
            "INSERT INTO regras (palavra, sinal, conta_id, ignorar, prioridade, origem) "
            "SELECT ?, ?, ?, ?, coalesce(max(prioridade), 0) + 1, 'usuario' "
            "FROM regras WHERE origem = 'usuario' "
            "ON CONFLICT (palavra, sinal, origem) DO UPDATE SET conta_id = excluded.conta_id, "
            "ignorar = excluded.ignorar, prioridade = excluded.prioridade",
            (palavra, sinal, conta_id, int(conta_id is None)))
        return classificar(con)


def _exigir_conta(con: sqlite3.Connection, conta_id: int | None) -> None:
    if conta_id is not None and not con.execute(
        "SELECT 1 FROM contas WHERE id = ?", (conta_id,)).fetchone():
        raise ErroRegra(f"A conta {conta_id} não existe.")
