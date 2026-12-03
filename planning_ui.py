from io import BytesIO
import math

import folium
import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

from calc_dkva import (
    AIRCRAFT,
    CANOPY_CATALOG,
    VA_HEADWIND_FACTOR,
    azimuth_and_distance,
    calculate_launch_geometry,
    coordinate_to_gms,
    destination,
    dispersion_distance,
    free_fall_distance,
    launch_entry_headings,
    launch_segment_specs,
    max_blocks,
    max_dispersion,
    max_interval,
    magnetic_to_true_azimuth,
    mean_wind,
    navigation_axis_magnetic,
    normalize_azimuth,
    opposite_azimuth,
    one_minute_out,
    round_heading_to_five,
    safety_margin,
    true_to_magnetic_azimuth,
    va_distance,
    va_sensitivity,
    vertical_speed_fps,
    vertical_speed_mps,
)
from camadas import CANOPY, FREE_FALL, delimit_layers
from camadas_ui import (
    legs_frame,
    phase_layers,
    render_classification,
    render_layer_trace,
    study_profile,
)
from daa import (
    altimeter_adjustment,
    cypres_adjustment,
    isa_pressure_hpa,
    round_qnh_to_even,
    round_vigil_military_ps_altitude,
    vigil_adjustment,
)
from equipes import (
    CANOPY_SCALE,
    CATEGORY_MINIMUMS,
    WORK_SCALE,
    check_launch_order,
    minimum_command_height,
    plan_passages,
    sort_team,
    validate_command_height_edits,
)
from kml_export import export_kmz, export_kmz_folders
from mission_dashboard import render_map_legend
from ventos import FORECAST_ERROR, phase_legs, vector_sum


SEGMENT_COLORS = {
    "velame": "#ff0000",
    "queda": "#ffffff",
    "arrasto": "#0000ff",
    "dispersao": "#ffff00",
    "margem": "#000000",
    "pouso": "#00ff00",
}

LAUNCH_TYPES = ["Nariz", "Cauda", "Boca do Cone"]


def _round_heading(value):
    return round_heading_to_five(value)


CANOPY_EDITOR_KEY = "canopy_catalog_editor"
CANOPY_DATA_KEY = "dkva_canopy_catalog_data"


def _initial_canopy_frame():
    rows = []
    for canopy in CANOPY_CATALOG:
        speed = canopy["speed_kt"]
        glide = canopy["glide"]
        rows.append({
            "Modelo": canopy["model"],
            "Uso na Divisão": canopy["team_label"],
            "Tamanho (ft²)": str(canopy["size_ft2"]),
            "V (kt)": "[A CONFIRMAR]" if speed is None else f"{speed:g}",
            "G": "[A CONFIRMAR]" if glide is None else f"{glide:g}",
            "Vv (ft/s)": "[A CONFIRMAR]",
            "Vv (m/s)": "[A CONFIRMAR]",
            "Razão de avanço": "[A CONFIRMAR]",
            "Fonte": canopy["source"],
            "Link da fonte": canopy["source_url"],
            "Consulta": canopy["consulted_on"],
        })
    return pd.DataFrame(rows)


def _catalog_number(value, model, label):
    if value is None or pd.isna(value):
        return None
    text = str(value).strip().replace(",", ".")
    if not text or text.upper() == "[A CONFIRMAR]":
        return None
    try:
        number = float(text)
    except ValueError as exc:
        raise ValueError(f"{model}: {label} deve ser numérico ou [A CONFIRMAR].") from exc
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{model}: {label} deve ser maior que zero.")
    return number


def _refresh_canopy_frame(frame):
    refreshed = frame.copy()
    errors = []
    values = {}
    for index, row in refreshed.iterrows():
        model = str(row["Modelo"])
        try:
            speed = _catalog_number(row["V (kt)"], model, "V (kt)")
            glide = _catalog_number(row["G"], model, "G")
        except ValueError as exc:
            errors.append(str(exc))
            speed = None
            glide = None
        if speed is None or glide is None:
            refreshed.at[index, "Vv (ft/s)"] = "[A CONFIRMAR]"
            refreshed.at[index, "Vv (m/s)"] = "[A CONFIRMAR]"
            refreshed.at[index, "Razão de avanço"] = "[A CONFIRMAR]"
        else:
            refreshed.at[index, "Vv (ft/s)"] = f"{vertical_speed_fps(speed, glide):.2f}"
            refreshed.at[index, "Vv (m/s)"] = f"{vertical_speed_mps(speed, glide):.2f}"
            refreshed.at[index, "Razão de avanço"] = f"{glide:.2f}"
        values[model] = {"speed_kt": speed, "glide": glide}
    return refreshed, values, errors


def _migrate_legacy_canopy_catalog(frame):
    migrated = frame.copy()
    for canopy in CANOPY_CATALOG:
        rows = migrated.index[migrated["Modelo"].astype(str) == canopy["model"]]
        if not len(rows):
            continue

        index = rows[0]
        if (
            canopy["size_ft2"] != "[A CONFIRMAR]"
            and str(migrated.at[index, "Tamanho (ft²)"]).strip().upper()
            == "[A CONFIRMAR]"
        ):
            migrated.at[index, "Tamanho (ft²)"] = str(canopy["size_ft2"])
            migrated.at[index, "Fonte"] = canopy["source"]

        if canopy["model"] == "VP 300":
            old_source = str(migrated.at[index, "Fonte"])
            old_glide = str(migrated.at[index, "G"]).strip().replace(",", ".")
            if (
                old_glide == "3.5"
                and "G=3.2 substituído por G=3.5" in old_source
            ):
                migrated.at[index, "G"] = f"{canopy['glide']:g}"
                migrated.at[index, "Fonte"] = canopy["source"]
    return migrated


def _render_canopy_catalog_editor():
    st.markdown("#### Tabela técnica única de velames")
    st.caption(
        "Vv (ft/s) = V × 1,68781 / G; Vv (m/s) = Vv × 0,3048. "
        "Razão de avanço = G é uma premissa de distância horizontal sem vento por unidade de altura; "
        "não foi localizada definição CSL pública. Valores sem fonte permanecem [A CONFIRMAR]."
    )
    st.caption(
        "VP 300: V=23.69 kt e G=3.20 conforme a aba Parachutes da planilha; "
        "área de 372 ft² conforme a imagem 3."
    )
    existing = st.session_state.get(CANOPY_DATA_KEY)
    if not isinstance(existing, pd.DataFrame):
        existing, _, _ = _refresh_canopy_frame(_initial_canopy_frame())
    else:
        existing = _migrate_legacy_canopy_catalog(existing)
    st.session_state[CANOPY_DATA_KEY] = existing

    edited = st.data_editor(
        existing,
        hide_index=True,
        use_container_width=True,
        num_rows="fixed",
        key=CANOPY_EDITOR_KEY,
        disabled=[
            "Modelo",
            "Uso na Divisão",
            "Vv (ft/s)",
            "Vv (m/s)",
            "Razão de avanço",
        ],
        column_config={
            "Modelo": st.column_config.TextColumn(),
            "Uso na Divisão": st.column_config.TextColumn(),
            "Tamanho (ft²)": st.column_config.TextColumn(),
            "V (kt)": st.column_config.TextColumn(),
            "G": st.column_config.TextColumn(),
            "Vv (ft/s)": st.column_config.TextColumn(),
            "Vv (m/s)": st.column_config.TextColumn(),
            "Razão de avanço": st.column_config.TextColumn(),
            "Fonte": st.column_config.TextColumn(),
            "Link da fonte": st.column_config.LinkColumn(
                display_text="Abrir fonte",
            ),
            "Consulta": st.column_config.TextColumn(),
        },
    )
    refreshed, values, errors = _refresh_canopy_frame(edited)
    st.session_state[CANOPY_DATA_KEY] = refreshed
    st.session_state.dkva_parachute_config = values
    if errors:
        st.error("Tabela de velames inválida: " + " ".join(errors))
    return values, bool(errors)


def _layer_options(wind_df, target_ft, command_ft, launch_ft):
    if wind_df is None or wind_df.empty:
        return [], [], pd.DataFrame()
    frame = wind_df.copy()
    limits = delimit_layers(target_ft, command_ft, launch_ft)
    phases = frame["Altitude NOAA ft"].map(lambda value: limits.phase_of(float(value)))
    frame["Camada DKVA"] = phases.map({CANOPY: "Velame", FREE_FALL: "Queda livre"}).fillna(
        "Fora da camada"
    )
    va, ql = (
        frame.loc[frame["Camada DKVA"] == name, "Pressão mb"].astype(int).tolist()
        for name in ("Velame", "Queda livre")
    )
    return va, ql, frame


def _wind_summary(frame, selected_mb):
    selected = frame[frame["Pressão mb"].isin(selected_mb)].copy()
    if selected.empty:
        return None, selected
    result = mean_wind(
        selected["Direção °"].astype(float).tolist(),
        selected["Velocidade kt"].astype(float).tolist(),
    )
    return result, selected


def _combine_legs(legs, distance_of):
    """Soma vetorial dos deslocamentos dos trechos (Manual do MSL, Dog Leg)."""
    distances = [distance_of(leg) for leg in legs]
    if len(legs) == 1:
        return distances[0], float(legs[0].direction), distances
    total, azimuth = vector_sum(
        [(distance, leg.direction) for distance, leg in zip(distances, legs)]
    )
    return total, float(int(azimuth + 0.5) % 360), distances


