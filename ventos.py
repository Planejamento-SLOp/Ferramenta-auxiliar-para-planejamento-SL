"""Medias de direcao, Dog Leg e erro de previsao (Manual do MSL, p. 103-108)."""
from dataclasses import dataclass
from math import atan2, cos, degrees, floor, hypot, radians, sin

NORMAL = "Normal"
DOG_LEG = "Dog Leg"
FORECAST_ERROR = "Erro de previsão"
CLASSES = [NORMAL, DOG_LEG, FORECAST_ERROR]
SHIFT_DEG = 90


def angular_difference(a, b):
    difference = abs(float(a) - float(b)) % 360
    return min(difference, 360 - difference)


@dataclass(frozen=True)
class QuadrantMean:
    total: float
    exact: float              # media ja com a subtracao de 360
    rounded: int              # arredondamento do MSL
    raw_rounded: int          # antes de subtrair 360
    corrected_indices: list   # posicoes que receberam +360


def quadrant_mean(directions):
    """Media aritmetica com a correcao de ventos incompativeis (1o e 4o quadrantes)."""
    values = [float(value) for value in directions]
    if not values:
        raise ValueError("Lista vazia para media aritmetica")
    corrected = []
    if any(270 < v <= 360 for v in values) and any(0 <= v < 90 for v in values):
        corrected = [i for i, v in enumerate(values) if 0 <= v < 90]
    total = sum(values) + 360 * len(corrected)
    raw = total / len(values)
    raw_rounded = int(floor(raw + 0.5))
    return QuadrantMean(
        total=total,
        exact=raw - 360 if raw > 360 else raw,
        rounded=raw_rounded - 360 if raw_rounded > 360 else raw_rounded,
        raw_rounded=raw_rounded,
        corrected_indices=corrected,
    )


@dataclass
class Classification:
    classes: dict   # mb -> NORMAL / DOG_LEG / FORECAST_ERROR (ja com o MSL)
    automatic: dict
    alerts: list    # (mb, texto)


def classify_profile(profile, overrides=None):
    """profile: [(mb, altitude_ft, direcao)] do fim do vento de solo ao lancamento.

    Premissas do criterio (confirmadas pelo usuario em 2026-12-03):
    - erro de previsao: difere >= 90 graus da camada de baixo e da de cima, e
      essas duas diferem menos de 90 entre si;
    - Dog Leg: difere >= 90 da camada anterior, a camada seguinte tambem difere
      >= 90 da anterior e menos de 90 da nova, e ha ao menos 2 camadas no trecho
      de baixo. A marca fica na primeira camada do trecho de cima;
    - camada de borda (sem as duas vizinhas) e padrao ambiguo: so alerta.
    """
    ordered = sorted(profile, key=lambda item: item[1])
    layers = [(mb, float(direction)) for mb, _, direction in ordered]
    automatic = {mb: NORMAL for mb, _ in layers}
    alerts = []

    for i in range(1, len(layers) - 1):
        below, here, above = layers[i - 1][1], layers[i][1], layers[i + 1][1]
        if (angular_difference(here, below) >= SHIFT_DEG
                and angular_difference(here, above) >= SHIFT_DEG
                and angular_difference(below, above) < SHIFT_DEG):
            automatic[layers[i][0]] = FORECAST_ERROR

    valid = [layer for layer in layers if automatic[layer[0]] != FORECAST_ERROR]
    start = 0  # primeiro indice do trecho corrente
    for k in range(1, len(valid)):
        previous, current = valid[k - 1][1], valid[k][1]
        if angular_difference(current, previous) < SHIFT_DEG:
            continue
        mb = valid[k][0]
        if k == len(valid) - 1:
            alerts.append((mb, f"{mb} mb: camada no topo do perfil difere 90° ou mais da de "
                               "baixo. Sem a camada de cima — o MSL deve classificar."))
            continue
        following = valid[k + 1][1]
        maintained = (angular_difference(following, previous) >= SHIFT_DEG
                      and angular_difference(following, current) < SHIFT_DEG)
        if k - start >= 2 and maintained:
            automatic[mb] = DOG_LEG
            start = k
        elif k == 1:
            edge = valid[0][0]
            alerts.append((edge, f"{edge} mb: camada na base do perfil difere 90° ou mais da de "
                                 "cima. Sem a camada de baixo — o MSL deve classificar."))
            start = k
        else:
            alerts.append((mb, f"{mb} mb: variação de 90° ou mais sem padrão claro de Dog Leg "
                               "ou erro de previsão — o MSL deve classificar."))

    classes = dict(automatic)
    for mb, kind in (overrides or {}).items():
        if mb in classes and kind in CLASSES:
            classes[mb] = kind
    decided = set(overrides or {})
    return Classification(classes, automatic, [a for a in alerts if a[0] not in decided])


@dataclass
class Leg:
    bottom_ft: float
    top_ft: float
    a_kft: float
    used_mb: list
    excluded_mb: list
    speed_kt: float
    mean: QuadrantMean
    corrected_mb: list

    @property
    def direction(self):
        return self.mean.rounded


def phase_legs(layers, bottom_ft, top_ft, classes, selected_mb=None):
    """Divide uma fase em trechos nos Dog Legs.

    layers: [(mb, altitude_ft, direcao, velocidade)] da fase. O erro de previsao
    sai das medias, mas a altitude permanece no A (espessura do trecho).
    Confirmado em 2026-12-03: limite entre trechos = altitude do primeiro nivel do trecho de cima.
    """
    ordered = sorted(layers, key=lambda item: item[1])
    groups = []
    for layer in ordered:
        if not groups or classes.get(layer[0]) == DOG_LEG:
            groups.append([])
        groups[-1].append(layer)
    if not groups:
        raise ValueError("Fase sem camadas de vento.")
    cuts = [min(max(group[0][1], bottom_ft), top_ft) for group in groups[1:]]
    bounds = [bottom_ft, *cuts, top_ft]

    legs = []
    for group, low, high in zip(groups, bounds, bounds[1:]):
        if high <= low and len(groups) > 1:
            continue
        excluded = [g[0] for g in group if classes.get(g[0]) == FORECAST_ERROR]
        used = [g for g in group
                if g[0] not in excluded and (selected_mb is None or g[0] in selected_mb)]
        if not used:
            raise ValueError(
                f"Trecho {low:.0f}–{high:.0f} ft sem camada válida para a média."
            )
        mean = quadrant_mean([g[2] for g in used])
        legs.append(Leg(
            bottom_ft=low,
            top_ft=high,
            a_kft=(high - low) / 1000,
            used_mb=[g[0] for g in used],
            excluded_mb=excluded,
            speed_kt=sum(float(g[3]) for g in used) / len(used),
            mean=mean,
            corrected_mb=[used[i][0] for i in mean.corrected_indices],
        ))
    return legs


def vector_sum(displacements):
    """Soma de deslocamentos [(distancia, azimute)] -> (distancia, azimute)."""
    east = sum(d * sin(radians(a)) for d, a in displacements)
    north = sum(d * cos(radians(a)) for d, a in displacements)
    return hypot(east, north), degrees(atan2(east, north)) % 360
