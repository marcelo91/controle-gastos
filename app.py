"""Tela do controle de gastos. Só apresentação: as regras ficam em src/gastos."""

import os
from contextlib import closing
from datetime import date

import streamlit as st

from gastos.assinaturas import ErroAssinatura, alterar, cancelar, incluir, ler_valor
from gastos.carga import reais
from gastos.db import CAMINHO_BANCO, conectar, migrar
from gastos.extrato import ErroExtrato, importar
from gastos.mes import (
    ajustar_conta,
    compromissos,
    conferir_fechamento,
    definir_previsto,
    fechar_mes,
    lista_de_meses,
    mover_lancamento,
    painel,
    pendencias_anteriores,
    reabrir_mes,
    somar_meses,
)
from gastos.regras import ErroRegra, corrigir, criar_regra

IGNORAR = "Ignorar"
STATUS = {
    "Atrasada": "🔴 Atrasada",
    "Parcial": "🟡 Parcial",
    "Pendente": "⚪ Pendente",
    "Paga": "🟢 Paga",
    "Sem cobrança": "➖ Sem cobrança",
}
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
         "setembro", "outubro", "novembro", "dezembro"]


def nome_mes(mes: str) -> str:
    return f"{MESES[int(mes[5:]) - 1]}/{mes[:4]}"


