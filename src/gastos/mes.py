"""Previsto, status das contas e painel do mês."""

import calendar
import re
import sqlite3
from dataclasses import dataclass
from datetime import date

from gastos.db import transacao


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
    """Indica se há cobrança no mês. Sem `total_parcelas`, só acaba se for cancelada."""
    if _cancelada(parcela, mes):
        return False
    decorridos = _indice(mes) - _indice(parcela["primeira_cobranca"])
    total = parcela["total_parcelas"]
    return decorridos >= 0 and (total is None or decorridos < total)


def _cancelada(parcela, mes: str) -> bool:
    fim = parcela["cancelada_a_partir_de"]
    return fim is not None and _indice(mes) >= _indice(fim)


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
        "SELECT c.tipo, c.calculado, coalesce(cm.previsto_manual, cm.previsto) AS previsto "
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


@dataclass(frozen=True)
class ItemMes:
    """Uma conta no mês, com valores sempre no sentido natural dela."""

    conta_id: int
    nome: str
    tipo: str
    categoria: str
    dia_vencimento: int | None
    previsto: int
    extrato: int  # o que passou pelo banco
    pago_manual: int  # informado na tela, por não estar no extrato do mês
    status: str
    previsto_informado: bool  # valor real do mês, no lugar do previsto normal

    @property
    def pago(self) -> int:
        return self.extrato + self.pago_manual

    @property
    def falta(self) -> int:
        """O que resta de uma conta não quitada, nunca o valor cheio se houve parte paga."""
        return 0 if self.status in ("Paga", "Sem cobrança") else self.previsto - self.pago

    @property
    def excedente(self) -> int:
        return max(0, self.pago - self.previsto)


@dataclass(frozen=True)
class PainelMes:
    mes: str
    itens: list[ItemMes]
    entrou: int
    saiu: int
    a_classificar: int  # quantidade
    saida_sem_conta: int  # valor
    sobra_prevista: int

    def do_tipo(self, tipo: str) -> list[ItemMes]:
        return [i for i in self.itens if i.tipo == tipo]

    @property
    def sobrou(self) -> int:
        """Só o que passou pelo banco; `pago_manual` não entra, para conferir com o extrato."""
        return self.entrou - self.saiu

    @property
    def falta_pagar(self) -> int:
        return sum(i.falta for i in self.do_tipo("conta"))

    @property
    def gastos_extras(self) -> int:
        return sum(i.excedente for i in self.do_tipo("dia_a_dia")) + self.saida_sem_conta


def status_conta(
    previsto: int, pago: int, varia: bool, dia_vencimento: int | None, mes: str, hoje: date
) -> str:
    if previsto == 0 and pago == 0:
        return "Sem cobrança"
    if pago >= previsto or (varia and pago > 0):
        return "Paga"
    _indice(mes)  # valida o formato
    ano, numero = map(int, mes.split("-"))
    ultimo = calendar.monthrange(ano, numero)[1]
    # Sem dia, ou com dia que o mês não tem, vale o fim do mês.
    if hoje > date(ano, numero, min(dia_vencimento or ultimo, ultimo)):
        return "Atrasada"
    return "Parcial" if pago > 0 else "Pendente"


def painel(con: sqlite3.Connection, mes: str, hoje: date) -> PainelMes:
    """Tudo o que a tela mostra de um mês já criado."""
    sobra_prevista = resumo_previsto(con, mes).sobra_prevista
    itens = []
    for c in con.execute(
        "SELECT c.*, coalesce(cm.previsto_manual, cm.previsto) AS previsto, "
        "cm.previsto_manual IS NOT NULL AS informado, coalesce(cm.pago_manual, 0) AS manual, "
        "cm.status AS status_final, "
        "cm.conta_id IS NOT NULL AS no_mes, coalesce(l.total, 0) AS total "
        "FROM contas c "
        "LEFT JOIN contas_mes cm ON cm.conta_id = c.id AND cm.mes = :mes "
        "LEFT JOIN (SELECT conta_id, sum(valor) AS total FROM lancamentos "
        "           WHERE mes_referencia = :mes GROUP BY conta_id) l ON l.conta_id = c.id "
        "WHERE cm.conta_id IS NOT NULL OR l.conta_id IS NOT NULL ORDER BY c.id",
        {"mes": mes},
    ).fetchall():
        previsto = c["previsto"]
        if previsto is None:
            calcular = CALCULOS.get(c["calculado"]) if c["no_mes"] else None
            previsto = calcular(con, mes) if calcular else 0
        extrato = c["total"] if c["tipo"] == "entrada" else -c["total"]
        itens.append(ItemMes(
            conta_id=c["id"], nome=c["nome"], tipo=c["tipo"], categoria=c["categoria"],
            dia_vencimento=c["dia_vencimento"], previsto=previsto, extrato=extrato,
            pago_manual=c["manual"],
            # Mês fechado mostra o status gravado, mesmo que a conta mude depois.
            status=c["status_final"] or status_conta(
                previsto, extrato + c["manual"], bool(c["valor_varia"]),
                c["dia_vencimento"], mes, hoje),
            previsto_informado=bool(c["informado"]),
        ))
    # Linha ignorada: sem conta, mas com classificado_por.
    totais = con.execute(
        "SELECT coalesce(sum(valor) FILTER (WHERE valor > 0), 0) AS entrou, "
        "coalesce(-sum(valor) FILTER (WHERE valor < 0), 0) AS saiu, "
        "count(*) FILTER (WHERE conta_id IS NULL) AS sem_conta, "
        "coalesce(-sum(valor) FILTER (WHERE conta_id IS NULL AND valor < 0), 0) AS saida_sem_conta "
        "FROM lancamentos WHERE mes_referencia = ? "
        "AND (conta_id IS NOT NULL OR classificado_por IS NULL)", (mes,)).fetchone()
    return PainelMes(mes, itens, totais["entrou"], totais["saiu"], totais["sem_conta"],
                     totais["saida_sem_conta"], sobra_prevista)