def _segment_defaults(launch_type, va_m, ql_m, va_dir, ql_dir, dispersion, drag, margin):
    return launch_segment_specs(
        launch_type,
        va_m,
        ql_m,
        va_dir,
        ql_dir,
        dispersion,
        drag,
        safety_m=margin,
    )


def _overrides_from_editor(editor_frame, specs):
    """Keep only values the MSL changed in the editor.

    Unchanged rows must follow the recalculated defaults; storing every row
    froze VA, QL, dispersion and drag at the first values shown, so a new
    NB/I, aircraft or wind was displayed in the metrics but not plotted.
    """
    defaults = {spec["id"]: spec for spec in specs}
    overrides = {}
    for _, row in editor_frame.iterrows():
        spec = defaults.get(row["segment_id"])
        if spec is None:
            continue
        changed = {}
        distance = float(row["distance_m"])
        azimuth = normalize_azimuth(float(row["azimuth_deg"]))
        if not math.isclose(distance, float(spec["distance_m"]), abs_tol=1e-6):
            changed["distance_m"] = distance
        if not math.isclose(azimuth, normalize_azimuth(spec["azimuth"]), abs_tol=1e-6):
            changed["azimuth"] = azimuth
        if changed:
            overrides[row["segment_id"]] = changed
    return overrides


def _migrate_legacy_segment_overrides(overrides, va_direction):
    migrated = dict(overrides)
    va_azimuth = normalize_azimuth(va_direction)
    opposite_va = opposite_azimuth(va_azimuth)
    # Previous defaults that pointed the segments the wrong way.
    old_defaults = {
        "Nariz": {"dispersion": va_azimuth},
        "Cauda": {"drag": opposite_va, "last_drag": opposite_va},
        "Boca do Cone": {
            "half_1": normalize_azimuth(va_azimuth + 90),
            "half_2": normalize_azimuth(va_azimuth + 270),
        },
    }
    new_defaults = {
        "Nariz": {"dispersion": opposite_va},
        "Cauda": {"drag": va_azimuth, "last_drag": va_azimuth},
        "Boca do Cone": {
            "half_1": normalize_azimuth(va_azimuth + 270),
            "half_2": normalize_azimuth(va_azimuth + 90),
        },
    }

    for launch_type, segment_defaults in old_defaults.items():
        old_segments = migrated.get(launch_type)
        if not isinstance(old_segments, dict):
            continue
        migrated_segments = dict(old_segments)
        for segment_id, old_azimuth in segment_defaults.items():
            saved = migrated_segments.get(segment_id)
            if not isinstance(saved, dict) or "azimuth" not in saved:
                continue
            if normalize_azimuth(float(saved["azimuth"])) == old_azimuth:
                updated = dict(saved)
                updated["azimuth"] = new_defaults[launch_type][segment_id]
                migrated_segments[segment_id] = updated
        migrated[launch_type] = migrated_segments
    return migrated


def _ps_description(point, direction_context):
    landing = direction_context["landing_direction_true"]
    landing_magnetic = direction_context["landing_direction_magnetic"]
    landing_text = (
        "Sem eixo de pouso calculado"
        if landing is None
        else f"{landing:.0f}° V / {landing_magnetic:03.0f}° M"
    )
    return "\n".join([
        f"Entrada da aeronave: {point['entry_heading_magnetic']:03.0f}° M / "
        f"{point['entry_heading_true']:03.0f}° V",
        f"Vento médio de velame: {direction_context['va_direction_true']:.0f}° V / "
        f"{direction_context['va_direction_magnetic']:03.0f}° M",
        f"Vento médio de queda livre: {direction_context['ql_direction_true']:.0f}° V / "
        f"{direction_context['ql_direction_magnetic']:03.0f}° M",
        f"Vento de superfície, de onde vem (V/M): {landing_text}",
        f"Proa de pouso contra o vento (V/M): {landing_text}",
        f"Eixo de navegação magnético: {direction_context['navigation_magnetic']:03.0f}°",
        f"Posição alvo→PS: {point['distance_to_target_m']:.0f} m, "
        f"{point['target_to_ps_true']:.0f}° V / {point['target_to_ps_magnetic']:03.0f}° M",
        f"Azimute PS→alvo magnético: {point['ps_to_target_magnetic']:03.0f}°",
        f"Coordenada PS (GMS): {point['ps_gms']}",
        f"Coordenada PS (GD): {point['ps_gd']}",
        f"Coordenada 1' fora (GMS): {point['one_minute_out_gms']}",
        f"Coordenada 1' fora (GD): {point['one_minute_out_gd']}",
    ])


def _placemarks_for_geometry(
    launch_type,
    lat,
    lon,
    segments,
    gdh,
    ps_records,
    direction_context,
    landing_direction=None,
    landing_speed=None,
):
    def named_time(name):
        return f"{name} {gdh}Z" if gdh.strip() else name

    placemarks = [{
        "type": "point",
        "name": "ALVO",
        "coordinates": (lat, lon),
    }]
    if landing_direction is not None:
        landing_end = destination(lat, lon, 500, landing_direction)
        placemarks.extend([
            {
                "type": "line",
                "name": "Eixo de Pouso (500m)",
                "style": "pouso",
                "coordinates": ((lat, lon), landing_end),
            },
            {
                "type": "point",
                "name": f"Provável direção de pouso — {landing_speed:.1f} kt",
                "coordinates": landing_end,
            },
        ])
    terminal_names = {
        "Nariz": {"drag": named_time("PS NARIZ")},
        "Cauda": {"drag": named_time("PS CAUDA")},
        "Boca do Cone": {
            "drag_1": named_time("PS BC 1"),
            "drag_2": named_time("PS BC 2"),
        },
    }
    for segment in segments:
        name = segment["name"]
        if segment["id"] == "va":
            name = named_time("VELAME ABERTO")
        placemarks.append({
            "type": "line",
            "name": name,
            "style": segment["style"],
            "coordinates": (segment["start_coord"], segment["end_coord"]),
        })
    for segment_id, name in terminal_names[launch_type].items():
        point = next(item for item in ps_records if item["segment_id"] == segment_id)
        placemarks.append({
            "type": "point",
            "name": name,
            "coordinates": point["coordinates"],
            "description": _ps_description(point, direction_context),
        })
        placemarks.append({
            "type": "point",
            "name": f"1' FORA — {launch_type} — {point['name']}",
            "coordinates": point["one_minute_out"],
            "description": (
                f"Distância PS–1' fora: {point['one_minute_out_distance_m']:.0f} m\n"
                f"GMS: {point['one_minute_out_gms']}\nGD: {point['one_minute_out_gd']}"
            ),
        })
        placemarks.append({
            "type": "line",
            "name": f"Reta 1' fora–PS — {point['name']}",
            "style": "minuto_fora",
            "coordinates": (point["one_minute_out"], point["coordinates"]),
        })
    if launch_type == "Nariz":
        terminal = next(segment for segment in segments if segment["id"] == "limit")
        placemarks.append({
            "type": "point",
            "name": "Limite",
            "coordinates": terminal["end_coord"],
        })
    elif launch_type == "Cauda":
        terminal = next(segment for segment in segments if segment["id"] == "last_drag")
        placemarks.append({
            "type": "point",
            "name": "Limite LÇMTO CAUDA",
            "coordinates": terminal["end_coord"],
        })
    return placemarks


def _kmz_for_geometry(
    launch_type,
    lat,
    lon,
    segments,
    gdh,
    ps_records,
    direction_context,
    folder_name,
    landing_direction=None,
    landing_speed=None,
):
    placemarks = _placemarks_for_geometry(
        launch_type,
        lat,
        lon,
        segments,
        gdh,
        ps_records,
        direction_context,
        landing_direction,
        landing_speed,
    )
    return export_kmz(folder_name, placemarks)


def _launch_folder_name(launch_type, entry_headings):
    headings = entry_headings[launch_type]
    if launch_type == "Boca do Cone":
        return (
            f"Lançamento Boca do Cone — ENTRADAS {headings[0]:03.0f}° (PS 1) / "
            f"{headings[1]:03.0f}° (PS 2)"
        )
    return f"Lançamento {launch_type} — ENTRADA {headings[0]:03.0f}°"


def _ps_records_for_geometry(
    launch_type,
    segments,
    target,
    entry_headings,
    aircraft_speed_ms,
    declination,
):
    terminal_specs = {
        "Nariz": [("drag", "PS NARIZ")],
        "Cauda": [("drag", "PS CAUDA")],
        "Boca do Cone": [("drag_1", "PS BC 1"), ("drag_2", "PS BC 2")],
    }
    segment_by_id = {segment["id"]: segment for segment in segments}
    records = []
    for (segment_id, name), entry_magnetic in zip(
        terminal_specs[launch_type],
        entry_headings[launch_type],
    ):
        ps = segment_by_id[segment_id]["end_coord"]
        target_to_ps_true, distance_m = azimuth_and_distance(
            target[0],
            target[1],
            ps[0],
            ps[1],
        )
        ps_to_target_true, _ = azimuth_and_distance(
            ps[0],
            ps[1],
            target[0],
            target[1],
        )
        one_out = one_minute_out(
            ps[0],
            ps[1],
            aircraft_speed_ms,
            entry_magnetic,
            declination,
        )
        one_out_lat, one_out_lon = one_out["coordinate"]
        records.append({
            "segment_id": segment_id,
            "name": name,
            "coordinates": ps,
            "entry_heading_magnetic": entry_magnetic,
            "entry_heading_true": one_out["entry_heading_true"],
            "ps_to_target_true": ps_to_target_true,
            "ps_to_target_magnetic": true_to_magnetic_azimuth(
                ps_to_target_true,
                declination,
            ),
            "target_to_ps_true": target_to_ps_true,
            "target_to_ps_magnetic": true_to_magnetic_azimuth(
                target_to_ps_true,
                declination,
            ),
            "distance_to_target_m": distance_m,
            "one_minute_out": one_out["coordinate"],
            "one_minute_out_distance_m": one_out["distance_m"],
            "ps_gms": coordinate_to_gms(*ps),
            "ps_gd": f"{ps[0]:.7f}, {ps[1]:.7f}",
            "one_minute_out_gms": coordinate_to_gms(one_out_lat, one_out_lon),
            "one_minute_out_gd": f"{one_out_lat:.7f}, {one_out_lon:.7f}",
        })
    return records


