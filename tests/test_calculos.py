import io
import xml.etree.ElementTree as ET
import zipfile

import pytest

from calc_dkva import (
    AIRCRAFT,
    CANOPY_CATALOG,
    calculate_launch_geometry,
    dispersion_distance,
    free_fall_distance,
    launch_entry_headings,
    launch_segment_specs,
    mean_wind,
    navigation_axis_magnetic,
    opposite_azimuth,
    safety_margin,
    azimuth_and_distance,
    va_distance,
    va_tailwind_distance,
    vertical_speed_fps,
)
from kml_export import export_kmz_folders
from planning_ui import _launch_folder_name, _placemarks_for_geometry, _ps_records_for_geometry


TARGET = (-20.527058, -54.810283)
# Planilha HALO!N22 = 23 (oeste digitado positivo) equivale, no app, a -23
# (oeste negativo, magnético = verdadeiro - declinação).
DECLINATION = -23
VA_DIRECTIONS = [300, 299, 303, 311, 321]
VA_SPEEDS = [11, 9, 9, 8, 7]
QL_DIRECTIONS = [297, 289, 285, 285]
QL_SPEEDS = [15, 13, 13, 13]
EXPECTED = {
    "Scorpion 190": {
        "speed_kt": 30.73,
        "glide": 3.53,
        "vv_fps": 14.693,
        "va_nose_m": 2303.5,
        "va_tail_m": 5536.2,
        "margin_m": 800,
    },
    "Merlin 260": {
        "speed_kt": 28.58,
        "glide": 3.95,
        "vv_fps": 12.212,
        "va_nose_m": 2499.8,
        "va_tail_m": 6298.7,
        "margin_m": 800,
    },
    "VP 300": {
        "speed_kt": 23.69,
        "glide": 3.20,
        "vv_fps": 12.495,
        "va_nose_m": 1839.1,
        "va_tail_m": 5350.7,
        "margin_m": 400,
    },
}
KML_NS = {"kml": "http://www.opengis.net/kml/2.2"}


def _case_inputs(model):
    canopy = next(item for item in CANOPY_CATALOG if item["model"] == model)
    va_wind = mean_wind(VA_DIRECTIONS, VA_SPEEDS)
    ql_wind = mean_wind(QL_DIRECTIONS, QL_SPEEDS)
    va_nose = va_distance(
        5500,
        1500,
        va_wind["speed_kt"],
        canopy["speed_kt"],
        canopy["glide"],
    )
    va_tail = va_tailwind_distance(
        5500,
        1500,
        va_wind["speed_kt"],
        canopy["speed_kt"],
        canopy["glide"],
    )
    ql = free_fall_distance(ql_wind["speed_kt"], 12000, 5500)
    margin = safety_margin(va_nose)
    return canopy, va_wind, ql_wind, va_nose, va_tail, ql, margin


def _case_geometry(model, launch_type):
    canopy, va_wind, ql_wind, va_nose, va_tail, ql, margin = _case_inputs(model)
    dispersion = dispersion_distance(10, 3, AIRCRAFT["KC-390 (C-390)"]["speed_ms"])
    # HALO!I22 = VA_Nariz!B26 para todos os tipos de lançamento.
    specs = launch_segment_specs(
        launch_type,
        va_nose,
        ql,
        va_wind["arithmetic_direction"],
        ql_wind["arithmetic_direction"],
        dispersion,
        AIRCRAFT["KC-390 (C-390)"]["drag_m"],
        safety_m=margin,
    )
    segments, _ = calculate_launch_geometry(*TARGET, specs)
    return segments, va_wind, ql_wind, va_nose, va_tail, ql, margin


@pytest.mark.parametrize("model", ["Scorpion 190", "Merlin 260", "VP 300"])
def test_spreadsheet_case_values_for_each_parachute(model):
    expected = EXPECTED[model]
    canopy, va_wind, ql_wind, va_nose, va_tail, ql, margin = _case_inputs(model)

    assert canopy["speed_kt"] == expected["speed_kt"]
    assert canopy["glide"] == expected["glide"]
    assert vertical_speed_fps(canopy["speed_kt"], canopy["glide"]) == pytest.approx(
        expected["vv_fps"], abs=0.0005
    )
    assert va_wind["speed_kt"] == pytest.approx(8.8)
    assert ql_wind["speed_kt"] == pytest.approx(13.5)
    assert va_nose == pytest.approx(expected["va_nose_m"], abs=0.5)
    assert va_tail == pytest.approx(expected["va_tail_m"], abs=0.5)
    assert ql == pytest.approx(263.25, abs=0.01)
    assert margin == expected["margin_m"]


