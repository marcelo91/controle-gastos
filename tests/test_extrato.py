from contextlib import closing
from pathlib import Path

import pytest
from pdf_ficticio import gerar_pdf

from gastos.db import MIGRACOES, conectar, migrar, versao
from gastos.extrato import ErroExtrato, centavos, importar, ler_csv, ler_pdf, main, normalizar

ARQUIVO = Path(__file__).parent / "fixtures" / "extrato_ficticio.csv"
CSV = ARQUIVO.read_bytes()


def total(con):
    return con.execute("SELECT count(*) FROM lancamentos").fetchone()[0]


def test_le_valores_com_sinal_e_ignora_agendados():
    linhas = ler_csv(CSV)
    assert [x.valor for x in linhas] == [100000, -5000, -5000, -120000, 30000]
    assert (linhas[0].data, linhas[0].descricao, linhas[0].documento) == (
        "2030-10-31", "CRÉDITO FICTICIO", "1")


def test_aceita_codificacao_do_windows():
    assert ler_csv(CSV.decode("utf-8").encode("cp1252")) == ler_csv(CSV)


@pytest.mark.parametrize("antes, depois, mensagem", [
    ("Histórico", "Outra", "Cabeçalho"),
    ("01/11/2030;COMPRA A;3; ;50,00;950,00\n", "", "saldo não fecha em 2030-11-02"),
    ("1.200,00;", "1.200,01;", "saldo não fecha"),
    ("02/11/2030", "32/11/2030", "Linha 6"),
    ("1.200,00;", "1200.00;", "Linha 6"),
    ("4; ;1.200,00", "4;1,00;1.200,00", "Linha 6"),
    ("02/11/2030;COMPRA B", "TEXTO NOVO;COMPRA B", "Linha 6"),
])
def test_recusa_extrato_com_problema(con, antes, depois, mensagem):
    texto = CSV.decode("utf-8")
    assert antes in texto
    with pytest.raises(ErroExtrato, match=mensagem):
        importar(con, texto.replace(antes, depois, 1).encode(), "x.csv")
    assert total(con) == 0


def test_importa_mantendo_iguais_e_usa_o_mes_da_data(con):
    resultado = importar(con, CSV, "x.csv")
    assert (resultado.novos, resultado.repetidos) == (5, 0)
    meses = con.execute(
        "SELECT mes_referencia, count(*) FROM lancamentos GROUP BY 1 ORDER BY 1").fetchall()
    assert [tuple(m) for m in meses] == [("2030-10", 1), ("2030-11", 4)]
    assert con.execute(
        "SELECT count(*) FROM lancamentos WHERE descricao = 'COMPRA A'").fetchone()[0] == 2


def test_reimportar_nao_cria_nada(con):
    importar(con, CSV, "x.csv")
    resultado = importar(con, CSV, "outro-nome.csv")
    assert (resultado.novos, resultado.repetidos) == (0, 5)
    assert total(con) == 5


def test_extrato_mais_completo_cria_so_o_que_falta(con):
    texto = CSV.decode("utf-8")
    parcial = texto.replace("03/11/2030;CRÉDITO  FICTICIO;5;300,00; ;50,00\n", "")
    importar(con, parcial.encode(), "parcial.csv")
    assert importar(con, CSV, "x.csv").novos == 1


def test_mes_fechado_nao_recebe_lancamento_novo(con):
    con.execute("INSERT INTO meses VALUES ('2030-11', 'fechado', '2030-12-01')")
    with pytest.raises(ErroExtrato, match="2030-11"):
        importar(con, CSV, "x.csv")
    assert total(con) == 0


def test_migracao_2_preserva_lancamentos(tmp_path):
    with closing(conectar(tmp_path / "x.db")) as con:
        migrar(con, MIGRACOES[:1])
        con.execute(
            "INSERT INTO lancamentos (hash, data, mes_referencia, descricao, valor, "
            "arquivo_origem) VALUES ('h', '2030-01-01', '2030-01', 'D', -1, 'a')")
        migrar(con)
        assert versao(con) == len(MIGRACOES)
        assert tuple(con.execute("SELECT descricao, documento FROM lancamentos").fetchone()) == (
            "D", None)
    assert len(list((tmp_path / "backups").iterdir())) == 1


def test_comando(tmp_path, capsys):
    banco = ["--banco", str(tmp_path / "x.db")]
    assert main([str(ARQUIVO), *banco]) == 0
    assert "5 lançamentos novos" in capsys.readouterr().out
    assert main([str(tmp_path / "nao-existe.csv"), *banco]) == 1