def _magnetic_wind_text(magnetic_direction, speed_kt):
    speed = f"{speed_kt:.1f}".replace(".", ",")
    return f"{magnetic_direction:03.0f}° M · {speed} kt"


def _render_max_dispersion(launch_type, va_m, safety_m, dispersion_m, blocks,
                           interval_s, aircraft_speed_ms):
    dispersion_max = max_dispersion(launch_type, va_m, safety_m)
    blocks_max = max_blocks(dispersion_max, interval_s, aircraft_speed_ms)
    interval_max = max_interval(dispersion_max, blocks, aircraft_speed_ms)
    columns = st.columns(3)
    columns[0].metric("Dispersão máxima admissível", f"{math.floor(dispersion_max)} m")
    columns[1].metric("NB máximo (I atual)", "—" if blocks_max is None else str(blocks_max))
    columns[2].metric(
        "I máximo (NB atual)",
        "—" if interval_max is None else f"{interval_max:.1f}".replace(".", ",") + " s",
    )
    st.caption(
        f"Dispersão máxima — {launch_type}: modelo de apoio — validar com o MSL. "
        "Considera os segmentos calculados, sem as edições manuais."
    )
    if dispersion_m > dispersion_max:
        st.warning(
            f"Dispersão planejada ({dispersion_m:.0f} m) acima da máxima admissível "
            f"({math.floor(dispersion_max)} m): há saltadores que abririam a sotavento "
            "do alvo ou fora do alcance do velame."
        )


def _geometry_table(segments):
    rows = []
    for segment in segments:
        start_lat, start_lon = segment["start_coord"]
        end_lat, end_lon = segment["end_coord"]
        rows.append({
            "Segmento": segment["name"],
            "Azimute (°)": round(segment["azimuth"], 1),
            "Distância (m)": round(segment["distance_m"], 1),
            "Lat início": round(start_lat, 7),
            "Lon início": round(start_lon, 7),
            "Lat fim": round(end_lat, 7),
            "Lon fim": round(end_lon, 7),
        })
    return pd.DataFrame(rows)