def ajustar_conta(
    con: sqlite3.Connection, mes: str, conta_id: int, dia_vencimento: int | None, pago_manual: int
) -> None:
    """Grava o dia de vencimento da conta e o que foi pago fora do extrato do mês."""
    with transacao(con):
        _exigir_status(con, mes, "aberto")
        con.execute("UPDATE contas SET dia_vencimento = ? WHERE id = ?", (dia_vencimento, conta_id))
        con.execute(
            "UPDATE contas_mes SET pago_manual = ? WHERE mes = ? AND conta_id = ?",
            (pago_manual or None, mes, conta_id))


def definir_previsto(
    con: sqlite3.Connection, mes: str, conta_id: int, valor: int | None
) -> None:
    """Informa o valor real da conta no mês; nulo volta ao previsto normal."""
    with transacao(con):
        _exigir_status(con, mes, "aberto")
        mudou = con.execute(
            "UPDATE contas_mes SET previsto_manual = ? WHERE mes = ? AND conta_id = ?",
            (valor, mes, conta_id)).rowcount
        if not mudou:
            raise ValueError(f"A conta {conta_id} não está no mês {mes}.")


def mover_lancamento(con: sqlite3.Connection, lancamento_id: int, mes: str) -> None:
    """Troca o mês em que o lançamento conta. A data do banco não muda.

    O mês de destino pode não ter painel, para tirar o que é de antes do início do controle.
    """
    _indice(mes)  # valida o formato
    with transacao(con):
        atual = con.execute(
            "SELECT mes_referencia FROM lancamentos WHERE id = ?", (lancamento_id,)).fetchone()
        if atual is None:
            raise ValueError(f"O lançamento {lancamento_id} não existe.")
        fechado = con.execute(
            "SELECT min(mes) FROM meses WHERE status = 'fechado' AND mes IN (?, ?)",
            (atual["mes_referencia"], mes)).fetchone()[0]
        if fechado:
            raise ValueError(f"O mês {fechado} está fechado. Reabra antes.")
        con.execute(
            "UPDATE lancamentos SET mes_referencia = ? WHERE id = ?", (mes, lancamento_id))


@dataclass(frozen=True)
class Conferencia:
    """O que avisar antes de fechar o mês."""

    pendentes: list[ItemMes]
    a_classificar: int
    ultimo_lancamento: date | None
    fim_do_mes: date

    @property
    def extrato_incompleto(self) -> bool:
        return self.ultimo_lancamento is None or self.ultimo_lancamento < self.fim_do_mes


def _mes_do_indice(indice: int) -> str:
    ano, numero = divmod(indice, 12)
    return f"{ano:04d}-{numero + 1:02d}"


def lista_de_meses(inicio: str, fim: str) -> list[str]:
    return [_mes_do_indice(i) for i in range(_indice(inicio), _indice(fim) + 1)]


def somar_meses(mes: str, quantidade: int) -> str:
    return _mes_do_indice(_indice(mes) + quantidade)


def mes_seguinte(mes: str) -> str:
    return somar_meses(mes, 1)


def conferir_fechamento(con: sqlite3.Connection, mes: str, hoje: date) -> Conferencia:
    p = painel(con, mes, hoje)
    ultimo = con.execute(
        "SELECT max(data) FROM lancamentos WHERE mes_referencia = ?", (mes,)).fetchone()[0]
    ano, numero = map(int, mes.split("-"))
    return Conferencia(
        pendentes=[i for i in p.do_tipo("conta") if i.falta > 0],
        a_classificar=p.a_classificar,
        ultimo_lancamento=date.fromisoformat(ultimo) if ultimo else None,
        fim_do_mes=date(ano, numero, calendar.monthrange(ano, numero)[1]),
    )


