"""Casos obrigatórios A-G (Curso de Salto Livre, planilha PS ATLZ, Manual do MSL)."""
import pytest

from calc_dkva import free_fall_distance, mean_wind
from camadas import NOAA_ALTITUDE_BY_MB, delimit_layers, split_by_half
from ventos import (
    DOG_LEG,
    FORECAST_ERROR,
    NORMAL,
    classify_profile,
    phase_legs,
    quadrant_mean,
    vector_sum,
)


def _phases(area_ft, command_ft, launch_ft):
    limits = delimit_layers(area_ft, command_ft, launch_ft)
    result = {}
    for mb, altitude in sorted(NOAA_ALTITUDE_BY_MB.items(), key=lambda item: item[1]):
        result.setdefault(limits.phase_of(altitude), []).append(mb)
    return limits, result


def test_tabela_noaa_do_curso_e_da_planilha():
    assert NOAA_ALTITUDE_BY_MB == {
        1000: 0, 975: 750, 950: 1500, 925: 2250, 900: 3000, 850: 4500, 800: 6000,
        750: 7500, 700: 9000, 650: 10500, 600: 12000, 550: 13500, 500: 15000,
        450: 16500, 400: 18000, 350: 19500, 300: 21000, 250: 22500, 200: 24000,
        150: 25500, 100: 27000, 50: 28500, 20: 30000,
    }


def test_limite_exato_no_nivel_deixa_a_faixa_acima():
    assert split_by_half(6000).first_level_above_ft == 6000
    assert split_by_half(6750).first_level_above_ft == 7500
    assert split_by_half(6749).first_level_above_ft == 6000


def test_caso_a_guaratingueta():
    limits, phases = _phases(1700, 5000, 10000)

    assert (limits.ground.y_ft, limits.ground.middle_ft) == (2450, 2625)
    assert (limits.command.y_ft, limits.command.middle_ft) == (6700, 6750)
    assert (limits.launch.y_ft, limits.launch.middle_ft) == (11700, 11250)
    assert phases["Velame aberto"] == [925, 900, 850]
    assert phases["Queda livre"] == [800, 750, 700, 650]


def test_caso_c_resende():
    _, phases = _phases(1322, 5500, 12000)

    assert phases["Vento de solo (desprezado)"][-1] == 950
    assert phases["Velame aberto"] == [925, 900, 850, 800]
    assert phases["Queda livre"] == [750, 700, 650, 600]

    wind = mean_wind([268, 283, 291, 295], [8, 15, 21, 22])
    assert wind["speed_kt"] == pytest.approx(16.5)
    assert wind["exact_direction"] == pytest.approx(284.25)
    assert wind["arithmetic_direction"] == 284
    assert wind["corrected_indices"] == []
    assert free_fall_distance(wind["speed_kt"], 12000, 5500) == pytest.approx(321.75)

    profile = [
        (925, 2250, 192), (900, 3000, 189), (850, 4500, 184), (800, 6000, 213),
        (750, 7500, 268), (700, 9000, 283), (650, 10500, 291), (600, 12000, 295),
    ]
    result = classify_profile(profile)
    assert set(result.classes.values()) == {NORMAL}


def test_caso_b_zl_afonsos_regressao():
    # Altitude da ZL AFONSOS nao esta gravada no app (vem de consulta online):
    # o resultado e o mesmo em toda a faixa 0-200 ft, comandamento 5500 e
    # lancamento 10300 (padroes do DKVA). Mesmas camadas da regra anterior.
    for area_ft in (0, 100, 110, 200):
        _, phases = _phases(area_ft, 5500, 10300)
        assert phases["Velame aberto"] == [975, 950, 925, 900, 850]
        assert phases["Queda livre"] == [800, 750, 700]


@pytest.mark.parametrize("directions, total, exact, rounded", [
    ([345, 350, 345, 10, 15, 350], 2135, 355.833, 356),
    ([345, 355, 5, 20, 25, 35], 2225, 10.833, 11),
])
def test_caso_d_correcao_de_quadrantes(directions, total, exact, rounded):
    mean = quadrant_mean(directions)

    assert mean.total == total
    assert mean.exact == pytest.approx(exact, abs=0.001)
    assert mean_wind(directions, [1] * 6)["arithmetic_direction"] == rounded
    assert mean.corrected_indices == [i for i, d in enumerate(directions) if d < 90]


