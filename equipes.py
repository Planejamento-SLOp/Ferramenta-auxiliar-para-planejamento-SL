import math
import unicodedata

from calc_dkva import CANOPY_CATALOG, max_blocks, max_dispersion


WORK_SCALE = [
    "DIVE", "SIT FLY", "DORSO", "LOOP", "½ SÉRIE", "NO CONTACT",
    "CURVA-CURVA", "VOO LATERAL", "QE", "SLOP", "FQL",
]

CANOPY_SCALE = [item["team_label"] for item in CANOPY_CATALOG]

CATEGORY_MINIMUMS = {
    "AI": 5500,
    "A": 4500,
    "B": 4000,
    "C": 3500,
    "D": 3000,
    "Estagiário ESL/EMSL/Readaptação": 5500,
    "Equipe SL da Bda Inf Pqdt / instrução CSL": 2500,
}


TRABALHO_SLOP = "SLOP"
VELAME_SLOP = "OPERACIONAL VP 300"


def rows_turned_slop(before, after):
    """Rotulos das linhas de `after` cujo trabalho acabou de passar a SLOP.

    Linha que acabou de chegar so entra se ainda estiver sem velame, para nao
    desfazer uma escolha ja feita.

    before e after sao {rotulo da linha: dados}. A linha anterior de cada saltador
    e procurada primeiro por linha identica, depois pela identificacao e so entao
    pela posicao (renomeacao): excluir uma linha muda a posicao das de baixo.
    """
    unused = dict(before)
    previous = {}
    for same in (
        lambda old, new: old == new,
        lambda old, new: bool(new.get("identificacao"))
        and old.get("identificacao") == new.get("identificacao"),
        None,
    ):
        for label, row in after.items():
            if label in previous:
                continue
            if same is None:
                found = label if label in unused else None
            else:
                candidates = [label, *unused] if label in unused else list(unused)
                found = next((key for key in candidates if same(unused[key], row)), None)
            if found is not None:
                previous[label] = unused.pop(found)
    turned = []
    for label, row in after.items():
        if row.get("trabalho_ql") != TRABALHO_SLOP:
            continue
        if label not in previous:
            if not row.get("velame"):
                turned.append(label)
        elif previous[label].get("trabalho_ql") != TRABALHO_SLOP:
            turned.append(label)
    return turned


def _normalized(value):
    value = unicodedata.normalize("NFKD", str(value))
    return "".join(character for character in value if not unicodedata.combining(character)).upper().strip()


def _rank(value, scale):
    normalized = _normalized(value).replace("1/2", "½")
    return next(
        (index for index, option in enumerate(scale) if _normalized(option).replace("1/2", "½") == normalized),
        len(scale),
    )


def minimum_command_height(category, tandem=False, operational=False, armed_equipped=False,
                          canopy_operational=False, training_bda=False, csl_team=False):
    minimum = next(
        (height for name, height in CATEGORY_MINIMUMS.items() if _normalized(name) == _normalized(category)),
        0,
    )
    minimum = max(minimum, 4500 if armed_equipped or operational else 0)
    minimum = max(minimum, 4000 if canopy_operational else 0)
    minimum = max(minimum, 3000 if training_bda else 0)
    minimum = max(minimum, 2500 if csl_team else 0)
    if tandem:
        minimum = max(minimum, 5500)
    return minimum


def sort_team(members, launch_type):
    def sink_priority(member):
        canopy_rank = _rank(member.get("velame", ""), CANOPY_SCALE)
        work_rank = _rank(member.get("trabalho_ql", ""), WORK_SCALE)
        weight = float(member.get("peso_kg", 0) or 0)
        return work_rank, canopy_rank, -weight

    tandems = [member for member in members if bool(member.get("tandem"))]
    others = [member for member in members if not bool(member.get("tandem"))]
    if launch_type == "Nariz":
        ordered = sorted(others, key=sink_priority)
    elif launch_type == "Cauda":
        ordered = sorted(others, key=sink_priority, reverse=True)
    elif launch_type == "Boca do Cone":
        center_order = sorted(others, key=sink_priority)
        positions = [None] * len(center_order)
        center = len(center_order) // 2
        indices = [center]
        for offset in range(1, len(center_order) + 1):
            if center - offset >= 0:
                indices.append(center - offset)
            if center + offset < len(center_order):
                indices.append(center + offset)
        for member, position in zip(center_order, indices):
            positions[position] = member
        ordered = positions
    else:
        raise ValueError("Tipo de lancamento desconhecido")
    return ordered + tandems