def render_dkva(create_base_map, location_search, terrain_lookup, weighted_direction):
    st.subheader("SALTO SOBRE O ALVO (DKVA)")
    st.warning(
        "Ferramenta de apoio ao MSL. Confira os dados meteorológicos oficiais, "
        "a doutrina e cada segmento antes de qualquer decisão."
    )
    wind_df = st.session_state.get("df_windgram")
    if wind_df is None or wind_df.empty:
        st.info("Processe o Windgram na aba Planejamento / Windgram para habilitar o DKVA.")
        return

    st.markdown("#### Parâmetros de entrada")
    with st.expander("Tabela técnica única de velames — DKVA e Divisão das Equipes"):
        catalog_values, catalog_invalid = _render_canopy_catalog_editor()
    if catalog_invalid:
        return
    parachute_config = {
        model: data
        for model, data in catalog_values.items()
        if data["speed_kt"] is not None and data["glide"] is not None
    }
    if not parachute_config:
        st.error("Cadastre V e G para pelo menos um velame.")
        return
    st.session_state.dkva_parachute_config = parachute_config
    parachute_names = list(catalog_values)
    selected_parachute_index = (
        parachute_names.index("VP 300") if "VP 300" in parachute_names else 0
    )
    if st.session_state.get("dkva_parachute") not in parachute_names:
        st.session_state.dkva_parachute = parachute_names[selected_parachute_index]
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        target_ft = st.number_input(
            "Altitude da área de salto (ft MSL)",
            min_value=0.0,
            value=float(st.session_state.get("altitude_ft", 0.0)),
            step=50.0,
            key="dkva_alt_area",
        )
    with c2:
        default_command = float(st.session_state.get("altura_comandamento_ft", 5500.0))
        command_ft = st.number_input(
            "Altura de comandamento / abertura (ft AGL)",
            min_value=0.0,
            value=default_command,
            step=100.0,
            key="dkva_command_ft",
        )
    with c3:
        default_launch = float(st.session_state.get("altura_saida_ft", 10300.0))
        launch_ft = st.number_input(
            "Altura de lançamento (ft AGL)",
            min_value=0.0,
            value=default_launch,
            step=100.0,
            key="dkva_launch_ft",
        )
    with c4:
        parachute = st.selectbox(
            "Paraquedas",
            parachute_names,
            key="dkva_parachute",
        )

    st.session_state.altitude_ft = float(target_ft)
    st.session_state.altura_comandamento_ft = float(command_ft)
    st.session_state.altura_saida_ft = float(launch_ft)
    parachute_data = catalog_values[parachute]
    if parachute_data["speed_kt"] is None or parachute_data["glide"] is None:
        st.error(
            f"V ou G de {parachute} está [A CONFIRMAR]. "
            "Atualize a tabela técnica ou selecione um velame com valores disponíveis."
        )
        return
    c5, c6, c7, c8 = st.columns(4)
    with c5:
        va_speed = float(parachute_data["speed_kt"])
        st.metric("Velocidade do velame V (kt)", f"{va_speed:.2f}")
    with c6:
        glide = float(parachute_data["glide"])
        st.metric("Razão de planeio G", f"{glide:.2f}")
    with c7:
        st.metric("Vv (ft/s)", f"{vertical_speed_fps(va_speed, glide):.2f}")
    with c8:
        st.metric("Vv (m/s)", f"{vertical_speed_mps(va_speed, glide):.2f}")
    c9, c10 = st.columns(2)
    with c9:
        minimum_over_target = st.number_input(
            "Altura mínima sobre o alvo (ft)",
            min_value=0.0,
            value=1500.0,
            step=100.0,
            key="dkva_min_over_target",
        )
    with c10:
        st.number_input(
            "Fator de margem",
            min_value=0.0,
            max_value=1.5,
            value=VA_HEADWIND_FACTOR,
            step=0.05,
            key="dkva_margin_factor",
            disabled=True,
            help="0,75 aplica a margem de 25% indicada na planilha.",
        )

    va_layers, ql_layers, classified = _layer_options(
        wind_df, target_ft, command_ft, launch_ft
    )
    limits = delimit_layers(target_ft, command_ft, launch_ft)
    profile = []
    if isinstance(classified, pd.DataFrame) and not classified.empty:
        render_layer_trace(limits, classified)
        profile = study_profile(classified, limits)
    st.caption("Camadas DKVA: sem perda no comandamento.")
    if not va_layers:
        st.error("Não há níveis Windgram classificados na camada de velame para esses parâmetros.")
        return
    if not ql_layers:
        st.error("Não há níveis Windgram classificados na camada de queda livre para esses parâmetros.")
        return

    st.markdown("#### Seleção das camadas NOAA")
    # Se a delimitacao mudar, a selecao volta a incluir todas as camadas.
    for key, options in (("dkva_selected_va", va_layers), ("dkva_selected_ql", ql_layers)):
        if st.session_state.get(f"{key}_opcoes") != options:
            st.session_state[f"{key}_opcoes"] = list(options)
            st.session_state.pop(key, None)
    l1, l2 = st.columns(2)
    with l1:
        selected_va = st.multiselect(
            "Camadas do velame (mb)",
            va_layers,
            default=va_layers,
            key="dkva_selected_va",
        )
    with l2:
        selected_ql = st.multiselect(
            "Camadas da queda livre (mb)",
            ql_layers,
            default=ql_layers,
            key="dkva_selected_ql",
        )
    classes = render_classification(profile, "dkva").classes if profile else {}
    excluded = [mb for mb, kind in classes.items() if kind == FORECAST_ERROR]
    va_summary, va_frame = _wind_summary(
        classified, [mb for mb in selected_va if mb not in excluded]
    )
    ql_summary, ql_frame = _wind_summary(
        classified, [mb for mb in selected_ql if mb not in excluded]
    )
    if va_summary is None or ql_summary is None:
        st.error("Selecione ao menos um nível válido para velame e queda livre.")
        return

    declination = float(
        st.session_state.get(
            "dkva_declination",
            st.session_state.get(
                "declinacao_usada",
                st.session_state.get("declinacao", 0.0),
            ),
        ) or 0.0
    )
    landing_data = wind_df[wind_df["Fase"] == "Velame aberto"].copy()
    landing_data = landing_data.sort_values("Altitude NOAA ft", ascending=True).head(2)
    landing_direction = None
    landing_speed = None
    if not landing_data.empty:
        landing_directions = landing_data["Direção °"].astype(float).tolist()
        landing_speeds = landing_data["Velocidade kt"].astype(float).tolist()
        landing_direction = weighted_direction(landing_directions, landing_speeds)
        landing_speed = sum(landing_speeds) / len(landing_speeds)

    for phase, summary, frame in (
        ("Velame", va_summary, va_frame),
        ("Queda livre", ql_summary, ql_frame),
    ):
        with st.expander(f"Camadas usadas — {phase}"):
            st.dataframe(
                frame[["Pressão mb", "Altitude NOAA ft", "Direção °", "Velocidade kt"]],
                hide_index=True,
                use_container_width=True,
            )
            magnetic_direction = true_to_magnetic_azimuth(
                summary["arithmetic_direction"],
                declination,
            )
            st.write(
                f"Vento médio: **{summary['speed_kt']:.3f} kt** · "
                f"Média aritmética: **{summary['raw_arithmetic_direction']}°** · "
                f"Direção usada verdadeira/magnética: "
                f"**{summary['arithmetic_direction']:.0f}° / {magnetic_direction:03.0f}°**"
            )
            if summary["corrected_indices"]:
                corrected = frame.iloc[summary["corrected_indices"]]["Pressão mb"]
                st.info(
                    "Ventos incompatíveis (1º e 4º quadrantes): somados 360° às camadas "
                    + ", ".join(f"{int(mb)} mb" for mb in corrected)
                    + " antes da média."
                )

    def va_leg_distance(leg):
        return va_distance(
            leg.top_ft - target_ft,
            leg.bottom_ft - target_ft,
            leg.speed_kt,
            va_speed,
            glide,
            VA_HEADWIND_FACTOR,
        )

    def ql_leg_distance(leg):
        return free_fall_distance(leg.speed_kt, leg.top_ft - target_ft, leg.bottom_ft - target_ft)

    trace = []
    resultants = {}
    try:
        va_headwind_m = va_distance(
            command_ft,
            minimum_over_target,
            va_summary["speed_kt"],
            va_speed,
            glide,
            VA_HEADWIND_FACTOR,
        )
        ql_m = free_fall_distance(
            ql_summary["speed_kt"],
            launch_ft,
            command_ft,
        )
        if profile:
            for name, layers, selected, bottom, top, distance_of in (
                ("Velame aberto", va_layers, selected_va,
                 target_ft + minimum_over_target, target_ft + command_ft, va_leg_distance),
                ("Queda livre", ql_layers, selected_ql,
                 target_ft + command_ft, target_ft + launch_ft, ql_leg_distance),
            ):
                legs = phase_legs(
                    phase_layers(classified, layers), bottom, top, classes, selected
                )
                total, azimuth, distances = _combine_legs(legs, distance_of)
                trace.append(legs_frame(name, legs, distances))
                if len(legs) > 1:
                    speed = sum(leg.speed_kt * leg.a_kft for leg in legs) / sum(
                        leg.a_kft for leg in legs
                    )
                    resultants[name] = (total, azimuth, speed, len(legs))
    except ValueError as exc:
        st.error(str(exc))
        return
    if "Velame aberto" in resultants:
        va_headwind_m, azimuth, speed, _ = resultants["Velame aberto"]
        va_headwind_m = round(va_headwind_m, 1)
        va_summary = {**va_summary, "arithmetic_direction": azimuth, "speed_kt": speed}
    if "Queda livre" in resultants:
        ql_m, azimuth, speed, _ = resultants["Queda livre"]
        ql_m = round(ql_m, 2)
        ql_summary = {**ql_summary, "arithmetic_direction": azimuth, "speed_kt": speed}
    if trace:
        st.markdown("#### Memória de cálculo por trecho")
        st.dataframe(pd.concat(trace), hide_index=True, use_container_width=True)
    for name, (total, azimuth, speed, count) in resultants.items():
        st.warning(
            f"Dog Leg em {name}: {count} trechos. Resultante vetorial {total:.1f} m / "
            f"{azimuth:03.0f}° V. O mapa, o KMZ, as proas e o arrasto usam a resultante "
            f"(velocidade exibida: média ponderada pela espessura, {speed:.1f} kt) [A CONFIRMAR]."
        )

    st.markdown("#### Aeronave e processo")
    p1, p2, p3, p4 = st.columns(4)
    aircraft_names = list(AIRCRAFT)
    with p1:
        aircraft = st.selectbox("Aeronave", aircraft_names, index=aircraft_names.index("C-105"), key="dkva_aircraft")
    with p2:
        aircraft_speed = st.number_input(
            "Velocidade de lançamento (m/s)",
            min_value=1.0,
            value=float(AIRCRAFT[aircraft]["speed_ms"]),
            step=1.0,
            key=f"dkva_air_speed_{aircraft}",
        )
    with p3:
        drag_m = st.number_input(
            "Arrasto da aeronave (m)",
            min_value=0.0,
            value=float(AIRCRAFT[aircraft]["drag_m"]),
            step=10.0,
            key=f"dkva_drag_{aircraft}",
        )
    with p4:
        blocks = st.number_input("NB — número de blocos", min_value=1, value=7, step=1, key="nb_dkva")
    p5, p6, p7, p8 = st.columns(4)
    with p5:
        interval = st.number_input("I — intervalo entre blocos (s)", min_value=0.0, value=3.0, step=0.5, key="ib_dkva")
    with p6:
        declination = st.number_input(
            "Declinação magnética WMM / manual (°)",
            value=declination,
            step=0.1,
            key="dkva_declination",
            help="Oeste negativo. A proa magnética é calculada como verdadeiro − declinação.",
        )
        st.caption(
            "Fonte: declinação geomag salva pelo app ou sobrescrita manualmente. "
            "O pacote instalado contém WMM-2015; a comparação com o NCEI não foi concluída "
            "(o endpoint exige chave). Nenhum modelo foi atualizado."
        )
    with p7:
        gdh = st.text_input("GDH da missão (Zulu, opcional)", key="dkva_gdh")
    with p8:
        launch_type = st.radio(
            "Tipo de lançamento",
            LAUNCH_TYPES,
            horizontal=False,
            key="tipo_lanc_dkva_radio",
        )
    st.session_state.ae_dkva = aircraft
    st.session_state.declinacao_usada = declination
    dispersion_full = dispersion_distance(blocks, interval, aircraft_speed)
    # HALO!I22 = VA_Nariz!B26 for every launch type (reference KMZ files use
    # the same VA line for Nariz, Cauda and Boca do Cone).
    va_m = va_headwind_m

    try:
        margin_rules_default = pd.DataFrame([
            {"Até (m)": 1000, "Margem (m)": 200},
            {"Até (m)": 2000, "Margem (m)": 400},
            {"Até (m)": 3000, "Margem (m)": 800},
            {"Até (m)": 4000, "Margem (m)": 1000},
        ])
        with st.expander("Tabela de margem de segurança Boca do Cone"):
            margin_rules = st.data_editor(
                margin_rules_default,
                hide_index=True,
                use_container_width=True,
                num_rows="fixed",
                key="dkva_margin_rules",
                disabled=True,
            )
        thresholds = margin_rules["Até (m)"].astype(float).tolist()
        if thresholds != sorted(thresholds) or len(set(thresholds)) != len(thresholds):
            st.error("Os limites da tabela de margem devem ser crescentes e sem duplicatas.")
            return
        if any(float(value) < 0 for value in margin_rules["Margem (m)"]):
            st.error("A margem de segurança não pode ser negativa.")
            return
        margin_m = safety_margin(va_headwind_m)
    except (ValueError, KeyError) as exc:
        st.error(f"Tabela de margem inválida: {exc}")
        return

    va_direction = float(va_summary["arithmetic_direction"])
    ql_direction = float(ql_summary["arithmetic_direction"])
    declination = float(declination)
    va_direction_magnetic = true_to_magnetic_azimuth(va_direction, declination)
    ql_direction_magnetic = true_to_magnetic_azimuth(ql_direction, declination)
    landing_direction_magnetic = (
        None
        if landing_direction is None
        else true_to_magnetic_azimuth(landing_direction, declination)
    )
    entry_headings = launch_entry_headings(va_direction, declination)
    heading_nose = entry_headings["Nariz"][0]
    heading_tail = entry_headings["Cauda"][0]
    heading_bc, reverse_heading_bc = entry_headings["Boca do Cone"]
    navigation_magnetic = navigation_axis_magnetic(va_direction, declination)
    st.markdown("#### Resultado e azimutes auxiliares")
    metrics = st.columns(4)
    metrics[0].metric("Velame aberto", f"{va_m} m")
    metrics[1].metric("Queda livre", f"{ql_m} m")
    metrics[2].metric("Dispersão total", f"{dispersion_full:.0f} m")
    metrics[3].metric("Arrasto", f"{drag_m:.0f} m")
    direction_columns = st.columns(4)
    direction_columns[0].container(key="dkva_wind_va").metric(
        "Vento resultante — velame aberto",
        _magnetic_wind_text(va_direction_magnetic, va_summary["speed_kt"]),
    )
    direction_columns[1].container(key="dkva_wind_ql").metric(
        "Vento resultante — queda livre",
        _magnetic_wind_text(ql_direction_magnetic, ql_summary["speed_kt"]),
    )
    direction_columns[2].metric(
        "Vento superfície — de onde vem (V/M)",
        "—"
        if landing_direction is None
        else f"{landing_direction:.0f}° / {landing_direction_magnetic:03.0f}°",
    )
    direction_columns[3].metric(
        "Proa de pouso contra o vento (V/M)",
        "—"
        if landing_direction is None
        else f"{landing_direction:.0f}° / {landing_direction_magnetic:03.0f}°",
    )
    entry_text = {
        "Nariz": f"PS: {heading_nose:03.0f}°",
        "Cauda": f"PS: {heading_tail:03.0f}°",
        "Boca do Cone": (
            f"PS 1: {heading_bc:03.0f}° · PS 2: {reverse_heading_bc:03.0f}°"
        ),
    }[launch_type]
    axis_columns = st.columns(3)
    axis_columns[0].metric("Eixo de navegação (mag)", f"{navigation_magnetic:03.0f}°")
    axis_columns[1].metric(f"Proa de entrada (mag) — {launch_type}", entry_text)
    axis_columns[2].metric("Declinação aplicada", f"{declination:+.1f}°")
    _render_max_dispersion(
        launch_type, va_m, margin_m, dispersion_full, blocks, interval, aircraft_speed
    )
    st.write({
        "Contra-azimute VA": f"{opposite_azimuth(va_direction):.0f}°",
        "Perpendiculares BC": f"{normalize_azimuth(va_direction + 90):03.0f}° / {normalize_azimuth(va_direction - 90):03.0f}°",
        "Entrada Nariz (mag)": f"{heading_nose:03.0f}°",
        "Entrada Cauda (mag)": f"{heading_tail:03.0f}°",
        "Entrada Boca do Cone (mag)": f"{heading_bc:03.0f}° / {reverse_heading_bc:03.0f}°",
        "Navegação magnética": f"{navigation_magnetic:03.0f}°",
        "Conversões": f"{va_m * 3.281:.0f} ft · {va_m / 1852:.3f} NM",
    })
    if va_summary["speed_kt"] >= va_speed:
        st.error("W ≥ Va → sem progressão")
        return

    with st.expander("Sensibilidade do velame — vento de 0 a 20 kt"):
        st.dataframe(
            pd.DataFrame(va_sensitivity(command_ft, minimum_over_target, va_speed, glide)),
            hide_index=True,
            use_container_width=True,
        )

    try:
        margin_for_specs = margin_m
        specs = _segment_defaults(
            launch_type,
            va_m,
            ql_m,
            va_direction,
            ql_direction,
            dispersion_full,
            drag_m,
            margin_for_specs,
        )
    except ValueError as exc:
        st.error(str(exc))
        return
    all_overrides = _migrate_legacy_segment_overrides(
        dict(st.session_state.get("dkva_segment_overrides", {})),
        va_direction,
    )
    editor_key = f"dkva_segments_editor_{launch_type}"
    # Only MSL edits are stored, so recalculated defaults reach the plot.
    saved_for_type = all_overrides.get(launch_type, {})
    editor_initial = pd.DataFrame([
        {
            "segment_id": spec["id"],
            "Segmento": spec["name"],
            "azimuth_deg": saved_for_type.get(spec["id"], {}).get("azimuth", spec["azimuth"]),
            "distance_m": saved_for_type.get(spec["id"], {}).get("distance_m", spec["distance_m"]),
        }
        for spec in specs
    ])
    with st.expander("Editar todos os segmentos antes de calcular as coordenadas", expanded=True):
        edited = st.data_editor(
            editor_initial,
            hide_index=True,
            use_container_width=True,
            key=editor_key,
            disabled=["segment_id", "Segmento"],
            column_config={
                "azimuth_deg": st.column_config.NumberColumn("Azimute (°)", min_value=0.0, max_value=359.9, step=1.0),
                "distance_m": st.column_config.NumberColumn("Comprimento (m)", min_value=0.0, step=10.0),
            },
        )
    current_overrides = _overrides_from_editor(edited, specs)
    all_overrides[launch_type] = current_overrides
    st.session_state.dkva_segment_overrides = all_overrides

    lat = float(st.session_state.get("lat", 0.0))
    lon = float(st.session_state.get("lon", 0.0))
    all_geometries = {}
    for kind in LAUNCH_TYPES:
        kind_specs = _segment_defaults(
            kind,
            va_headwind_m,
            ql_m,
            va_direction,
            ql_direction,
            dispersion_full,
            drag_m,
            margin_for_specs,
        )
        segments, anchors = calculate_launch_geometry(
            lat, lon, kind_specs, all_overrides.get(kind, {})
        )
        all_geometries[kind] = {"segments": segments, "anchors": anchors}
    segments = all_geometries[launch_type]["segments"]
    st.dataframe(_geometry_table(segments), hide_index=True, use_container_width=True)
    point_records_by_type = {
        kind: _ps_records_for_geometry(
            kind,
            geometry["segments"],
            (lat, lon),
            entry_headings,
            aircraft_speed,
            declination,
        )
        for kind, geometry in all_geometries.items()
    }
    selected_point_records = point_records_by_type[launch_type]
    if launch_type == "Boca do Cone":
        bc_ps = st.radio(
            "Ponto BC integrado ao Folder/DAA",
            ["PS BC 1", "PS BC 2"],
            horizontal=True,
            key="dkva_bc_ps_selected",
        )
        selected_ps_id = "drag_1" if bc_ps == "PS BC 1" else "drag_2"
        selected_point = next(
            point for point in selected_point_records
            if point["segment_id"] == selected_ps_id
        )
    elif launch_type == "Cauda":
        selected_point = selected_point_records[0]
    else:
        selected_point = selected_point_records[0]
    point_rows = []
    landing_true_text = (
        "—"
        if landing_direction is None
        else f"{landing_direction:.0f}° V / {landing_direction_magnetic:03.0f}° M"
    )
    for point in selected_point_records:
        point_rows.append({
            "Ponto": point["name"],
            "Vento VA (V/M)": f"{va_direction:.0f}° / {va_direction_magnetic:03.0f}°",
            "Vento QL (V/M)": f"{ql_direction:.0f}° / {ql_direction_magnetic:03.0f}°",
            "Vento superfície (V/M)": landing_true_text,
            "Proa pouso (V/M)": landing_true_text,
            "Navegação (mag)": f"{navigation_magnetic:03.0f}°",
            "Entrada aeronave (mag)": f"{point['entry_heading_magnetic']:03.0f}°",
            "Azimute PS→alvo (mag)": f"{point['ps_to_target_magnetic']:03.0f}°",
            "Posição alvo→PS": (
                f"{point['distance_to_target_m']:.0f} m · "
                f"{point['target_to_ps_true']:.0f}° V / "
                f"{point['target_to_ps_magnetic']:03.0f}° M"
            ),
            "Coordenada PS (GMS)": point["ps_gms"],
            "Coordenada PS (GD)": point["ps_gd"],
            "1' fora (GMS)": point["one_minute_out_gms"],
            "1' fora (GD)": point["one_minute_out_gd"],
        })
    st.markdown("#### Pontos de saída e azimutes")
    st.dataframe(pd.DataFrame(point_rows), hide_index=True, use_container_width=True)
    selected_ps = selected_point["coordinates"]
    st.session_state.ps_lat, st.session_state.ps_lon = selected_ps
    st.session_state.ps_origem = f"PS DKVA ({launch_type})"
    if st.button("Consultar altitude/QFE do PS selecionado", key="dkva_query_ps_weather"):
        with st.spinner("Consultando altitude e pressão do PS..."):
            ps_altitude, ps_qfe = terrain_lookup(*selected_ps)
        if ps_altitude is not None:
            st.session_state.altitude_consulta_ft = float(ps_altitude)
        if ps_qfe is not None:
            st.session_state.qfe_consulta_hpa = float(ps_qfe)
        if ps_altitude is None and ps_qfe is None:
            st.error("A consulta do PS não retornou altitude nem QFE.")
        else:
            st.success("Dados do PS atualizados para a aba Ajuste de DAA.")
    st.session_state.dkva_latest = {
        "launch_type": launch_type,
        "va_m": va_m,
        "ql_m": ql_m,
        "va_direction": va_direction,
        "ql_direction": ql_direction,
        "va_direction_magnetic": va_direction_magnetic,
        "ql_direction_magnetic": ql_direction_magnetic,
        "landing_direction_true": landing_direction,
        "landing_direction_magnetic": landing_direction_magnetic,
        "navigation_magnetic": navigation_magnetic,
        "entry_headings": entry_headings,
        "declination": declination,
        "aircraft_speed_ms": aircraft_speed,
        "points_by_type": point_records_by_type,
        "segments": segments,
        "ps_lat": selected_ps[0],
        "ps_lon": selected_ps[1],
        "selected_ps_id": selected_point["segment_id"],
    }

    st.markdown("#### Mapa satelital")
    map_type = st.selectbox("Geometria exibida no mapa", ["Todos"] + LAUNCH_TYPES, key="dkva_map_type")
    map_object = create_base_map([lat, lon], zoom=12)
    folium.Marker([lat, lon], tooltip="ALVO", popup="ALVO").add_to(map_object)
    visible_kinds = list(all_geometries) if map_type == "Todos" else [map_type]
    if map_type != "Todos" and map_type not in all_geometries:
        st.warning("Essa geometria está bloqueada pela regra de margem de segurança.")
    for kind in visible_kinds:
        if kind not in all_geometries:
            continue
        for segment in all_geometries[kind]["segments"]:
            folium.PolyLine(
                [segment["start_coord"], segment["end_coord"]],
                color=SEGMENT_COLORS[segment["style"]],
                weight=4,
                tooltip=f"{kind}: {segment['name']} — {segment['distance_m']:.0f} m / {segment['azimuth']:.0f}°",
            ).add_to(map_object)
    if landing_direction is not None:
        landing_end = destination(lat, lon, 500, landing_direction)
        folium.PolyLine(
            [(lat, lon), landing_end],
            color=SEGMENT_COLORS["pouso"],
            weight=4,
            tooltip=f"Eixo de pouso — {landing_direction:.0f}° / {landing_speed:.1f} kt",
        ).add_to(map_object)
    st_folium(map_object, width=None, height=500, key="mapa_dkva_novo", returned_objects=[])
    render_map_legend()
    st.caption("Cores: velame vermelho · queda livre branca · arrasto azul · dispersão amarela · margem preta · eixo de pouso verde.")

    st.markdown("#### Exportar KMZ por tipo de lançamento")
    direction_context = {
        "va_direction_true": va_direction,
        "va_direction_magnetic": va_direction_magnetic,
        "ql_direction_true": ql_direction,
        "ql_direction_magnetic": ql_direction_magnetic,
        "landing_direction_true": landing_direction,
        "landing_direction_magnetic": landing_direction_magnetic,
        "navigation_magnetic": navigation_magnetic,
    }
    if all(kind in all_geometries for kind in LAUNCH_TYPES):
        combined_folders = []
        for kind in LAUNCH_TYPES:
            folder_name = _launch_folder_name(kind, entry_headings)
            placemarks = _placemarks_for_geometry(
                kind,
                lat,
                lon,
                all_geometries[kind]["segments"],
                gdh,
                point_records_by_type[kind],
                direction_context,
                landing_direction,
                landing_speed,
            )
            combined_folders.append({
                "name": folder_name,
                "placemarks": placemarks,
            })
        combined_kmz = export_kmz_folders(
            "Todos os lançamentos",
            combined_folders,
        )
        st.download_button(
            "Baixar KMZ — todos os lançamentos",
            data=combined_kmz,
            file_name="Lancamentos_Nariz_Cauda_Boca_do_Cone.kmz",
            mime="application/vnd.google-earth.kmz",
            key="download_kmz_all_launches",
        )
    else:
        st.info("Não foi possível compor o KMZ com todas as geometrias.")
    st.caption("A reta do 1' fora ao PS usa a cor magenta no KMZ.")
    kmz_columns = st.columns(3)
    for column, kind in zip(kmz_columns, LAUNCH_TYPES):
        if kind not in all_geometries:
            column.button(
                f"KMZ — {kind} bloqueado",
                disabled=True,
                key=f"download_kmz_{kind}_blocked",
            )
            continue
        kmz_data = _kmz_for_geometry(
            kind,
            lat,
            lon,
            all_geometries[kind]["segments"],
            gdh,
            point_records_by_type[kind],
            direction_context,
            _launch_folder_name(kind, entry_headings),
            landing_direction,
            landing_speed,
        )
        column.download_button(
            f"Baixar KMZ — {kind}",
            data=kmz_data,
            file_name=f"Lancamento_{kind.replace(' ', '_')}.kmz",
            mime="application/vnd.google-earth.kmz",
            key=f"download_kmz_{kind}",
        )
    _render_departure_field(create_base_map, location_search, terrain_lookup)


