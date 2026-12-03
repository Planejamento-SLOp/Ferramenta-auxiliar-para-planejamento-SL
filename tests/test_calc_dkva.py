from calc_dkva import (
    CANOPY_CATALOG, arithmetic_mean, circular_mean, mean_wind, va_distance,
    free_fall_distance, dispersion_distance, safety_margin,
    destination, normalize_azimuth, launch_segment_specs,
    calculate_launch_geometry, va_sensitivity, true_to_magnetic_azimuth,
    magnetic_to_true_azimuth, navigation_axis_magnetic,
    launch_entry_headings, azimuth_and_distance, one_minute_out,
    coordinate_to_gms, vertical_speed_fps, vertical_speed_mps,
)
from kml_export import export_kmz, export_kmz_folders
from planning_ui import (
    _launch_folder_name,
    _initial_canopy_frame,
    _migrate_legacy_canopy_catalog,
    _migrate_legacy_segment_overrides,
    _overrides_from_editor,
    _placemarks_for_geometry,
    _ps_records_for_geometry,
)
import io
import pandas as pd
import pytest
import zipfile


def test_va_calculation():
    assert round(va_distance(5500, 1500, 17, 23.69, 3.5, 0.75)) == 904


def test_free_fall_calculation():
    assert free_fall_distance(8.33, 10300, 5500) == pytest.approx(119.95)


def test_dispersions():
    assert dispersion_distance(7, 3, 70) == 1470
    assert dispersion_distance(7, 3, 70) / 2 == 735


def test_safety_margin():
    assert safety_margin(999) == 200
    assert safety_margin(1000) == 400
    assert safety_margin(2500) == 800
    assert safety_margin(3999) == 1000
    assert safety_margin(4000) == 0
    assert safety_margin(4500) == 0


def test_north_crossing_alert():
    result = mean_wind([350, 10], [10, 10])
    assert result["circular_direction"] == 0
    # Manual do MSL, Tab 6-25: soma 360 no 1o quadrante antes da media
    assert result["arithmetic_direction"] == 360
    assert result["corrected_indices"] == [1]


def test_destination_model():
    lat, lon = destination(-22.474983, -44.477361, 1110, 350)
    assert abs(lat - (-22.465111492985084)) < 0.000001
    assert abs(lon - (-44.4792337717187)) < 0.000001
    assert normalize_azimuth(-1) == 359


def test_magnetic_bearings_match_planilha_case():
    # Planilha (Resende): M19 = 319, N22 = 19 (oeste digitado positivo)
    # -> M31 = 340, M32 = 160, M33 = 070, M34 = 250, M35 = 158.
    # No app a mesma declinação é -19 (oeste negativo).
    assert true_to_magnetic_azimuth(319, -19) == 338
    assert magnetic_to_true_azimuth(340, -19) == 321
    assert navigation_axis_magnetic(319, -19) == 158
    assert launch_entry_headings(319, -19) == {
        "Nariz": [340],
        "Cauda": [160],
        "Boca do Cone": [70, 250],
    }


def test_one_minute_out_is_opposite_true_entry_heading():
    result = one_minute_out(-22.4, -44.4, 70, 340, -19)
    bearing, distance = azimuth_and_distance(
        -22.4,
        -44.4,
        *result["coordinate"],
    )
    assert result["distance_m"] == 4200
    assert distance == pytest.approx(4200, abs=0.01)
    assert bearing == pytest.approx(141, abs=0.01)
    assert "S" in coordinate_to_gms(*result["coordinate"])
    assert "O" in coordinate_to_gms(*result["coordinate"])


def test_ps_records_include_one_minute_out_for_each_launch_heading():
    target = (-22.4, -44.4)
    entries = launch_entry_headings(319, -19)
    for kind, expected_entries in entries.items():
        specs = launch_segment_specs(
            kind,
            va_m=826,
            ql_m=120,
            va_az=319,
            ql_az=319,
            dispersion_m=1470,
            drag_m=300,
            safety_m=200,
        )
        segments, _ = calculate_launch_geometry(*target, specs)
        records = _ps_records_for_geometry(
            kind,
            segments,
            target,
            entries,
            aircraft_speed_ms=70,
            declination=-19,
        )

        assert [record["entry_heading_magnetic"] for record in records] == expected_entries
        assert len(records) == len(expected_entries)
        for record in records:
            bearing, distance = azimuth_and_distance(
                *record["coordinates"],
                *record["one_minute_out"],
            )
            assert distance == pytest.approx(4200, abs=0.01)
            assert bearing == pytest.approx(
                (record["entry_heading_true"] + 180) % 360,
                abs=0.01,
            )
            assert record["ps_gms"] == coordinate_to_gms(*record["coordinates"])
            assert record["one_minute_out_gms"] == coordinate_to_gms(
                *record["one_minute_out"]
            )


