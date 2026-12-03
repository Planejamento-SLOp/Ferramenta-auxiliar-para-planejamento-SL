from equipes import WORK_SCALE, check_launch_order, plan_passages


def _member(name, work, minimum=3000, **extra):
    return {"identificacao": name, "trabalho_ql": work, "velame": "SCORPION",
            "peso_kg": 80, "_minimum": minimum, **extra}


WORKS = ["DIVE", "SIT FLY", "DORSO", "LOOP", "QE", "SLOP", "FQL", "VOO LATERAL"]
ROSTER = [_member(f"S{i}", work) for i, work in enumerate(WORKS)]


def _by_passage(placed):
    result = {}
    for member in placed:
        result.setdefault(member["passagem_atribuida"], []).append(member)
    return result


def test_blocos_reiniciam_e_regra_do_nariz_vale_em_cada_passagem():
    passages = _by_passage(plan_passages(ROSTER, "Nariz", 5500, max_per_passage=4))

    assert list(passages) == [1, 2]
    for group in passages.values():
        assert [m["bloco_numero"] for m in group] == [1, 2, 3, 4]
        assert [m["ordem"] for m in group] == [1, 2, 3, 4]
        heights = [m["sugerido_ft"] for m in group]
        assert heights == [5500, 5500, 5500, 5500]  # blocos diferentes, ate 6 por altura


def test_regra_da_cauda_reaplicada_so_entre_a_passagem():
    roster = [_member(f"S{i}", WORKS[i], bloco="A" if i % 2 else "B") for i in range(8)]
    for group in _by_passage(plan_passages(roster, "Cauda", 5500, max_per_passage=4)).values():
        ranks = [WORK_SCALE.index(m["trabalho_ql"]) for m in group]
        assert ranks[0] > ranks[-1]  # quem afunda mais sai por ultimo na cauda
        heights = [m["sugerido_ft"] for m in group]
        assert heights == sorted(heights, reverse=True)
        assert min(heights) == 5500


def test_passagem_manual_e_respeitada():
    roster = [dict(m) for m in ROSTER]
    roster[0]["passagem"] = 2
    placed = plan_passages(roster, "Nariz", 5500, max_per_passage=4)
    diver = next(m for m in placed if m["identificacao"] == "S0")
    assert diver["passagem_atribuida"] == 2
    assert [len(g) for g in _by_passage(placed).values()] == [4, 4]


def test_divisao_pelo_numero_de_passagens():
    placed = plan_passages(ROSTER, "Nariz", 5500, passage_count=3)
    assert [len(g) for g in _by_passage(placed).values()] == [3, 3, 2]


def test_mesmo_bloco_informado_recebe_o_mesmo_numero():
    roster = [_member("A", "DIVE", bloco="x"), _member("B", "DIVE", bloco="x"),
              _member("C", "FQL", bloco=None)]
    placed = plan_passages(roster, "Nariz", 5500, max_per_passage=8)
    assert [m["bloco_numero"] for m in placed] == [1, 1, 2]


def test_minimo_maior_so_eleva_a_base_da_propria_passagem():
    roster = [_member("A", "DIVE", 6000), _member("B", "FQL", 3000)]
    placed = plan_passages(roster, "Nariz", 4000, max_per_passage=1)
    assert [m["sugerido_ft"] for m in placed] == [6000, 4000]


def _heights(values, tandem=()):
    return [{"identificacao": f"S{i}", "altura_comandamento_ft": v, "tandem": i in tandem}
            for i, v in enumerate(values)]


def test_alerta_de_ordem_de_comandamento():
    assert check_launch_order(_heights([4000, 4500, 4500]), "Nariz") == []
    assert len(check_launch_order(_heights([4500, 4000]), "Nariz")) == 1
    assert check_launch_order(_heights([5000, 4500, 4500]), "Cauda") == []
    assert len(check_launch_order(_heights([4500, 5000]), "Cauda")) == 1
    assert check_launch_order(_heights([5500, 5000, 4500, 5000]), "Boca do Cone") == []
    assert len(check_launch_order(_heights([4500, 5000, 4500, 5000]), "Boca do Cone")) == 1
    assert check_launch_order(_heights([5000, 4500, 5500], tandem=(2,)), "Cauda") == []