def _render_departure_field(create_base_map, location_search, terrain_lookup):
    st.divider()
    st.markdown("### Aeródromo de partida e ajuste altimétrico")
    saved_aerodromes = {
        "Personalizado / Outro": None,
        "Aeródromo de Goiânia": {"lat": -16.630929, "lon": -49.217527},
        "Skydive Cerrado": {"lat": -16.362042, "lon": -48.928371},
    }
    selected = st.selectbox(
        "Aeródromo conhecido",
        list(saved_aerodromes),
        key="dkva_known_airfield",
    )
    if selected != "Personalizado / Outro" and st.session_state.get("dkva_last_airfield") != selected:
        coordinates = saved_aerodromes[selected]
        st.session_state.lat_aerodromo_partida = coordinates["lat"]
        st.session_state.lon_aerodromo_partida = coordinates["lon"]
        st.session_state.dkva_last_airfield = selected
        st.session_state.mapa_aerodromo_rev = int(
            st.session_state.get("mapa_aerodromo_rev", 0)
        ) + 1
        st.rerun()
    if selected == "Personalizado / Outro":
        st.session_state.dkva_last_airfield = selected

    with st.form("dkva_airfield_search"):
        query = st.text_input("Buscar aeródromo/localidade de partida", key="dkva_airfield_query")
        search_clicked = st.form_submit_button("Buscar local do aeródromo")
    if search_clicked and query.strip():
        result = location_search(query)
        if result:
            st.session_state.lat_aerodromo_partida = float(result["lat"])
            st.session_state.lon_aerodromo_partida = float(result["lon"])
            st.session_state.dkva_last_airfield = "Personalizado / Outro"
            st.session_state.mapa_aerodromo_rev = int(
                st.session_state.get("mapa_aerodromo_rev", 0)
            ) + 1
            st.rerun()
        else:
            st.error("Aeródromo/localidade não encontrado.")

    revision = int(st.session_state.get("mapa_aerodromo_rev", 0))
    default_lat = float(st.session_state.get("lat_aerodromo_partida", st.session_state.get("lat", 0.0)))
    default_lon = float(st.session_state.get("lon_aerodromo_partida", st.session_state.get("lon", 0.0)))
    a1, a2 = st.columns(2)
    with a1:
        airfield_lat = st.number_input(
            "Latitude do aeródromo",
            value=default_lat,
            step=0.0001,
            format="%.6f",
            key=f"dkva_airfield_lat_{revision}",
        )
    with a2:
        airfield_lon = st.number_input(
            "Longitude do aeródromo",
            value=default_lon,
            step=0.0001,
            format="%.6f",
            key=f"dkva_airfield_lon_{revision}",
        )
    st.session_state.lat_aerodromo_partida = airfield_lat
    st.session_state.lon_aerodromo_partida = airfield_lon
    airfield_map = create_base_map([airfield_lat, airfield_lon], zoom=12)
    folium.Marker(
        [airfield_lat, airfield_lon],
        tooltip="Aeródromo de partida",
        icon=folium.Icon(color="blue", icon="flag"),
    ).add_to(airfield_map)
    map_result = st_folium(
        airfield_map,
        width=None,
        height=360,
        key=f"dkva_airfield_map_{revision}",
        returned_objects=["last_clicked"],
    )
    if map_result and map_result.get("last_clicked"):
        clicked = map_result["last_clicked"]
        new_coordinates = [round(float(clicked["lat"]), 7), round(float(clicked["lng"]), 7)]
        if st.session_state.get("dkva_airfield_last_click") != new_coordinates:
            st.session_state.dkva_airfield_last_click = new_coordinates
            st.session_state.lat_aerodromo_partida, st.session_state.lon_aerodromo_partida = new_coordinates
            st.session_state.mapa_aerodromo_rev = revision + 1
            st.rerun()

    if st.button("Calcular diferença altimétrica", key="dkva_airfield_altitude"):
        altitude, _ = terrain_lookup(airfield_lat, airfield_lon)
        st.session_state.altitude_aerodromo_partida_ft = altitude
        if altitude is None:
            st.session_state.altimetro_aerodromo_alvo_ft = None
            st.error("Não foi possível consultar a altitude do aeródromo.")
        else:
            target_altitude = float(st.session_state.get("altitude_ft", 0.0))
            st.session_state.altimetro_aerodromo_alvo_ft = altitude - target_altitude
    r1, r2 = st.columns(2)
    altitude_airfield = st.session_state.get("altitude_aerodromo_partida_ft")
    difference = st.session_state.get("altimetro_aerodromo_alvo_ft")
    r1.metric("Altitude do aeródromo (ft MSL)", "—" if altitude_airfield is None else f"{altitude_airfield:.0f}")
    r2.metric("Diferença altimétrica (ft)", "—" if difference is None else f"{difference:+.0f}")
    if difference is not None:
        st.caption("Diferença altimétrica = altitude do aeródromo de partida − altitude do alvo.")


