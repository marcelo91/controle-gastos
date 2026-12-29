"""Leitura e importação do extrato bancário em CSV."""

import argparse
import csv
import hashlib
import io
import re
import sqlite3
import sys
import unicodedata
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from gastos.db import CAMINHO_BANCO, conectar, migrar, transacao

COLUNAS = ["DATA", "HISTORICO", "DOCTO.", "CREDITO (R$)", "DEBITO (R$)", "SALDO (R$)"]


class ErroExtrato(Exception):
    """O extrato foi recusado e nada foi gravado."""


@dataclass(frozen=True)
class Linha:
    data: str  # AAAA-MM-DD
    descricao: str
    documento: str
    valor: int  # centavos; saída é negativa


@dataclass(frozen=True)
class Resultado:
    novos: int
    repetidos: int


def normalizar(texto: str) -> str:
    """Maiúsculas, sem acentos e com espaços simples."""
    sem_acento = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c))
    return " ".join(sem_acento.upper().split())


def centavos(texto: str) -> int:
    """Converte '1.234,56' em 123456, sem passar por ponto flutuante."""
    texto = texto.strip()
    if not re.fullmatch(r"-?(\d+|\d{1,3}(\.\d{3})+),\d{2}", texto):
        raise ValueError(f"valor inválido: {texto!r}")
    return int(texto.replace(".", "").replace(",", ""))


def ler_csv(conteudo: bytes) -> list[Linha]:
    """Lê os lançamentos. Linha desconhecida é erro, para nada se perder em silêncio."""
    try:
        texto = conteudo.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = conteudo.decode("cp1252", errors="replace")

    linhas: list[Linha] = []
    saldos: list[int] = []
    cabecalho = False
    for numero, campos in enumerate(csv.reader(io.StringIO(texto), delimiter=";"), start=1):
        campos = [c.strip() for c in campos]
        if not cabecalho:
            # Antes do cabeçalho vêm agência e conta, que não são guardadas.
            cabecalho = [normalizar(c) for c in campos[:6]] == COLUNAS
            continue
        inicio = normalizar(campos[0]) if campos else ""
        if not any(campos) or inicio.startswith("OS DADOS ACIMA"):
            continue
        if inicio.startswith("LANCAMENTOS PERIODICOS"):
            break  # agendamentos futuros, ainda não realizados
        try:
            linha, saldo = _ler_linha(campos)
        except ValueError as erro:
            raise ErroExtrato(f"Linha {numero} não reconhecida: {erro}") from erro
        linhas.append(linha)
        saldos.append(saldo)

    if not cabecalho:
        raise ErroExtrato("Cabeçalho não encontrado. Este não parece ser o CSV do extrato.")
    if not linhas:
        raise ErroExtrato("O extrato não tem lançamentos.")
    _conferir_saldo(linhas, saldos)
    return linhas


def _ler_linha(campos: list[str]) -> tuple[Linha, int]:
    if len(campos) != 6:
        raise ValueError(f"esperava 6 colunas, vieram {len(campos)}")
    data, descricao, documento, credito, debito, saldo = campos
    if not descricao:
        raise ValueError("sem histórico")
    if bool(credito) == bool(debito):
        raise ValueError("deve ter crédito ou débito, só um deles")
    dia = datetime.strptime(data, "%d/%m/%Y").date().isoformat()
    valor = abs(centavos(credito)) if credito else -abs(centavos(debito))
    return Linha(dia, " ".join(descricao.split()), documento, valor), centavos(saldo)


def _conferir_saldo(linhas: list[Linha], saldos: list[int]) -> None:
    """Refaz o saldo linha a linha. O banco omite o sinal, então compara em módulo."""
    quebras = []
    for inicial in (abs(saldos[0]), -abs(saldos[0])):
        atual = inicial
        for i in range(1, len(linhas)):
            atual += linhas[i].valor
            if abs(atual) != abs(saldos[i]):
                quebras.append(i)
                break
        else:
            return
    linha = linhas[max(quebras)]
    raise ErroExtrato(
        f"O saldo não fecha em {linha.data} ({linha.descricao}). Pode faltar alguma linha."
    )


def com_hash(linhas: list[Linha]) -> list[tuple[str, Linha]]:
    """Numera as linhas idênticas do arquivo, para manter gastos iguais no mesmo dia."""
    vistas: Counter = Counter()
    resultado = []
    for linha in linhas:
        chave = (linha.data, linha.valor, normalizar(linha.descricao))
        vistas[chave] += 1
        texto = "|".join(map(str, (*chave, vistas[chave])))
        resultado.append((hashlib.sha256(texto.encode()).hexdigest(), linha))
    return resultado


def importar(con: sqlite3.Connection, conteudo: bytes, nome_arquivo: str) -> Resultado:
    """Grava os lançamentos novos em uma transação. Reimportar não cria nada."""
    linhas = com_hash(ler_csv(conteudo))
    with transacao(con):
        fechados = {m["mes"] for m in con.execute("SELECT mes FROM meses WHERE status = 'fechado'")}
        existentes = {r["hash"] for r in con.execute("SELECT hash FROM lancamentos")}
        novas = [(h, linha) for h, linha in linhas if h not in existentes]
        bloqueados = sorted({linha.data[:7] for _, linha in novas} & fechados)
        if bloqueados:
            raise ErroExtrato(
                f"Há lançamentos novos em mês fechado: {', '.join(bloqueados)}. Reabra antes."
            )
        con.executemany(
            "INSERT INTO lancamentos (hash, data, mes_referencia, descricao, valor, "
            "arquivo_origem, documento) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(h, x.data, x.data[:7], x.descricao, x.valor, nome_arquivo, x.documento or None)
             for h, x in novas],
        )
    return Resultado(novos=len(novas), repetidos=len(linhas) - len(novas))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Importa um extrato em CSV.")
    parser.add_argument("arquivo", type=Path)
    parser.add_argument("--banco", type=Path, default=CAMINHO_BANCO)
    args = parser.parse_args(argv)
    with closing(conectar(args.banco)) as con:
        migrar(con)
        try:
            resultado = importar(con, args.arquivo.read_bytes(), args.arquivo.name)
        except (ErroExtrato, OSError) as erro:
            print(f"Importação não realizada.\n{erro}", file=sys.stderr)
            return 1
    print(f"{resultado.novos} lançamentos novos; {resultado.repetidos} já existiam.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
