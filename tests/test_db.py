import sqlite3
from contextlib import closing

import pytest

from gastos.db import MIGRACOES, ErroMigracao, conectar, migrar, transacao, versao

TABELAS = {"contas", "parcelas", "meses", "contas_mes", "lancamentos", "regras"}


def tabelas(con):
    return {l["name"] for l in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_banco_novo_recebe_todas_as_tabelas(con):
    assert tabelas(con) == TABELAS
    assert versao(con) == len(MIGRACOES)


def test_migrar_de_novo_nao_muda_nem_copia(con, tmp_path):
    assert migrar(con) == len(MIGRACOES)
    assert not (tmp_path / "backups").exists()


def test_falha_no_meio_desfaz_a_migracao(tmp_path):
    with closing(conectar(tmp_path / "x.db")) as con:
        with pytest.raises(sqlite3.OperationalError):
            migrar(con, [["CREATE TABLE a (id INTEGER)", "COMANDO INVALIDO"]])
        assert tabelas(con) == set()
        assert versao(con) == 0


def test_copia_o_banco_antes_de_migrar(tmp_path):
    primeira = ["CREATE TABLE a (id INTEGER)", "INSERT INTO a VALUES (7)"]
    with closing(conectar(tmp_path / "x.db")) as con:
        migrar(con, [primeira])
        assert migrar(con, [primeira, ["DELETE FROM a"]]) == 2
        assert con.execute("SELECT count(*) FROM a").fetchone()[0] == 0
    [copia] = (tmp_path / "backups").glob("x-v1-*.db")
    with closing(conectar(copia)) as con:
        assert versao(con) == 1
        assert con.execute("SELECT id FROM a").fetchone()["id"] == 7


def test_recusa_banco_mais_novo_que_o_codigo(con):
    con.execute("PRAGMA user_version = 999")
    with pytest.raises(ErroMigracao, match="999"):
        migrar(con)


def test_transacao_desfaz_tudo_em_erro(con):
    with pytest.raises(RuntimeError):
        with transacao(con):
            con.execute("INSERT INTO meses (mes) VALUES ('2030-01')")
            raise RuntimeError
    assert con.execute("SELECT count(*) FROM meses").fetchone()[0] == 0


CONTA = "INSERT INTO contas (nome, tipo, categoria, valor_padrao, calculado, dia_vencimento) VALUES "
LANCAMENTO = (
    "INSERT INTO lancamentos (hash, data, mes_referencia, descricao, valor, conta_id, "
    "arquivo_origem) VALUES "
)
REGRA = "INSERT INTO regras (palavra, sinal, conta_id, ignorar, prioridade, origem) VALUES "


@pytest.mark.parametrize("comando", [
    CONTA + "('N', 'invalido', 'C', 1, NULL, NULL)",
    CONTA + "('N', 'conta', 'C', NULL, NULL, NULL)",
    CONTA + "('N', 'conta', 'C', 1, 'fatura_prevista', NULL)",
    CONTA + "('N', 'conta', 'C', 1, NULL, 32)",
    CONTA + "('CONTA A', 'conta', 'C', 1, NULL, NULL)",
    CONTA + "('N', 'conta', 'C', 1.5, NULL, NULL)",
    "INSERT INTO meses (mes) VALUES ('2030-13')",
    "INSERT INTO meses (mes) VALUES ('2030-1')",
    "INSERT INTO meses (mes, status) VALUES ('2030-01', 'fechado')",
    "INSERT INTO contas_mes (mes, conta_id) VALUES ('2030-01', 1)",
    LANCAMENTO + "('h', '2030-02-30', '2030-02', 'D', -1, NULL, 'a')",
    LANCAMENTO + "('h', '2030-02-01', '2030-02', 'D', -1, 999, 'a')",
    REGRA + "('P', 'saida', NULL, 0, 1, 'usuario')",
    REGRA + "('P', 'saida', 1, 1, 1, 'usuario')",
    REGRA + "('PALAVRA A', 'saida', 1, 0, 1, 'inicial')",
])
def test_banco_rejeita_dado_invalido(con_carregado, comando):
    with pytest.raises(sqlite3.IntegrityError):
        con_carregado.execute(comando)


def test_hash_do_lancamento_e_unico(con):
    comando = LANCAMENTO + "('h', '2030-02-01', '2030-02', 'D', -1, NULL, 'a')"
    con.execute(comando)
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(comando)


def test_regra_do_usuario_convive_com_a_inicial(con_carregado):
    con_carregado.execute(REGRA + "('PALAVRA A', 'saida', 1, 0, 1, 'usuario')")