def test_spreadsheet_direction_formulas_and_dispersion_values():
    va_wind = mean_wind(VA_DIRECTIONS, VA_SPEEDS)
    ql_wind = mean_wind(QL_DIRECTIONS, QL_SPEEDS)

    assert va_wind["arithmetic_direction"] == 307
    assert ql_wind["arithmetic_direction"] == 289
    assert mean_wind([350, 10], [10, 10])["arithmetic_direction"] == 360
    assert launch_entry_headings(307, DECLINATION) == {
        "Nariz": [330],
        "Cauda": [150],
        "Boca do Cone": [60, 240],
    }
    assert navigation_axis_magnetic(307, DECLINATION) == 150
    # HALO!M35 não normaliza após somar a declinação; o app reproduz.
    assert navigation_axis_magnetic(0, -200) == 380
    assert dispersion_distance(10, 3, 70) == 2100
    assert dispersion_distance(10, 3, 70) / 2 == 1050


EXPECTED_SEGMENTS = {
    "Nariz": ["va", "ql", "dispersion", "drag", "limit"],
    "Cauda": ["va", "ql", "drag", "last_ql", "last_drag"],
    "Boca do Cone": ["va", "ql", "safety", "half_1", "drag_1", "half_2", "drag_2"],
}


@pytest.mark.parametrize("model", ["Scorpion 190", "Merlin 260", "VP 300"])
@pytest.mark.parametrize("launch_type", ["Nariz", "Cauda", "Boca do Cone"])
def test_kmz_segment_endpoints_measure_geodetic_spreadsheet_distances(model, launch_type):
    segments, va_wind, ql_wind, va_nose, _, ql, margin = _case_geometry(model, launch_type)
    by_id = {segment["id"]: segment for segment in segments}
    va_az = va_wind["arithmetic_direction"]
    back_az = opposite_azimuth(va_az)

    assert [segment["id"] for segment in segments] == EXPECTED_SEGMENTS[launch_type]
    assert by_id["va"]["distance_m"] == va_nose
    assert by_id["va"]["azimuth"] == va_az
    assert by_id["ql"]["distance_m"] == ql
    assert by_id["ql"]["azimuth"] == ql_wind["arithmetic_direction"]
    if launch_type == "Nariz":
        # PS = PSP - (dispersão + arrasto), no contra-azimute do velame.
        assert by_id["dispersion"]["start"] == "ql"
        assert by_id["dispersion"]["distance_m"] == pytest.approx(2100)
        assert by_id["dispersion"]["azimuth"] == back_az
        assert by_id["drag"]["start"] == "dispersion"
        assert by_id["drag"]["azimuth"] == back_az
        assert by_id["limit"]["start"] == "ql"
        assert by_id["limit"]["azimuth"] == back_az
        drag_ids = ["drag", "limit"]
    elif launch_type == "Cauda":
        # PS = PSP + arrasto, paralelo ao velame e no mesmo sentido.
        assert by_id["drag"]["start"] == "ql"
        assert by_id["drag"]["azimuth"] == va_az
        assert by_id["last_ql"]["start"] == "target"
        assert by_id["last_drag"]["azimuth"] == va_az
        drag_ids = ["drag", "last_drag"]
    else:
        assert by_id["safety"]["distance_m"] == margin
        assert by_id["safety"]["azimuth"] == back_az
        assert by_id["half_1"]["distance_m"] == pytest.approx(1050)
        assert by_id["half_2"]["distance_m"] == pytest.approx(1050)
        assert by_id["half_1"]["azimuth"] == (va_az + 270) % 360  # HALO!N27
        assert by_id["half_2"]["azimuth"] == (va_az + 90) % 360  # HALO!N25
        assert by_id["drag_1"]["azimuth"] == by_id["half_1"]["azimuth"]
        assert by_id["drag_2"]["azimuth"] == by_id["half_2"]["azimuth"]
        drag_ids = ["drag_1", "drag_2"]
    assert all(by_id[segment_id]["distance_m"] == 300 for segment_id in drag_ids)

    for segment in segments:
        bearing, distance = azimuth_and_distance(
            *segment["start_coord"],
            *segment["end_coord"],
        )
        assert distance == pytest.approx(segment["distance_m"], abs=1)
        assert bearing == pytest.approx(segment["azimuth"], abs=0.01)