def fechar_mes(con: sqlite3.Connection, mes: str, hoje: date) -> str:
    """Congela valores e status, fecha o mês e abre o seguinte. Devolve o mês seguinte."""
    with transacao(con):
        _exigir_status(con, mes, "aberto")
        anterior = con.execute(
            "SELECT min(mes) FROM meses WHERE status = 'aberto' AND mes < ?", (mes,)).fetchone()[0]
        if anterior:
            raise ValueError(f"Feche antes o mês {anterior}, que ainda está aberto.")
        for i in painel(con, mes, hoje).itens:
            con.execute(
                "INSERT INTO contas_mes (mes, conta_id, previsto, pago, status) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT (mes, conta_id) DO UPDATE SET "
                "previsto = excluded.previsto, pago = excluded.pago, status = excluded.status",
                (mes, i.conta_id, i.previsto, i.pago, i.status))
        con.execute(
            "UPDATE meses SET status = 'fechado', fechado_em = ? WHERE mes = ?",
            (hoje.isoformat(), mes))
        seguinte = mes_seguinte(mes)
        # Já existe quando o mês foi reaberto e está sendo fechado de novo.
        if not con.execute("SELECT 1 FROM meses WHERE mes = ?", (seguinte,)).fetchone():
            criar_mes(con, seguinte)
    return seguinte


def reabrir_mes(con: sqlite3.Connection, mes: str) -> None:
    """Volta a calcular o mês. Lançamentos, ajustes e o mês seguinte ficam como estão."""
    with transacao(con):
        _exigir_status(con, mes, "fechado")
        con.execute("UPDATE meses SET status = 'aberto', fechado_em = NULL WHERE mes = ?", (mes,))
        con.execute("UPDATE contas_mes SET pago = NULL, status = NULL WHERE mes = ?", (mes,))
        con.execute(
            "UPDATE contas_mes SET previsto = NULL WHERE mes = ? "
            "AND conta_id IN (SELECT id FROM contas WHERE calculado IS NOT NULL)", (mes,))


def pendencias_anteriores(con: sqlite3.Connection, mes: str, hoje: date) -> dict[str, int]:
    """Quanto cada conta ainda deve de meses anteriores.

    O que for pago além do previsto em um mês abate primeiro a dívida que veio de trás.
    """
    dividas: dict[str, int] = {}
    meses = con.execute("SELECT mes FROM meses WHERE mes <= ? ORDER BY mes", (mes,)).fetchall()
    for (atual,) in meses:
        for i in painel(con, atual, hoje).do_tipo("conta"):
            divida = max(0, dividas.get(i.nome, 0) - i.excedente)
            dividas[i.nome] = divida + (i.falta if atual < mes else 0)
    return {nome: valor for nome, valor in dividas.items() if valor > 0}


def _exigir_status(con: sqlite3.Connection, mes: str, status: str) -> None:
    linha = con.execute("SELECT status FROM meses WHERE mes = ?", (mes,)).fetchone()
    if linha is None or linha["status"] != status:
        raise ValueError(f"O mês {mes} não está {status}.")


@dataclass(frozen=True)
class Compromisso:
    """Assinatura ou parcela, vista a partir de um mês."""

    item: str
    valor: int
    no_debito: bool
    debito_a_partir_de: str | None
    comeca: str
    restantes: int | None  # cobranças que faltam, contando a do mês; nulo = assinatura
    termina: str | None
    cancelada_a_partir_de: str | None


def compromissos(con: sqlite3.Connection, mes: str) -> list[Compromisso]:
    """Assinaturas e parcelas ainda não encerradas no mês, inclusive as que vão começar."""
    resultado = []
    for p in con.execute("SELECT * FROM parcelas ORDER BY valor DESC, item"):
        if _cancelada(p, mes):
            continue
        total, inicio = p["total_parcelas"], _indice(p["primeira_cobranca"])
        restantes = termina = None
        if total is not None:
            restantes = min(total, inicio + total - _indice(mes))
            if restantes <= 0:
                continue
            termina = _mes_do_indice(inicio + total - 1)
        resultado.append(Compromisso(
            # O que ainda não começou vale pela situação da primeira cobrança.
            p["item"], p["valor"], _no_debito(p, max(mes, p["primeira_cobranca"])),
            p["debito_a_partir_de"],
            p["primeira_cobranca"], restantes, termina, p["cancelada_a_partir_de"]))
    return resultado
