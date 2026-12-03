"""Componentes Streamlit: rastreio das camadas e classificacao pelo MSL."""
import pandas as pd
import streamlit as st

from camadas import CANOPY, COMMAND, FREE_FALL, GROUND, MB_BY_ALTITUDE, justifications, phase_levels
from ventos import CLASSES, classify_profile

OVERRIDES_KEY = "classificacao_msl"
AUTO = "Automático"
STUDY_PHASES = (CANOPY, COMMAND, FREE_FALL)


def study_profile(frame, limits):
    """[(mb, altitude, direcao)] do fim do vento de solo ate o lancamento."""
    if frame is None or frame.empty:
        return []
    return [
        (int(row["Pressão mb"]), float(row["Altitude NOAA ft"]), float(row["Direção °"]))
        for _, row in frame.iterrows()
        if limits.phase_of(float(row["Altitude NOAA ft"])) in STUDY_PHASES
    ]


def phase_layers(frame, mbs):
    """[(mb, altitude, direcao, velocidade)] das camadas pedidas."""
    return [
        (int(row["Pressão mb"]), float(row["Altitude NOAA ft"]),
         float(row["Direção °"]), float(row["Velocidade kt"]))
        for _, row in frame[frame["Pressão mb"].isin(mbs)].iterrows()
    ]


def current_classification(profile):
    return classify_profile(profile, st.session_state.get(OVERRIDES_KEY, {}))


def reset_classification():
    st.session_state[OVERRIDES_KEY] = {}


def _store_choice(widget_key, mb):
    overrides = dict(st.session_state.get(OVERRIDES_KEY, {}))
    choice = st.session_state[widget_key]
    if choice == AUTO:
        overrides.pop(mb, None)
    else:
        overrides[mb] = choice
    st.session_state[OVERRIDES_KEY] = overrides


def render_classification(profile, prefix):
    """Mostra alertas e deixa o MSL confirmar ou desfazer cada camada."""
    result = current_classification(profile)
    flagged = [f"{mb} mb: {kind}" for mb, kind in result.classes.items() if kind != CLASSES[0]]
    st.markdown("#### Dog Leg e erro de previsão")
    if flagged:
        st.warning("Classificação em uso — confirme: " + " · ".join(flagged))
    for _, text in result.alerts:
        st.warning(text)
    if not flagged and not result.alerts:
        st.caption("Nenhum Dog Leg ou erro de previsão detectado no perfil.")
    st.caption(
        "Critério (confirmado em 2026-12-03): erro de previsão = uma camada que difere 90° ou mais da de baixo "
        "e da de cima; Dog Leg = mudança de 90° ou mais que se mantém em 2 ou mais camadas. "
        "A marca Dog Leg fica na primeira camada do trecho de cima."
    )
    with st.expander("Confirmar ou alterar a classificação de cada camada",
                     expanded=bool(flagged or result.alerts)):
        directions = {mb: (altitude, direction) for mb, altitude, direction in profile}
        columns = st.columns(3)
        ordered = sorted(profile, key=lambda item: item[1], reverse=True)
        for index, (mb, altitude, direction) in enumerate(ordered):
            key = f"{prefix}_classe_{mb}"
            st.session_state[key] = st.session_state.get(OVERRIDES_KEY, {}).get(mb, AUTO)
            columns[index % 3].selectbox(
                f"{mb} mb · {altitude:.0f} ft · {directions[mb][1]:03.0f}°",
                [AUTO, *CLASSES],
                key=key,
                format_func=lambda option, auto=result.automatic[mb]: (
                    f"{AUTO}: {auto}" if option == AUTO else option
                ),
                on_change=_store_choice,
                args=(key, mb),
            )
    return result


def render_layer_trace(limits, frame):
    """Niveis por fase, limites Y, metades M e a justificativa de cada limite."""
    levels = phase_levels(limits)
    rows = []
    present = set() if frame is None or frame.empty else set(frame["Pressão mb"].astype(int))
    missing = []
    for phase in (GROUND, CANOPY, COMMAND, FREE_FALL):
        items = levels.get(phase, [])
        if not items:
            continue
        rows.append({
            "Fase": phase,
            "Níveis (ft)": ", ".join(str(level) for level, _ in items),
            "Níveis (mb)": ", ".join(str(mb) for _, mb in items),
        })
        if phase != GROUND:
            missing += [MB_BY_ALTITUDE[level] for level, _ in items
                        if MB_BY_ALTITUDE[level] not in present]
    st.markdown("#### Delimitação das camadas")
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    st.caption(
        f"Altitude da área usada: {limits.area_ft:.0f} ft MSL. "
        "Cada nível representa a faixa dele até o nível de cima."
    )
    for line in justifications(limits):
        st.caption(line)
    if missing:
        st.error(
            "Windgram sem os níveis esperados no estudo: "
            + ", ".join(f"{mb} mb" for mb in missing)
        )


def legs_frame(phase, legs, distances=None):
    rows = []
    for index, leg in enumerate(legs):
        row = {
            "Fase": phase,
            "Trecho": index + 1,
            "Altitude (ft MSL)": f"{leg.bottom_ft:.0f}–{leg.top_ft:.0f}",
            "A (kft)": round(leg.a_kft, 3),
            "Camadas na média (mb)": ", ".join(str(mb) for mb in leg.used_mb),
            "Erro de previsão (mb)": ", ".join(str(mb) for mb in leg.excluded_mb) or "—",
            "+360° em (mb)": ", ".join(str(mb) for mb in leg.corrected_mb) or "—",
            "V (kt)": f"{leg.speed_kt:.3f}",
            "Direção (° V)": f"{leg.direction:03d}",
        }
        if distances is not None:
            row["D (m)"] = f"{distances[index]:.2f}"
        rows.append(row)
    return pd.DataFrame(rows)
