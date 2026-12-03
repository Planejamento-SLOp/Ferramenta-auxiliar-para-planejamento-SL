"""O app inteiro: preencher, trocar de aba em varias ordens e voltar."""
import pytest

from tests.app_de_teste import (
    CONTROLE, DAA, DKVA, EQUIPES, FOLDER, PAINEL, PLANEJAMENTO, VELAME,
    aba, botao, carregar_windgram, conferir, novo_app, sem_rede,
)

ORDEM = [PAINEL, FOLDER, EQUIPES, VELAME, DAA, PLANEJAMENTO, CONTROLE, DKVA, PAINEL]

# (aba, tipo, chave, valor digitado)
PREENCHIMENTO = [
    (PLANEJAMENTO, "text_input", "dados__localidade", "ZL TESTE"),
    (PLANEJAMENTO, "text_input", "dados__busca", "cidade teste"),
    (PLANEJAMENTO, "number_input", "perda_comandamento", 800.0),
    (PLANEJAMENTO, "number_input", "altura_saida", 12500.0),
    (VELAME, "number_input", "velame__a", 6.0),
    (VELAME, "number_input", "velame__fs", 2.5),
    (VELAME, "number_input", "velame__ctehz", 22.0),
    (VELAME, "number_input", "velame__v", 11.0),
    (VELAME, "number_input", "velame__k", 41.0),
    (VELAME, "text_input", "velame__busca_aerodromo", "aerodromo teste"),
    (VELAME, "text_input", "velame__novo_nome", "Perfil teste"),
    (CONTROLE, "number_input", "controle__distancia", 1.2),
    (CONTROLE, "radio", "tipo_lanc_geral", "Lançamento de Cauda"),
    (CONTROLE, "selectbox", "sel_aero_kmz", "Outra (Manual)"),
    (CONTROLE, "number_input", "num_aero_kmz4", 55.0),
    (CONTROLE, "number_input", "nb_kmz_geral", 4),
    (CONTROLE, "number_input", "ib_kmz_geral", 2.5),
    (DKVA, "number_input", "dkva_min_over_target", 1600.0),
    (DKVA, "selectbox", "dkva_aircraft", "C-95"),
    (DKVA, "number_input", "dkva_drag_C-95", 320.0),
    (DKVA, "number_input", "nb_dkva", 5),
    (DKVA, "number_input", "ib_dkva", 4.0),
    (DKVA, "number_input", "dkva_declination", -20.5),
    (DKVA, "text_input", "dkva_gdh", "031200"),
    (DKVA, "radio", "tipo_lanc_dkva_radio", "Cauda"),
    (DKVA, "selectbox", "dkva_map_type", "Cauda"),
    (DKVA, "text_input", "dkva_airfield_query", "pista teste"),
    (EQUIPES, "selectbox", "equipes_tipo_lancamento", "Cauda"),
    (EQUIPES, "selectbox", "equipes_situacao", "Operacional"),
    (EQUIPES, "number_input", "equipes_altura_saida", 11800),
    (EQUIPES, "text_input", "equipes_max_passagem_text", "8"),
    (EQUIPES, "number_input", "equipes_numero_passagens", 2),
    (EQUIPES, "number_input", "equipes_intervalo", 4.0),
    (EQUIPES, "selectbox", "equipes_aeronave", "C-95"),
    (EQUIPES, "number_input", "equipes_altura_base", 6000),
    (DAA, "number_input", "daa_dep_ft", 2450.0),
    (DAA, "number_input", "daa_ps_ft", 3100.0),
    (DAA, "selectbox", "daa_equipment", "Vigil"),
    (DAA, "number_input", "daa_qfe_hpa", 915.0),
    (FOLDER, "selectbox", "sel_aero_folder", "Outra (Manual)"),
    (FOLDER, "number_input", "num_aero_f4", 64.0),
    (FOLDER, "selectbox", "folder_tipo_lancamento", "Lançamento de Cauda"),
    (FOLDER, "selectbox", "formato_coord_folder", "GD - Graus decimais"),
    (FOLDER, "text_input", "folder_lat_4_fora", "-17.5000"),
    (FOLDER, "text_input", "folder_lon_4_fora", "-49.6000"),
    (FOLDER, "number_input", "folder_base_nuvens", 14000),
]


@pytest.fixture(autouse=True)
def rede_desligada(monkeypatch):
    sem_rede(monkeypatch)


def _widget(app, tipo, chave):
    return getattr(app, tipo)(key=chave)


def _preparado():
    app = carregar_windgram(novo_app())
    aba(app, VELAME)
    return botao(app, "Calcular D")  # libera a exportacao KMZ dos pontos de controle