def assign_command_heights(ordered, base_ft, max_per_passage, launch_type):
    if max_per_passage < 1:
        raise ValueError("Informe o maximo de saltadores por passagem")
    placements = []
    passages = [ordered[index:index + max_per_passage] for index in range(0, len(ordered), max_per_passage)]
    for passage_index, passage in enumerate(passages, 1):
        if launch_type == "Boca do Cone":
            center = (len(passage) - 1) / 2
            blocks_by_altitude = {}
            for position, member in enumerate(passage):
                height_level = int(abs(position - center)) * 500
                block = str(member.get("bloco", position + 1))
                altitude = base_ft + height_level
                while block in blocks_by_altitude.setdefault(altitude, set()):
                    altitude += 500
                blocks_by_altitude.setdefault(altitude, set()).add(block)
                placements.append({
                    **member,
                    "passagem_atribuida": passage_index,
                    "altura_comandamento_atribuida_ft": altitude,
                })
            continue

        altitude_groups = []
        current_group = []
        blocks_in_group = set()
        for position, member in enumerate(passage, 1):
            block = str(member.get("bloco", position))
            if current_group and (len(current_group) >= 6 or block in blocks_in_group):
                altitude_groups.append(current_group)
                current_group = []
                blocks_in_group = set()
            current_group.append(member)
            blocks_in_group.add(block)
        if current_group:
            altitude_groups.append(current_group)

        group_count = len(altitude_groups)
        for group_index, group in enumerate(altitude_groups):
            if launch_type == "Nariz":
                altitude = base_ft + group_index * 500
            elif launch_type == "Cauda":
                altitude = base_ft + (group_count - group_index - 1) * 500
            for member in group:
                placements.append({
                    **member,
                    "passagem_atribuida": passage_index,
                    "altura_comandamento_atribuida_ft": altitude,
                })
    return placements


def plan_passages(members, launch_type, base_ft, max_per_passage=None, passage_count=None):
    """Cada passagem e um novo lancamento: ordem, blocos e alturas sao refeitos nela.

    Cada membro traz "_minimum"; "passagem" (opcional) fixa a passagem escolhida
    pelo MSL e "bloco" (opcional) agrupa quem sai junto.
    """
    if passage_count:
        capacity = math.ceil(len(members) / passage_count)
    elif max_per_passage and max_per_passage >= 1:
        capacity = max_per_passage
    else:
        raise ValueError("Informe o maximo de saltadores por passagem")

    groups = {}
    for member in members:
        if member.get("passagem"):
            groups.setdefault(int(member["passagem"]), []).append(member)
    passage = 1
    for member in sort_team(members, launch_type):
        if member.get("passagem"):
            continue
        while len(groups.get(passage, [])) >= capacity:
            passage += 1
        groups.setdefault(passage, []).append(member)

    placed = []
    for passage in sorted(groups):
        ordered = sort_team(groups[passage], launch_type)
        numbers = {}
        numbered = []
        for position, member in enumerate(ordered, 1):
            label = str(member.get("bloco") or "").strip() or f"\0{position}"
            label = (bool(member.get("tandem")), label)  # tandem nao sai junto com os demais
            number = numbers.setdefault(label, len(numbers) + 1)
            numbered.append({**member, "ordem": position, "bloco_numero": number,
                             "bloco": str(number)})
        base = max([int(base_ft), *(int(m.get("_minimum", 0)) for m in numbered)])
        for member in assign_command_heights(numbered, base, len(numbered), launch_type):
            placed.append({
                **member,
                "passagem_atribuida": passage,
                "sugerido_ft": member.pop("altura_comandamento_atribuida_ft"),
            })
    return placed


def check_launch_order(members, launch_type):
    """Alertas quando a ordem de comandamento contraria a regra do tipo de lancamento.

    members: uma passagem, na ordem de saida. Tandem fica fora da comparacao.
    """
    column = [m for m in members if not bool(m.get("tandem"))]
    center = (len(column) - 1) / 2
    alerts = []
    for index, (first, second) in enumerate(zip(column, column[1:])):
        if launch_type == "Nariz":
            direction = 1
        elif launch_type == "Cauda":
            direction = -1
        elif index + 1 <= center:
            direction = -1
        elif index >= center:
            direction = 1
        else:
            continue
        difference = float(second["altura_comandamento_ft"]) - float(first["altura_comandamento_ft"])
        if difference * direction < 0:
            lower, higher = (second, first) if difference < 0 else (first, second)
            alerts.append(
                f"{launch_type}: {lower['identificacao']} comanda abaixo de "
                f"{higher['identificacao']}, contra a regra do tipo de lançamento."
            )
    return alerts


