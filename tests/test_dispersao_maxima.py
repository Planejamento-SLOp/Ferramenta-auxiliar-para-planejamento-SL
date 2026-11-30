"""Modelo de apoio da dispersao maxima (nao e doutrina): validar com o MSL."""
import pytest

from calc_dkva import (
    CANOPY_CATALOG,
    free_fall_distance,
    jumper_opening_points,
    max_blocks,
    max_dispersion,
    max_interval,
    opening_within_reach,
    safety_margin,
    va_distance,
)

TARGET = (-20.527058, -54.810283)
RESENDE = (-22.474983, -44.477361)
LAUNCHES = ["Nariz", "Cauda", "Boca do Cone"]
SPEED_C390 = 70.0


def _case(model):
    canopy = next(item for item in CANOPY_CATALOG if item["model"] == model)
    va = va_distance(5500, 1500, 8.8, canopy["speed_kt"], canopy["glide"])
    return {
        "lat": TARGET[0], "lon": TARGET[1], "va_m": va,
        "ql_m": free_fall_distance(13.5, 12000, 5500),
        "va_az": 307.0, "ql_az": 289.0, "drag_m": 300.0,
        "safety_m": safety_margin(va),
    }


def _all_within_reach(case, launch_type, dispersion_m):
    points = jumper_opening_points(
        launch_type=launch_type, dispersion_m=dispersion_m, jumpers=11, **case
    )
    return all(
        opening_within_reach(case["lat"], case["lon"], point, case["va_m"], case["va_az"])
        for point in points
    )


@pytest.mark.parametrize("model", ["Scorpion 190", "Merlin 260", "VP 300"])
@pytest.mark.parametrize("launch_type", LAUNCHES)
def test_openings_are_in_reach_up_to_dmax_and_not_beyond(model, launch_type):
    case = _case(model)
    dmax = max_dispersion(launch_type, case["va_m"], case["safety_m"])

    assert _all_within_reach(case, launch_type, dmax - 5)
    assert not _all_within_reach(case, launch_type, dmax + 5)


@pytest.mark.parametrize("launch_type", LAUNCHES)
def test_resende_reference_dispersion_is_admissible(launch_type):
    # Retas dos KMZ de referencia: VA 1106 m, QL 531 m, margem 400 m, dispersao 720 m.
    case = {
        "lat": RESENDE[0], "lon": RESENDE[1], "va_m": 1106.0, "ql_m": 531.0,
        "va_az": 350.0, "ql_az": 298.0, "drag_m": 300.0, "safety_m": 400.0,
    }

    assert max_dispersion(launch_type, 1106.0, 400.0) > 720
    assert _all_within_reach(case, launch_type, 720)


@pytest.mark.parametrize(
    "model, launch_type, dmax, blocks, interval",
    [
        ("VP 300", "Nariz", 1839.1, 8, 2.5),
        ("VP 300", "Cauda", 1839.1, 8, 2.5),
        ("VP 300", "Boca do Cone", 2290.2, 10, 3.0),
        ("Scorpion 190", "Nariz", 2303.5, 10, 3.0),
        ("Scorpion 190", "Boca do Cone", 3490.3, 16, 4.5),
        ("Merlin 260", "Nariz", 2499.8, 11, 3.5),
        ("Merlin 260", "Boca do Cone", 3665.9, 17, 5.0),
    ],
)
def test_case_values(model, launch_type, dmax, blocks, interval):
    case = _case(model)
    result = max_dispersion(launch_type, case["va_m"], case["safety_m"])

    assert result == pytest.approx(dmax, abs=0.5)
    assert max_blocks(result, 3.0, SPEED_C390) == blocks
    assert max_interval(result, 10, SPEED_C390) == interval


def test_limits_of_the_model():
    # HALO!I32 devolve margem 0 a partir de 4000 m: na Boca do Cone nao sobra dispersao.
    assert max_dispersion("Boca do Cone", 4200.0, safety_margin(4200.0)) == 0
    # Margem maior que o velame: o centro ficaria a sotavento do alvo.
    assert max_dispersion("Boca do Cone", 150.0, 200.0) == 0
    assert max_blocks(1839.1, 0, SPEED_C390) is None
    with pytest.raises(ValueError):
        max_dispersion("Outro", 1000.0)