def test_boca_do_cone_kmz_contains_both_ps_one_minute_outs_and_metadata():
    target = (-22.4, -44.4)
    entries = launch_entry_headings(319, -19)
    specs = launch_segment_specs(
        "Boca do Cone",
        va_m=826,
        ql_m=120,
        va_az=319,
        ql_az=319,
        dispersion_m=1470,
        drag_m=300,
        safety_m=200,
    )
    segments, _ = calculate_launch_geometry(*target, specs)
    points = _ps_records_for_geometry(
        "Boca do Cone",
        segments,
        target,
        entries,
        aircraft_speed_ms=70,
        declination=-19,
    )
    context = {
        "va_direction_true": 319,
        "va_direction_magnetic": 338,
        "ql_direction_true": 310,
        "ql_direction_magnetic": 329,
        "landing_direction_true": 320,
        "landing_direction_magnetic": 339,
        "navigation_magnetic": 158,
    }

    placemarks = _placemarks_for_geometry(
        "Boca do Cone",
        *target,
        segments,
        "1200",
        points,
        context,
        landing_direction=320,
        landing_speed=5.0,
    )
    one_out_points = [
        item for item in placemarks
        if item["type"] == "point" and item["name"].startswith("1' FORA")
    ]
    one_out_lines = [
        item for item in placemarks
        if item["type"] == "line" and item["style"] == "minuto_fora"
    ]
    description = next(
        item["description"] for item in placemarks
        if item["type"] == "point" and item["name"].startswith("PS BC 1")
    )

    assert _launch_folder_name("Boca do Cone", entries) == (
        "Lançamento Boca do Cone — ENTRADAS 070° (PS 1) / 250° (PS 2)"
    )
    assert len(one_out_points) == 2
    assert len(one_out_lines) == 2
    assert all(len(line["coordinates"]) == 2 for line in one_out_lines)
    assert "Entrada da aeronave: 070° M" in description
    assert "Eixo de navegação magnético: 158°" in description
    assert "Coordenada 1' fora (GMS):" in description
    assert "Coordenada 1' fora (GD):" in description


def test_canopy_vertical_speed_uses_requested_conversions():
    value_fps = vertical_speed_fps(23.69, 3.2)
    assert value_fps == pytest.approx(23.69 * 1.68781 / 3.2)
    assert vertical_speed_mps(23.69, 3.2) == pytest.approx(value_fps * 0.3048)


def test_vp300_uses_spreadsheet_glide_and_image_size():
    vp300 = next(item for item in CANOPY_CATALOG if item["model"] == "VP 300")

    assert vp300["size_ft2"] == 372
    assert vp300["glide"] == 3.2
    assert "G=3.20" in vp300["source"]


def test_catalog_sizes_are_populated_in_the_shared_technical_table():
    expected_sizes = {
        "Silhouette": 210,
        "Scorpion 190": 190,
        "Navigator": 260,
        "Merlin 260": 260,
        "Tandem": 372,
        "VP 300": 372,
    }
    catalog_sizes = {
        item["model"]: item["size_ft2"] for item in CANOPY_CATALOG
    }
    assert catalog_sizes == expected_sizes

    frame = _initial_canopy_frame()
    table_sizes = dict(zip(frame["Modelo"], frame["Tamanho (ft²)"]))
    assert table_sizes == {model: str(size) for model, size in expected_sizes.items()}


def test_existing_session_catalog_migrates_new_sizes_and_spreadsheet_glide():
    frame = _initial_canopy_frame()
    legacy_source = {
        "Scorpion 190": "Planilha PS ATLZ.xlsx, aba Parachutes",
        "Silhouette": "[A CONFIRMAR] — fonte técnica pública não localizada",
        "Merlin 260": "Planilha PS ATLZ.xlsx, aba Parachutes",
        "Navigator": "[A CONFIRMAR] — fonte técnica pública não localizada",
        "Tandem": (
            "Strong Parachutes DHT; múltiplos velames principais, "
            "sem V/G publicado"
        ),
    }
    for model, source in legacy_source.items():
        index = frame.index[frame["Modelo"] == model][0]
        frame.at[index, "Tamanho (ft²)"] = "[A CONFIRMAR]"
        frame.at[index, "Fonte"] = source

    vp300_index = frame.index[frame["Modelo"] == "VP 300"][0]
    frame.at[vp300_index, "G"] = "3.5"
    frame.at[vp300_index, "Fonte"] = (
        "Imagem 3 fornecida pelo usuário: 372 ft² e G=3.5; "
        "Planilha PS ATLZ.xlsx, aba Parachutes: V=23.69 kt e G=3.2 "
        "(G=3.2 substituído por G=3.5 conforme orientação do usuário)"
    )

    migrated = _migrate_legacy_canopy_catalog(frame)

    assert migrated.at[vp300_index, "G"] == "3.2"
    assert "G=3.20" in migrated.at[vp300_index, "Fonte"]
    assert migrated.at[vp300_index, "V (kt)"] == frame.at[vp300_index, "V (kt)"]
    for model, size in {
        "Scorpion 190": 190,
        "Silhouette": 210,
        "Merlin 260": 260,
        "Navigator": 260,
        "Tandem": 372,
    }.items():
        index = migrated.index[migrated["Modelo"] == model][0]
        assert migrated.at[index, "Tamanho (ft²)"] == str(size)


