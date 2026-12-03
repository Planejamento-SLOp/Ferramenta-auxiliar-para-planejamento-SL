"""Exportacao do app inteiro: valores iguais aos da tela, com ou sem a aba aberta."""
from io import BytesIO

import pandas as pd
import pytest
from openpyxl import load_workbook

from tests.app_de_teste import (
    CONTROLE, DAA, DKVA, EQUIPES, FOLDER, PAINEL, PLANEJAMENTO, VELAME,
    aba, botao, carregar_windgram, conferir, novo_app, sem_rede,
)

ABAS = ["Dados do Salto", "Camadas e Ventos", "Cálculo do PS", "DKVA",
        "Divisão das Equipes", "Ajuste de DAA", "Folder do Piloto"]

# Saltadores inventados para teste.
SALTADORES = pd.DataFrame([
    {"identificacao": "Saltador Um", "categoria": "C", "trabalho_ql": None, "velame": None,
     "peso_kg": 80.0, "tandem": False, "bloco": None, "passagem": None},
    {"identificacao": "Saltador Dois", "categoria": "AI", "trabalho_ql": None, "velame": None,
     "peso_kg": 95.0, "tandem": False, "bloco": None, "passagem": None},
])


def saltadores():
    from equipes import CANOPY_SCALE, WORK_SCALE

    frame = SALTADORES.copy()
    frame["trabalho_ql"] = WORK_SCALE[0]
    frame["velame"] = CANOPY_SCALE[0]
    return frame


@pytest.fixture(autouse=True)
def rede_desligada(monkeypatch):
    sem_rede(monkeypatch)


def preparado():
    app = carregar_windgram(novo_app())
    conferir(app.text_input(key="dados__localidade").set_value("ZL TESTE").run())
    aba(app, VELAME)
    botao(app, "Calcular D")
    app.session_state["plan"]["equipes_membros"] = (None, saltadores())
    aba(app, EQUIPES)
    conferir(app.text_input(key="equipes_max_passagem_text").set_value("10").run())
    return app


def exportado(app):
    return load_workbook(BytesIO(app.session_state["exportacao_completa"]))


def celulas(sheet):
    return [c.value for row in sheet.iter_rows() for c in row if c.value is not None]


def tabela(sheet, primeiro, coluna_inicial=1):
    """Linhas da tabela cujo cabecalho comeca por `primeiro`, como dicionarios."""
    for row in sheet.iter_rows():
        if row[0].value == primeiro and row[1].value is not None:
            cabecalho = [c.value for c in row if c.value is not None]
            linhas = []
            numero = row[0].row + 1
            while sheet.cell(numero, 1).value is not None:
                linhas.append({t: sheet.cell(numero, i + 1) for i, t in enumerate(cabecalho)})
                numero += 1
            return linhas
    raise AssertionError(f"tabela {primeiro} não encontrada em {sheet.title}")


def metrica(app, rotulo):
    return [m.value for m in app.metric if m.label == rotulo][0]


def test_planejamento_completo_tem_uma_aba_por_secao():
    app = preparado()
    livro = exportado(app)
    assert livro.sheetnames == ABAS
    for sheet in livro.worksheets:
        assert sheet["A1"].value.startswith("PLANEJAMENTO SLOp — ")
        assert "ZL TESTE" in celulas(sheet), sheet.title
        assert sheet.freeze_panes and sheet.print_area
        assert not any("segment_id" in str(v) or "azimuth" in str(v) for v in celulas(sheet))


def test_dkva_exportado_sem_abrir_a_aba_e_igual_ao_da_tela():
    app = preparado()
    sem_abrir = tabela(exportado(app)["DKVA"], "Segmento")
    sem_abrir = [[c.value for c in linha.values()] for linha in sem_abrir]
    aba(app, DKVA)
    tela = [d.value for d in app.dataframe if "Segmento" in d.value.columns
            and "Lat início" in d.value.columns][0]
    assert sem_abrir == tela.values.tolist()
    aba(app, PAINEL)
    depois = tabela(exportado(app)["DKVA"], "Segmento")
    assert [[c.value for c in linha.values()] for linha in depois] == sem_abrir
    resumo = {l["Item"].value: l["Valor"].value for l in tabela(exportado(app)["DKVA"], "Item")}
    assert f"{resumo['Velame aberto (m)']} m" == str(app.session_state["dkva_latest"]["va_m"]) + " m"


def test_pontos_de_saida_exportados_iguais_aos_da_tela():
    app = preparado()
    aba(app, DKVA)
    tela = [d.value for d in app.dataframe if "Coordenada PS (GMS)" in d.value.columns][0]
    # Na planilha cada ponto e uma coluna (cabe no A4); cada campo, uma linha.
    planilha = {l["Ponto"].value: l for l in tabela(exportado(app)["DKVA"], "Ponto")}
    for _, ponto in tela.iterrows():
        for campo in tela.columns.drop("Ponto"):
            assert planilha[campo][ponto["Ponto"]].value == ponto[campo]


