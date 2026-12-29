"""Abre a tela de verdade, sem navegador, sobre um banco fictício."""

import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import FICTICIOS
from streamlit.testing.v1 import AppTest, local_script_runner
from test_regras import lancar, situacao

from gastos.carga import carregar
from gastos.db import conectar, migrar

APP = str(Path(__file__).parents[1] / "app.py")


@pytest.fixture(autouse=True)
def relogio_estavel(monkeypatch):
    """O AppTest conta o limite pelo relógio do sistema, que no WSL pode saltar minutos."""
    monkeypatch.setattr(local_script_runner, "time",
                        SimpleNamespace(time=time.monotonic, sleep=time.sleep))


@pytest.fixture
def banco(tmp_path, monkeypatch):
    caminho = tmp_path / "tela.db"
    monkeypatch.setenv("GASTOS_BANCO", str(caminho))
    with closing(conectar(caminho)) as con:
        migrar(con)
        yield con


def abrir():
    tela = AppTest.from_file(APP, default_timeout=30).run()
    assert not tela.exception
    return tela


def test_banco_vazio_orienta_a_carga(banco):
    assert "carga inicial" in abrir().info[0].value


def test_mostra_os_indicadores(banco):
    carregar(banco, FICTICIOS)
    lancar(banco, "X", 5000)
    lancar(banco, "X", -1234, detalhe="LOJA")
    tela = abrir()
    assert tela.title[0].value == "Novembro/2030"
    assert {m.label: m.value for m in tela.metric} == {
        "Entrou": "R$ 50,00", "Saiu": "R$ 12,34", "Sobrou": "R$ 37,66",
        "Falta pagar": "R$ 212,30", "Gastos extras": "R$ 12,34", "Sobra prevista": "R$ 737,70"}
    assert "2 lançamentos a classificar" in tela.warning[0].value


def test_cria_regra_a_partir_da_sugestao(banco):
    carregar(banco, FICTICIOS)
    id_ = lancar(banco, "X", -1234, detalhe="LOJA NOVA")
    tela = AppTest.from_file(APP, default_timeout=30)
    tela.session_state["sugestoes"] = {("LOJA NOVA", "saida"): "GASTO A"}
    tela.run()
    tela.button(key="criar-saida-LOJA NOVA").click().run()
    assert not tela.exception
    assert "Regra criada" in tela.success[0].value
    assert situacao(banco, id_) == ("GASTO A", "regra")


def test_mes_fechado_abre_sem_permitir_salvar(banco):
    carregar(banco, FICTICIOS)
    lancar(banco, "X", -1234)
    banco.execute("UPDATE meses SET status = 'fechado', fechado_em = '2030-12-01'")
    salvar = {b.label: b.disabled for b in abrir().button
              if b.label in ("Salvar contas", "Salvar lançamentos")}
    assert salvar == {"Salvar contas": True, "Salvar lançamentos": True}


def test_fecha_e_reabre_pela_tela(banco):
    carregar(banco, FICTICIOS)

    def botao(tela, texto):
        return next(b for b in tela.button if b.label == texto)

    tela = abrir()
    assert botao(tela, "Fechar mês").disabled  # há avisos e falta confirmar
    tela.checkbox(key="ciente-2030-11").check().run()
    botao(tela, "Fechar mês").click().run()
    assert not tela.exception
    assert "Dezembro/2030 está aberto" in tela.success[0].value
    assert tela.title[0].value == "Dezembro/2030"
    assert any("De meses anteriores" in w.value for w in tela.warning)

    por_rotulo(tela.selectbox, "Mês").select("2030-11").run()
    botao(tela, "Reabrir mês").click().run()
    assert not tela.exception
    assert banco.execute(
        "SELECT status FROM meses WHERE mes = '2030-11'").fetchone()["status"] == "aberto"


def test_aba_de_assinaturas(banco):
    carregar(banco, FICTICIOS)
    tela = abrir()
    assinaturas, parcelas = [d.value for d in tela.dataframe if "Item" in d.value]
    assert assinaturas.to_dict("records") == [
        {"Item": "ASSINATURA", "Por mês": "R$ 2,00", "Onde": "Cartão (débito em dezembro/2030)",
         "Situação": "Ativa"}]
    assert parcelas[["Item", "Faltam", "Termina", "Total que falta"]].values.tolist() == [
        ["PARCELADO", "3x", "janeiro/2031", "R$ 30,00"],
        ["DEBITO COM FIM", "2x", "dezembro/2030", "R$ 0,60"]]


def por_rotulo(elementos, texto):
    return next(e for e in elementos if e.label == texto)


def test_inclui_altera_cancela_e_reativa_pela_tela(banco):
    carregar(banco, FICTICIOS)
    tela = abrir()

    def parcela(item):
        return tuple(banco.execute(
            "SELECT valor, primeira_cobranca, total_parcelas, debito_a_partir_de, "
            "cancelada_a_partir_de FROM parcelas WHERE item = ?", (item,)).fetchone())

    def clicar(texto):
        por_rotulo(tela.button, texto).click().run()
        assert not tela.exception

    por_rotulo(tela.text_input, "Nome").input("AAA NOVA")
    por_rotulo(tela.text_input, "Valor por mês (R$)").input("texto")
    clicar("Incluir assinatura")
    assert "Valor não reconhecido" in tela.error[0].value
    por_rotulo(tela.text_input, "Valor por mês (R$)").input("25,90")
    por_rotulo(tela.selectbox, "No débito a partir de").select("2030-12")
    clicar("Incluir assinatura")
    assert "AAA NOVA: incluída." in tela.success[0].value
    assert parcela("AAA NOVA") == (2590, "2030-11", None, "2030-12", None)

    # Em ordem alfabética, a nova é a primeira da lista de alteração.
    [_, valor] = [t for t in tela.text_input if t.label == "Valor por mês (R$)"]
    assert valor.value == "25,90"
    valor.input("30")
    clicar("Salvar alterações")
    assert parcela("AAA NOVA") == (3000, "2030-11", None, "2030-12", None)

    por_rotulo(tela.selectbox, "Sem cobrança a partir de").select("2031-01")
    clicar("Cancelar assinatura")
    assert parcela("AAA NOVA")[4] == "2031-01"
    clicar("Reativar")
    assert parcela("AAA NOVA")[4] is None


def test_avisos_nao_mudam_a_posicao_das_abas(banco):
    """Se as abas mudassem de posição, o navegador as remontaria e voltaria à primeira."""
    carregar(banco, FICTICIOS)

    def posicao(tela):
        [indice] = [i for i, bloco in tela.main.children.items() if "tab" in {
            getattr(b, "type", "") for b in getattr(bloco, "children", {}).values()}]
        return indice

    sem_avisos = posicao(abrir())
    lancar(banco, "X", -1234)
    tela = AppTest.from_file(APP, default_timeout=30)
    tela.session_state["aviso"] = "Salvo."
    tela.run()
    assert (len(tela.success), len(tela.warning) > 0) == (1, True)
    assert posicao(tela) == sem_avisos
