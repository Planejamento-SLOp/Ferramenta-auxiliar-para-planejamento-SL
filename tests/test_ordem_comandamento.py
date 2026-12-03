"""Nariz: quem comanda mais baixo sai primeiro, ao clicar em Aplicar ordem. Tandem sempre por ultimo."""
from io import BytesIO

import pandas as pd
import pytest
from openpyxl import load_workbook

from equipes import (CANOPY_SCALE, WORK_SCALE, order_by_command, plan_passages,
                     suggest_max_per_passage)
from tests.app_de_teste import (DKVA, EQUIPES, PAINEL, PLANEJAMENTO, aba, botao, carregar_windgram,
                                conferir, novo_app, sem_rede)

TIPOS = ["Nariz", "Cauda", "Boca do Cone"]


def _membro(nome, peso, **extra):
    return {"identificacao": nome, "trabalho_ql": WORK_SCALE[0], "velame": CANOPY_SCALE[0],
            "peso_kg": peso, "_minimum": 4000, **extra}


# Mesmo trabalho e velame: no Nariz a doutrina ordena do mais pesado para o mais leve.
CASO = [_membro("DME", 100), _membro("FIL", 95), _membro("TSV", 90),
        _membro("HLW", 85), _membro("DCZ", 80)]


def _doutrina(tipo, roster=CASO, maximo=10):
    return plan_passages(roster, tipo, 5500, max_per_passage=maximo)


def _nomes(grupo):
    return [m["identificacao"] for m in grupo]


def _reordenar(placed, alturas, padrao=6500):
    return order_by_command(placed, lambda m: alturas.get(m["identificacao"], padrao))


def test_caso_fil_sai_primeiro_e_blocos_sao_renumerados():
    doutrina = _doutrina("Nariz")
    assert _nomes(doutrina) == ["DME", "FIL", "TSV", "HLW", "DCZ"]
    final = _reordenar(doutrina, {"FIL": 5500})
    assert _nomes(final) == ["FIL", "DME", "TSV", "HLW", "DCZ"]
    assert [m["bloco_numero"] for m in final] == [1, 2, 3, 4, 5]
    assert [m["ordem"] for m in final] == [1, 2, 3, 4, 5]


@pytest.mark.parametrize("tipo", TIPOS)
def test_mesma_altura_mantem_a_doutrina(tipo):
    doutrina = _doutrina(tipo)
    assert _nomes(_reordenar(doutrina, {})) == _nomes(doutrina)


@pytest.mark.parametrize("tipo", TIPOS)
def test_tres_alturas_em_ordem_crescente_com_desempate_da_doutrina(tipo):
    alturas = {"DME": 6500, "FIL": 5500, "TSV": 5000, "HLW": 6500, "DCZ": 5500}
    doutrina = _nomes(_doutrina(tipo))
    esperado = sorted(doutrina, key=lambda nome: alturas[nome])  # estavel
    assert _nomes(_reordenar(_doutrina(tipo), alturas)) == esperado


def test_nunca_muda_de_passagem():
    doutrina = _doutrina("Nariz", maximo=3)
    final = _reordenar(doutrina, {"DCZ": 3000, "TSV": 5000})
    antes = {m["identificacao"]: m["passagem_atribuida"] for m in doutrina}
    assert {m["identificacao"]: m["passagem_atribuida"] for m in final} == antes
    assert _nomes(final) == ["TSV", "DME", "FIL", "DCZ", "HLW"]
    assert [m["bloco_numero"] for m in final] == [1, 2, 3, 1, 2]


def test_bloco_informado_continua_saindo_junto():
    roster = [_membro("A", 100), _membro("B", 95, bloco="x"), _membro("C", 90, bloco="x")]
    final = _reordenar(_doutrina("Nariz", roster), {"C": 5000, "A": 6000})
    assert _nomes(final) == ["C", "B", "A"]
    assert [m["bloco_numero"] for m in final] == [1, 1, 2]


def test_sugerido_acompanha_o_saltador():
    doutrina = _doutrina("Cauda", maximo=10)
    sugerido = {m["identificacao"]: m["sugerido_ft"] for m in doutrina}
    final = _reordenar(doutrina, {"FIL": 5000})
    assert {m["identificacao"]: m["sugerido_ft"] for m in final} == sugerido


# ---- no app ----

@pytest.fixture
def sem_internet(monkeypatch):
    sem_rede(monkeypatch)


