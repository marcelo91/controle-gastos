"""Carga inicial a partir de dados/dados_iniciais.json."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from gastos.db import CAMINHO_BANCO, RAIZ, conectar, migrar, transacao
from gastos.mes import assinaturas_debito, criar_mes, fatura_prevista, resumo_previsto

CAMINHO_JSON = RAIZ / "dados" / "dados_iniciais.json"
IGNORAR = "Ignorar"


class ErroCarga(Exception):
    """A carga foi recusada e nada foi gravado."""


def _repetidos(valores: list) -> list:
    return sorted({v for v in valores if valores.count(v) > 1})


def validar(dados: dict) -> list[str]:
    """Devolve os problemas do arquivo. O schema do banco confere o restante."""
    erros = [f"Falta a chave {c!r}." for c in ("mes_inicial", "contas", "parcelas", "regras")
             if c not in dados]
    if erros:
        return erros
    nomes = [c["nome"] for c in dados["contas"]]
    erros += [f"Conta repetida: {n}." for n in _repetidos(nomes)]
    erros += [f"Parcela repetida: {i}." for i in _repetidos([p["item"] for p in dados["parcelas"]])]
    erros += [
        f"Regra repetida: {palavra} ({sinal})."
        for palavra, sinal in _repetidos([(r["palavra"], r["sinal"]) for r in dados["regras"]])
    ]
    for conta in dados["contas"]:
        if (conta["valor_padrao"] is None) != (conta.get("calculado") is not None):
            erros.append(f"Conta {conta['nome']}: informe valor_padrao ou calculado, só um deles.")
    for parcela in dados["parcelas"]:
        if parcela["valor"] is None:
            erros.append(f"Parcela {parcela['item']}: sem valor.")
    for regra in dados["regras"]:
        if regra["conta"] != IGNORAR and regra["conta"] not in nomes:
            erros.append(f"Regra {regra['palavra']}: a conta {regra['conta']} não existe.")
    return erros


def carregar(con: sqlite3.Connection, caminho: Path | str = CAMINHO_JSON) -> dict:
    """Grava contas, parcelas, regras e o mês inicial em uma única transação."""
    try:
        dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
        erros = validar(dados)
    except FileNotFoundError as erro:
        raise ErroCarga(f"Arquivo não encontrado: {caminho}") from erro
    except json.JSONDecodeError as erro:
        raise ErroCarga(f"JSON inválido: {erro}") from erro
    except KeyError as erro:
        raise ErroCarga(f"Falta o campo {erro} em um dos itens.") from erro
    if erros:
        raise ErroCarga("\n".join(erros))

    try:
        with transacao(con):
            if con.execute("SELECT EXISTS (SELECT 1 FROM contas)").fetchone()[0]:
                raise ErroCarga("O banco já tem contas. A carga inicial só roda uma vez.")
            _gravar(con, dados)
    except (sqlite3.IntegrityError, KeyError) as erro:
        raise ErroCarga(f"Dados recusados pelo banco: {erro}") from erro
    return dados


def _gravar(con: sqlite3.Connection, dados: dict) -> None:
    ids = {}
    for c in dados["contas"]:
        ids[c["nome"]] = con.execute(
            "INSERT INTO contas (nome, tipo, categoria, dia_vencimento, valor_padrao, "
            "valor_varia, calculado) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (c["nome"], c["tipo"], c["categoria"], c["dia_vencimento"], c["valor_padrao"],
             int(c["valor_varia"]), c.get("calculado")),
        ).lastrowid
    for p in dados["parcelas"]:
        con.execute(
            "INSERT INTO parcelas (item, valor, primeira_cobranca, total_parcelas, "
            "debito_a_partir_de) VALUES (?, ?, ?, ?, ?)",
            (p["item"], p["valor"], p["primeira_cobranca"], p["total_parcelas"],
             p["debito_a_partir_de"]),
        )
    for r in dados["regras"]:
        ignorar = r["conta"] == IGNORAR
        con.execute(
            "INSERT INTO regras (palavra, sinal, conta_id, ignorar, prioridade, origem) "
            "VALUES (?, ?, ?, ?, ?, 'inicial')",
            (r["palavra"], r["sinal"], None if ignorar else ids[r["conta"]], int(ignorar),
             r["prioridade"]),
        )
    criar_mes(con, dados["mes_inicial"])


def reais(centavos: int) -> str:
    texto = f"{abs(centavos) / 100:,.2f}".translate(str.maketrans(",.", ".,"))
    return f"{'-' if centavos < 0 else ''}R$ {texto}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cria o banco e faz a carga inicial.")
    parser.add_argument("--banco", type=Path, default=CAMINHO_BANCO)
    parser.add_argument("--json", type=Path, default=CAMINHO_JSON)
    args = parser.parse_args(argv)

    with closing(conectar(args.banco)) as con:
        migrar(con)
        try:
            dados = carregar(con, args.json)
        except ErroCarga as erro:
            print(f"Carga não realizada.\n{erro}", file=sys.stderr)
            return 1

        mes = dados["mes_inicial"]
        resumo = resumo_previsto(con, mes)
        print(f"Carga concluída: {len(dados['contas'])} contas, "
              f"{len(dados['parcelas'])} parcelas e {len(dados['regras'])} regras.")
        print(f"\nPrevisto de {mes}")
        for rotulo, valor in (
            ("Entradas", resumo.entradas),
            ("Contas", resumo.contas),
            ("Dia a dia", resumo.dia_a_dia),
            ("Sobra prevista", resumo.sobra_prevista),
            ("Fatura", fatura_prevista(con, mes)),
            ("Assinaturas débito", assinaturas_debito(con, mes)),
        ):
            print(f"  {rotulo:<19}{reais(valor):>15}")

    pendencias = [i for i in dados["contas"] + dados["parcelas"] if i.get("confirmar")]
    if pendencias:
        print("\nA confirmar")
        for item in pendencias:
            print(f"  {item.get('nome') or item['item']}: {item['confirmar']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
