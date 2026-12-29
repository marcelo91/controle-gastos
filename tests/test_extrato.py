from contextlib import closing
from pathlib import Path

import pytest

from gastos.db import MIGRACOES, conectar, migrar, versao
from gastos.extrato import ErroExtrato, centavos, importar, ler_csv, main, normalizar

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
