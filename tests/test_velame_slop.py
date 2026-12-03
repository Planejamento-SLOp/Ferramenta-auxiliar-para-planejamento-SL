"""Passar o trabalho para SLOP preenche o velame; a escolha manual posterior fica."""
import pandas as pd
import pytest

from equipes import CANOPY_SCALE, VELAME_SLOP, rows_turned_slop
from tests.app_de_teste import EQUIPES, PAINEL, aba, conferir, novo_app, sem_rede


def _linha(nome, trabalho=None, velame=None):
    return {"identificacao": nome, "trabalho_ql": trabalho, "velame": velame}


def _linhas(*itens):
    return dict(enumerate(itens))


def test_usa_a_opcao_que_ja_existe():
    assert VELAME_SLOP in CANOPY_SCALE and VELAME_SLOP == "OPERACIONAL VP 300"


@pytest.mark.parametrize("anterior", [None, "DIVE"])
def test_mudanca_para_slop_dispara(anterior):
    antes = _linhas(_linha("A", anterior, "MERLIN"))
    depois = _linhas(_linha("A", "SLOP", "MERLIN"))
    assert rows_turned_slop(antes, depois) == [0]


def test_linha_nova_ja_com_slop_dispara():
    assert rows_turned_slop({}, _linhas(_linha("A", "SLOP"))) == [0]


def test_linha_sem_nome_que_passa_a_slop_dispara():
    assert rows_turned_slop(_linhas(_linha(None)), _linhas(_linha(None, "SLOP"))) == [0]


def test_troca_manual_do_velame_nao_dispara():
    antes = _linhas(_linha("A", "SLOP", VELAME_SLOP))
    assert rows_turned_slop(antes, _linhas(_linha("A", "SLOP", "MERLIN"))) == []


def test_sair_de_slop_nao_dispara():
    antes = _linhas(_linha("A", "SLOP", VELAME_SLOP))
    assert rows_turned_slop(antes, _linhas(_linha("A", "DIVE", VELAME_SLOP))) == []


def test_so_o_saltador_que_mudou():
    antes = _linhas(_linha("A", "DIVE", "MERLIN"), _linha("B", "DIVE", "SCORPION"),
                    _linha("C", "SLOP", "MERLIN"))
    depois = _linhas(_linha("A", "DIVE", "MERLIN"), _linha("B", "SLOP", "SCORPION"),
                     _linha("C", "SLOP", "MERLIN"))
    assert rows_turned_slop(antes, depois) == [1]


def test_renomear_nao_dispara():
    antes = _linhas(_linha("A", "SLOP", "MERLIN"))
    assert rows_turned_slop(antes, _linhas(_linha("Novo nome", "SLOP", "MERLIN"))) == []


def test_excluir_linha_nao_dispara_em_quem_mudou_de_posicao():
    antes = _linhas(_linha("A", "DIVE", "MERLIN"), _linha("B", "SLOP", "MERLIN"))
    assert rows_turned_slop(antes, {0: _linha("B", "SLOP", "MERLIN")}) == []


def test_nomes_repetidos_nao_confundem_a_exclusao():
    antes = _linhas(_linha("A", "DIVE", "MERLIN"), _linha("A", "SLOP", "SCORPION"))
    assert rows_turned_slop(antes, {0: _linha("A", "SLOP", "SCORPION")}) == []


# ---- ligado a tabela do QL ----

def _tabela(*linhas):
    return pd.DataFrame(linhas, columns=["identificacao", "trabalho_ql", "velame"])