def test_equipes_com_comandamento_abaixo_do_minimo_destacado():
    app = preparado()
    primeiro = [n for n in app.number_input if n.key.startswith("equipes_cmd_")][0]
    chave = primeiro.key
    conferir(app.number_input(key=chave).set_value(1000).run())
    aba(app, PAINEL)
    sheet = exportado(app)["Divisão das Equipes"]
    linhas = tabela(sheet, "Passagem")
    abaixo = [l for l in linhas if l["Situação"].value == "ABAIXO DO MÍNIMO"]
    assert len(abaixo) == 1
    assert abaixo[0]["Altura comandamento (ft AGL)"].value == 1000
    assert abaixo[0]["Altura comandamento (ft AGL)"].fill.fgColor.rgb.endswith("B00020")
    assert "Altura de comandamento abaixo do mínimo" in celulas(sheet)
    aba(app, EQUIPES)
    assert app.number_input(key=chave).value == 1000


def test_daa_exportado_igual_ao_da_tela():
    app = preparado()
    aba(app, DAA)
    conferir(app.number_input(key="daa_dep_ft").set_value(2500.0).run())
    conferir(app.number_input(key="daa_ps_ft").set_value(3100.0).run())
    conferir(app.selectbox(key="daa_equipment").set_value("Vigil Militar").run())
    tela = {m.label: m.value for m in app.metric}
    aba(app, PAINEL)
    itens = {l["Item"].value: l["Valor"] for l in tabela(exportado(app)["Ajuste de DAA"], "Item")}
    assert tela["Vigil Militar — QNH PS"] == f"{itens['Vigil Militar — QNH PS (hPa)'].value} hPa"
    assert tela["Vigil Militar — Alt PS"] == f"+{itens['Vigil Militar — Alt PS (ft)'].value:.0f} ft"
    ajuste = itens["Ajuste de altímetro (Dep − Pouso) (ft)"]
    assert tela["Ajuste de altímetro (Dep − Pouso)"].startswith(f"{ajuste.value:+.0f} ft")
    assert isinstance(ajuste.value, (int, float))


def test_folder_e_camadas_acompanham_a_tela():
    app = preparado()
    aba(app, FOLDER)
    conferir(app.text_input(key="folder_lat_4_fora").set_value("-17.5000").run())
    aba(app, PAINEL)
    livro = exportado(app)
    assert "-17.5000" in celulas(livro["Folder do Piloto"])
    camadas = tabela(livro["Camadas e Ventos"], "Pressão (mb)")
    tela = app.session_state["df_windgram"]
    assert [l["Pressão (mb)"].value for l in camadas] == tela["Pressão mb"].tolist()
    assert [l["Fase"].value for l in camadas] == tela["Fase"].tolist()


def test_dkva_usado_no_folder_acompanha_mudanca_feita_em_outra_aba():
    app = preparado()
    aba(app, DKVA)
    antes = app.session_state["dkva_latest"]["ql_m"]
    aba(app, PLANEJAMENTO)
    conferir(app.number_input(key="altura_saida").set_value(13000.0).run())
    aba(app, FOLDER)
    depois = app.session_state["dkva_latest"]["ql_m"]
    assert depois != antes
    aba(app, DKVA)
    assert app.session_state["dkva_latest"]["ql_m"] == depois


def test_sem_dados_a_exportacao_nao_inventa_nem_quebra():
    app = novo_app()
    livro = exportado(app)
    assert livro.sheetnames == ABAS
    assert "—" in celulas(livro["Dados do Salto"])
    assert any("Windgram" in str(v) for v in celulas(livro["DKVA"]))


def test_exportacao_da_aba_ativa():
    app = preparado()
    aba(app, DAA)
    livro = load_workbook(BytesIO(app.session_state["exportacao_aba"]))
    assert livro.sheetnames == ["Ajuste de DAA"]
    aba(app, PAINEL)
    assert "exportacao_aba" not in app.session_state


def test_memoria_de_calculo_e_folder_exportam_numeros():
    app = preparado()
    aba(app, DKVA)
    tela = [d.value for d in app.dataframe if "D (m)" in d.value.columns][0]
    aba(app, PAINEL)
    livro = exportado(app)
    memoria = [l for l in tabela(livro["DKVA"], "Fase") if "D (m)" in l]
    for linha, (_, mostrado) in zip(memoria, tela.iterrows()):
        assert f"{linha['V (kt)'].value:.3f}" == mostrado["V (kt)"]
        assert f"{linha['Direção (° V)'].value:03d}" == mostrado["Direção (° V)"]
        assert f"{linha['D (m)'].value:.2f}" == mostrado["D (m)"]
        assert linha["Direção (° V)"].number_format == '000"°"'
    folder = {l["Item"].value: l["Valor"] for l in tabela(livro["Folder do Piloto"], "Item")}
    assert folder["Altura de lançamento"].value == 12000
    assert folder["Altura de lançamento"].number_format == '#,##0 "ft"'
    assert isinstance(folder["Distância teórica 1' fora"].value, int)
    assert folder["Eixo de lançamento"].number_format == '000"°"'
