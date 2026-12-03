import hashlib
import math

import folium
import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

import estado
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
    current_classification,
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
    VELAME_SLOP,
    WORK_SCALE,
    check_launch_order,
    minimum_command_height,
    order_by_command,
    plan_passages,
    rows_turned_slop,
    sort_team,
    suggest_max_per_passage,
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

    edited = estado.tabela(
        CANOPY_EDITOR_KEY,
        existing,
        hide_index=True,
        use_container_width=True,
        num_rows="fixed",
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
    if not refreshed.equals(edited):
        # Colunas calculadas mudaram: recria o editor ja com os valores novos.
        estado.recriar_tabela(CANOPY_EDITOR_KEY, refreshed)
        st.rerun()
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


class SecaoIndisponivel(Exception):
    """Faltam dados para calcular a secao; a mensagem explica o que falta."""


def _dkva_pouso(wind_df, weighted_direction):
    """(direcao, velocidade) de pouso: as 2 camadas mais baixas do velame aberto."""
    landing_data = wind_df[wind_df["Fase"] == "Velame aberto"].copy()
    landing_data = landing_data.sort_values("Altitude NOAA ft", ascending=True).head(2)
    if landing_data.empty:
        return None, None
    directions = landing_data["Direção °"].astype(float).tolist()
    speeds = landing_data["Velocidade kt"].astype(float).tolist()
    return weighted_direction(directions, speeds), sum(speeds) / len(speeds)


def _dkva_distancias(classified, va_layers, ql_layers, selected_va, selected_ql, classes,
                     profile, va_summary, ql_summary, target_ft, command_ft, launch_ft,
                     minimum_over_target, va_speed, glide):
    """Distancias de velame aberto e queda livre, com a divisao em trechos (Dog Leg)."""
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
    if "Velame aberto" in resultants:
        va_headwind_m, azimuth, speed, _ = resultants["Velame aberto"]
        va_headwind_m = round(va_headwind_m, 1)
        va_summary = {**va_summary, "arithmetic_direction": azimuth, "speed_kt": speed}
    if "Queda livre" in resultants:
        ql_m, azimuth, speed, _ = resultants["Queda livre"]
        ql_m = round(ql_m, 2)
        ql_summary = {**ql_summary, "arithmetic_direction": azimuth, "speed_kt": speed}
    return va_headwind_m, ql_m, va_summary, ql_summary, trace, resultants


def _dkva_geometrias(lat, lon, va_headwind_m, ql_m, va_direction, ql_direction, dispersion,
                     drag_m, margin_m, overrides, entry_headings, aircraft_speed, declination):
    geometries = {}
    for kind in LAUNCH_TYPES:
        kind_specs = _segment_defaults(
            kind, va_headwind_m, ql_m, va_direction, ql_direction, dispersion, drag_m, margin_m,
        )
        segments, anchors = calculate_launch_geometry(
            lat, lon, kind_specs, overrides.get(kind, {})
        )
        geometries[kind] = {"segments": segments, "anchors": anchors}
    records = {
        kind: _ps_records_for_geometry(
            kind, geometry["segments"], (lat, lon), entry_headings, aircraft_speed, declination,
        )
        for kind, geometry in geometries.items()
    }
    return geometries, records


def _dkva_ponto_selecionado(launch_type, records, bc_ps):
    if launch_type == "Boca do Cone":
        selected_ps_id = "drag_1" if bc_ps == "PS BC 1" else "drag_2"
        return next(point for point in records if point["segment_id"] == selected_ps_id)
    return records[0]


def _dkva_linhas_ps(records, va_direction, va_direction_magnetic, ql_direction,
                    ql_direction_magnetic, landing_direction, landing_direction_magnetic,
                    navigation_magnetic):
    landing_true_text = (
        "—"
        if landing_direction is None
        else f"{landing_direction:.0f}° V / {landing_direction_magnetic:03.0f}° M"
    )
    return [
        {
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
        }
        for point in records
    ]


def calcular_dkva(weighted_direction, parachute=None, command_ft=None):
    """Mesmo calculo da aba DKVA a partir do armazenamento central, sem desenhar nada.

    parachute e command_ft substituem os da aba (alcance de um saltador especifico).
    """
    state = st.session_state
    wind_df = state.get("df_windgram")
    if wind_df is None or wind_df.empty:
        raise SecaoIndisponivel("Processe o Windgram na aba Planejamento / Windgram.")
    existing = state.get(CANOPY_DATA_KEY)
    if not isinstance(existing, pd.DataFrame):
        existing = _initial_canopy_frame()
    _, catalog, errors = _refresh_canopy_frame(existing)
    if errors:
        raise SecaoIndisponivel("Tabela de velames inválida: " + " ".join(errors))
    names = list(catalog)
    default_parachute = "VP 300" if "VP 300" in names else names[0]
    if parachute is None:
        parachute = estado.saneado(
            estado.valor("dkva_parachute", default_parachute), default_parachute, names
        )
    elif parachute not in names:
        raise SecaoIndisponivel(f"Velame {parachute} sem V e G na Tabela técnica.")
    data = catalog[parachute]
    if data["speed_kt"] is None or data["glide"] is None:
        raise SecaoIndisponivel(f"V ou G de {parachute} está [A CONFIRMAR].")
    va_speed, glide = float(data["speed_kt"]), float(data["glide"])
    target_ft = float(state.get("altitude_ft", 0.0))
    if command_ft is None:
        command_ft = estado.valor("missao__comandamento", float(state.get("altura_comandamento_ft", 5500.0)))
    launch_ft = estado.valor("missao__saida", float(state.get("altura_saida_ft", 10300.0)))
    minimum_over_target = estado.valor("dkva_min_over_target", 1500.0)

    va_layers, ql_layers, classified = _layer_options(wind_df, target_ft, command_ft, launch_ft)
    if not va_layers or not ql_layers:
        raise SecaoIndisponivel(
            "Windgram sem níveis nas camadas de velame e de queda livre para esses parâmetros."
        )
    limits = delimit_layers(target_ft, command_ft, launch_ft)
    profile = study_profile(classified, limits)
    selected_va = estado.saneado(
        estado.valor("dkva_selected_va", va_layers, tuple(va_layers)), va_layers, va_layers
    )
    selected_ql = estado.saneado(
        estado.valor("dkva_selected_ql", ql_layers, tuple(ql_layers)), ql_layers, ql_layers
    )
    classes = current_classification(profile).classes if profile else {}
    excluded = [mb for mb, kind in classes.items() if kind == FORECAST_ERROR]
    va_summary, _ = _wind_summary(classified, [mb for mb in selected_va if mb not in excluded])
    ql_summary, _ = _wind_summary(classified, [mb for mb in selected_ql if mb not in excluded])
    if va_summary is None or ql_summary is None:
        raise SecaoIndisponivel("Selecione ao menos um nível válido para velame e queda livre.")
    try:
        va_headwind_m, ql_m, va_summary, ql_summary, trace, resultants = _dkva_distancias(
            classified, va_layers, ql_layers, selected_va, selected_ql, classes, profile,
            va_summary, ql_summary, target_ft, command_ft, launch_ft, minimum_over_target,
            va_speed, glide,
        )
        margin_m = safety_margin(va_headwind_m)
    except ValueError as exc:
        raise SecaoIndisponivel(str(exc)) from exc

    declination = float(estado.valor(
        "dkva_declination",
        float(state.get("declinacao_usada", state.get("declinacao", 0.0)) or 0.0),
        state.get("declinacao"),
    ) or 0.0)
    aircraft = estado.valor("dkva_aircraft", "C-105")
    aircraft_speed = estado.valor(f"dkva_air_speed_{aircraft}", float(AIRCRAFT[aircraft]["speed_ms"]))
    drag_m = estado.valor(f"dkva_drag_{aircraft}", float(AIRCRAFT[aircraft]["drag_m"]))
    blocks = estado.valor("nb_dkva", 7)
    interval = estado.valor("ib_dkva", 3.0)
    launch_type = estado.valor("tipo_lanc_dkva_radio", LAUNCH_TYPES[0])
    dispersion = dispersion_distance(blocks, interval, aircraft_speed)

    va_direction = float(va_summary["arithmetic_direction"])
    ql_direction = float(ql_summary["arithmetic_direction"])
    if va_summary["speed_kt"] >= va_speed:
        raise SecaoIndisponivel("W ≥ Va → sem progressão")
    landing_direction, landing_speed = _dkva_pouso(wind_df, weighted_direction)
    va_direction_magnetic = true_to_magnetic_azimuth(va_direction, declination)
    ql_direction_magnetic = true_to_magnetic_azimuth(ql_direction, declination)
    landing_magnetic = (
        None if landing_direction is None
        else true_to_magnetic_azimuth(landing_direction, declination)
    )
    entry_headings = launch_entry_headings(va_direction, declination)
    navigation_magnetic = navigation_axis_magnetic(va_direction, declination)
    lat, lon = float(state.get("lat", 0.0)), float(state.get("lon", 0.0))
    overrides = _migrate_legacy_segment_overrides(
        dict(state.get("dkva_segment_overrides", {})), va_direction
    )
    try:
        geometries, records = _dkva_geometrias(
            lat, lon, va_headwind_m, ql_m, va_direction, ql_direction, dispersion, drag_m,
            margin_m, overrides, entry_headings, aircraft_speed, declination,
        )
    except ValueError as exc:
        raise SecaoIndisponivel(str(exc)) from exc
    selected_records = records[launch_type]
    selected = _dkva_ponto_selecionado(
        launch_type, selected_records, estado.valor("dkva_bc_ps_selected", "PS BC 1")
    )
    segments = geometries[launch_type]["segments"]
    latest = {
        "launch_type": launch_type,
        "va_m": va_headwind_m,
        "ql_m": ql_m,
        "va_direction": va_direction,
        "ql_direction": ql_direction,
        "va_direction_magnetic": va_direction_magnetic,
        "ql_direction_magnetic": ql_direction_magnetic,
        "landing_direction_true": landing_direction,
        "landing_direction_magnetic": landing_magnetic,
        "navigation_magnetic": navigation_magnetic,
        "entry_headings": entry_headings,
        "declination": declination,
        "aircraft_speed_ms": aircraft_speed,
        "points_by_type": records,
        "segments": segments,
        "ps_lat": selected["coordinates"][0],
        "ps_lon": selected["coordinates"][1],
        "selected_ps_id": selected["segment_id"],
    }
    return {
        "latest": latest,
        "parachute": parachute, "va_speed": va_speed, "glide": glide,
        "target_ft": target_ft, "command_ft": command_ft, "launch_ft": launch_ft,
        "minimum_over_target": minimum_over_target,
        "va_summary": va_summary, "ql_summary": ql_summary,
        "landing_speed": landing_speed,
        "aircraft": aircraft, "aircraft_speed": aircraft_speed, "drag_m": drag_m,
        "blocks": blocks, "interval": interval, "dispersion": dispersion, "margin_m": margin_m,
        "gdh": estado.valor("dkva_gdh", ""),
        "selected_va": selected_va, "selected_ql": selected_ql,
        "trace": pd.concat(trace) if trace else None,
        "resultants": resultants,
        "geometry_table": _geometry_table(segments),
        "ps_rows": _dkva_linhas_ps(
            selected_records, va_direction, va_direction_magnetic, ql_direction,
            ql_direction_magnetic, landing_direction, landing_magnetic, navigation_magnetic,
        ),
    }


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
    default_parachute = "VP 300" if "VP 300" in parachute_names else parachute_names[0]
    st.session_state.setdefault("altitude_ft", 0.0)
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        target_ft = estado.espelho(
            st.number_input,
            "Altitude da área de salto (ft MSL)",
            "dkva_alt_area",
            "altitude_ft",
            min_value=0.0,
            step=50.0,
        )
    with c2:
        command_ft = estado.compartilhado(
            st.number_input,
            "Altura de comandamento / abertura (ft AGL)",
            "dkva_command_ft",
            "missao__comandamento",
            float(st.session_state.get("altura_comandamento_ft", 5500.0)),
            min_value=0.0,
            step=100.0,
        )
    with c3:
        launch_ft = estado.compartilhado(
            st.number_input,
            "Altura de lançamento (ft AGL)",
            "dkva_launch_ft",
            "missao__saida",
            float(st.session_state.get("altura_saida_ft", 10300.0)),
            min_value=0.0,
            step=100.0,
        )
    with c4:
        parachute = estado.campo(
            st.selectbox,
            "Paraquedas",
            "dkva_parachute",
            default_parachute,
            opcoes=parachute_names,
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
        minimum_over_target = estado.campo(
            st.number_input,
            "Altura mínima sobre o alvo (ft)",
            "dkva_min_over_target",
            1500.0,
            min_value=0.0,
            step=100.0,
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
    l1, l2 = st.columns(2)
    with l1:
        selected_va = estado.campo(
            st.multiselect,
            "Camadas do velame (mb)",
            "dkva_selected_va",
            va_layers,
            depende_de=tuple(va_layers),
            opcoes=va_layers,
        )
    with l2:
        selected_ql = estado.campo(
            st.multiselect,
            "Camadas da queda livre (mb)",
            "dkva_selected_ql",
            ql_layers,
            depende_de=tuple(ql_layers),
            opcoes=ql_layers,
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

    declination_source = st.session_state.get("declinacao")
    declination_default = float(
        st.session_state.get("declinacao_usada", st.session_state.get("declinacao", 0.0)) or 0.0
    )
    declination = float(
        estado.valor("dkva_declination", declination_default, declination_source) or 0.0
    )
    landing_direction, landing_speed = _dkva_pouso(wind_df, weighted_direction)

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

    try:
        va_headwind_m, ql_m, va_summary, ql_summary, trace, resultants = _dkva_distancias(
            classified, va_layers, ql_layers, selected_va, selected_ql, classes, profile,
            va_summary, ql_summary, target_ft, command_ft, launch_ft, minimum_over_target,
            va_speed, glide,
        )
    except ValueError as exc:
        st.error(str(exc))
        return
    if trace:
        st.markdown("#### Memória de cálculo por trecho")
        st.dataframe(pd.concat(trace), hide_index=True, use_container_width=True)
    for name, (total, azimuth, speed, count) in resultants.items():
        st.warning(
            f"Dog Leg em {name}: {count} trechos. Resultante vetorial {total:.1f} m / "
            f"{azimuth:03.0f}° V. O mapa, o KMZ, as proas e o arrasto usam a resultante "
            f"(velocidade exibida: média ponderada pela espessura, {speed:.1f} kt)."
        )

    st.markdown("#### Aeronave e processo")
    p1, p2, p3, p4 = st.columns(4)
    aircraft_names = list(AIRCRAFT)
    with p1:
        aircraft = estado.campo(
            st.selectbox, "Aeronave", "dkva_aircraft", "C-105", opcoes=aircraft_names
        )
    with p2:
        aircraft_speed = estado.campo(
            st.number_input,
            "Velocidade de lançamento (m/s)",
            f"dkva_air_speed_{aircraft}",
            float(AIRCRAFT[aircraft]["speed_ms"]),
            min_value=1.0,
            step=1.0,
        )
    with p3:
        drag_m = estado.campo(
            st.number_input,
            "Arrasto da aeronave (m)",
            f"dkva_drag_{aircraft}",
            float(AIRCRAFT[aircraft]["drag_m"]),
            min_value=0.0,
            step=10.0,
        )
    with p4:
        blocks = estado.campo(
            st.number_input, "NB — número de blocos", "nb_dkva", 7, min_value=1, step=1
        )
    p5, p6, p7, p8 = st.columns(4)
    with p5:
        interval = estado.campo(
            st.number_input, "I — intervalo entre blocos (s)", "ib_dkva", 3.0,
            min_value=0.0, step=0.5,
        )
    with p6:
        declination = estado.campo(
            st.number_input,
            "Declinação magnética WMM / manual (°)",
            "dkva_declination",
            declination_default,
            depende_de=declination_source,
            step=0.1,
            help="Oeste negativo. A proa magnética é calculada como verdadeiro − declinação.",
        )
        st.caption(
            "Fonte: declinação geomag salva pelo app ou sobrescrita manualmente. "
            "O pacote instalado contém WMM-2015; a comparação com o NCEI não foi concluída "
            "(o endpoint exige chave). Nenhum modelo foi atualizado."
        )
    with p7:
        gdh = estado.campo(st.text_input, "GDH da missão (Zulu, opcional)", "dkva_gdh", "")
    with p8:
        launch_type = estado.campo(
            st.radio,
            "Tipo de lançamento",
            "tipo_lanc_dkva_radio",
            LAUNCH_TYPES[0],
            opcoes=LAUNCH_TYPES,
            horizontal=False,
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
        edited = estado.tabela(
            editor_key,
            editor_initial,
            depende_de=tuple(
                (spec["id"], round(float(spec["azimuth"]), 6), round(float(spec["distance_m"]), 6))
                for spec in specs
            ),
            hide_index=True,
            use_container_width=True,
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
    all_geometries, point_records_by_type = _dkva_geometrias(
        lat, lon, va_headwind_m, ql_m, va_direction, ql_direction, dispersion_full, drag_m,
        margin_for_specs, all_overrides, entry_headings, aircraft_speed, declination,
    )
    segments = all_geometries[launch_type]["segments"]
    st.dataframe(_geometry_table(segments), hide_index=True, use_container_width=True)
    selected_point_records = point_records_by_type[launch_type]
    bc_ps = "PS BC 1"
    if launch_type == "Boca do Cone":
        bc_ps = estado.campo(
            st.radio,
            "Ponto BC integrado ao Folder/DAA",
            "dkva_bc_ps_selected",
            "PS BC 1",
            opcoes=["PS BC 1", "PS BC 2"],
            horizontal=True,
        )
    selected_point = _dkva_ponto_selecionado(launch_type, selected_point_records, bc_ps)
    point_rows = _dkva_linhas_ps(
        selected_point_records, va_direction, va_direction_magnetic, ql_direction,
        ql_direction_magnetic, landing_direction, landing_direction_magnetic, navigation_magnetic,
    )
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
    map_type = estado.campo(
        st.selectbox, "Geometria exibida no mapa", "dkva_map_type", "Todos",
        opcoes=["Todos"] + LAUNCH_TYPES,
    )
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
    selected = estado.campo(
        st.selectbox,
        "Aeródromo conhecido",
        "dkva_known_airfield",
        "Personalizado / Outro",
        opcoes=list(saved_aerodromes),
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

    # Sem st.form: o texto digitado precisa ficar salvo mesmo sem clicar em buscar.
    with st.container(border=True):
        query = estado.campo(
            st.text_input, "Buscar aeródromo/localidade de partida", "dkva_airfield_query", ""
        )
        search_clicked = st.button("Buscar local do aeródromo", key="dkva_airfield_search_btn")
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
    st.session_state.setdefault("lat_aerodromo_partida", float(st.session_state.get("lat", 0.0)))
    st.session_state.setdefault("lon_aerodromo_partida", float(st.session_state.get("lon", 0.0)))
    a1, a2 = st.columns(2)
    with a1:
        airfield_lat = estado.espelho(
            st.number_input,
            "Latitude do aeródromo",
            f"dkva_airfield_lat_{revision}",
            "lat_aerodromo_partida",
            step=0.0001,
            format="%.6f",
        )
    with a2:
        airfield_lon = estado.espelho(
            st.number_input,
            "Longitude do aeródromo",
            f"dkva_airfield_lon_{revision}",
            "lon_aerodromo_partida",
            step=0.0001,
            format="%.6f",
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


def _rationale(member, launch_type, previous=None, height=None):
    if member["ordem"] < member.get("ordem_doutrinaria", member["ordem"]):
        return f"Ordem ajustada pela altura de comandamento ({height} ft)."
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


JUMP_SITUATIONS = [
    "Desportivo — adestramento Bda Inf Pqdt",
    "Operacional",
    "Operacional armado e equipado",
]


def _velame_do_slop(antes, depois):
    """Tabela com o velame preenchido para quem acabou de passar a SLOP, ou None."""
    def linhas(frame):
        return frame.astype(object).where(pd.notna(frame), None).to_dict("index")

    novos = [
        rotulo for rotulo in rows_turned_slop(linhas(antes), linhas(depois))
        if depois.at[rotulo, "velame"] != VELAME_SLOP
    ]
    if not novos:
        return None
    ajustada = depois.copy()
    ajustada["velame"] = ajustada["velame"].astype(object)
    ajustada.loc[novos, "velame"] = VELAME_SLOP
    return ajustada


def _membros(members_df):
    members = members_df.astype(object).where(pd.notna(members_df), None).to_dict("records")
    members = [m for m in members if str(m.get("identificacao") or "").strip()]
    identity_counts = {}
    for member in members:
        identity = str(member["identificacao"]).strip()
        occurrence = identity_counts.get(identity, 0)
        identity_counts[identity] = occurrence + 1
        member["_member_key"] = (identity, occurrence)
    return members


def _incompletos(members):
    return [
        member["identificacao"]
        for member in members
        if not member.get("categoria")
        or not member.get("trabalho_ql")
        or not member.get("velame")
        or member.get("peso_kg") is None
    ]


def _completos(members):
    missing = set(_incompletos(members))
    return [member for member in members if member["identificacao"] not in missing]


def _ordenados(members, launch_type, jump_situation):
    ordered = sort_team(members, launch_type)
    for member in ordered:
        member["_minimum"] = max(
            CATEGORY_MINIMUMS.get(member["categoria"], 0),
            _member_minimum(member, jump_situation),
        )
    return ordered


def _maximo(text):
    try:
        number = int(str(text).strip())
    except ValueError:
        return None
    return number if number >= 1 else None


def _ordem_preliminar(ordered):
    return [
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
    ]


def _resumo_passagem(number, group, interval, aircraft_speed):
    blocks = max(member["bloco_numero"] for member in group)
    return {
        "Passagem": number,
        "Saltadores": len(group),
        "Blocos (NB)": blocks,
        "Último bloco sai em (s)": (blocks - 1) * interval,
        "Dispersão NB·I·V (m)": round(dispersion_distance(blocks, interval, aircraft_speed)),
    }


def _comandamento(member, edits):
    """Valor do campo de altura: o informado pelo MSL ou, sem edicao, o minimo aplicavel."""
    return int(edits.get(member["_member_key"], int(member["_minimum"])))


ORDEM_APLICADA = "equipes_ordem_aplicada"  # alturas no ultimo clique em "Aplicar ordem"


def _por_altura(placed, edits, applied):
    return order_by_command(
        placed, lambda member: applied.get(member["_member_key"], _comandamento(member, edits))
    )


def _em_ordem_de_saida(placed, edits, launch_type):
    """Unica ordenacao usada pela tela, pela exportacao e pelo relatorio.

    Fora do Nariz, ou antes de "Aplicar ordem", vale a ordem doutrinaria.
    """
    applied = st.session_state.get(ORDEM_APLICADA)
    if launch_type != "Nariz" or applied is None:
        return [{**member, "ordem_doutrinaria": member["ordem"]} for member in placed]
    return _por_altura(placed, edits, applied)


def _ordem_pendente(doctrine, shown, edits, launch_type):
    """True quando as alturas atuais pedem uma ordem diferente da mostrada."""
    if launch_type != "Nariz":
        return False
    wanted = _por_altura(doctrine, edits, {})
    return [m["_member_key"] for m in wanted] != [m["_member_key"] for m in shown]


def _aplicar_ordem(placed):
    edits = st.session_state.get("equipes_commandamento_edits", {})
    st.session_state[ORDEM_APLICADA] = {
        member["_member_key"]: _comandamento(member, edits) for member in placed
    }


def sugerir_maximo(members, launch_type, interval, aircraft_name, weighted_direction):
    """Maximo sugerido por passagem, com o alcance calculado como na aba DKVA."""
    edits = st.session_state.get("equipes_commandamento_edits", {})
    team = [{
        "identificacao": member["identificacao"], "velame": member["velame"],
        "altura_comandamento_ft": _comandamento(member, edits),
    } for member in members]

    def reach(model, height):
        try:
            result = calcular_dkva(weighted_direction, parachute=model, command_ft=float(height))
        except SecaoIndisponivel as exc:
            raise ValueError(str(exc)) from exc
        return result["latest"]["va_m"], result["margin_m"]

    return suggest_max_per_passage(
        team, launch_type, float(interval), float(AIRCRAFT[aircraft_name]["speed_ms"]), reach,
    )


def texto_da_sugestao(suggestion, interval, aircraft_name):
    if suggestion["maximo"] is None:
        return f"Máximo sugerido indisponível — {suggestion['motivo']}"
    speed = AIRCRAFT[aircraft_name]["speed_ms"]
    return (
        f"Máximo sugerido por passagem: **{suggestion['maximo']}** saltadores, um por bloco "
        f"(modelo de apoio — validar com o MSL). Limita: {suggestion['limitante']} "
        f"({suggestion['velame']}, comandamento {suggestion['altura_ft']} ft), velame aberto "
        f"{suggestion['va_m']:.0f} m; dispersão máxima {math.floor(suggestion['dispersao_m'])} m "
        f"÷ ({interval:g} s × {speed:g} m/s)."
    )


def alertas_da_sugestao(suggestion, rows_summary):
    """Passagens com mais blocos do que o sugerido para todos alcancarem a area de pouso."""
    if suggestion is None or suggestion["maximo"] is None:
        return {}
    return {
        item["Passagem"]: (
            f"{item['Blocos (NB)']} blocos, acima dos {suggestion['maximo']} sugeridos para todos "
            "alcançarem a área de pouso."
        )
        for item in rows_summary if item["Blocos (NB)"] > suggestion["maximo"]
    }


def _linha_saltador(number, member, edits, launch_type, interval, previous):
    minimum = int(member["_minimum"])
    value = _comandamento(member, edits)
    ordered_by = member.get("altura_ordem_ft")
    if previous is not None and previous.get("altura_ordem_ft") != ordered_by:
        previous = None  # o desempate por peso so vale entre alturas iguais
    return {
        "Passagem": number,
        "Bloco": member["bloco_numero"],
        "Ordem": member["ordem"],
        "Saída (s)": (member["bloco_numero"] - 1) * interval,
        "Identificação": member["identificacao"],
        "Categoria": member["categoria"],
        "Trabalho QL": member["trabalho_ql"],
        "Velame": member["velame"],
        "Peso (kg)": member["peso_kg"],
        "Mínimo aplicável (ft)": minimum,
        "Sugerido (ft AGL)": member["sugerido_ft"],
        "Altura comandamento (ft AGL)": value,
        "Situação": "ABAIXO DO MÍNIMO" if value < minimum else "OK",
        "Justificativa": _rationale(member, launch_type, previous, ordered_by),
    }


def _valores_passagem(group, rows):
    return [
        {
            "identificacao": member["identificacao"],
            "altura_comandamento_ft": row["Altura comandamento (ft AGL)"],
            "minimum_ft": row["Mínimo aplicável (ft)"],
            "bloco": str(member["bloco_numero"]),
            "tandem": bool(member.get("tandem")),
        }
        for member, row in zip(group, rows)
    ]


def _alertas_passagem(values, launch_type, exit_height):
    # No Nariz, comandar mais baixo que quem sai antes nao e erro: basta aplicar a ordem.
    order_alerts = [] if launch_type == "Nariz" else check_launch_order(values, launch_type)
    return order_alerts + [
        error for error in validate_command_height_edits(values, exit_height)
        if "abaixo do mínimo" not in error
    ]


def calcular_equipes():
    """Mesma divisao da aba Divisão das Equipes a partir do armazenamento central."""
    table = estado.preenchido("equipes_membros")
    members = [] if table is None else _membros(table)
    if not members:
        raise SecaoIndisponivel("Nenhum saltador na tabela da aba Divisão das Equipes.")
    missing = _incompletos(members)
    members = _completos(members)
    if not members:
        raise SecaoIndisponivel(
            "Complete categoria, trabalho, velame e peso para: " + ", ".join(missing)
        )
    launch_type = estado.valor("equipes_tipo_lancamento", LAUNCH_TYPES[0])
    situation = estado.valor("equipes_situacao", JUMP_SITUATIONS[0])
    exit_height = estado.valor(
        "equipes_altura_saida", int(st.session_state.get("altura_saida_ft", 10300)),
        estado.preenchido("missao__saida"),
    )
    interval = float(estado.valor("equipes_intervalo", 3.0))
    aircraft = estado.valor("equipes_aeronave", "C-105")
    count = int(estado.valor("equipes_numero_passagens", 0))
    maximum = _maximo(estado.valor("equipes_max_passagem_text", ""))
    ordered = _ordenados(members, launch_type, situation)
    result = {
        "tipo": launch_type, "situacao": situation, "altura_saida": exit_height,
        "intervalo": interval, "aeronave": aircraft, "maximo": maximum, "passagens": count,
        "linhas": [], "resumo": [], "alertas": [], "preliminar": None, "ordem_pendente": False,
        "membros": members, "incompletos": missing,
    }
    if maximum is None and not count:
        result["preliminar"] = _ordem_preliminar(ordered)
        return result
    edits = st.session_state.get("equipes_commandamento_edits", {})
    doctrine = plan_passages(
        members, launch_type, int(estado.valor("equipes_altura_base", 5500)),
        max_per_passage=maximum, passage_count=count or None,
    )
    placed = _em_ordem_de_saida(doctrine, edits, launch_type)
    result["ordem_pendente"] = _ordem_pendente(doctrine, placed, edits, launch_type)
    passages = {}
    for member in placed:
        passages.setdefault(member["passagem_atribuida"], []).append(member)
    speed = float(AIRCRAFT[aircraft]["speed_ms"])
    for number, group in passages.items():
        rows, previous = [], None
        for member in group:
            rows.append(_linha_saltador(number, member, edits, launch_type, interval, previous))
            previous = member
        result["linhas"] += rows
        result["resumo"].append(_resumo_passagem(number, group, interval, speed))
        if maximum is not None and len(group) > maximum:
            result["alertas"].append(
                f"{number}ª passagem com {len(group)} saltadores, acima do máximo de {maximum}."
            )
        result["alertas"] += [
            f"{number}ª passagem — {alert}"
            for alert in _alertas_passagem(_valores_passagem(group, rows), launch_type, exit_height)
        ]
    return result


def _usar_sugestao(number):
    estado.definir("equipes_max_passagem_text", str(number))


def render_teams(weighted_direction):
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
        launch_type = estado.campo(
            st.selectbox, "Tipo de lançamento", "equipes_tipo_lancamento", LAUNCH_TYPES[0],
            opcoes=LAUNCH_TYPES,
        )
    with c2:
        jump_situation = estado.campo(
            st.selectbox,
            "Tipo de salto",
            "equipes_situacao",
            JUMP_SITUATIONS[0],
            opcoes=JUMP_SITUATIONS,
        )
    with c3:
        exit_height = estado.campo(
            st.number_input,
            "Altura de saída (ft AGL)",
            "equipes_altura_saida",
            int(st.session_state.get("altura_saida_ft", 10300)),
            depende_de=estado.preenchido("missao__saida"),
            min_value=0,
            step=100,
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
    members_df = estado.tabela(
        "equipes_membros",
        initial,
        ajustar=_velame_do_slop,
        num_rows="dynamic",
        hide_index=True,
        use_container_width=True,
        column_config={
            "identificacao": st.column_config.TextColumn("Nome / identificação", required=True),
            "categoria": st.column_config.SelectboxColumn("Categoria", options=categories),
            "trabalho_ql": st.column_config.SelectboxColumn("Trabalho em QL", options=WORK_SCALE),
            "velame": st.column_config.SelectboxColumn("Velame", options=CANOPY_SCALE),
            "peso_kg": st.column_config.NumberColumn("Peso (kg)", min_value=1.0, step=1.0),
            "tandem": st.column_config.CheckboxColumn("Tandem", default=False),
            "bloco": st.column_config.TextColumn("Bloco"),
            "passagem": st.column_config.NumberColumn("Passagem (manual)", min_value=1, step=1),
        },
    )
    input_members = _membros(members_df)
    d1, d2 = st.columns(2)
    max_passage_text = estado.campo(
        d1.text_input,
        "Máximo de saltadores por passagem (informado pelo MSL)",
        "equipes_max_passagem_text",
        "",
        placeholder="Obrigatório para atribuir passagens e alturas",
    )
    passage_count = estado.campo(
        d2.number_input,
        "Número de passagens (0 = dividir pela capacidade)",
        "equipes_numero_passagens",
        0,
        min_value=0,
        step=1,
    )
    d3, d4 = st.columns(2)
    interval = estado.campo(
        d3.number_input, "Intervalo entre blocos (s)", "equipes_intervalo", 3.0,
        min_value=0.0, step=0.5,
    )
    aircraft_names = list(AIRCRAFT)
    aircraft = estado.campo(
        d4.selectbox, "Aeronave da passagem", "equipes_aeronave", "C-105",
        opcoes=aircraft_names,
    )
    base_command = estado.campo(
        st.number_input,
        "Altura-base de comandamento (ft AGL) [A CONFIRMAR]",
        "equipes_altura_base",
        5500,
        min_value=0,
        step=500,
        help="Premissa editável; a altura final nunca será menor que o mínimo individual.",
    )

    suggestion = None
    complete = _completos(input_members)
    if complete:
        _ordenados(complete, launch_type, jump_situation)  # preenche o minimo de cada um
        suggestion = sugerir_maximo(complete, launch_type, interval, aircraft, weighted_direction)
        st.markdown(texto_da_sugestao(suggestion, float(interval), aircraft))
        if suggestion["maximo"]:
            st.button(
                "Usar o máximo sugerido", key="equipes_usar_sugerido",
                on_click=_usar_sugestao, args=(suggestion["maximo"],),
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

    missing = _incompletos(input_members)
    if missing:
        # quem esta incompleto fica fora da divisao ate ser preenchido
        st.error("Complete categoria, trabalho, velame e peso para: " + ", ".join(missing))
        input_members = _completos(input_members)
        if not input_members:
            return

    ordered = _ordenados(input_members, launch_type, jump_situation)

    max_per_passage = _maximo(max_passage_text)
    if max_per_passage is None and (max_passage_text.strip() or not passage_count):
        st.error("Informe um máximo por passagem válido (ou o número de passagens).")

    if max_per_passage is None and not passage_count:
        st.markdown("#### Ordem preliminar (passagens e alturas pendentes)")
        st.dataframe(pd.DataFrame(_ordem_preliminar(ordered)), hide_index=True, use_container_width=True)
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
        float(interval), float(AIRCRAFT[aircraft]["speed_ms"]), suggestion,
    )


def _command_key(member_key):
    return f"equipes_cmd_{member_key[0]}_{member_key[1]}"


def _store_command(member_key):
    edits = dict(st.session_state.get("equipes_commandamento_edits", {}))
    edits[member_key] = st.session_state[_command_key(member_key)]
    st.session_state.equipes_commandamento_edits = edits


def _render_passages(placed, launch_type, exit_height, max_per_passage, interval, aircraft_speed,
                     suggestion=None):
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
        st.session_state.pop(ORDEM_APLICADA, None)
        st.rerun()
    if b2.button("Voltar ao mínimo aplicável", key="equipes_reset_commandamento"):
        st.session_state.equipes_commandamento_edits = {}
        st.session_state.pop(ORDEM_APLICADA, None)
        st.rerun()

    doctrine = placed
    if launch_type == "Nariz":
        st.button(
            "Aplicar ordem", key="equipes_aplicar_ordem", type="primary",
            on_click=_aplicar_ordem, args=(doctrine,),
        )
    current = st.session_state.get("equipes_commandamento_edits", {})
    placed = _em_ordem_de_saida(doctrine, current, launch_type)
    pending = _ordem_pendente(doctrine, placed, current, launch_type)
    if pending:
        st.info(
            "Alturas de comandamento alteradas: clique em Aplicar ordem para que quem comanda "
            "mais baixo saia primeiro."
        )
    passages = {}
    for member in placed:
        passages.setdefault(member["passagem_atribuida"], []).append(member)
    export_rows = []
    summary = []
    widths = [0.6, 0.6, 2, 1.5, 1.7, 1.1, 1.1, 1.6]
    for number, group in passages.items():
        summary.append(_resumo_passagem(number, group, interval, aircraft_speed))
        st.markdown(f"##### {number}ª passagem")
        if max_per_passage is not None and len(group) > max_per_passage:
            st.error(
                f"{number}ª passagem com {len(group)} saltadores, acima do máximo de {max_per_passage}."
            )
        if any(member["ordem"] != member["ordem_doutrinaria"] for member in group):
            st.caption("Ordem ajustada pela altura de comandamento; alturas iguais seguem a doutrina.")
        too_many = alertas_da_sugestao(suggestion, summary[-1:]).get(number)
        header = st.columns(widths)
        for column, title in zip(header, [
            "Bloco", "Saída (s)", "Identificação", "Categoria", "Trabalho / velame",
            "Mínimo aplicável (ft)", "Sugerido (ft)", "Altura de comandamento (ft)",
        ]):
            column.caption(title)
        below = []
        rows = []
        previous = None
        edits = st.session_state.get("equipes_commandamento_edits", {})
        for member in group:
            member_key = member["_member_key"]
            widget_key = _command_key(member_key)
            minimum = int(member["_minimum"])
            value = _comandamento(member, edits)
            st.session_state[widget_key] = value
            is_below = value < minimum
            # a chave acompanha o saltador, nao a linha em que ele esta
            saltador = hashlib.md5(repr(member_key).encode("utf-8")).hexdigest()[:10]
            container_key = f"cmd_{'abaixo' if is_below else 'ok'}_{saltador}"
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
            rows.append(_linha_saltador(number, member, edits, launch_type, interval, previous))
            export_rows.append(rows[-1])
            previous = member
        if below:
            st.error("Comandamento ABAIXO DO MÍNIMO — corrija: " + "; ".join(below))
        alerts = _alertas_passagem(_valores_passagem(group, rows), launch_type, exit_height)
        if too_many:
            alerts.append(too_many)
        for alert in alerts:
            st.warning(f"{number}ª passagem — {alert}")
        if not below and not alerts and not pending:
            st.success(
                f"{number}ª passagem sem alertas nas regras configuradas; "
                "confirme a doutrina e as restrições da ZL."
            )
        with st.expander(f"Justificativas da {number}ª passagem"):
            for row in export_rows[-len(group):]:
                st.write(f"{row['Identificação']}: {row['Justificativa']}")

    st.markdown("#### Resumo por passagem")
    st.dataframe(pd.DataFrame(summary), hide_index=True, use_container_width=True)

    st.session_state.equipes_resultado = export_rows
    st.caption("Para imprimir o briefing, use o botão de exportação em Excel no fim da página.")


DAA_EQUIPMENT = ["Cypres", "Vigil", "Cypres Militar", "Vigil Militar"]


def _daa_calculo(dep_ft, pouso_ft, ps_ft, equipment, qfe):
    """Resultados do Ajuste de DAA; campos sem dados ficam None."""
    result = {
        "qfe": qfe, "isa": False, "ajuste_altimetro": None, "cypres": None, "vigil": None,
        "militar_qfe": None, "qnh_intermediario": None, "qnh_par": None, "alt_ps": None,
    }
    if qfe is None or qfe <= 0:
        result["qfe"] = None if ps_ft is None else float(isa_pressure_hpa(ps_ft))
        result["isa"] = ps_ft is not None
    if dep_ft is not None and pouso_ft is not None:
        result["ajuste_altimetro"] = altimeter_adjustment(dep_ft, pouso_ft)
    if equipment == "Cypres" and ps_ft is not None and dep_ft is not None:
        result["cypres"] = cypres_adjustment(ps_ft, dep_ft)
    elif equipment == "Vigil" and ps_ft is not None and dep_ft is not None:
        result["vigil"] = vigil_adjustment(ps_ft, dep_ft)
    elif equipment == "Cypres Militar":
        result["militar_qfe"] = result["qfe"]
    elif equipment == "Vigil Militar" and result["qfe"] is not None and ps_ft is not None:
        result["qnh_intermediario"] = result["qfe"] + ps_ft / 27
        result["qnh_par"] = round_qnh_to_even(result["qnh_intermediario"])
        result["alt_ps"] = round_vigil_military_ps_altitude(ps_ft)
    return result


def calcular_daa():
    """Mesmos valores da aba Ajuste de DAA a partir do armazenamento central."""
    state = st.session_state

    def field(key, source):
        value = state.get(source)
        return estado.valor(key, None if value is None else float(value))

    dep_ft = field("daa_dep_ft", "altitude_aerodromo_partida_ft")
    pouso_ft = field("daa_pouso_ft", "altitude_ft")
    ps_ft = field("daa_ps_ft", "altitude_consulta_ft")
    qfe = field("daa_qfe_hpa", "qfe_consulta_hpa")
    equipment = estado.valor("daa_equipment", DAA_EQUIPMENT[0])
    return {
        "dep_ft": dep_ft, "pouso_ft": pouso_ft, "ps_ft": ps_ft, "qfe_informado": qfe,
        "equipamento": equipment, **_daa_calculo(dep_ft, pouso_ft, ps_ft, equipment, qfe),
    }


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
                estado.esquecer("daa_ps_ft")
            if new_qfe is not None:
                st.session_state.qfe_consulta_hpa = float(new_qfe)
                qfe_default = float(new_qfe)
                estado.esquecer("daa_qfe_hpa")
            if new_altitude is None and new_qfe is None:
                st.error("A consulta não retornou altitude nem QFE. Informe valores manualmente.")

    def number(column_widget, label, key, source, **kwargs):
        return estado.campo(
            column_widget, label, key, None if source is None else float(source), **kwargs
        )

    def origin(key, source, name):
        if estado.preenchido(key) is not None or source is None:
            return "digitado"
        return name

    c1, c2, c3 = st.columns(3)
    with c1:
        dep_ft = number(
            st.number_input, "Altitude do aeródromo de decolagem — Dep (ft AMSL)",
            "daa_dep_ft", dep_default, step=10.0,
        )
        source_dep = origin("daa_dep_ft", dep_default, "app (aeródromo)")
    with c2:
        pouso_ft = number(
            st.number_input, "Altitude da área de pouso (ft AMSL)",
            "daa_pouso_ft", pouso_default, step=10.0,
        )
        source_pouso = origin("daa_pouso_ft", pouso_default, "app (alvo)")
    with c3:
        ps_ft = number(
            st.number_input, "Altitude do ponto de saída — PS (ft AMSL)",
            "daa_ps_ft", ps_default, step=10.0,
        )
        source_ps = origin("daa_ps_ft", ps_default, "consulta do app")
    st.caption(f"Fontes preenchidas: Dep — {source_dep}; Pouso — {source_pouso}; PS — {source_ps}.")

    equipment = estado.campo(
        st.selectbox,
        "Equipamento",
        "daa_equipment",
        DAA_EQUIPMENT[0],
        opcoes=DAA_EQUIPMENT,
    )
    qfe = number(
        st.number_input,
        "QFE do PS (hPa), opcional",
        "daa_qfe_hpa",
        qfe_default,
        min_value=0.0,
        step=0.1,
        help="Se vazio, será usada a estimativa ISA e exibido um aviso.",
    )
    result = _daa_calculo(dep_ft, pouso_ft, ps_ft, equipment, qfe)
    effective_qfe = result["qfe"]
    if result["isa"]:
        st.warning("Estimativa ISA — confirmar com a calculadora Cypres ou dado de pressão real.")
    elif effective_qfe is None:
        st.warning("Informe a altitude do PS para estimar QFE pela atmosfera ISA.")

    altimeter = result["ajuste_altimetro"]
    if altimeter is not None:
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
        if result["cypres"] is not None:
            st.metric("Ajuste Cypres", f"{result['cypres']:+.0f} ft")
            st.caption(f"Δ = PS − Dep = {ps_ft:.0f} − {dep_ft:.0f} = {ps_ft - dep_ft:+.0f} ft; teto em passos de 30 ft.")
        else:
            st.info("Informe as altitudes de PS e Dep para calcular o ajuste Cypres.")
    elif equipment == "Vigil":
        if result["vigil"] is not None:
            st.metric("Ajuste Vigil", f"{result['vigil']:+.0f} ft")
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
        if result["qnh_par"] is not None:
            st.metric("Vigil Militar — QNH PS", f"{result['qnh_par']} hPa")
            st.metric("Vigil Militar — Alt PS", f"+{result['alt_ps']:.0f} ft")
            st.caption(f"QNH intermediário {result['qnh_intermediario']:.1f} hPa → par mais próximo; Alt PS arredondada para cima em passos de 300 ft.")
        else:
            st.info("Informe QFE ou altitude PS para calcular QNH e Alt PS.")