def order_by_command(placed, command_height):
    """Lancamento de nariz: em cada passagem, quem comanda mais baixo sai primeiro.

    placed vem de plan_passages, ja na ordem doutrinaria, que desempata alturas
    iguais. Tandem continua por ultimo. Quem divide um bloco continua saindo
    junto, na vez do comandamento mais baixo do bloco. Ninguem muda de passagem.
    """
    passages = {}
    for member in placed:
        passages.setdefault(member["passagem_atribuida"], []).append(member)
    result = []
    for group in passages.values():
        lowest = {}
        for member in group:
            block, height = member["bloco_numero"], command_height(member)
            lowest[block] = min(height, lowest.get(block, height))
        ordered = sorted(
            group,
            key=lambda m: (bool(m.get("tandem")), lowest[m["bloco_numero"]], m["bloco_numero"],
                           command_height(m)),
        )
        numbers = {}
        for position, member in enumerate(ordered, 1):
            number = numbers.setdefault(member["bloco_numero"], len(numbers) + 1)
            result.append({
                **member, "ordem": position, "ordem_doutrinaria": member["ordem"],
                "bloco_numero": number, "bloco": str(number),
                "altura_ordem_ft": command_height(member),
            })
    return result


CAUDA_MAXIMO = 16  # "equipe com mais de 16 saltadores nao e aconselhavel"


def suggest_max_per_passage(members, launch_type, interval_s, aircraft_speed_ms, reach):
    """Maior passagem em que todos ainda abrem ao alcance da area de pouso.

    Modelo de apoio (dispersao maxima do DKVA), a validar pelo MSL. members traz
    "identificacao", "velame" e "altura_comandamento_ft"; reach(modelo, altura)
    devolve (velame aberto em m, margem de seguranca em m) ou levanta ValueError.
    Vale o saltador de menor alcance, um saltador por bloco. Sem dado de qualquer
    saltador, nao ha numero.
    """
    models = {item["team_label"]: item["model"] for item in CANOPY_CATALOG}
    limit, missing, cache = None, {}, {}
    for member in members:
        model = models.get(member["velame"], member["velame"])
        key = (model, int(member["altura_comandamento_ft"]))
        try:
            if key not in cache:
                cache[key] = reach(*key)
        except ValueError as exc:
            missing.setdefault(str(exc), []).append(str(member["identificacao"]))
            continue
        va_m, margin_m = cache[key]
        dispersion = max_dispersion(launch_type, va_m, margin_m)
        if limit is None or dispersion < limit["dispersao_m"]:
            limit = {
                "limitante": str(member["identificacao"]), "velame": model, "altura_ft": key[1],
                "va_m": va_m, "dispersao_m": dispersion,
            }
    if missing:
        reason = "; ".join(f"{', '.join(names)}: {why}" for why, names in missing.items())
        return {"maximo": None, "motivo": reason}
    if limit is None:
        return {"maximo": None, "motivo": "Nenhum saltador informado."}
    blocks = max_blocks(limit["dispersao_m"], interval_s, aircraft_speed_ms)
    if blocks is None:
        return {"maximo": None, "motivo": "Informe um intervalo entre blocos maior que zero."}
    if launch_type == "Cauda":
        blocks = min(blocks, CAUDA_MAXIMO)
    return {"maximo": blocks, "motivo": None, **limit}


def validate_command_height_edits(members, exit_height_ft):
    errors = []
    heights = {}
    exit_height = float(exit_height_ft)
    if not math.isfinite(exit_height):
        raise ValueError("Altura de saída inválida")

    for member in members:
        name = str(member.get("identificacao") or "Saltador")
        try:
            height = float(member["altura_comandamento_ft"])
            minimum = float(member.get("minimum_ft", 0))
        except (KeyError, TypeError, ValueError):
            errors.append(f"{name}: informe um comandamento numérico.")
            continue
        if not math.isfinite(height) or not math.isfinite(minimum):
            errors.append(f"{name}: comandamento ou mínimo não numérico.")
            continue
        heights.setdefault(height, []).append(member)
        if height < minimum:
            errors.append(
                f"{name}: {height:g} ft abaixo do mínimo aplicável de {minimum:g} ft."
            )
        if height >= exit_height:
            errors.append(
                f"{name}: comandamento deve ficar abaixo da altura de saída ({exit_height:g} ft)."
            )

    distinct_heights = sorted(heights)
    for lower, upper in zip(distinct_heights, distinct_heights[1:]):
        if upper - lower < 500:
            errors.append(
                f"Intervalo menor que 500 ft entre os grupos de {lower:g} ft e {upper:g} ft."
            )

    for height, group in heights.items():
        if len(group) > 6:
            errors.append(f"Mais de 6 saltadores definidos a {height:g} ft.")
        blocks = [str(member.get("bloco") or "").strip() for member in group]
        if len(blocks) != len(set(blocks)):
            errors.append(
                f"Blocos repetidos a {height:g} ft; no máximo 6, todos de blocos diferentes."
            )
    return errors