def test_tabela_preenche_recria_o_editor_e_respeita_a_troca_manual(monkeypatch):
    import estado
    from planning_ui import _velame_do_slop

    state, bases, reruns, edicao = {}, [], [], {}

    def editor(base, key, **kwargs):
        """Como o st.data_editor: as edicoes continuam enquanto a chave existir."""
        bases.append((base.copy(), key))
        state.setdefault(key, {})
        if "valor" in edicao:
            state[key]["valor"] = edicao.pop("valor")
        return state[key].get("valor", base).copy()

    monkeypatch.setattr(estado.st, "session_state", state)
    monkeypatch.setattr(estado.st, "data_editor", editor)
    class Rerun(Exception):
        """Como o st.rerun real, interrompe a execucao."""

    def rerun():
        reruns.append(True)
        raise Rerun

    monkeypatch.setattr(estado.st, "rerun", rerun)
    estado.iniciar()
    inicial = _tabela(["A", "DIVE", "MERLIN"], ["B", "DIVE", "SCORPION"])

    def desenhar(valor=None):
        if valor is not None:
            edicao["valor"] = valor
        try:
            return estado.tabela("t", inicial, ajustar=_velame_do_slop)
        except Rerun:
            return None

    desenhar()
    desenhar(_tabela(["A", "SLOP", "MERLIN"], ["B", "DIVE", "SCORPION"]))
    assert len(reruns) == 1
    assert estado.valor("t")["velame"].tolist() == [VELAME_SLOP, "SCORPION"]
    desenhar()  # rerun: editor recriado ja com o velame novo
    assert bases[-1][1] != bases[0][1] and bases[-1][0]["velame"].tolist() == [VELAME_SLOP, "SCORPION"]
    desenhar(_tabela(["A", "SLOP", "SCORPION"], ["B", "DIVE", "SCORPION"]))  # troca manual
    desenhar()
    desenhar()
    assert len(reruns) == 1
    assert estado.valor("t")["velame"].tolist() == ["SCORPION", "SCORPION"]


@pytest.fixture
def sem_internet(monkeypatch):
    sem_rede(monkeypatch)


def test_velame_slop_vale_nos_minimos_e_sobrevive_a_troca_de_aba(sem_internet):
    app = novo_app()
    tabela = pd.DataFrame([{
        "identificacao": "Um", "categoria": "B", "trabalho_ql": "SLOP", "velame": VELAME_SLOP,
        "peso_kg": 80.0, "tandem": False, "bloco": None, "passagem": None,
    }])
    app.session_state["plan"] = {"equipes_membros": (None, tabela)}
    aba(app, EQUIPES)
    conferir(app.text_input(key="equipes_max_passagem_text").set_value("10").run())
    aba(app, PAINEL)
    aba(app, EQUIPES)
    linha = app.session_state["equipes_resultado"][0]
    assert (linha["Velame"], linha["Mínimo aplicável (ft)"], linha["Sugerido (ft AGL)"]) == (
        VELAME_SLOP, 4000, 5500)


def test_linha_que_ja_chega_com_velame_escolhido_e_respeitada():
    assert rows_turned_slop({}, _linhas(_linha("A", "SLOP", "MERLIN"))) == []


def test_saltador_incompleto_fica_fora_sem_esconder_os_demais(sem_internet):
    app = novo_app()
    base = {"categoria": "B", "trabalho_ql": "DIVE", "velame": "MERLIN", "peso_kg": 80.0,
            "tandem": False, "bloco": None, "passagem": None}
    tabela = pd.DataFrame([{"identificacao": "Completo", **base},
                           {"identificacao": "Novo", **base, "peso_kg": None, "velame": None}])
    app.session_state["plan"] = {"equipes_membros": (None, tabela)}
    aba(app, EQUIPES)
    conferir(app.text_input(key="equipes_max_passagem_text").set_value("10").run())
    assert any("Complete categoria, trabalho, velame e peso para: Novo" in e.value for e in app.error)
    assert [l["Identificação"] for l in app.session_state["equipes_resultado"]] == ["Completo"]
    aba(app, PAINEL)
    from io import BytesIO

    from openpyxl import load_workbook

    sheet = load_workbook(BytesIO(app.session_state["exportacao_completa"]))["Divisão das Equipes"]
    textos = [str(c.value) for row in sheet.iter_rows() for c in row if c.value is not None]
    assert "Completo" in textos
    assert any("Fora da divisão por dados incompletos: Novo" in t for t in textos)