def _preencher(app):
    for nome, tipo, chave, valor in PREENCHIMENTO:
        if app.radio(key="aba_ativa_principal").value != nome:
            aba(app, nome)
        conferir(_widget(app, tipo, chave).set_value(valor).run())


def _conferir_tudo(app):
    diferentes = []
    atual = None
    for nome, tipo, chave, valor in PREENCHIMENTO:
        if atual != nome:
            aba(app, nome)
            atual = nome
        lido = _widget(app, tipo, chave).value
        if lido != valor:
            diferentes.append((nome, chave, valor, lido))
    assert diferentes == []


def test_nada_se_perde_trocando_de_aba():
    app = _preparado()
    _preencher(app)
    for nome in ORDEM:
        aba(app, nome)
    _conferir_tudo(app)
    for nome in reversed(ORDEM):
        aba(app, nome)
    _conferir_tudo(app)


def test_sem_aviso_de_valor_padrao_em_conflito(monkeypatch):
    from streamlit.elements.lib import policies

    monkeypatch.setattr(policies, "_shown_default_value_warning", False)
    app = carregar_windgram(novo_app())
    for nome in [PLANEJAMENTO, *ORDEM, *ORDEM]:
        aba(app, nome)
        assert [w.value for w in app.warning if "Session State" in w.value] == []


def test_windgram_e_comandamento_permanecem():
    app = carregar_windgram(novo_app(), comandamento=6000.0)
    texto = app.text_area(key="windgram_texto").value
    aba(app, FOLDER)
    aba(app, PLANEJAMENTO)
    assert app.text_area(key="windgram_texto").value == texto
    assert app.number_input(key="altura_comandamento").value == 6000.0


def test_alterar_dado_de_entrada_atualiza_as_abas_dependentes():
    app = carregar_windgram(novo_app())
    conferir(app.number_input(key="altura_saida").set_value(13000.0).run())
    aba(app, FOLDER)
    assert any("**Altura de lançamento:** 13.000 ft" == m.value for m in app.markdown)
    aba(app, EQUIPES)
    assert app.number_input(key="equipes_altura_saida").value == 13000
    aba(app, DKVA)
    assert app.number_input(key="dkva_launch_ft").value == 13000.0
    conferir(app.number_input(key="dkva_launch_ft").set_value(12800.0).run())
    aba(app, PLANEJAMENTO)
    assert app.number_input(key="altura_saida").value == 12800.0
    assert app.session_state["limites_camadas"][2] == 12800.0


def test_camadas_recalculam_quando_o_parametro_muda_em_outra_aba():
    app = carregar_windgram(novo_app())
    antes = app.session_state["df_windgram"]["Fase"].tolist()
    aba(app, DKVA)
    conferir(app.number_input(key="dkva_command_ft").set_value(9000.0).run())
    aba(app, PAINEL)
    depois = app.session_state["df_windgram"]["Fase"].tolist()
    assert app.session_state["limites_camadas"][1] == 9000.0
    assert antes != depois


def test_ordem_das_abas_nao_muda_o_padrao_de_cada_tela():
    app = novo_app()
    aba(app, PLANEJAMENTO)
    assert app.number_input(key="altura_comandamento").value == 12000.0
    assert app.number_input(key="altura_saida").value == 12000.0
    aba(app, EQUIPES)
    assert app.number_input(key="equipes_altura_saida").value == 12000
    aba(app, VELAME)
    assert app.number_input(key="velame__a").value == 12.0


def test_d_calculado_continua_na_tela_e_avisa_quando_fica_desatualizado():
    app = carregar_windgram(novo_app())
    aba(app, VELAME)
    botao(app, "Calcular D")
    distancia = [m.value for m in app.metric if m.label == "D em NM"]
    aba(app, PAINEL)
    aba(app, VELAME)
    assert [m.value for m in app.metric if m.label == "D em NM"] == distancia
    assert not any("desatualizado" in w.value for w in app.warning)
    conferir(app.number_input(key="velame__fs").set_value(3.0).run())
    assert any("desatualizado" in w.value for w in app.warning)


def test_limpar_planejamento_volta_tudo_ao_padrao():
    app = _preparado()
    _preencher(app)
    conferir(app.button(key="plano_limpar").click().run())
    conferir(app.button(key="plano_confirmar").click().run())
    assert "df_windgram" not in app.session_state
    aba(app, PLANEJAMENTO)
    assert app.text_area(key="windgram_texto").value == ""
    assert app.number_input(key="perda_comandamento").value == 1000.0
    assert app.text_input(key="dados__localidade").value == ""
    aba(app, FOLDER)
    assert app.text_input(key="folder_lat_4_fora").value == "-"
    assert app.number_input(key="folder_base_nuvens").value is None
    aba(app, EQUIPES)
    assert app.text_input(key="equipes_max_passagem_text").value == ""
