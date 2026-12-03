"""Padrao visual unico das planilhas exportadas."""
from datetime import datetime
from io import BytesIO

from openpyxl import load_workbook

from export_excel import Coluna, Secao, Tabela, gerar_xlsx, nome_arquivo

QUANDO = datetime(2026, 12, 3, 16, 33)


def _secao(linhas=None, destaques=None, colunas=None, tabelas=None):
    colunas = colunas or [
        Coluna("Segmento"),
        Coluna("Azimute (°V)", "azimute"),
        Coluna("Distância (m)", "metros"),
        Coluna("V (kt)", "decimal", 3),
        Coluna("Nível (mb)", "mb"),
        Coluna("Altura (ft)", "ft"),
        Coluna("Observação"),
    ]
    linhas = linhas or [
        ["VELAME ABERTO", 82, 2092.4, 6.8, 900, 5500, ""],
        ["=SOMA(A1)", 280.0, 300, 19.5, 850, 12000, None],
    ]
    return Secao(
        aba="DKVA",
        titulo="PLANEJAMENTO SLOp — DKVA",
        identificacao=[("Área de salto", "ZL TESTE"), ("Altitude da área (ft MSL)", 1815.0, "ft"),
                       ("Aeronave", None)],
        tabelas=tabelas or [Tabela("Segmentos", colunas, linhas, destaques=destaques or {})],
    )


def _abrir(secoes):
    return load_workbook(BytesIO(gerar_xlsx(secoes, QUANDO)))


def _linha_do_cabecalho(sheet, primeiro="Segmento"):
    for row in sheet.iter_rows(min_col=1, max_col=1):
        if row[0].value == primeiro:
            return row[0].row
    raise AssertionError(f"cabeçalho {primeiro} não encontrado")


def test_cabecalho_do_arquivo_e_identificacao():
    sheet = _abrir([_secao()])["DKVA"]
    textos = [str(c.value) for row in sheet.iter_rows() for c in row if c.value is not None]
    assert sheet["A1"].value == "PLANEJAMENTO SLOp — DKVA"
    assert "Gerado em 03/12/2026 16:33" in textos
    assert "ZL TESTE" in textos and "Altitude da área (ft MSL)" in textos
    assert textos[textos.index("Aeronave") + 1] == "—"


def test_numeros_continuam_numeros_com_formato():
    sheet = _abrir([_secao()])["DKVA"]
    linha = _linha_do_cabecalho(sheet) + 1
    _, azimute, distancia, velocidade, mb, altura, obs = [sheet.cell(linha, c) for c in range(1, 8)]
    assert (azimute.value, azimute.number_format) == (82, '000"°"')
    assert (distancia.value, distancia.number_format) == (2092.4, "#,##0")
    assert (velocidade.value, velocidade.number_format) == (6.8, "0.000")
    assert (mb.value, mb.number_format) == (900, "0")
    assert (altura.value, altura.number_format) == (5500, "#,##0")
    assert obs.value == "—"
    assert azimute.alignment.horizontal == "center"


def test_texto_do_usuario_nunca_vira_formula():
    sheet = _abrir([_secao()])["DKVA"]
    celula = sheet.cell(_linha_do_cabecalho(sheet) + 2, 1)
    assert (celula.value, celula.data_type) == ("=SOMA(A1)", "s")


def test_estilo_congelamento_filtro_largura_e_zebra():
    sheet = _abrir([_secao()])["DKVA"]
    linha = _linha_do_cabecalho(sheet)
    cabecalho = sheet.cell(linha, 1)
    assert cabecalho.fill.fgColor.rgb.endswith("2B2F33")
    assert cabecalho.font.color.rgb.endswith("FFFFFF") and cabecalho.font.bold
    assert cabecalho.border.bottom.color.rgb.endswith("D9B441")
    assert sheet.freeze_panes == f"A{linha + 1}"
    assert sheet.auto_filter.ref == f"A{linha}:G{linha + 2}"
    assert sheet.cell(linha + 2, 2).fill.fgColor.rgb.endswith("F2F2F2")
    assert sheet.cell(linha + 1, 2).border.left.style == "thin"
    assert sheet.column_dimensions["A"].width >= len("VELAME ABERTO")