def _member_minimum(member, jump_situation):
    category = member.get("categoria", "")
    parachute = str(member.get("velame", "")).upper()
    return minimum_command_height(
        category,
        tandem=bool(member.get("tandem", False)),
        operational=jump_situation == "Operacional",
        armed_equipped=jump_situation == "Operacional armado e equipado",
        canopy_operational=parachute == "OPERACIONAL VP 300",
        training_bda=jump_situation == "Desportivo — adestramento Bda Inf Pqdt",
        csl_team="equipe sl" in category.lower() or "instrução csl" in category.lower(),
    )


def _rationale(member, launch_type, previous=None):
    if bool(member.get("tandem")):
        return "TANDEM: último da equipe e destinado à última passagem."
    work = member.get("trabalho_ql", "—")
    canopy = member.get("velame", "—")
    weight = float(member.get("peso_kg", 0) or 0)
    if previous is not None and previous.get("trabalho_ql") == work and previous.get("velame") == canopy:
        return f"Desempate por peso ({weight:g} kg) no mesmo trabalho e velame."
    if launch_type == "Nariz":
        return f"Prioridade próxima ao alvo: trabalho {work}; velame {canopy}."
    if launch_type == "Cauda":
        return f"Ordem inversa ao afundamento: trabalho {work}; velame {canopy}."
    return f"Posição central por trabalho {work} e desempenho do velame {canopy}."