def _tabela_do_caso():
    return pd.DataFrame([
        {"identificacao": nome, "categoria": categoria, "trabalho_ql": WORK_SCALE[0],
         "velame": "OPERACIONAL VP 300", "peso_kg": peso, "tandem": False,
         "bloco": None, "passagem": None}
        for nome, categoria, peso in [("DME", "B", 100.0), ("FIL", "D", 95.0), ("TSV", "B", 90.0),
                                      ("HLW", "C", 85.0), ("DCZ", "B", 80.0)]
    ])


def _app(tipo="Nariz", app=None, tabela=None):
    app = app or novo_app()
    if "plan" not in app.session_state:
        app.session_state["plan"] = {}
    app.session_state["plan"]["equipes_membros"] = (None, _tabela_do_caso() if tabela is None else tabela)
    aba(app, EQUIPES)
    conferir(app.selectbox(key="equipes_tipo_lancamento").set_value(tipo).run())
    conferir(app.number_input(key="equipes_intervalo").set_value(2.0).run())
    conferir(app.text_input(key="equipes_max_passagem_text").set_value("10").run())
    return app


def _aplicar(app):
    conferir(app.button(key="equipes_aplicar_ordem").click().run())


def _textos(app):
    return [e.value for e in [*app.caption, *app.info, *app.warning, *app.error, *app.success, *app.markdown]]


def _comandar(app, nome, altura):
    conferir(app.number_input(key=f"equipes_cmd_{nome}_0").set_value(altura).run())


def _campos(app):
    return [(n.key.split("_")[2], n.value) for n in app.number_input
            if n.key.startswith("equipes_cmd_")]


def _resultado(app):
    return [(r["Bloco"], r["Saída (s)"], r["Identificação"], r["Altura comandamento (ft AGL)"])
            for r in app.session_state["equipes_resultado"]]


ESPERADO = [(1, 0, "FIL", 5500), (2, 2, "DME", 6500), (3, 4, "TSV", 6500),
            (4, 6, "HLW", 6500), (5, 8, "DCZ", 6500)]


def _caso(app):
    for nome in ("DME", "FIL", "TSV", "HLW", "DCZ"):
        _comandar(app, nome, 6500)
    _comandar(app, "FIL", 5500)


DOUTRINA = ["DME", "FIL", "TSV", "HLW", "DCZ"]


def test_so_reordena_ao_clicar_em_aplicar_ordem(sem_internet):
    app = _app()
    _caso(app)
    assert [n for n, _ in _campos(app)] == DOUTRINA
    assert any("clique em Aplicar ordem" in x for x in _textos(app))
    assert not [w.value for w in app.warning if "comanda abaixo" in w.value]
    _aplicar(app)
    assert _resultado(app) == ESPERADO
    assert _campos(app) == [(nome, altura) for _, _, nome, altura in ESPERADO]
    assert not any("clique em Aplicar ordem" in x for x in _textos(app))
    # novo ajuste nao mexe na ordem antes de novo clique
    _comandar(app, "DCZ", 5000)
    assert [n for n, _ in _campos(app)] == ["FIL", "DME", "TSV", "HLW", "DCZ"]
    _aplicar(app)
    assert [n for n, _ in _campos(app)] == ["DCZ", "FIL", "DME", "TSV", "HLW"]
    assert dict(_campos(app)) == {"DCZ": 5000, "FIL": 5500, "DME": 6500, "TSV": 6500, "HLW": 6500}


def test_ordem_aplicada_vai_para_a_exportacao_e_fica_apos_trocar_de_aba(sem_internet):
    app = _app()
    _caso(app)
    _aplicar(app)
    aba(app, PAINEL)
    sheet = load_workbook(BytesIO(app.session_state["exportacao_completa"]))["Divisão das Equipes"]
    inicio = next(r[0].row for r in sheet.iter_rows() if r[0].value == "Passagem")
    titulos = [c.value for c in sheet[inicio]]
    linhas = [dict(zip(titulos, (c.value for c in sheet[inicio + i]))) for i in range(1, 6)]
    assert [(l["Bloco"], l["Saída (s)"], l["Identificação"], l["Altura comandamento (ft AGL)"])
            for l in linhas] == ESPERADO
    assert linhas[0]["Justificativa"] == "Ordem ajustada pela altura de comandamento (5500 ft)."
    aba(app, EQUIPES)
    assert _campos(app) == [(nome, altura) for _, _, nome, altura in ESPERADO]


