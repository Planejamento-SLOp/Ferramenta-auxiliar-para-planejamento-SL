from streamlit.elements.lib import policies
from streamlit.testing.v1 import AppTest


def _dkva_parachute_selector():
    # Roda dentro do AppTest: o fonte desta funcao vira o script, sem acentos.
    import pandas as pd
    import streamlit as st
    import planning_ui

    st.session_state.df_windgram = pd.DataFrame({"Fase": ["Velame aberto"]})
    original = planning_ui._layer_options
    planning_ui._layer_options = lambda *args: ([], [], None)  # para apos o seletor
    try:
        planning_ui.render_dkva(None, None, None, None)
    finally:
        planning_ui._layer_options = original


def test_dkva_parachute_defaults_to_vp300_without_streamlit_warning(monkeypatch):
    # O Streamlit mostra esse aviso uma vez por processo; zera para o teste ser fiel.
    monkeypatch.setattr(policies, "_shown_default_value_warning", False)

    app = AppTest.from_function(_dkva_parachute_selector, default_timeout=60).run()

    assert not app.exception
    assert app.selectbox(key="dkva_parachute").value == "VP 300"
    assert [w.value for w in app.warning if "dkva_parachute" in w.value] == []
