"""Leitura e importação do extrato bancário em PDF ou CSV."""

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

import pdfplumber
from pdfplumber.utils.exceptions import PdfminerException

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
    detalhe: str = ""  # estabelecimento ou favorecido, só no PDF


@dataclass(frozen=True)
class Resultado:
    novos: int
    repetidos: int
    completados: int  # já existiam e receberam o detalhe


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


def ler(conteudo: bytes) -> list[Linha]:
    """Lê o extrato, reconhecendo o formato pelo conteúdo."""
    return ler_pdf(conteudo) if conteudo.startswith(b"%PDF") else ler_csv(conteudo)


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
    return _montar(*campos)


def _montar(data, descricao, documento, credito, debito, saldo, detalhe="") -> tuple[Linha, int]:
    if not descricao:
        raise ValueError("sem histórico")
    if bool(credito) == bool(debito):
        raise ValueError("deve ter crédito ou débito, só um deles")
    dia = datetime.strptime(data, "%d/%m/%Y").date().isoformat()
    valor = abs(centavos(credito)) if credito else -abs(centavos(debito))
    linha = Linha(
        data=dia,
        descricao=" ".join(descricao.split()),
        documento=documento.lstrip("0"),  # o PDF completa com zeros; o CSV, não
        valor=valor,
        detalhe=" ".join(detalhe.split()),
    )
    return linha, centavos(saldo)


def ler_pdf(conteudo: bytes) -> list[Linha]:
    """Lê os lançamentos do PDF pela posição das colunas e confere saldo e totais."""
    linhas: list[Linha] = []
    saldos: list[int] = []
    totais = None
    data = ""
    try:
        with pdfplumber.open(io.BytesIO(conteudo)) as pdf:
            paginas = [p.extract_words(keep_blank_chars=True, x_tolerance=2) for p in pdf.pages]
    except PdfminerException as erro:
        raise ErroExtrato("Não foi possível abrir o PDF. Ele pode ter senha.") from erro

    for numero, palavras in enumerate(paginas, start=1):
        for campos in _linhas_da_pagina(palavras, numero):
            if totais is not None:
                raise ErroExtrato(f"Página {numero}: há lançamentos depois do total.")
            if normalizar(campos["DATA"]) == "TOTAL":
                totais = campos
                continue
            data = campos["DATA"] or data  # a data só aparece no primeiro lançamento do dia
            descricao, *detalhe = campos["HISTORICO"] or [""]
            try:
                linha, saldo = _montar(
                    data, descricao, campos["DOCTO."], campos["CREDITO (R$)"],
                    campos["DEBITO (R$)"], campos["SALDO (R$)"], " ".join(detalhe))
            except ValueError as erro:
                raise ErroExtrato(f"Página {numero}, linha não reconhecida: {erro}") from erro
            linhas.append(linha)
            saldos.append(saldo)

    if not linhas:
        raise ErroExtrato("O extrato não tem lançamentos.")
    if totais is None:
        raise ErroExtrato("O PDF não tem a linha de total. Pode faltar uma página.")
    _conferir_saldo(linhas, saldos)
    _conferir_totais(linhas, totais)
    return linhas


def _linhas_da_pagina(palavras: list[dict], numero: int) -> list[dict]:
    """Agrupa os textos da página. Cada saldo marca a altura de um lançamento."""
    titulos = {}
    for p in palavras:
        nome = normalizar(p["text"])
        if nome in COLUNAS and nome not in titulos:
            titulos[nome] = p
    if len(titulos) != len(COLUNAS):
        raise ErroExtrato(f"Página {numero}: cabeçalho não encontrado. É o PDF do extrato?")
    # Acima do cabeçalho vêm nome, agência e conta, que não são guardados.
    corpo = [p for p in palavras if p["top"] > titulos["DATA"]["bottom"]]

    def coluna(p: dict) -> str:
        # Textos alinham à esquerda; valores, à direita.
        if p["x0"] < (titulos["DOCTO."]["x0"] + titulos["DOCTO."]["x1"]) / 2:
            return min(COLUNAS[:3], key=lambda c: abs(titulos[c]["x0"] - p["x0"]))
        return min(COLUNAS[3:], key=lambda c: abs(titulos[c]["x1"] - p["x1"]))

    marcas = [p["top"] for p in corpo if coluna(p) == COLUNAS[5]]
    if corpo and not marcas:
        raise ErroExtrato(f"Página {numero}: nenhum saldo encontrado.")
    linhas = [dict.fromkeys(COLUNAS, "") | {"HISTORICO": []} for _ in marcas]
    for p in sorted(corpo, key=lambda p: p["top"]):
        nome = coluna(p)
        i = min(range(len(marcas)), key=lambda i: abs(marcas[i] - p["top"]))
        if nome == "HISTORICO":
            linhas[i][nome].append(p["text"].strip())
        elif linhas[i][nome] or abs(marcas[i] - p["top"]) > 2:
            raise ErroExtrato(f"Página {numero}: texto fora do lugar na coluna {nome}.")
        else:
            linhas[i][nome] = p["text"].strip()
    return linhas


def _conferir_totais(linhas: list[Linha], totais: dict) -> None:
    try:
        esperado = (centavos(totais["CREDITO (R$)"]), abs(centavos(totais["DEBITO (R$)"])))
    except ValueError as erro:
        raise ErroExtrato(f"Linha de total não reconhecida: {erro}") from erro
    lido = (sum(x.valor for x in linhas if x.valor > 0), -sum(x.valor for x in linhas if x.valor < 0))
    if lido != esperado:
        raise ErroExtrato("A soma dos lançamentos não bate com o total do extrato.")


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
    """Grava os lançamentos novos em uma transação. Reimportar não cria nada.

    O detalhe fica fora do hash: um PDF completa o que já veio de um CSV, sem duplicar.
    """
    linhas = com_hash(ler(conteudo))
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
            "arquivo_origem, documento, detalhe) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(h, x.data, x.data[:7], x.descricao, x.valor, nome_arquivo, x.documento or None,
              x.detalhe or None) for h, x in novas],
        )
        completados = sum(
            con.execute(
                "UPDATE lancamentos SET detalhe = ? "
                "WHERE hash = ? AND detalhe IS NULL AND documento IS ?",
                (x.detalhe, h, x.documento or None),
            ).rowcount
            for h, x in linhas if x.detalhe and h in existentes
        )
    return Resultado(len(novas), len(linhas) - len(novas), completados)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Importa um extrato em PDF ou CSV.")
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
    print(f"{resultado.novos} lançamentos novos; {resultado.repetidos} já existiam, "
          f"{resultado.completados} deles completados com o detalhe.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
