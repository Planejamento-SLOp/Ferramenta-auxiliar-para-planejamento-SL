"""Armazenamento central: nada se perde quando a aba deixa de ser desenhada."""
import pandas as pd
from streamlit.testing.v1 import AppTest


def _app():
    # Roda dentro do AppTest: o fonte desta funcao vira o script, sem acentos.
    import streamlit as st
    import estado

    estado.iniciar()
    aba = st.radio("aba", ["A", "B"], key="aba")
    estado.botao_limpar()
    if aba == "A":
        estado.campo(st.number_input, "numero", "a__numero", 10.0, step=1.0)
        estado.campo(st.number_input, "vazio", "a__vazio", None, step=1.0, value=None)
        estado.campo(st.text_input, "texto", "a__texto", "-")
        estado.campo(st.text_area, "area", "a__area", "")
        estado.campo(st.checkbox, "marca", "a__marca", False)
        estado.campo(st.selectbox, "lista", "a__lista", "y", opcoes=["x", "y", "z"])
        estado.campo(st.radio, "opcao", "a__opcao", "n", opcoes=["n", "c"])
        estado.campo(st.multiselect, "varios", "a__varios", [1, 2], opcoes=[1, 2, 3])
        origem = st.session_state.get("origem", 5.0)
        estado.campo(st.number_input, "derivado", "a__derivado", origem, depende_de=origem, step=1.0)
        estado.compartilhado(st.number_input, "altura", "a__altura", "altura", 100.0, step=1.0)
        st.session_state.setdefault("lat", 1.0)
        estado.espelho(st.number_input, "lat", "a__lat", "lat", step=1.0)
    else:
        estado.compartilhado(st.number_input, "altura B", "b__altura", "altura", 200.0, step=1.0)
        st.write(f"numero={estado.valor('a__numero', 10.0)}")


def _run():
    return AppTest.from_function(_app, default_timeout=60).run()


def _tab(app, name):
    app.radio(key="aba").set_value(name).run()
    assert not app.exception, app.exception


def _fill(app):
    app.number_input(key="a__numero").set_value(42.0).run()
    app.number_input(key="a__vazio").set_value(7.0).run()
    app.text_input(key="a__texto").set_value("ZL").run()
    app.text_area(key="a__area").set_value("700.mb 290@030").run()
    app.checkbox(key="a__marca").check().run()
    app.selectbox(key="a__lista").set_value("z").run()
    app.radio(key="a__opcao").set_value("c").run()
    app.multiselect(key="a__varios").set_value([3]).run()


def _values(app):
    return (
        app.number_input(key="a__numero").value,
        app.number_input(key="a__vazio").value,
        app.text_input(key="a__texto").value,
        app.text_area(key="a__area").value,
        app.checkbox(key="a__marca").value,
        app.selectbox(key="a__lista").value,
        app.radio(key="a__opcao").value,
        app.multiselect(key="a__varios").value,
    )


def test_todos_os_tipos_sobrevivem_a_troca_de_aba():
    app = _run()
    _fill(app)
    expected = (42.0, 7.0, "ZL", "700.mb 290@030", True, "z", "c", [3])
    assert _values(app) == expected
    for _ in range(3):
        _tab(app, "B")
        assert any(m.value == "numero=42.0" for m in app.markdown)
        _tab(app, "A")
    assert _values(app) == expected


def test_nao_tocado_mostra_o_padrao():
    app = _run()
    assert _values(app) == (10.0, None, "-", "", False, "y", "n", [1, 2])


def test_derivado_segue_a_origem_ate_o_msl_editar_e_volta_quando_ela_muda():
    app = _run()
    app.session_state["origem"] = 6.0
    app.run()
    assert app.number_input(key="a__derivado").value == 6.0
    app.number_input(key="a__derivado").set_value(9.0).run()
    _tab(app, "B")
    _tab(app, "A")
    assert app.number_input(key="a__derivado").value == 9.0
    app.session_state["origem"] = 8.0
    app.run()
    assert app.number_input(key="a__derivado").value == 8.0


def test_valor_compartilhado_entre_abas_com_padroes_proprios():
    app = _run()
    assert app.number_input(key="a__altura").value == 100.0
    _tab(app, "B")
    assert app.number_input(key="b__altura").value == 200.0
    app.number_input(key="b__altura").set_value(300.0).run()
    _tab(app, "A")
    assert app.number_input(key="a__altura").value == 300.0


def test_espelho_usa_a_chave_de_dominio():
    app = _run()
    app.number_input(key="a__lat").set_value(-22.0).run()
    assert app.session_state["lat"] == -22.0
    app.session_state["lat"] = 3.0
    app.run()
    assert app.number_input(key="a__lat").value == 3.0


def test_limpar_pede_confirmacao_e_volta_ao_padrao():
    app = _run()
    _fill(app)
    app.button(key="plano_limpar").click().run()
    assert app.number_input(key="a__numero").value == 42.0  # ainda sem confirmar
    app.button(key="plano_cancelar").click().run()
    assert app.number_input(key="a__numero").value == 42.0
    app.button(key="plano_limpar").click().run()
    app.button(key="plano_confirmar").click().run()
    assert not app.exception
    assert _values(app) == (10.0, None, "-", "", False, "y", "n", [1, 2])
    assert app.radio(key="aba").value == "A"


def test_nenhum_aviso_de_valor_padrao_em_conflito():
    app = _run()
    _fill(app)
    _tab(app, "B")
    _tab(app, "A")
    assert [w.value for w in app.warning] == []


def test_opcao_que_deixou_de_existir_volta_ao_padrao():
    import estado

    assert estado.saneado("w", "y", ["x", "y"]) == "y"
    assert estado.saneado([1, 9], [], [1, 2]) == [1]


def _fake_editor(returns):
    calls = []

    def editor(data, key, **kwargs):
        calls.append((data.copy(), key))
        return returns.pop(0)(data) if returns else data

    return editor, calls


def test_tabela_guarda_o_resultado_e_o_usa_como_base_ao_recriar(monkeypatch):
    import estado

    state = {}
    monkeypatch.setattr(estado.st, "session_state", state)
    empty = pd.DataFrame(columns=["nome"])
    one = pd.DataFrame({"nome": ["A1"]})
    editor, calls = _fake_editor([lambda data: one, lambda data: one])
    monkeypatch.setattr(estado.st, "data_editor", editor)

    estado.iniciar()
    estado.tabela("t", empty)
    state[calls[0][1]] = {}            # widget vivo
    estado.tabela("t", empty)
    assert calls[1][1] == calls[0][1]
    assert calls[1][0].empty           # base congelada enquanto o widget vive

    del state[calls[0][1]]             # troca de aba: o Streamlit apaga o widget
    estado.tabela("t", empty)
    assert calls[2][0]["nome"].tolist() == ["A1"]
    assert calls[2][1] != calls[0][1]  # chave nova: nao reaplica o delta antigo
    assert estado.valor("t", empty)["nome"].tolist() == ["A1"]


def test_tabela_recria_quando_a_origem_muda(monkeypatch):
    import estado

    state = {}
    monkeypatch.setattr(estado.st, "session_state", state)
    editor, calls = _fake_editor([])
    monkeypatch.setattr(estado.st, "data_editor", editor)

    estado.iniciar()
    estado.tabela("t", pd.DataFrame({"d": [1]}), depende_de=1)
    state[calls[0][1]] = {}
    estado.tabela("t", pd.DataFrame({"d": [2]}), depende_de=2)
    assert calls[1][0]["d"].tolist() == [2]
    assert calls[1][1] != calls[0][1]