def test_configuracao_de_impressao():
    sheet = _abrir([_secao()])["DKVA"]
    assert sheet.page_setup.paperSize == int(sheet.PAPERSIZE_A4)
    assert sheet.sheet_properties.pageSetUpPr.fitToPage
    assert (sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight) == (1, 0)
    assert sheet.page_setup.orientation == "landscape"
    assert sheet.print_area
    assert sheet.print_title_rows == f"$1:${_linha_do_cabecalho(sheet)}"
    assert sheet.oddFooter.center.text == "Planejamento SLOp — página &P de &N"


def test_poucas_colunas_ficam_em_retrato():
    secao = _secao(linhas=[["a", 1]], colunas=[Coluna("Item"), Coluna("Valor", "int")])
    assert _abrir([secao])["DKVA"].page_setup.orientation == "portrait"


def test_destaques_tem_cor_e_legenda():
    sheet = _abrir([_secao(destaques={0: "abaixo", (1, 3): "vento_forte"})])["DKVA"]
    linha = _linha_do_cabecalho(sheet)
    assert sheet.cell(linha + 1, 5).fill.fgColor.rgb.endswith("B00020")
    assert sheet.cell(linha + 2, 4).fill.fgColor.rgb.endswith("F4B6B6")
    assert sheet.cell(linha + 2, 5).fill.fgColor.rgb.endswith("F2F2F2")
    textos = [c.value for row in sheet.iter_rows() for c in row]
    assert "Legenda" in textos
    assert "Altura de comandamento abaixo do mínimo" in textos


def test_varias_tabelas_na_mesma_aba():
    tabelas = [
        Tabela("Um", [Coluna("Segmento"), Coluna("Valor", "int")], [["a", 1]]),
        Tabela("Dois", [Coluna("Item"), Coluna("Valor", "int")], []),
    ]
    sheet = _abrir([_secao(tabelas=tabelas)])["DKVA"]
    primeira = _linha_do_cabecalho(sheet)
    segunda = _linha_do_cabecalho(sheet, "Item")
    assert segunda > primeira
    assert sheet.cell(segunda + 1, 1).value == "—"
    assert sheet.print_title_rows != f"$1:${primeira}"  # nao repete o cabecalho errado


def test_uma_aba_por_secao_e_nome_de_arquivo():
    outra = _secao()
    outra.aba = "Camadas/Ventos: teste de nome muito comprido demais"
    nomes = _abrir([_secao(), outra]).sheetnames
    assert nomes[0] == "DKVA"
    assert len(nomes[1]) <= 31 and "/" not in nomes[1] and ":" not in nomes[1]
    assert nome_arquivo("PS", QUANDO) == "SLOp_PS_2026-12-03_1633.xlsx"
    assert nome_arquivo("Divisão das Equipes", QUANDO) == "SLOp_Divisao_das_Equipes_2026-12-03_1633.xlsx"


def test_formato_por_linha_em_tabela_item_valor():
    tabela = Tabela("Resumo", [Coluna("Item"), Coluna("Valor")],
                    [["Velame (m)", 2092.4], ["Rumo (°M)", 82]],
                    formatos={0: ("metros", 0), 1: ("azimute", 0)})
    sheet = _abrir([_secao(tabelas=[tabela])])["DKVA"]
    linha = _linha_do_cabecalho(sheet, "Item")
    assert sheet.cell(linha + 1, 2).number_format == "#,##0"
    assert sheet.cell(linha + 2, 2).number_format == '000"°"'
    assert sheet.cell(linha + 1, 2).alignment.horizontal == "center"