def render_teams():
    st.subheader("DIVISÃO DAS EQUIPES")
    st.warning("A ordenação é uma sugestão para revisão do MSL; confirme os critérios, mínimos e restrições da ZL.")
    with st.expander("Tabela técnica única de velames — DKVA e Divisão das Equipes"):
        _render_canopy_catalog_editor()
    st.caption(
        "OPERACIONAL VP 300 mantém o mínimo de 4.000 ft já configurado para velame operacional; "
        "confirme a regra com a doutrina vigente."
    )
    c1, c2, c3 = st.columns(3)
    with c1:
        launch_type = st.selectbox("Tipo de lançamento", LAUNCH_TYPES, key="equipes_tipo_lancamento")
    with c2:
        jump_situation = st.selectbox(
            "Tipo de salto",
            [
                "Desportivo — adestramento Bda Inf Pqdt",
                "Operacional",
                "Operacional armado e equipado",
            ],
            key="equipes_situacao",
        )
    with c3:
        exit_height = st.number_input(
            "Altura de saída (ft AGL)",
            min_value=0,
            value=int(st.session_state.get("altura_saida_ft", 10300)),
            step=100,
            key="equipes_altura_saida",
        )

    st.markdown("#### Saltadores (adicione linhas na tabela)")
    st.caption(
        "Bloco: repita o mesmo identificador para quem sai junto (a numeração reinicia em cada passagem). "
        "Passagem (manual): deixe em branco para a divisão automática."
    )
    categories = ["AI", "A", "B", "C", "D", "Estagiário ESL/EMSL/Readaptação", "Equipe SL da Bda Inf Pqdt / instrução CSL"]
    initial = pd.DataFrame(columns=[
        "identificacao", "categoria", "trabalho_ql", "velame", "peso_kg", "tandem", "bloco", "passagem",
    ])
    members_df = st.data_editor(
        initial,
        num_rows="dynamic",
        hide_index=True,
        use_container_width=True,
        key="equipes_membros",
        column_config={
            "identificacao": st.column_config.TextColumn("Nome / identificação", required=True),
            "categoria": st.column_config.SelectboxColumn("Categoria", options=categories, required=True),
            "trabalho_ql": st.column_config.SelectboxColumn("Trabalho em QL", options=WORK_SCALE, required=True),
            "velame": st.column_config.SelectboxColumn("Velame", options=CANOPY_SCALE, required=True),
            "peso_kg": st.column_config.NumberColumn("Peso (kg)", min_value=1.0, step=1.0, required=True),
            "tandem": st.column_config.CheckboxColumn("Tandem", default=False),
            "bloco": st.column_config.TextColumn("Bloco"),
            "passagem": st.column_config.NumberColumn("Passagem (manual)", min_value=1, step=1),
        },
    )
    input_members = members_df.astype(object).where(pd.notna(members_df), None).to_dict("records")
    input_members = [
        member for member in input_members
        if str(member.get("identificacao") or "").strip()
    ]
    identity_counts = {}
    for member in input_members:
        identity = str(member["identificacao"]).strip()
        occurrence = identity_counts.get(identity, 0)
        identity_counts[identity] = occurrence + 1
        member["_member_key"] = (identity, occurrence)
    d1, d2 = st.columns(2)
    max_passage_text = d1.text_input(
        "Máximo de saltadores por passagem (informado pelo MSL)",
        key="equipes_max_passagem_text",
        placeholder="Obrigatório para atribuir passagens e alturas",
    )
    passage_count = d2.number_input(
        "Número de passagens (0 = dividir pela capacidade)",
        min_value=0,
        value=0,
        step=1,
        key="equipes_numero_passagens",
    )
    d3, d4 = st.columns(2)
    interval = d3.number_input(
        "Intervalo entre blocos (s)", min_value=0.0, value=3.0, step=0.5, key="equipes_intervalo"
    )
    aircraft_names = list(AIRCRAFT)
    aircraft = d4.selectbox(
        "Aeronave da passagem", aircraft_names,
        index=aircraft_names.index("C-105"), key="equipes_aeronave",
    )
    base_command = st.number_input(
        "Altura-base de comandamento (ft AGL) [A CONFIRMAR]",
        min_value=0,
        value=5500,
        step=500,
        key="equipes_altura_base",
        help="Premissa editável; a altura final nunca será menor que o mínimo individual.",
    )

    st.markdown("#### Orientações de execução")
    st.info(
        "Intervalo orientativo entre saídas: 3–5 s. Track perpendicular ao eixo da aeronave; "
        "padronize a direção quando houver saltadores com o mesmo trabalho. "
        "Até 6 podem usar a mesma altura apenas em blocos diferentes. "
        "Verifique as restrições da ZL e o máximo por passagem informado pelo MSL."
    )
    if launch_type == "Cauda":
        st.warning("Lançamento de Cauda: equipe com mais de 16 saltadores não é aconselhável.")
    if not input_members:
        st.info("Adicione os saltadores na tabela para calcular a ordem.")
        return

    missing = [
        member["identificacao"]
        for member in input_members
        if not member.get("categoria")
        or not member.get("trabalho_ql")
        or not member.get("velame")
        or member.get("peso_kg") is None
    ]
    if missing:
        st.error("Complete categoria, trabalho, velame e peso para: " + ", ".join(missing))
        return

    ordered = sort_team(input_members, launch_type)
    for member in ordered:
        member["_minimum"] = max(
            CATEGORY_MINIMUMS.get(member["categoria"], 0),
            _member_minimum(member, jump_situation),
        )

    try:
        max_per_passage = int(max_passage_text.strip())
        if max_per_passage < 1:
            raise ValueError
    except ValueError:
        max_per_passage = None
        if max_passage_text.strip() or not passage_count:
            st.error("Informe um máximo por passagem válido (ou o número de passagens).")

    if max_per_passage is None and not passage_count:
        st.markdown("#### Ordem preliminar (passagens e alturas pendentes)")
        st.dataframe(pd.DataFrame([
            {
                "Ordem": index + 1,
                "Identificação": member["identificacao"],
                "Categoria": member["categoria"],
                "Trabalho QL": member["trabalho_ql"],
                "Velame": member["velame"],
                "Peso (kg)": member["peso_kg"],
                "Mínimo aplicável (ft)": member["_minimum"],
            }
            for index, member in enumerate(ordered)
        ]), hide_index=True, use_container_width=True)
        return

    placed = plan_passages(
        input_members,
        launch_type,
        int(base_command),
        max_per_passage=max_per_passage,
        passage_count=int(passage_count) or None,
    )
    _render_passages(
        placed, launch_type, exit_height, max_per_passage,
        float(interval), float(AIRCRAFT[aircraft]["speed_ms"]),
    )


def _command_key(member_key):
    return f"equipes_cmd_{member_key[0]}_{member_key[1]}"


def _store_command(member_key):
    edits = dict(st.session_state.get("equipes_commandamento_edits", {}))
    edits[member_key] = st.session_state[_command_key(member_key)]
    st.session_state.equipes_commandamento_edits = edits


def _render_passages(placed, launch_type, exit_height, max_per_passage, interval, aircraft_speed):
    st.markdown("#### Ordem de saída e comandamento por passagem")
    st.caption(
        "O campo começa no mínimo aplicável. A coluna Sugerido escalona os grupos de 500 ft "
        "pela regra do tipo de lançamento, refeita em cada passagem."
    )
    b1, b2 = st.columns(2)
    if b1.button("Aplicar sugestão automática", key="equipes_aplicar_sugestao"):
        st.session_state.equipes_commandamento_edits = {
            member["_member_key"]: member["sugerido_ft"] for member in placed
        }
        st.rerun()
    if b2.button("Voltar ao mínimo aplicável", key="equipes_reset_commandamento"):
        st.session_state.equipes_commandamento_edits = {}
        st.rerun()

    passages = {}
    for member in placed:
        passages.setdefault(member["passagem_atribuida"], []).append(member)
    export_rows = []
    summary = []
    widths = [0.6, 0.6, 2, 1.5, 1.7, 1.1, 1.1, 1.6]
    for number, group in passages.items():
        blocks = max(member["bloco_numero"] for member in group)
        summary.append({
            "Passagem": number,
            "Saltadores": len(group),
            "Blocos (NB)": blocks,
            "Último bloco sai em (s)": (blocks - 1) * interval,
            "Dispersão NB·I·V (m)": round(dispersion_distance(blocks, interval, aircraft_speed)),
        })
        st.markdown(f"##### {number}ª passagem")
        if max_per_passage is not None and len(group) > max_per_passage:
            st.error(
                f"{number}ª passagem com {len(group)} saltadores, acima do máximo de {max_per_passage}."
            )
        header = st.columns(widths)
        for column, title in zip(header, [
            "Bloco", "Saída (s)", "Identificação", "Categoria", "Trabalho / velame",
            "Mínimo aplicável (ft)", "Sugerido (ft)", "Altura de comandamento (ft)",
        ]):
            column.caption(title)
        below = []
        values = []
        previous = None
        edits = st.session_state.get("equipes_commandamento_edits", {})
        for member in group:
            member_key = member["_member_key"]
            widget_key = _command_key(member_key)
            minimum = int(member["_minimum"])
            value = int(edits.get(member_key, minimum))
            st.session_state[widget_key] = value
            is_below = value < minimum
            container_key = f"cmd_{'abaixo' if is_below else 'ok'}_{number}_{member['ordem']}"
            exit_after = (member["bloco_numero"] - 1) * interval
            with st.container(key=container_key):
                if is_below:
                    below.append(f"{member['identificacao']}: {value} ft (mínimo {minimum} ft)")
                    st.markdown(
                        f"<style>.st-key-{container_key} input {{background:#b00020 !important;"
                        "color:#ffffff !important;}}"
                        f".st-key-{container_key} [data-baseweb='input'] "
                        "{border:2px solid #ff1744 !important;}</style>",
                        unsafe_allow_html=True,
                    )
                row = st.columns(widths)
                row[0].write(f"{member['bloco_numero']}º")
                row[1].write(f"{exit_after:g}")
                row[2].write(member["identificacao"])
                row[3].write(member["categoria"])
                row[4].write(f"{member['trabalho_ql']} / {member['velame']}")
                row[5].write(f"{minimum} ft")
                row[6].write(f"{member['sugerido_ft']} ft")
                row[7].number_input(
                    f"Altura de comandamento (ft) — {member['identificacao']}",
                    min_value=0,
                    step=100,
                    key=widget_key,
                    on_change=_store_command,
                    args=(member_key,),
                    label_visibility="collapsed",
                )
            values.append({
                "identificacao": member["identificacao"],
                "altura_comandamento_ft": value,
                "minimum_ft": minimum,
                "bloco": str(member["bloco_numero"]),
                "tandem": bool(member.get("tandem")),
            })
            export_rows.append({
                "Passagem": number,
                "Bloco": member["bloco_numero"],
                "Ordem": member["ordem"],
                "Saída (s)": exit_after,
                "Identificação": member["identificacao"],
                "Categoria": member["categoria"],
                "Trabalho QL": member["trabalho_ql"],
                "Velame": member["velame"],
                "Peso (kg)": member["peso_kg"],
                "Mínimo aplicável (ft)": minimum,
                "Sugerido (ft AGL)": member["sugerido_ft"],
                "Altura comandamento (ft AGL)": value,
                "Situação": "ABAIXO DO MÍNIMO" if is_below else "OK",
                "Justificativa": _rationale(member, launch_type, previous),
            })
            previous = member
        if below:
            st.error("Comandamento ABAIXO DO MÍNIMO — corrija: " + "; ".join(below))
        alerts = check_launch_order(values, launch_type) + [
            error for error in validate_command_height_edits(values, exit_height)
            if "abaixo do mínimo" not in error
        ]
        for alert in alerts:
            st.warning(f"{number}ª passagem — {alert}")
        if not below and not alerts:
            st.success(
                f"{number}ª passagem sem alertas nas regras configuradas; "
                "confirme a doutrina e as restrições da ZL."
            )
        with st.expander(f"Justificativas da {number}ª passagem"):
            for row in export_rows[-len(group):]:
                st.write(f"{row['Identificação']}: {row['Justificativa']}")

    st.markdown("#### Resumo por passagem")
    st.dataframe(pd.DataFrame(summary), hide_index=True, use_container_width=True)

    export_df = pd.DataFrame(export_rows)
    st.session_state.equipes_resultado = export_rows
    csv_bytes = export_df.to_csv(index=False).encode("utf-8-sig")
    excel_buffer = BytesIO()
    with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
        export_df.to_excel(writer, index=False, sheet_name="Divisão")
    d1, d2 = st.columns(2)
    d1.download_button(
        "Exportar CSV",
        data=csv_bytes,
        file_name="divisao_equipes.csv",
        mime="text/csv",
        key="download_equipes_csv",
    )
    d2.download_button(
        "Exportar XLSX",
        data=excel_buffer.getvalue(),
        file_name="divisao_equipes.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="download_equipes_xlsx",
    )
    st.caption("Para impressão, use a função Imprimir do navegador após conferir a tabela.")


