import ast
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]


def _dkva_case():
    # Roda dentro do AppTest: o fonte desta funcao vira o script, sem acentos.
    import folium
    import pandas as pd
    import streamlit as st
    import planning_ui
    from calc_dkva import mean_wind

    winds = {
        "va": ([300, 299, 303, 311, 321], [11, 9, 9, 8, 7]),
        "ql": ([297, 289, 285, 285], [15, 13, 13, 13]),
    }

    def summary(_classified, selected):
        directions, speeds = winds[selected[0]]
        frame = pd.DataFrame(columns=["Press" + chr(227) + "o mb", "Altitude NOAA ft",
                                      "Dire" + chr(231) + chr(227) + "o " + chr(176), "Velocidade kt"])
        return mean_wind(directions, speeds), frame

    st.session_state.setdefault("df_windgram", pd.DataFrame(
        {"Fase": ["Velame aberto"], "Altitude NOAA ft": [0],
         "Dire" + chr(231) + chr(227) + "o " + chr(176): [300], "Velocidade kt": [11]}))
    st.session_state.setdefault("lat", -20.527058)
    st.session_state.setdefault("lon", -54.810283)
    st.session_state.setdefault("altura_saida_ft", 12000.0)
    st.session_state.setdefault("declinacao", -23.6)
    originals = planning_ui._layer_options, planning_ui._wind_summary
    planning_ui._layer_options = lambda *args: (["va"], ["ql"], None)
    planning_ui._wind_summary = summary
    try:
        planning_ui.render_dkva(
            lambda center, zoom=12: folium.Map(center, zoom_start=zoom),
            None, None, lambda directions, speeds: directions[0])
    finally:
        planning_ui._layer_options, planning_ui._wind_summary = originals


def _metrics():
    app = AppTest.from_function(_dkva_case, default_timeout=60).run()
    assert not app.exception
    return {metric.label: metric.value for metric in app.metric}


def test_wind_cards_show_only_magnetic_direction_and_intensity():
    metrics = _metrics()

    assert metrics["Vento resultante — velame aberto"] == "331° M · 8,8 kt"
    assert metrics["Vento resultante — queda livre"] == "313° M · 13,5 kt"
    assert not any(label.startswith("Vento médio") for label in metrics)


def test_quick_drop_zone_list_keeps_only_the_two_zones():
    tree = ast.parse((ROOT / "app.py").read_text(encoding="utf-8"))
    zone_lists = [
        ast.literal_eval(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.Dict)
        and any(getattr(key, "value", None) == "ZL AFONSOS" for key in node.keys)
    ]

    assert zone_lists == [{
        "Personalizado / Outro": None,
        "ZL AFONSOS": {"lat": -22.871642, "lon": -43.381392},
        "Base Avç SL-Resende": {"lat": -22.475264, "lon": -44.477178},
    }]


def test_max_dispersion_metrics_and_alert_in_dkva_tab():
    app = AppTest.from_function(_dkva_case, default_timeout=60).run()
    labels = ("Dispersão máxima admissível", "NB máximo (I atual)", "I máximo (NB atual)")

    def alerts():
        return [w.value for w in app.warning if "máxima admissível" in w.value]

    assert not app.exception
    assert alerts() == []  # NB 7: 1470 m cabe no VP 300

    app.number_input(key="nb_dkva").set_value(10).run()  # 2100 m
    metrics = {metric.label: metric.value for metric in app.metric}
    assert [metrics[label] for label in labels] == ["1839 m", "8", "2,5 s"]
    assert len(alerts()) == 1
    assert any("modelo de apoio — validar com o MSL" in c.value for c in app.caption)

    app.radio(key="tipo_lanc_dkva_radio").set_value("Boca do Cone").run()
    metrics = {metric.label: metric.value for metric in app.metric}
    assert [metrics[label] for label in labels] == ["2290 m", "10", "3,0 s"]
    assert alerts() == []