def test_identificacao_nao_alarga_colunas_de_planilha_larga():
    secao = _secao()
    secao.identificacao = [("Altura de comandamento (ft AGL)", 5500, "ft"),
                           ("Área de salto", "ZONA DE LANCAMENTO DE NOME BEM COMPRIDO")]
    secao.tabelas[0].colunas[1] = Coluna("Bloco", "int")
    sheet = _abrir([secao])["DKVA"]
    assert sheet.column_dimensions["A"].width < 24
    assert sheet.column_dimensions["B"].width < 20
    mesclas = [str(m) for m in sheet.merged_cells.ranges if m.min_row == 4]
    assert len(mesclas) == 2  # rotulo e valor ocupam varias colunas
    assert "ZONA DE LANCAMENTO DE NOME BEM COMPRIDO" in [c.value for c in sheet[4]]


def test_anexo_comeca_em_pagina_nova_depois_da_legenda():
    principal = _secao(destaques={0: "dogleg"}).tabelas[0]
    anexo = Tabela("Texto original", [Coluna("Linha")], [["500.mb 300@025"]], anexo=True)
    sheet = _abrir([_secao(tabelas=[principal, anexo])])["DKVA"]
    posicao = {c.value: c.row for row in sheet.iter_rows() for c in row if c.value is not None}
    assert posicao["Texto original"] > posicao["Legenda"]
    assert [quebra.id for quebra in sheet.row_breaks.brk] == [posicao["Texto original"] - 1]


def test_legenda_em_duas_colunas_nas_planilhas_largas():
    sheet = _abrir([_secao(destaques={0: "abaixo", 1: "dogleg"})])["DKVA"]
    posicao = {c.value: c.row for row in sheet.iter_rows() for c in row if c.value is not None}
    assert posicao["Altura de comandamento abaixo do mínimo"] == posicao[
        "Dog Leg (primeira camada do trecho de cima)"]


def test_numero_com_unidade():
    tabela = Tabela("Folder", [Coluna("Item"), Coluna("Valor")], [["Alt", 12000], ["Dist", 4200]],
                    formatos={0: ("ft_unidade", 0), 1: ("m_unidade", 0)})
    sheet = _abrir([_secao(tabelas=[tabela])])["DKVA"]
    linha = _linha_do_cabecalho(sheet, "Item")
    assert sheet.cell(linha + 1, 2).number_format == '#,##0 "ft"'
    assert sheet.cell(linha + 2, 2).number_format == '#,##0 "m"'


def test_legenda_de_planilha_larga_fica_ao_lado_da_identificacao():
    sheet = _abrir([_secao(destaques={0: "abaixo"})])["DKVA"]
    celula = {c.value: c for row in sheet.iter_rows() for c in row if c.value is not None}
    assert celula["Legenda"].row == 3 and celula["Legenda"].column > 2
    item = celula["Altura de comandamento abaixo do mínimo"]
    assert item.row < _linha_do_cabecalho(sheet)
    assert item.fill.fgColor.rgb.endswith("B00020") and item.font.color.rgb.endswith("FFFFFF")


def test_planilha_muito_larga_quebra_titulos_e_tabela_item_valor():
    colunas = [Coluna(f"Altura sugerida número {i}", "int") for i in range(12)]
    larga = Tabela("Larga", colunas, [list(range(12))])
    resumo = Tabela("Resumo", [Coluna("Item"), Coluna("Valor")],
                    [["Número de passagens (0 = pela capacidade)", "Desportivo — adestramento Bda"]])
    sheet = _abrir([_secao(tabelas=[larga, resumo])])["DKVA"]
    assert all(sheet.column_dimensions[c].width <= 18 for c in "ABCDEFGHIJKL")


def test_titulo_cabe_em_duas_linhas():
    from export_excel import _largura_do_titulo

    assert _largura_do_titulo("Altura comandamento (ft AGL)") == len("Altura comandamento")
    assert _largura_do_titulo("Justificativa") == len("Justificativa")
    assert _largura_do_titulo("Peso (kg)") == len("Peso")