def _set_default_state(key, value):
    if key not in st.session_state:
        st.session_state[key] = value


def render_daa(terrain_lookup):
    st.subheader("AJUSTE DE DAA")
    st.warning("Confirme o equipamento, a pressão e os resultados com a calculadora/dados oficiais.")
    dep_default = st.session_state.get("altitude_aerodromo_partida_ft")
    pouso_default = st.session_state.get("altitude_ft")
    ps_default = st.session_state.get("altitude_consulta_ft")
    qfe_default = st.session_state.get("qfe_consulta_hpa")
    if st.session_state.get("ps_lat") is None or st.session_state.get("ps_lon") is None:
        st.caption("O PS será preenchido automaticamente quando um PS for calculado na aba DKVA.")
    refresh = st.button("Consultar novamente altitude/QFE do PS", key="daa_refresh_ps")
    if refresh:
        ps_lat = st.session_state.get("ps_lat")
        ps_lon = st.session_state.get("ps_lon")
        if ps_lat is None or ps_lon is None:
            st.error("Calcule ou selecione um PS na aba DKVA antes da consulta.")
        else:
            with st.spinner("Consultando altitude e pressão do PS..."):
                new_altitude, new_qfe = terrain_lookup(float(ps_lat), float(ps_lon))
            if new_altitude is not None:
                st.session_state.altitude_consulta_ft = float(new_altitude)
                ps_default = float(new_altitude)
                st.session_state.daa_ps_ft = float(new_altitude)
            if new_qfe is not None:
                st.session_state.qfe_consulta_hpa = float(new_qfe)
                qfe_default = float(new_qfe)
                st.session_state.daa_qfe_hpa = float(new_qfe)
            if new_altitude is None and new_qfe is None:
                st.error("A consulta não retornou altitude nem QFE. Informe valores manualmente.")

    for key, value in (
        ("daa_dep_ft", dep_default),
        ("daa_pouso_ft", pouso_default),
        ("daa_ps_ft", ps_default),
        ("daa_qfe_hpa", qfe_default),
    ):
        _set_default_state(key, None if value is None else float(value))

    c1, c2, c3 = st.columns(3)
    with c1:
        dep_ft = st.number_input(
            "Altitude do aeródromo de decolagem — Dep (ft AMSL)",
            step=10.0,
            key="daa_dep_ft",
        )
        source_dep = "app (aeródromo)" if dep_default is not None else "digitado"
    with c2:
        pouso_ft = st.number_input(
            "Altitude da área de pouso (ft AMSL)",
            step=10.0,
            key="daa_pouso_ft",
        )
        source_pouso = "app (alvo)" if pouso_default is not None else "digitado"
    with c3:
        ps_ft = st.number_input(
            "Altitude do ponto de saída — PS (ft AMSL)",
            step=10.0,
            key="daa_ps_ft",
        )
        source_ps = "consulta do app" if ps_default is not None else "digitado"
    st.caption(f"Fontes preenchidas: Dep — {source_dep}; Pouso — {source_pouso}; PS — {source_ps}.")

    equipment = st.selectbox(
        "Equipamento",
        ["Cypres", "Vigil", "Cypres Militar", "Vigil Militar"],
        key="daa_equipment",
    )
    qfe = st.number_input(
        "QFE do PS (hPa), opcional",
        min_value=0.0,
        step=0.1,
        key="daa_qfe_hpa",
        help="Se vazio, será usada a estimativa ISA e exibido um aviso.",
    )
    effective_qfe = qfe
    if effective_qfe is None or effective_qfe <= 0:
        if ps_ft is not None:
            effective_qfe = float(isa_pressure_hpa(ps_ft))
            st.warning("Estimativa ISA — confirmar com a calculadora Cypres ou dado de pressão real.")
        else:
            effective_qfe = None
            st.warning("Informe a altitude do PS para estimar QFE pela atmosfera ISA.")

    altimeter = None
    if dep_ft is not None and pouso_ft is not None:
        altimeter = altimeter_adjustment(dep_ft, pouso_ft)
        st.metric(
            "Ajuste de altímetro (Dep − Pouso)",
            f"{altimeter:+.0f} ft · {'sentido horário' if altimeter >= 0 else 'sentido anti-horário'}",
        )
    else:
        st.info("Informe as altitudes de Dep e Pouso para calcular o ajuste do altímetro.")

    with st.expander("Passo a passo"):
        if effective_qfe is not None and ps_ft is not None:
            st.write(f"QNH estimado/calculado = QFE + Alt PS / 27 = {effective_qfe:.1f} + {ps_ft:.0f} / 27 = {effective_qfe + ps_ft / 27:.1f} hPa.")
        if altimeter is not None:
            st.write(f"Ajuste de altímetro = Dep − Pouso = {dep_ft:.0f} − {pouso_ft:.0f} = {altimeter:+.0f} ft.")

    if equipment == "Cypres":
        if ps_ft is not None and dep_ft is not None:
            result = cypres_adjustment(ps_ft, dep_ft)
            st.metric("Ajuste Cypres", f"{result:+.0f} ft")
            st.caption(f"Δ = PS − Dep = {ps_ft:.0f} − {dep_ft:.0f} = {ps_ft - dep_ft:+.0f} ft; teto em passos de 30 ft.")
        else:
            st.info("Informe as altitudes de PS e Dep para calcular o ajuste Cypres.")
    elif equipment == "Vigil":
        if ps_ft is not None and dep_ft is not None:
            result = vigil_adjustment(ps_ft, dep_ft)
            st.metric("Ajuste Vigil", f"{result:+.0f} ft")
            st.caption(f"Δ = PS − Dep = {ps_ft:.0f} − {dep_ft:.0f} = {ps_ft - dep_ft:+.0f} ft; teto em passos de 150 ft.")
        else:
            st.info("Informe as altitudes de PS e Dep para calcular o ajuste Vigil.")
    elif equipment == "Cypres Militar":
        if effective_qfe is not None:
            st.metric("DAA Cypres Militar — QFE PS", f"{effective_qfe:.1f} hPa")
            st.caption("Sem arredondamento pelo app: usar o valor de QFE confirmado pela calculadora Cypres.")
        else:
            st.info("Informe QFE ou altitude PS para obter o dado de referência.")
    else:
        if effective_qfe is not None and ps_ft is not None:
            qnh_value = effective_qfe + ps_ft / 27
            qnh_even = round_qnh_to_even(qnh_value)
            rounded_altitude = round_vigil_military_ps_altitude(ps_ft)
            st.metric("Vigil Militar — QNH PS", f"{qnh_even} hPa")
            st.metric("Vigil Militar — Alt PS", f"+{rounded_altitude:.0f} ft")
            st.caption(f"QNH intermediário {qnh_value:.1f} hPa → par mais próximo; Alt PS arredondada para cima em passos de 300 ft.")
        else:
            st.info("Informe QFE ou altitude PS para calcular QNH e Alt PS.")