def test_caso_e_queda_livre_halo_do_manual():
    wind = mean_wind(
        [160, 160, 165, 165, 155, 150, 185, 190], [85, 75, 75, 65, 50, 45, 20, 20]
    )
    assert wind["speed_kt"] == pytest.approx(54.375)
    assert wind["exact_direction"] == pytest.approx(166.25)
    assert wind["arithmetic_direction"] == 166
    assert free_fall_distance(wind["speed_kt"], 20000, 4000) == pytest.approx(2610)


PROFILE_F = [
    (975, 750, 212), (950, 1500, 218), (925, 2250, 207), (900, 3000, 214),
    (850, 4500, 218), (800, 6000, 210), (750, 7500, 214), (700, 9000, 203),
    (650, 10500, 202), (600, 12000, 204), (550, 13500, 208), (500, 15000, 310),
    (450, 16500, 309), (400, 18000, 305), (350, 19500, 320), (300, 21000, 316),
]


def test_caso_f_dog_leg():
    result = classify_profile(PROFILE_F)

    assert [mb for mb, kind in result.classes.items() if kind == DOG_LEG] == [500]
    assert FORECAST_ERROR not in result.classes.values()
    assert result.alerts == []


PROFILE_G = [
    (850, 4500, 250), (800, 6000, 269), (750, 7500, 177), (700, 9000, 275),
    (650, 10500, 278),
]


def test_caso_g_erro_de_previsao():
    result = classify_profile(PROFILE_G)
    assert result.classes == {850: NORMAL, 800: NORMAL, 750: FORECAST_ERROR,
                              700: NORMAL, 650: NORMAL}

    speeds = {850: 11, 800: 14, 750: 17, 700: 23, 650: 29}
    layers = [(mb, alt, direction, speeds[mb]) for mb, alt, direction in PROFILE_G]
    legs = phase_legs(layers, 4500, 12000, result.classes)

    assert len(legs) == 1
    assert legs[0].used_mb == [850, 800, 700, 650]
    assert legs[0].excluded_mb == [750]
    assert legs[0].speed_kt == pytest.approx((11 + 14 + 23 + 29) / 4)
    assert legs[0].mean.exact == pytest.approx((250 + 269 + 275 + 278) / 4)
    assert legs[0].a_kft == pytest.approx(7.5)


def test_confirmar_ou_desfazer_classificacao():
    undone = classify_profile(PROFILE_G, {750: NORMAL})
    assert undone.classes[750] == NORMAL
    forced = classify_profile(PROFILE_G, {700: DOG_LEG})
    assert forced.classes[700] == DOG_LEG


@pytest.mark.parametrize("profile", [
    [(850, 4500, 90), (800, 6000, 270), (750, 7500, 272), (700, 9000, 268)],
    [(850, 4500, 270), (800, 6000, 272), (750, 7500, 268), (700, 9000, 90)],
])
def test_camada_de_borda_gera_alerta_sem_classificar(profile):
    result = classify_profile(profile)
    assert set(result.classes.values()) == {NORMAL}
    assert len(result.alerts) == 1


def test_dog_leg_divide_trechos_com_a_por_espessura():
    layers = [(mb, alt, direction, 10) for mb, alt, direction in PROFILE_F]
    classes = classify_profile(PROFILE_F).classes
    legs = phase_legs(layers[8:], 10000, 21500, classes)

    assert [(leg.bottom_ft, leg.top_ft) for leg in legs] == [(10000, 15000), (15000, 21500)]
    assert [leg.a_kft for leg in legs] == [5.0, 6.5]


def test_soma_vetorial_dos_trechos():
    distance, azimuth = vector_sum([(300, 0), (400, 90)])
    assert distance == pytest.approx(500)
    assert azimuth == pytest.approx(53.13, abs=0.01)