@pytest.mark.parametrize("texto, valor", [("0,01", 1), ("1.234.567,89", 123456789), ("-5,00", -500)])
def test_centavos(texto, valor):
    assert centavos(texto) == valor


def test_normalizar():
    assert normalizar("  Pagto  Cobrança é ") == "PAGTO COBRANCA E"


# Os mesmos lançamentos do CSV: data, histórico, detalhe, documento, crédito, débito, saldo.
PAGINA_1 = [
    ("31/10/2030", "CRÉDITO FICTICIO", "REM: PESSOA A 31/10", "0000001", "1.000,00", "", "1.050,00"),
    ("01/11/2030", "COMPRA A", "LOJA UM", "0000002", "", "50,00", "1.000,00"),
    ("", "COMPRA A", "LOJA DOIS", "0000003", "", "50,00", "950,00"),
]
PAGINA_2 = [
    ("02/11/2030", "COMPRA B", "", "0000004", "", "1.200,00", "250,00"),
    ("03/11/2030", "CRÉDITO FICTICIO", "REM: PESSOA B 03/11", "0000005", "300,00", "", "50,00"),
]
TOTAL = [("Total", "", "", "", "1.300,00", "1.300,00", "50,00")]


def test_pdf_tem_os_mesmos_lancamentos_do_csv_e_o_detalhe():
    linhas = ler_pdf(gerar_pdf([PAGINA_1, PAGINA_2 + TOTAL]))
    campos = lambda x: (x.data, x.descricao, x.documento, x.valor)
    assert [campos(x) for x in linhas] == [campos(x) for x in ler_csv(CSV)]
    assert [x.detalhe for x in linhas] == [
        "REM: PESSOA A 31/10", "LOJA UM", "LOJA DOIS", "", "REM: PESSOA B 03/11"]


def test_pdf_completa_o_que_veio_do_csv_sem_duplicar(con):
    pdf = gerar_pdf([PAGINA_1, PAGINA_2 + TOTAL])
    importar(con, CSV, "x.csv")
    r = importar(con, pdf, "x.pdf")
    assert (r.novos, r.repetidos, r.completados) == (0, 5, 4)
    assert importar(con, pdf, "x.pdf").completados == 0
    assert importar(con, CSV, "x.csv").completados == 0
    detalhes = con.execute("SELECT documento, detalhe FROM lancamentos ORDER BY id").fetchall()
    assert [tuple(d) for d in detalhes][1:4] == [("2", "LOJA UM"), ("3", "LOJA DOIS"), ("4", None)]


def test_pdf_importado_direto(con):
    assert importar(con, gerar_pdf([PAGINA_1, PAGINA_2 + TOTAL]), "x.pdf").novos == 5


def trocar(linha, posicao, texto):
    return (*linha[:posicao], texto, *linha[posicao + 1:])


@pytest.mark.parametrize("paginas, mensagem", [
    ([PAGINA_1, PAGINA_2], "total"),
    ([PAGINA_2 + TOTAL], "total do extrato"),
    ([PAGINA_1[:2], PAGINA_2 + TOTAL], "saldo não fecha"),
    ([PAGINA_1 + TOTAL, PAGINA_2], "depois do total"),
    ([PAGINA_1, [trocar(PAGINA_2[0], 1, ""), PAGINA_2[1], *TOTAL]], "sem histórico"),
    ([PAGINA_1, [trocar(PAGINA_2[0], 4, "1,00"), PAGINA_2[1], *TOTAL]], "só um deles"),
    ([PAGINA_1, [trocar(PAGINA_2[0], 0, "Aviso"), PAGINA_2[1], *TOTAL]], "Página 2"),
    ([TOTAL], "não tem lançamentos"),
])
def test_recusa_pdf_com_problema(con, paginas, mensagem):
    with pytest.raises(ErroExtrato, match=mensagem):
        importar(con, gerar_pdf(paginas), "x.pdf")
    assert total(con) == 0


def test_recusa_pdf_que_nao_e_extrato():
    with pytest.raises(ErroExtrato, match="cabeçalho"):
        ler_pdf(gerar_pdf([PAGINA_1], cabecalho=False))
    with pytest.raises(ErroExtrato, match="abrir"):
        ler_pdf(b"%PDF-1.4 quebrado")


def test_importar_ja_classifica(con_carregado):
    con_carregado.execute("UPDATE regras SET palavra = 'LOJA DOIS' WHERE id = 1")
    importar(con_carregado, gerar_pdf([PAGINA_1, PAGINA_2 + TOTAL]), "x.pdf")
    linhas = con_carregado.execute(
        "SELECT documento FROM lancamentos WHERE classificado_por = 'regra'").fetchall()
    assert [x["documento"] for x in linhas] == ["3"]
