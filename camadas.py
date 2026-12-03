"""Delimitacao das camadas NOAA (padronizacao do Curso de Salto Livre / Planilha PS ATLZ)."""
from bisect import bisect_right
from dataclasses import dataclass

# Planilha PS ATLZ, aba HALO (colunas B e D): altitude NOAA (ft) por pressao (mb).
NOAA_ALTITUDE_BY_MB = {
    20: 30000, 50: 28500, 100: 27000, 150: 25500, 200: 24000, 250: 22500,
    300: 21000, 350: 19500, 400: 18000, 450: 16500, 500: 15000, 550: 13500,
    600: 12000, 650: 10500, 700: 9000, 750: 7500, 800: 6000, 850: 4500,
    900: 3000, 925: 2250, 950: 1500, 975: 750, 1000: 0,
}
LEVELS_FT = sorted(NOAA_ALTITUDE_BY_MB.values())
MB_BY_ALTITUDE = {altitude: mb for mb, altitude in NOAA_ALTITUDE_BY_MB.items()}
TOP_BAND_FT = 1500
GROUND_WIND_HEIGHT_FT = 750  # Manual do MSL, p. 104

BELOW_TARGET = "Abaixo do alvo"
GROUND = "Vento de solo (desprezado)"
CANOPY = "Velame aberto"
COMMAND = "Comandamento"
FREE_FALL = "Queda livre"
ABOVE_EXIT = "Acima da saída"


def next_level(level_ft):
    index = bisect_right(LEVELS_FT, level_ft)
    return LEVELS_FT[index] if index < len(LEVELS_FT) else level_ft + TOP_BAND_FT


@dataclass(frozen=True)
class Limit:
    y_ft: float
    band_low_ft: int
    band_high_ft: int
    middle_ft: float
    first_level_above_ft: int  # faixas abaixo deste nivel ficam na fase abaixo de Y

    @property
    def band_mb(self):
        return MB_BY_ALTITUDE[self.band_low_ft]

    @property
    def band_goes_below(self):
        return self.first_level_above_ft > self.band_low_ft


def split_by_half(y_ft):
    """Criterio da metade da camada para um limite Y (altitude NOAA, ft)."""
    y_ft = float(y_ft)
    low = LEVELS_FT[max(bisect_right(LEVELS_FT, y_ft) - 1, 0)]
    high = next_level(low)
    middle = (low + high) / 2
    return Limit(y_ft, low, high, middle, high if y_ft >= middle else low)


@dataclass(frozen=True)
class LayerLimits:
    area_ft: float
    ground: Limit
    canopy: Limit    # topo do velame aberto (comandamento menos a perda)
    command: Limit
    launch: Limit

    def phase_of(self, level_ft):
        if next_level(level_ft) <= self.area_ft:
            return BELOW_TARGET
        if level_ft < self.ground.first_level_above_ft:
            return GROUND
        if level_ft < self.canopy.first_level_above_ft:
            return CANOPY
        if level_ft < self.command.first_level_above_ft:
            return COMMAND
        if level_ft < self.launch.first_level_above_ft:
            return FREE_FALL
        return ABOVE_EXIT


def delimit_layers(area_ft, command_ft, launch_ft=None, command_loss_ft=0):
    """Alturas AGL; a altitude da area entra exata, sem arredondar para um nivel."""
    area_ft = float(area_ft)
    command_ft = float(command_ft)
    if launch_ft is None or launch_ft < command_ft:
        launch_ft = command_ft
    return LayerLimits(
        area_ft=area_ft,
        ground=split_by_half(area_ft + GROUND_WIND_HEIGHT_FT),
        canopy=split_by_half(area_ft + max(command_ft - command_loss_ft, 0)),
        command=split_by_half(area_ft + command_ft),
        launch=split_by_half(area_ft + float(launch_ft)),
    )


def _justify(name, limit, below, above):
    comparison = "≥" if limit.y_ft >= limit.middle_ft else "<"
    destination = below if limit.band_goes_below else above
    return (
        f"{name}: Y={limit.y_ft:.0f} {comparison} M={limit.middle_ft:.0f} "
        f"(faixa {limit.band_low_ft}–{limit.band_high_ft} ft) → "
        f"faixa {limit.band_mb} mb fica em {destination}"
    )


def justifications(limits):
    lines = [_justify("Limite do vento de solo (área + 750 ft)", limits.ground,
                      "vento de solo", "velame aberto")]
    has_loss = limits.canopy.y_ft != limits.command.y_ft
    if has_loss:
        lines.append(_justify("Topo do velame aberto (comandamento − perda)", limits.canopy,
                              "velame aberto", "comandamento"))
        lines.append(_justify("Limite de comandamento", limits.command,
                              "comandamento", "queda livre"))
    else:
        lines.append(_justify("Limite de comandamento", limits.command,
                              "velame aberto", "queda livre"))
    if limits.launch.y_ft > limits.command.y_ft:
        lines.append(_justify("Limite de lançamento", limits.launch,
                              "queda livre", "acima da saída"))
    return lines


def phase_levels(limits):
    """Niveis (ft, mb) da tabela NOAA em cada fase, de baixo para cima."""
    result = {}
    for level in LEVELS_FT:
        result.setdefault(limits.phase_of(level), []).append((level, MB_BY_ALTITUDE[level]))
    return result