def contar(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def valor(titulo: str):
    return st.column_config.TextColumn(titulo, alignment="right")


def avisar(texto: str) -> None:
    """Guarda o aviso para depois do recarregamento da tela."""
    st.session_state.aviso = texto
    st.session_state.versao = st.session_state.get("versao", 0) + 1
    st.rerun()


def meses_sem_painel(con) -> list[str]:
    return [m[0] for m in con.execute(
        "SELECT DISTINCT mes_referencia FROM lancamentos "
        "WHERE mes_referencia NOT IN (SELECT mes FROM meses) ORDER BY 1")]


def barra_lateral(con) -> str:
    meses = con.execute("SELECT mes, status FROM meses ORDER BY mes DESC").fetchall()
    situacao = {m["mes"]: m["status"] for m in meses}
    with st.sidebar:
        mes = st.selectbox(
            "Mês", list(situacao), format_func=lambda m: f"{nome_mes(m)} ({situacao[m]})")
        with st.form("importar", clear_on_submit=True):
            arquivo = st.file_uploader("Extrato do banco", type=["pdf", "csv"])
            enviar = st.form_submit_button("Importar extrato", type="primary")
        if enviar and arquivo is None:
            st.warning("Escolha um arquivo primeiro.")
        elif enviar:
            try:
                r = importar(con, arquivo.getvalue(), arquivo.name)
            except ErroExtrato as erro:
                st.error(f"Nada foi importado. {erro}")
            else:
                avisar(f"{r.novos} lançamentos novos; {r.repetidos} já existiam.")
        if fora := meses_sem_painel(con):
            st.caption("Há lançamentos de meses sem painel: "
                       + ", ".join(map(nome_mes, fora)) + ". Veja na aba Lançamentos.")
    return mes


def fechamento(con, mes: str, aberto: bool) -> None:
    with st.sidebar:
        if not aberto:
            st.caption("Mês fechado: os valores não mudam mais.")
            if st.button("Reabrir mês"):
                reabrir_mes(con, mes)
                avisar(f"{nome_mes(mes).capitalize()} reaberto.")
            return
        with st.expander("Fechar mês"):
            c = conferir_fechamento(con, mes, date.today())
            avisos = []
            if c.extrato_incompleto:
                ate = f"vai até {c.ultimo_lancamento:%d/%m}" if c.ultimo_lancamento else "está vazio"
                avisos.append(f"O extrato {ate}. Depois de fechar, não dá para importar o resto.")
            if c.a_classificar:
                avisos.append(
                    f"{contar(c.a_classificar, 'lançamento', 'lançamentos')} a classificar.")
            if c.pendentes:
                avisos.append(
                    f"{contar(len(c.pendentes), 'conta em aberto', 'contas em aberto')}, somando "
                    f"{reais(sum(i.falta for i in c.pendentes))}: "
                    + ", ".join(i.nome for i in c.pendentes)
                    + ". A cobrança aparece no mês seguinte.")
            for aviso in avisos:
                st.warning(aviso)
            ciente = not avisos or st.checkbox("Fechar mesmo assim", key=f"ciente-{mes}")
            if st.button("Fechar mês", disabled=not ciente):
                try:
                    seguinte = fechar_mes(con, mes, date.today())
                except ValueError as erro:
                    st.error(str(erro))
                else:
                    avisar(f"{nome_mes(mes).capitalize()} fechado. "
                           f"{nome_mes(seguinte).capitalize()} está aberto.")


def indicadores(p) -> None:
    linhas = [
        [("Entrou", p.entrou, "Tudo o que entrou na conta no mês."),
         ("Saiu", p.saiu, "Tudo o que saiu da conta no mês."),
         ("Sobrou", p.sobrou, "Entrou menos saiu, só com o que passou pelo banco.")],
        [("Falta pagar", p.falta_pagar, "O que resta das contas não quitadas."),
         ("Gastos extras", p.gastos_extras,
          "O que passou do planejado no dia a dia, mais as saídas sem classificação."),
         ("Sobra prevista", p.sobra_prevista,
          "Entradas previstas menos contas e gastos planejados.")],
    ]
    for linha in linhas:
        for coluna, (titulo, centavos, ajuda) in zip(st.columns(3), linha):
            coluna.metric(titulo, reais(centavos), help=ajuda, border=True)


def aba_contas(con, p, aberto: bool) -> None:
    ordem = list(STATUS)
    contas = sorted(p.do_tipo("conta"), key=lambda i: (ordem.index(i.status), i.dia_vencimento or 99))
    if dividas := pendencias_anteriores(con, p.mes, date.today()):
        st.warning(f"De meses anteriores, ainda faltam {reais(sum(dividas.values()))}: "
                   + ", ".join(f"{nome} ({reais(v)})" for nome, v in dividas.items())
                   + ". Não está somado em Falta pagar.")
    st.caption("Edite e salve. **Previsto:** o total do mês, incluindo o que já foi pago; apague para "
               "voltar ao normal. **Pago por fora:** o que não aparece no extrato deste mês.")
    tabela = st.data_editor(
        [{"id": i.conta_id, "Conta": i.nome, "Status": STATUS[i.status],
          "Previsto": i.previsto / 100, "No extrato": reais(i.extrato),
          "Falta": reais(i.falta), "Vence dia": i.dia_vencimento,
          "Pago por fora": i.pago_manual / 100} for i in contas],
        column_config={
            "id": None,
            "Previsto": st.column_config.NumberColumn(min_value=0.0, step=0.01, format="localized"),
            "No extrato": valor("No extrato"), "Falta": valor("Falta"),
            "Vence dia": st.column_config.NumberColumn(min_value=1, max_value=31, step=1),
            "Pago por fora": st.column_config.NumberColumn(min_value=0.0, step=0.01, format="localized"),
        },
        disabled=True if not aberto else
        ["id", "Conta", "Status", "No extrato", "Falta"],
        hide_index=True, width="stretch", height="content",
        key=f"contas-{p.mes}-{st.session_state.get('versao', 0)}")
    if st.button("Salvar contas", disabled=not aberto):
        mudou = 0
        for antes, linha in zip(contas, tabela):
            dia = int(linha["Vence dia"]) if linha["Vence dia"] else None
            manual = round((linha["Pago por fora"] or 0) * 100)
            previsto = None if linha["Previsto"] is None else round(linha["Previsto"] * 100)
            ajuste = (dia, manual) != (antes.dia_vencimento, antes.pago_manual)
            # Vazio desfaz o valor informado; se não havia nenhum, nada muda.
            novo_previsto = (antes.previsto_informado if previsto is None
                             else previsto != antes.previsto)
            if ajuste:
                ajustar_conta(con, p.mes, antes.conta_id, dia, manual)
            if novo_previsto:
                definir_previsto(con, p.mes, antes.conta_id, previsto)
            mudou += ajuste or novo_previsto
        avisar(contar(mudou, "conta atualizada.", "contas atualizadas.") if mudou else "Nada mudou.")


def aba_resumo(itens, colunas) -> None:
    st.dataframe(
        [{"Conta": i.nome} | {titulo: reais(calcular(i)) for titulo, calcular in colunas.items()}
         for i in itens],
        column_config={titulo: valor(titulo) for titulo in colunas},
        hide_index=True, width="stretch", height="content")


def aba_assinaturas(con, mes: str) -> None:
    todos = compromissos(con, mes)

    def onde(c) -> str:
        if c.no_debito:
            return "Débito"
        if c.debito_a_partir_de:
            return f"Cartão (débito em {nome_mes(c.debito_a_partir_de)})"
        return "Cartão"

    def tabela(titulo: str, itens: list, extras) -> None:
        cobrados = [c for c in itens if c.comeca <= mes]
        st.subheader(titulo)
        if not itens:
            st.caption("Nenhuma neste mês.")
            return
        cartao = sum(c.valor for c in cobrados if not c.no_debito)
        debito = sum(c.valor for c in cobrados if c.no_debito)
        st.caption(f"{reais(cartao + debito)} em {nome_mes(mes)}: {reais(cartao)} no cartão "
                   f"e {reais(debito)} no débito.")
        st.dataframe(
            [{"Item": c.item, "Por mês": reais(c.valor), "Onde": onde(c)} | extras(c)
             for c in itens],
            column_config={"Por mês": valor("Por mês")},
            hide_index=True, width="stretch", height="content")

    def comeco(c) -> dict:
        if c.cancelada_a_partir_de:
            return {"Situação": f"Cancelada a partir de {nome_mes(c.cancelada_a_partir_de)}"}
        return {"Situação": "Ativa" if c.comeca <= mes else f"Começa em {nome_mes(c.comeca)}"}

    tabela("Assinaturas", [c for c in todos if c.restantes is None], comeco)
    tabela("Parcelas com data para acabar", [c for c in todos if c.restantes is not None],
           lambda c: comeco(c) | {"Faltam": f"{c.restantes}x", "Termina": nome_mes(c.termina),
                                  "Total que falta": reais(c.restantes * c.valor)})
    st.caption("As mudanças valem para todos os meses abertos. Mês fechado não muda.")
    with st.expander("Incluir"):
        formulario_assinatura(con, mes, None)
    with st.expander("Alterar ou cancelar"):
        parcelas = {p["id"]: p for p in con.execute("SELECT * FROM parcelas ORDER BY item, id")}
        if not parcelas:
            st.caption("Nada cadastrado ainda.")
            return
        escolhida = parcelas[st.selectbox(
            "Qual?", list(parcelas), key=f"escolha-{st.session_state.get('versao', 0)}",
            format_func=lambda i: parcelas[i]["item"]
            + (" (cancelada)" if parcelas[i]["cancelada_a_partir_de"] else ""))]
        formulario_assinatura(con, mes, escolhida)
        st.divider()
        cancelamento(con, mes, escolhida)


def formulario_assinatura(con, mes: str, atual) -> None:
    """Inclui quando `atual` é nulo; senão, altera."""
    chave = f"{atual['id'] if atual else 'nova'}-{st.session_state.get('versao', 0)}"
    inicio = atual["primeira_cobranca"] if atual else mes
    debito = atual["debito_a_partir_de"] if atual else None
    conhecidos = [m for m in (inicio, debito, mes) if m]
    meses = lista_de_meses(somar_meses(min(conhecidos), -12), somar_meses(max(conhecidos), 24))
    with st.form(f"form-{chave}", border=False):
        a, b = st.columns(2)
        item = a.text_input("Nome", atual["item"] if atual else "", key=f"item-{chave}")
        texto = b.text_input("Valor por mês (R$)", key=f"valor-{chave}", placeholder="25,90",
                             value=reais(atual["valor"])[3:] if atual else "")
        primeira = a.selectbox("Primeira cobrança", meses, meses.index(inicio),
                               format_func=nome_mes, key=f"inicio-{chave}")
        total = b.number_input(
            "Número de parcelas (0 = assinatura, sem data para acabar)", min_value=0, step=1,
            value=(atual["total_parcelas"] or 0) if atual else 0, key=f"total-{chave}")
        opcoes = [None, *meses]
        no_debito = a.selectbox(
            "No débito a partir de", opcoes, opcoes.index(debito), key=f"debito-{chave}",
            format_func=lambda m: nome_mes(m) if m else "Fica no cartão")
        if st.form_submit_button("Salvar alterações" if atual else "Incluir assinatura"):
            try:
                campos = (item, ler_valor(texto), primeira, int(total) or None, no_debito)
                if atual:
                    alterar(con, atual["id"], *campos)
                else:
                    incluir(con, *campos)
            except ErroAssinatura as erro:
                st.error(str(erro))
            else:
                avisar(f"{item.strip()}: {'alterações salvas' if atual else 'incluída'}.")


def cancelamento(con, mes: str, atual) -> None:
    if fim := atual["cancelada_a_partir_de"]:
        st.caption(f"Cancelada a partir de {nome_mes(fim)}.")
        if st.button("Reativar"):
            cancelar(con, atual["id"], None)
            avisar(f"{atual['item']}: reativada.")
        return
    quando = st.selectbox(
        "Sem cobrança a partir de", lista_de_meses(mes, somar_meses(mes, 24)),
        format_func=nome_mes, key=f"cancelar-{atual['id']}-{st.session_state.get('versao', 0)}")
    if st.button("Cancelar assinatura"):
        cancelar(con, atual["id"], quando)
        avisar(f"{atual['item']}: cancelada a partir de {nome_mes(quando)}.")


def aba_lancamentos(con, p, aberto: bool) -> None:
    oferecer_regras(con)
    mes = p.mes
    if fora := meses_sem_painel(con):
        mes = st.selectbox("Mostrar lançamentos de", [p.mes, *fora], format_func=nome_mes,
                           key=f"origem-{p.mes}")
        aberto = aberto or mes != p.mes
    pendentes = con.execute(
        "SELECT count(*) FROM lancamentos WHERE mes_referencia = ? "
        "AND conta_id IS NULL AND classificado_por IS NULL", (mes,)).fetchone()[0]
    so_pendentes = st.toggle(f"Só a classificar ({pendentes})", value=pendentes > 0,
                             key=f"pendentes-{mes}")
    nomes = {c["id"]: c["nome"] for c in con.execute("SELECT id, nome FROM contas ORDER BY nome")}
    ids = {nome: id_ for id_, nome in nomes.items()} | {IGNORAR: None}
    lancamentos = con.execute(
        "SELECT * FROM lancamentos WHERE mes_referencia = ? "
        "AND (NOT ? OR (conta_id IS NULL AND classificado_por IS NULL)) ORDER BY data, id",
        (mes, so_pendentes)).fetchall()
    if not lancamentos:
        st.info("Nenhum lançamento para mostrar.")
        return

    def conta_atual(x):
        return nomes.get(x["conta_id"], IGNORAR if x["classificado_por"] else None)

    fechados = {m["mes"] for m in con.execute("SELECT mes FROM meses WHERE status = 'fechado'")}
    destinos = {nome_mes(m): m
                for m in lista_de_meses(somar_meses(min(mes, p.mes), -2), somar_meses(p.mes, 1))
                if m == mes or m not in fechados}
    st.caption("**Conta:** corrige a classificação. **Mês:** muda o mês em que o lançamento conta, "
               "como a fatura paga no começo do mês seguinte. "
               "Clique na célula para selecionar e de novo para abrir a lista.")
    tabela = st.data_editor(
        [{"id": x["id"], "Data": f"{x['data'][8:]}/{x['data'][5:7]}", "Histórico": x["descricao"],
          "Detalhe": x["detalhe"] or "", "Valor": reais(x["valor"]), "Conta": conta_atual(x),
          "Mês": nome_mes(mes)}
         for x in lancamentos],
        column_config={
            "id": None, "Valor": valor("Valor"),
            "Conta": st.column_config.SelectboxColumn(options=[*nomes.values(), IGNORAR]),
            "Mês": st.column_config.SelectboxColumn(options=list(destinos), required=True),
        },
        disabled=True if not aberto else ["id", "Data", "Histórico", "Detalhe", "Valor"],
        hide_index=True, width="stretch",
        key=f"lancamentos-{mes}-{so_pendentes}-{st.session_state.get('versao', 0)}")
    if st.button("Salvar lançamentos", disabled=not aberto):
        sugestoes = st.session_state.setdefault("sugestoes", {})
        mudou = 0
        for antes, linha in zip(lancamentos, tabela):
            destino = destinos[linha["Mês"]]
            if linha["Conta"] and linha["Conta"] != conta_atual(antes):
                palavra = corrigir(con, antes["id"], ids[linha["Conta"]])
                sinal = "entrada" if antes["valor"] > 0 else "saida"
                sugestoes[(palavra, sinal)] = linha["Conta"]
            elif destino == mes:
                continue
            if destino != mes:
                mover_lancamento(con, antes["id"], destino)
            mudou += 1
        avisar(contar(mudou, "lançamento atualizado.", "lançamentos atualizados.") if mudou else "Nada mudou.")


def oferecer_regras(con) -> None:
    """Depois de uma correção, oferece criar a regra para os próximos lançamentos."""
    sugestoes = st.session_state.get("sugestoes", {})
    if not sugestoes:
        return
    st.subheader("Repetir nas próximas vezes?")
    st.caption("A regra vale para todo lançamento que contiver o texto. Encurte se precisar.")
    for (palavra, sinal), conta in list(sugestoes.items()):
        texto, criar, dispensar = st.columns([4, 2, 1], vertical_alignment="bottom")
        chave = f"{sinal}-{palavra}"
        novo = texto.text_input(f"{'Entrada' if sinal == 'entrada' else 'Saída'} → {conta}",
                                palavra, key=f"texto-{chave}")
        if criar.button("Criar regra", key=f"criar-{chave}"):
            linha = con.execute("SELECT id FROM contas WHERE nome = ?", (conta,)).fetchone()
            try:
                criar_regra(con, novo, sinal, linha["id"] if linha else None)
            except ErroRegra as erro:
                st.error(str(erro))
            else:
                del sugestoes[(palavra, sinal)]
                avisar(f"Regra criada: {novo} → {conta}.")
        if dispensar.button("Não", key=f"dispensar-{chave}"):
            del sugestoes[(palavra, sinal)]
            st.rerun()


def main() -> None:
    st.set_page_config(page_title="Controle de gastos", page_icon="💰", layout="wide")
    with closing(conectar(os.environ.get("GASTOS_BANCO", CAMINHO_BANCO))) as con:
        migrar(con)
        if con.execute("SELECT 1 FROM meses").fetchone() is None:
            st.info("O banco está vazio. Rode a carga inicial: `.venv/bin/python -m gastos.carga`")
            return
        mes = barra_lateral(con)
        aberto = con.execute(
            "SELECT status FROM meses WHERE mes = ?", (mes,)).fetchone()["status"] == "aberto"
        fechamento(con, mes, aberto)
        p = painel(con, mes, date.today())
        st.title(nome_mes(mes).capitalize())
        # Lugar fixo para os avisos: se mudassem a posição das abas, a tela voltaria à primeira.
        lugar_aviso = st.container()
        if aviso := st.session_state.pop("aviso", None):
            lugar_aviso.success(aviso)
        indicadores(p)
        lugar_pendencia = st.container()
        if p.a_classificar:
            lugar_pendencia.warning(f"{contar(p.a_classificar, 'lançamento', 'lançamentos')} a classificar, com {reais(p.saida_sem_conta)} "
                       "de saídas. Veja a aba Lançamentos.")
        contas, dia_a_dia, entradas, assinaturas, lancamentos = st.tabs(
            ["Contas", "Dia a dia", "Entradas", "Assinaturas", "Lançamentos"])
        with contas:
            aba_contas(con, p, aberto)
        with dia_a_dia:
            aba_resumo(p.do_tipo("dia_a_dia"), {
                "Planejado": lambda i: i.previsto, "Gasto": lambda i: i.pago,
                "Passou": lambda i: i.excedente})
        with entradas:
            aba_resumo(p.do_tipo("entrada"), {
                "Previsto": lambda i: i.previsto, "Recebido": lambda i: i.pago})
        with assinaturas:
            aba_assinaturas(con, mes)
        with lancamentos:
            aba_lancamentos(con, p, aberto)


main()