@pytest.mark.parametrize("launch_type", ["Nariz", "Cauda", "Boca do Cone"])
def test_one_minute_out_is_on_the_launch_axis_and_ends_at_ps(launch_type):
    segments, va_wind, *_ = _case_geometry("VP 300", launch_type)
    entries = launch_entry_headings(va_wind["arithmetic_direction"], DECLINATION)
    records = _ps_records_for_geometry(
        launch_type, segments, TARGET, entries,
        aircraft_speed_ms=70, declination=DECLINATION,
    )
    by_id = {segment["id"]: segment for segment in segments}
    for record in records:
        # O último segmento antes do PS é o arrasto: a aeronave voa do 1' fora
        # para o PS e o arrasto leva o saltador no sentido do voo.
        drag = by_id[record["segment_id"]]
        flight_true, distance = azimuth_and_distance(
            *record["one_minute_out"], *record["coordinates"]
        )
        assert distance == pytest.approx(4200, abs=1)
        # Diferença máxima de 2,5° vem do arredondamento da proa a 5°.
        delta = abs((flight_true - opposite_azimuth(drag["azimuth"]) + 180) % 360 - 180)
        assert delta <= 2.5 + 0.01


def test_kmz_export_round_trip_preserves_segment_coordinates_and_distances():
    launch_types = ["Nariz", "Cauda", "Boca do Cone"]
    entries = launch_entry_headings(307, DECLINATION)
    folders = []
    expected_by_type = {}
    for launch_type in launch_types:
        segments, va_wind, ql_wind, _, _, _, margin = _case_geometry(
            "VP 300", launch_type
        )
        records = _ps_records_for_geometry(
            launch_type,
            segments,
            TARGET,
            entries,
            aircraft_speed_ms=70,
            declination=DECLINATION,
        )
        context = {
            "va_direction_true": va_wind["arithmetic_direction"],
            "va_direction_magnetic": va_wind["arithmetic_direction"] - DECLINATION,
            "ql_direction_true": ql_wind["arithmetic_direction"],
            "ql_direction_magnetic": ql_wind["arithmetic_direction"] - DECLINATION,
            "navigation_magnetic": navigation_axis_magnetic(307, DECLINATION),
            "landing_direction_true": None,
            "landing_direction_magnetic": None,
        }
        placemarks = _placemarks_for_geometry(
            launch_type,
            *TARGET,
            segments,
            "",
            records,
            context,
        )
        folders.append({
            "name": _launch_folder_name(launch_type, entries),
            "placemarks": placemarks,
        })
        expected_by_type[launch_type] = {
            ("VELAME ABERTO" if segment["id"] == "va" else segment["name"]): segment
            for segment in segments
        }

    kmz = export_kmz_folders("Caso Planilha PS ATLZ", folders)
    with zipfile.ZipFile(io.BytesIO(kmz)) as archive:
        root = ET.fromstring(archive.read("doc.kml"))

    xml_folders = {
        folder.findtext("kml:name", namespaces=KML_NS): folder
        for folder in root.findall(".//kml:Folder", KML_NS)
    }
    for launch_type in launch_types:
        folder_name = _launch_folder_name(launch_type, entries)
        placemarks = {
            placemark.findtext("kml:name", namespaces=KML_NS): placemark
            for placemark in xml_folders[folder_name].findall("kml:Placemark", KML_NS)
            if placemark.find(
                ".//kml:LineString/kml:coordinates",
                KML_NS,
            ) is not None
        }
        for line_name, segment in expected_by_type[launch_type].items():
            coordinates_text = placemarks[line_name].findtext(
                ".//kml:LineString/kml:coordinates",
                namespaces=KML_NS,
            )
            points = []
            for coordinate_text in coordinates_text.split():
                lon, lat, *_ = map(float, coordinate_text.split(","))
                points.append((lat, lon))
            bearing, distance = azimuth_and_distance(*points[0], *points[1])
            assert distance == pytest.approx(segment["distance_m"], abs=1)
            assert bearing == pytest.approx(segment["azimuth"], abs=0.01)