def test_geometry_for_all_launch_types_and_editable_segments():
    cases = [
        ("Nariz", 720, 200, {"dispersion": (720, 170), "drag": (300, 170), "limit": (300, 170)}),
        ("Cauda", 720, 200, {"drag": (300, 350), "last_drag": (300, 350)}),
        ("Boca do Cone", 720, 400, {"safety": (400, 170), "half_1": (360, 260), "drag_1": (300, 260), "half_2": (360, 80), "drag_2": (300, 80)}),
    ]
    for launch_type, dispersion, margin, expected in cases:
        specs = launch_segment_specs(
            launch_type, 1110, 531, 350, 298, dispersion, 300, safety_m=margin
        )
        segments, anchors = calculate_launch_geometry(
            -22.474983, -44.477361, specs
        )
        by_id = {segment["id"]: segment for segment in segments}
        for segment_id, (distance, azimuth) in expected.items():
            assert by_id[segment_id]["distance_m"] == distance
            assert by_id[segment_id]["azimuth"] == azimuth
        assert anchors["va"] == by_id["va"]["end_coord"]
        edited, _ = calculate_launch_geometry(
            -22.474983,
            -44.477361,
            specs,
            {"va": {"distance_m": 1200, "azimuth": 20}},
        )
        assert edited[0]["distance_m"] == 1200
        assert edited[0]["azimuth"] == 20


def test_legacy_default_segment_azimuths_migrate_without_overwriting_custom_values():
    legacy = {
        "Nariz": {
            "dispersion": {"distance_m": 2100, "azimuth": 350},
        },
        "Cauda": {
            "drag": {"distance_m": 300, "azimuth": 170},
            "last_drag": {"distance_m": 300, "azimuth": 44},
        },
        "Boca do Cone": {
            "half_1": {"distance_m": 1050, "azimuth": 80},
            "half_2": {"distance_m": 900, "azimuth": 260},
        },
    }

    migrated = _migrate_legacy_segment_overrides(legacy, 350)

    assert migrated["Nariz"]["dispersion"] == {
        "distance_m": 2100,
        "azimuth": 170,
    }
    assert migrated["Cauda"]["drag"]["azimuth"] == 350
    assert migrated["Cauda"]["last_drag"]["azimuth"] == 44
    assert migrated["Boca do Cone"]["half_1"]["azimuth"] == 260
    assert migrated["Boca do Cone"]["half_2"]["azimuth"] == 80
    assert migrated["Boca do Cone"]["half_2"]["distance_m"] == 900
    assert legacy["Nariz"]["dispersion"]["azimuth"] == 350


def test_sensitivity_table_matches_spreadsheet_shape():
    table = va_sensitivity(5500, 1500, 23.69, 3.2)
    assert len(table) == 21
    assert table[0]["Vento (kt)"] == 0
    assert table[-1]["Vento (kt)"] == 20
    assert table[0]["VA_Nariz (m)"] < table[0]["VA_VentoCauda (m)"]
    assert table[-1]["VA_Nariz (m)"] < table[-1]["VA_VentoCauda (m)"]


def test_kmz_has_folder_styles_and_coordinates():
    data = export_kmz(
        "Lançamento Nariz",
        [
            {"type": "point", "name": "ALVO", "coordinates": (-22.4, -44.4)},
            {
                "type": "line",
                "name": "VELAME ABERTO",
                "style": "velame",
                "coordinates": ((-22.4, -44.4), (-22.3, -44.3)),
            },
        ],
    )
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        kml = archive.read("doc.kml").decode("utf-8")
    assert "<Folder><name>Lançamento Nariz</name>" in kml
    assert "<color>ff0000ff</color>" in kml
    assert "<name>ALVO</name>" in kml
    assert "-44.4,-22.4,0" in kml


