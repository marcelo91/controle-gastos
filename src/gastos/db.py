"""Conexão, transações e migrações do banco SQLite."""

import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
CAMINHO_BANCO = RAIZ / "dados" / "gastos.db"


class ErroMigracao(Exception):
    """A migração não pode ser feita com segurança."""


def _check_mes(coluna: str) -> str:
    return (
        f"CHECK ({coluna} GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]' "
        f"AND substr({coluna}, 6, 2) BETWEEN '01' AND '12')"
    )


# Cada migração é uma lista de comandos. Nunca altere uma já aplicada: acrescente outra.
MIGRACOES: list[list[str]] = [
    [
        """
        CREATE TABLE contas (
            id             INTEGER PRIMARY KEY,
            nome           TEXT    NOT NULL UNIQUE,
            tipo           TEXT    NOT NULL CHECK (tipo IN ('conta', 'dia_a_dia', 'entrada')),
            categoria      TEXT    NOT NULL,
            dia_vencimento INTEGER CHECK (dia_vencimento BETWEEN 1 AND 31),
            valor_padrao   INTEGER CHECK (valor_padrao >= 0),
            valor_varia    INTEGER NOT NULL DEFAULT 0 CHECK (valor_varia IN (0, 1)),
            ativa          INTEGER NOT NULL DEFAULT 1 CHECK (ativa IN (0, 1)),
            calculado      TEXT    CHECK (calculado IN ('fatura_prevista', 'assinaturas_debito')),
            CHECK ((valor_padrao IS NULL) = (calculado IS NOT NULL)),
            CHECK (calculado IS NULL OR tipo = 'conta')
        ) STRICT
        """,
        f"""
        CREATE TABLE parcelas (
            id                 INTEGER PRIMARY KEY,
            item               TEXT    NOT NULL,
            valor              INTEGER NOT NULL CHECK (valor >= 0),
            primeira_cobranca  TEXT    NOT NULL {_check_mes('primeira_cobranca')},
            total_parcelas     INTEGER CHECK (total_parcelas > 0),
            debito_a_partir_de TEXT    {_check_mes('debito_a_partir_de')}
        ) STRICT
        """,
        f"""
        CREATE TABLE meses (
            mes        TEXT NOT NULL PRIMARY KEY {_check_mes('mes')},
            status     TEXT NOT NULL DEFAULT 'aberto' CHECK (status IN ('aberto', 'fechado')),
            fechado_em TEXT,
            CHECK ((status = 'fechado') = (fechado_em IS NOT NULL))
        ) STRICT
        """,
        """
        CREATE TABLE contas_mes (
            mes         TEXT    NOT NULL REFERENCES meses (mes),
            conta_id    INTEGER NOT NULL REFERENCES contas (id),
            previsto    INTEGER CHECK (previsto >= 0),
            pago_manual INTEGER CHECK (pago_manual >= 0),
            pago        INTEGER,
            status      TEXT CHECK (status IN
                ('Sem cobrança', 'Paga', 'Atrasada', 'Parcial', 'Pendente')),
            PRIMARY KEY (mes, conta_id)
        ) STRICT
        """,
        f"""
        CREATE TABLE lancamentos (
            id                INTEGER PRIMARY KEY,
            hash              TEXT    NOT NULL UNIQUE,
            data              TEXT    NOT NULL CHECK (date(data) IS NOT NULL AND date(data) = data),
            mes_referencia    TEXT    NOT NULL {_check_mes('mes_referencia')},
            descricao         TEXT    NOT NULL,
            valor             INTEGER NOT NULL,
            conta_id          INTEGER REFERENCES contas (id),
            classificado_por  TEXT    CHECK (classificado_por IN ('regra', 'manual')),
            arquivo_origem    TEXT    NOT NULL
        ) STRICT
        """,
        "CREATE INDEX ix_lancamentos_mes ON lancamentos (mes_referencia)",
        "CREATE INDEX ix_lancamentos_conta ON lancamentos (conta_id)",
        """
        CREATE TABLE regras (
            id         INTEGER PRIMARY KEY,
            palavra    TEXT    NOT NULL CHECK (palavra <> ''),
            sinal      TEXT    NOT NULL CHECK (sinal IN ('saida', 'entrada')),
            conta_id   INTEGER REFERENCES contas (id),
            ignorar    INTEGER NOT NULL DEFAULT 0 CHECK (ignorar IN (0, 1)),
            prioridade INTEGER NOT NULL,
            origem     TEXT    NOT NULL DEFAULT 'usuario' CHECK (origem IN ('inicial', 'usuario')),
            UNIQUE (palavra, sinal, origem),
            CHECK ((conta_id IS NULL) = (ignorar = 1))
        ) STRICT
        """,
    ],
    # 2: número do documento, para identificar lançamentos de descrição genérica.
    ["ALTER TABLE lancamentos ADD COLUMN documento TEXT"],
    # 3: estabelecimento ou favorecido, que só o PDF informa.
    ["ALTER TABLE lancamentos ADD COLUMN detalhe TEXT"],
    # 4: cancelamento sem apagar o histórico; do mês indicado em diante não há cobrança.
    [f"ALTER TABLE parcelas ADD COLUMN cancelada_a_partir_de TEXT "
     f"{_check_mes('cancelada_a_partir_de')}"],
    # 5: valor real do mês (fatura que chegou, por exemplo), que vale no lugar do previsto.
    ["ALTER TABLE contas_mes ADD COLUMN previsto_manual INTEGER CHECK (previsto_manual >= 0)"],
]


def conectar(caminho: Path | str = CAMINHO_BANCO) -> sqlite3.Connection:
    """Abre o banco em autocommit; para gravar em conjunto, use `transacao`."""
    Path(caminho).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(caminho, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


@contextmanager
def transacao(con: sqlite3.Connection):
    """Confirma tudo no fim do bloco ou desfaz tudo em caso de erro."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise


def versao(con: sqlite3.Connection) -> int:
    return con.execute("PRAGMA user_version").fetchone()[0]


def copiar_banco(con: sqlite3.Connection) -> Path:
    """Copia o banco para `backups/`, ao lado dele, e devolve o caminho da cópia."""
    banco = Path(con.execute("PRAGMA database_list").fetchone()["file"])
    momento = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    destino = banco.parent / "backups" / f"{banco.stem}-v{versao(con)}-{momento}.db"
    destino.parent.mkdir(exist_ok=True)
    with closing(sqlite3.connect(destino)) as copia:
        con.backup(copia)
    return destino


def migrar(con: sqlite3.Connection, migracoes: list[list[str]] | None = None) -> int:
    """Aplica as migrações pendentes e devolve a versão final do banco."""
    migracoes = MIGRACOES if migracoes is None else migracoes
    atual = versao(con)
    if atual > len(migracoes):
        raise ErroMigracao(
            f"O banco está na versão {atual}, mas o código só conhece até a {len(migracoes)}."
        )
    if 0 < atual < len(migracoes):
        copiar_banco(con)
    for numero, comandos in enumerate(migracoes[atual:], start=atual + 1):
        with transacao(con):
            for comando in comandos:
                con.execute(comando)
            con.execute(f"PRAGMA user_version = {numero}")
    return versao(con)