def test_voltar_ao_minimo_desfaz_a_ordem_aplicada(sem_internet):
    app = _app()
    _caso(app)
    _aplicar(app)
    botao(app, "Voltar ao mínimo aplicável")
    assert [n for n, _ in _campos(app)] == DOUTRINA


@pytest.mark.parametrize("tipo", ["Cauda", "Boca do Cone"])
def test_cauda_e_boca_do_cone_seguem_so_a_doutrina(sem_internet, tipo):
    app = _app(tipo)
    antes = [n for n, _ in _campos(app)]
    _caso(app)
    assert [n for n, _ in _campos(app)] == antes
    assert not [b for b in app.button if b.key == "equipes_aplicar_ordem"]
    assert [w.value for w in app.warning if "comanda abaixo" in w.value]  # alerta que ja existia


# ---- tandem sempre por ultimo ----

@pytest.mark.parametrize("tipo", TIPOS)
def test_tandem_sai_por_ultimo_mesmo_comandando_mais_baixo(tipo):
    roster = [_membro("TDM", 120, tandem=True), *CASO]
    final = _reordenar(_doutrina(tipo, roster), {"TDM": 3000})
    assert _nomes(final)[-1] == "TDM"


@pytest.mark.parametrize("tipo", TIPOS)
def test_tandem_nao_divide_bloco_com_quem_nao_e_tandem(tipo):
    roster = [_membro("TDM", 120, tandem=True, bloco="x"), _membro("A", 90, bloco="x"), _membro("B", 80)]
    placed = _doutrina(tipo, roster)
    tandem = placed[-1]
    assert tandem["identificacao"] == "TDM"
    assert [m["bloco_numero"] for m in placed].count(tandem["bloco_numero"]) == 1
    assert tandem["bloco_numero"] == max(m["bloco_numero"] for m in placed)


# ---- maximo sugerido por passagem ----

def _alcances(tabela):
    return lambda model, height: tabela[(model, height)]


def _saltador(nome, velame, altura):
    return {"identificacao": nome, "velame": velame, "altura_comandamento_ft": altura}


def test_sugestao_usa_o_saltador_de_menor_alcance():
    membros = [_saltador("A", "OPERACIONAL VP 300", 5500), _saltador("B", "MERLIN", 5500)]
    r = suggest_max_per_passage(membros, "Nariz", 3.0, 70.0, _alcances(
        {("VP 300", 5500): (1839.1, 400), ("Merlin 260", 5500): (2499.8, 800)}))
    assert (r["maximo"], r["limitante"], r["va_m"], r["dispersao_m"]) == (8, "A", 1839.1, 1839.1)


def test_sugestao_nao_da_numero_sem_dado_de_velame():
    membros = [_saltador("A", "OPERACIONAL VP 300", 5500), _saltador("B", "NAVIGATOR", 5500)]

    def alcance(model, height):
        if model == "Navigator":
            raise ValueError("V ou G de Navigator está [A CONFIRMAR].")
        return 1839.1, 400

    r = suggest_max_per_passage(membros, "Nariz", 3.0, 70.0, alcance)
    assert r["maximo"] is None and "B" in r["motivo"] and "Navigator" in r["motivo"]


def test_sugestao_na_cauda_respeita_o_limite_de_16_ja_existente():
    r = suggest_max_per_passage([_saltador("A", "MERLIN", 5500)], "Cauda", 1.0, 40.0,
                                lambda *_: (2500.0, 800))
    assert r["maximo"] == 16


def test_sugestao_no_app_confere_com_o_alcance_do_dkva(sem_internet):
    app = carregar_windgram(novo_app())
    aba(app, PLANEJAMENTO)
    conferir(app.number_input(key="altura_comandamento").set_value(5500.0).run())
    aba(app, DKVA)
    va = app.session_state["dkva_latest"]["va_m"]
    tabela = _tabela_do_caso()
    app = _app(app=app, tabela=tabela)
    for nome in DOUTRINA:
        _comandar(app, nome, 5500)
    esperado = int(va // (2.0 * 70.0))
    assert any(f"Máximo sugerido por passagem: **{esperado}**" in m.value for m in app.markdown)
    conferir(app.button(key="equipes_usar_sugerido").click().run())
    assert app.text_input(key="equipes_max_passagem_text").value == str(esperado)


def test_sem_windgram_a_sugestao_explica_o_que_falta(sem_internet):
    app = _app()
    assert any("Máximo sugerido indisponível" in x and "Windgram" in x for x in _textos(app))