def test_combined_kmz_has_launch_folders_descriptions_and_magenta_line():
    data = export_kmz_folders(
        "Todos os lançamentos",
        [{
            "name": "Lançamento Nariz — ENTRADA 340°",
            "placemarks": [
                {
                    "type": "point",
                    "name": "PS NARIZ",
                    "coordinates": (-22.4, -44.4),
                    "description": "Entrada 340° & eixo 158°",
                },
                {
                    "type": "line",
                    "name": "Reta 1' fora–PS",
                    "style": "minuto_fora",
                    "coordinates": ((-22.41, -44.4), (-22.4, -44.4)),
                },
            ],
        }, {
            "name": "Lançamento Cauda — ENTRADA 160°",
            "placemarks": [],
        }, {
            "name": "Lançamento Boca do Cone — ENTRADAS 070° (PS 1) / 250° (PS 2)",
            "placemarks": [],
        }],
    )
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        kml = archive.read("doc.kml").decode("utf-8")

    assert "<Folder><name>Lançamento Nariz — ENTRADA 340°</name>" in kml
    assert "<Folder><name>Lançamento Cauda — ENTRADA 160°</name>" in kml
    assert (
        "<Folder><name>Lançamento Boca do Cone — ENTRADAS 070° (PS 1) / "
        "250° (PS 2)</name>" in kml
    )
    assert "Entrada 340° &amp; eixo 158°" in kml
    assert "<color>ffff00ff</color>" in kml
    assert "<name>Reta 1' fora–PS</name>" in kml


def test_editor_keeps_only_msl_edits_so_new_dispersion_reaches_the_plot():
    specs_nb7 = launch_segment_specs("Nariz", 1106, 531, 350, 298, 1470, 300)
    editor = pd.DataFrame([
        {
            "segment_id": spec["id"],
            "Segmento": spec["name"],
            "azimuth_deg": spec["azimuth"],
            "distance_m": spec["distance_m"],
        }
        for spec in specs_nb7
    ])
    assert _overrides_from_editor(editor, specs_nb7) == {}

    editor.loc[editor["segment_id"] == "drag", "distance_m"] = 250
    overrides = _overrides_from_editor(editor, specs_nb7)
    assert overrides == {"drag": {"distance_m": 250.0}}

    # NB passa de 7 para 10: a dispersão recalculada chega à geometria,
    # e a edição do MSL no arrasto é preservada.
    specs_nb10 = launch_segment_specs("Nariz", 1106, 531, 350, 298, 2100, 300)
    segments, _ = calculate_launch_geometry(-22.474983, -44.477361, specs_nb10, overrides)
    by_id = {segment["id"]: segment for segment in segments}
    assert by_id["dispersion"]["distance_m"] == 2100
    assert by_id["drag"]["distance_m"] == 250


REFERENCE_TARGET = (-22.474983, -44.477361)
# Pontos lidos dos KMZ de referência Lançamento_Nariz/Cauda/Boca_do_Cone.kmz
# (traçados manualmente no Google Earth: VA 1106 m/350°, QL 531 m/298°,
# dispersão 720 m, arrasto 300 m, margem 400 m).
REFERENCE_POINTS = {
    "Nariz": {
        "dispersion": (-22.46927558882381, -44.48263978270956),
        "drag": (-22.47199166666666, -44.48211666666667),
        "limit": (-22.46554487930222, -44.48330798562382),
    },
    "Cauda": {
        "drag": (-22.46018259849007, -44.48429626542466),
        "last_drag": (-22.47001499572591, -44.48242642753194),
    },
    "Boca do Cone": {
        "safety": (-22.46642586200243, -44.48311877288562),
        "drag_1": (-22.46745255360134, -44.48949335917157),
        "drag_2": (-22.46540626542757, -44.47679053700355),
    },
}


@pytest.mark.parametrize("launch_type", ["Nariz", "Cauda", "Boca do Cone"])
def test_geometry_matches_reference_google_earth_files(launch_type):
    specs = launch_segment_specs(launch_type, 1106, 531, 350, 298, 720, 300, safety_m=400)
    segments, _ = calculate_launch_geometry(*REFERENCE_TARGET, specs)
    by_id = {segment["id"]: segment for segment in segments}
    for segment_id, reference in REFERENCE_POINTS[launch_type].items():
        _, distance = azimuth_and_distance(*by_id[segment_id]["end_coord"], *reference)
        # Tolerância de 10 m: o arquivo de referência foi desenhado à mão
        # (ex.: 349,9°, 298,1°, 1106,1 m).
        assert distance < 10, (segment_id, distance)
