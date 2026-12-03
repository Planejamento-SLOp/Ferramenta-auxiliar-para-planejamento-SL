"""Geracao das planilhas .xlsx do Planejamento SLOp com um unico padrao visual."""
import re
import unicodedata
from dataclasses import dataclass, field
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.pagebreak import Break

MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
VAZIO = "—"

GRAFITE = "2B2F33"
DOURADO = "D9B441"
BRANCO = "FFFFFF"
ZEBRA = "F2F2F2"
GRADE = "BFBFBF"

# chave: (fundo, texto, legenda). Cores iguais as da tela.
DESTAQUES = {
    "abaixo": ("B00020", BRANCO, "Altura de comandamento abaixo do mínimo"),
    "previsao": ("FF9800", "000000", "Camada com erro de previsão (fora das médias)"),
    "dogleg": ("FFEB3B", "000000", "Dog Leg (primeira camada do trecho de cima)"),
    "vento_forte": ("F4B6B6", "000000", "Vento acima de 18 kt no velame aberto"),
    "alerta": ("FFE599", "000000", "Alerta exibido na tela"),
    "folder4": ("E6332A", "000000", "4' fora (cor do Folder do Piloto)"),
    "folder1": ("FFFF66", "000000", "1' fora (cor do Folder do Piloto)"),
    "folderps": ("63B35D", "000000", "Ponto de saída (cor do Folder do Piloto)"),
    "Vento de solo (desprezado)": ("F4CCCC", "000000", "Fase: vento de solo (desprezado)"),
    "Velame aberto": ("A6FF4D", "000000", "Fase: velame aberto"),
    "Comandamento": ("FFD966", "000000", "Fase: comandamento"),
    "Queda livre": ("6FA8DC", "000000", "Fase: queda livre"),
    "Acima da saída": ("DDDDDD", "000000", "Fase: acima da saída"),
}

NUMERICOS = {"azimute", "metros", "decimal", "mb", "ft", "int", "ft_unidade", "m_unidade"}
LARGURA_TEXTO = 45  # acima disso o texto quebra em linhas, para a impressao nao encolher
LARGURA_ITEM = 30  # tabelas Item/Valor nao alargam as colunas das tabelas maiores
MUITAS_COLUNAS = 12  # a partir daqui as colunas sao apertadas para a letra nao sumir
LARGURA_ITEM_MUITAS = 14
LARGURA_TEXTO_MUITAS = 38


@dataclass
class Coluna:
    titulo: str
    formato: str = "texto"  # texto, azimute, metros, decimal, mb, ft, int
    casas: int = 0


@dataclass
class Tabela:
    titulo: str
    colunas: list
    linhas: list
    destaques: dict = field(default_factory=dict)  # linha ou (linha, coluna) -> chave
    formatos: dict = field(default_factory=dict)  # linha -> (formato, casas) da coluna 2
    anexo: bool = False  # vai depois da legenda, em pagina nova


@dataclass
class Secao:
    aba: str
    titulo: str
    identificacao: list  # (rotulo, valor) ou (rotulo, valor, formato[, casas])
    tabelas: list
    observacoes: list = field(default_factory=list)


def formato_numerico(formato, casas=0):
    base = "0." + "0" * casas if casas else "0"
    if formato == "azimute":
        return '000"°"'
    if formato == "metros":
        return "#,##0"
    if formato == "ft":
        return "#,##0." + "0" * casas if casas else "#,##0"
    if formato == "ft_unidade":
        return '#,##0 "ft"'
    if formato == "m_unidade":
        return '#,##0 "m"'
    if formato in ("mb", "int"):
        return "0"
    if formato == "decimal":
        return base
    return "General"


def nome_arquivo(assunto, quando):
    limpo = unicodedata.normalize("NFKD", assunto).encode("ascii", "ignore").decode("ascii")
    limpo = re.sub(r"[^A-Za-z0-9]+", "_", limpo).strip("_")
    return f"SLOp_{limpo}_{quando:%Y-%m-%d_%H%M}.xlsx"


def _nome_aba(nome, usados):
    limpo = re.sub(r"[\[\]:*?/\\]", " ", nome).strip()[:31]
    final, indice = limpo, 2
    while final in usados:
        sufixo = f" {indice}"
        final = limpo[:31 - len(sufixo)] + sufixo
        indice += 1
    return final


def _preenchimento(cor):
    return PatternFill("solid", fgColor=cor)


def _borda(inferior=None):
    fina = Side(style="thin", color=GRADE)
    baixo = Side(style="medium", color=inferior) if inferior else fina
    return Border(left=fina, right=fina, top=fina, bottom=baixo)


def _vazio(valor):
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        return True
    return isinstance(valor, float) and valor != valor  # NaN


def _escrever(celula, valor, formato="texto", casas=0):
    if _vazio(valor):
        celula.value = VAZIO
        return
    if hasattr(valor, "item"):  # tipos numpy
        valor = valor.item()
    celula.value = valor
    if isinstance(valor, str):
        celula.data_type = "s"  # texto digitado nunca vira formula
    elif formato in NUMERICOS:
        celula.number_format = formato_numerico(formato, casas)


def _comprimento(valor, formato, casas):
    if _vazio(valor):
        return 1
    if formato in NUMERICOS and not isinstance(valor, str):
        extra = {"azimute": 1, "ft_unidade": 3, "m_unidade": 2}.get(formato, 0)
        return len(f"{float(valor):,.{casas}f}") + extra
    return max(len(parte) for parte in str(valor).split("\n"))


def _largura_do_titulo(titulo):
    """Menor largura em que o titulo quebra em no maximo duas linhas."""
    palavras = titulo.split()
    largura = max(len(p) for p in palavras)
    while True:
        linhas, atual = 1, 0
        for palavra in palavras:
            junto = atual + 1 + len(palavra) if atual else len(palavra)
            if junto > largura:
                linhas, atual = linhas + 1, len(palavra)
            else:
                atual = junto
        if linhas <= 2:
            return largura
        largura += 1


def _larguras(secao):
    larguras = {}
    maior_tabela = max([len(t.colunas) for t in secao.tabelas] + [2])
    # Primeiro as tabelas maiores; as de Item/Valor so completam, com limite.
    for tabela in sorted(secao.tabelas, key=lambda t: len(t.colunas), reverse=True):
        estreita = maior_tabela > 2 and len(tabela.colunas) <= 2
        for indice, coluna in enumerate(tabela.colunas):
            maior = max(
                [
                    _comprimento(linha[indice], *(
                        tabela.formatos[numero] if indice == 1 and numero in tabela.formatos
                        else (coluna.formato, coluna.casas)
                    ))
                    for numero, linha in enumerate(tabela.linhas)
                ],
                default=1,
            )
            muitas = maior_tabela >= MUITAS_COLUNAS
            titulo = _largura_do_titulo(coluna.titulo)
            if not muitas:
                titulo = max(titulo, min(len(coluna.titulo), 18))
            largura = min(max(maior, titulo) + 3,
                          LARGURA_TEXTO_MUITAS if muitas else LARGURA_TEXTO)
            if estreita or (tabela.anexo and indice == 0):
                largura = min(largura, LARGURA_ITEM_MUITAS if muitas else LARGURA_ITEM)
            larguras[indice] = max(larguras.get(indice, 8), largura)
    if maior_tabela <= 2:
        for par in secao.identificacao:
            larguras[0] = max(larguras.get(0, 8), min(len(par[0]) + 3, 40))
            larguras[1] = max(larguras.get(1, 8), min(len(str(par[1] or "")) + 3, 40))
    return larguras


def _colunas_para(larguras, inicio, total, necessario):
    """Ultima coluna (indice a partir de 0) de uma celula mesclada que comporte o texto."""
    soma = 0
    for indice in range(inicio, total):
        soma += larguras.get(indice, 14)
        if soma >= necessario:
            return indice
    return total - 1


def _faixa(sheet, linha, texto, colunas, tamanho=11, fundo=None, cor="000000", linha_dourada=False):
    sheet.merge_cells(start_row=linha, start_column=1, end_row=linha, end_column=colunas)
    celula = sheet.cell(linha, 1)
    _escrever(celula, texto)
    celula.font = Font(bold=True, size=tamanho, color=cor)
    celula.alignment = Alignment(vertical="center")
    for indice in range(1, colunas + 1):
        atual = sheet.cell(linha, indice)
        if fundo:
            atual.fill = _preenchimento(fundo)
        if linha_dourada:
            atual.border = Border(bottom=Side(style="medium", color=DOURADO))


def _tabela(sheet, linha, tabela, total, usados):
    """Escreve titulo, cabecalho e corpo a partir de `linha`; devolve (cabecalho, ultima linha)."""
    _faixa(sheet, linha, tabela.titulo, total, linha_dourada=True)
    linha += 1
    cabecalho = linha
    for indice, coluna in enumerate(tabela.colunas, start=1):
        celula = sheet.cell(cabecalho, indice, coluna.titulo)
        celula.fill = _preenchimento(GRAFITE)
        celula.font = Font(bold=True, color=BRANCO)
        celula.border = _borda(inferior=DOURADO)
        celula.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.row_dimensions[cabecalho].height = 32
    corpo = tabela.linhas or [[None] * len(tabela.colunas)]
    for numero, valores in enumerate(corpo):
        linha += 1
        for indice, (coluna, valor) in enumerate(zip(tabela.colunas, valores)):
            celula = sheet.cell(linha, indice + 1)
            formato, casas = coluna.formato, coluna.casas
            if indice == 1 and numero in tabela.formatos:
                formato, casas = tabela.formatos[numero]
            _escrever(celula, valor, formato, casas)
            celula.border = _borda()
            celula.alignment = Alignment(
                horizontal="center" if formato in NUMERICOS else "left",
                vertical="center",
                wrap_text=True,
            )
            if numero % 2:
                celula.fill = _preenchimento(ZEBRA)
            chave = tabela.destaques.get((numero, indice), tabela.destaques.get(numero))
            if chave:
                fundo, texto, _ = DESTAQUES[chave]
                celula.fill = _preenchimento(fundo)
                celula.font = Font(color=texto, bold=chave == "abaixo")
                if chave not in usados:
                    usados.append(chave)
    return cabecalho, linha


def _legenda(sheet, linha, usados, total):
    """Legenda das cores; em planilhas largas vai em duas colunas para caber na pagina."""
    sheet.cell(linha, 1, "Legenda").font = Font(bold=True)
    por_linha = 2 if total >= 6 else 1
    for posicao, chave in enumerate(usados):
        if posicao % por_linha == 0:
            linha += 1
        coluna = 1 + (posicao % por_linha) * (total // 2)
        fundo, _, legenda = DESTAQUES[chave]
        amostra = sheet.cell(linha, coluna, "")
        amostra.fill = _preenchimento(fundo)
        amostra.border = _borda()
        sheet.cell(linha, coluna + 1, legenda).font = Font(size=9)
    return linha


def _legenda_no_topo(sheet, usados, inicio, total, larguras):
    """Uma celula colorida com o texto por item, em duas colunas, a direita da identificacao."""
    sheet.cell(3, inicio, "Legenda").font = Font(bold=True)
    # divide as colunas restantes em duas metades de largura parecida
    meio = min(
        range(inicio + 1, total + 1),
        key=lambda c: abs(sum(larguras.get(i - 1, 14) for i in range(inicio, c))
                          - sum(larguras.get(i - 1, 14) for i in range(c, total + 1))),
    )
    faixas = ((inicio, meio - 1), (meio, total))
    for posicao, chave in enumerate(usados):
        linha = 4 + posicao // 2
        primeira, ultima = faixas[posicao % 2]
        fundo, texto, legenda = DESTAQUES[chave]
        celula = sheet.cell(linha, primeira, legenda)
        celula.font = Font(size=9, color=texto)
        celula.alignment = Alignment(vertical="center", shrink_to_fit=True)
        for coluna in range(primeira, ultima + 1):
            sheet.cell(linha, coluna).fill = _preenchimento(fundo)
            sheet.cell(linha, coluna).border = _borda()
        if ultima > primeira:
            sheet.merge_cells(start_row=linha, start_column=primeira,
                              end_row=linha, end_column=ultima)


def _planilha(sheet, secao, quando):
    larguras = _larguras(secao)
    total = max([len(t.colunas) for t in secao.tabelas] + [2])
    for indice in range(total):
        sheet.column_dimensions[get_column_letter(indice + 1)].width = larguras.get(indice, 14)

    _faixa(sheet, 1, secao.titulo, total, tamanho=14, fundo=GRAFITE, cor=BRANCO, linha_dourada=True)
    sheet.row_dimensions[1].height = 24
    _faixa(sheet, 2, f"Gerado em {quando:%d/%m/%Y %H:%M}", total, tamanho=9)

    linha = 3
    maior_rotulo = max([len(par[0]) for par in secao.identificacao] + [0]) + 2
    maior_valor = max([len(str(par[1] or "")) for par in secao.identificacao] + [0]) + 3
    fim_rotulo = min(_colunas_para(larguras, 0, total, maior_rotulo), total - 2)
    fim_valor = _colunas_para(larguras, fim_rotulo + 1, total, maior_valor)
    for rotulo, valor, *resto in secao.identificacao:
        formato = resto[0] if resto else "texto"
        casas = resto[1] if len(resto) > 1 else 0
        nome = sheet.cell(linha, 1)
        nome.value, nome.font = rotulo, Font(bold=True, size=10)
        celula = sheet.cell(linha, fim_rotulo + 2)
        _escrever(celula, valor, formato, casas)
        celula.alignment = Alignment(horizontal="left", vertical="top")
        nome.alignment = Alignment(vertical="top")
        for primeira_col, ultima_col in ((0, fim_rotulo), (fim_rotulo + 1, fim_valor)):
            if ultima_col > primeira_col:
                sheet.merge_cells(start_row=linha, start_column=primeira_col + 1,
                                  end_row=linha, end_column=ultima_col + 1)
        linha += 1
    linha -= 1  # ultima linha usada
    fim_identificacao = linha

    usados = []
    primeira = None
    for tabela in [t for t in secao.tabelas if not t.anexo]:
        linha += 2  # uma linha em branco antes de cada tabela
        cabecalho, linha = _tabela(sheet, linha, tabela, total, usados)
        if primeira is None:
            primeira = (cabecalho, linha, len(tabela.colunas))

    if secao.observacoes:
        linha += 1
        for texto in secao.observacoes:
            linha += 1
            _faixa(sheet, linha, texto, total, tamanho=9)
            sheet.cell(linha, 1).font = Font(size=9, italic=True)
            sheet.cell(linha, 1).alignment = Alignment(wrap_text=True, vertical="top")
            largura = sum(larguras.get(i, 14) for i in range(total))
            sheet.row_dimensions[linha].height = 14 * (1 + len(texto) // max(int(largura), 20))

    # Planilha larga: a legenda vai ao lado da identificacao e nao gasta linhas da pagina.
    inicio = fim_valor + 3  # deixa uma coluna de respiro depois da identificacao
    no_topo = total >= 6 and inicio < total and len(usados) <= 2 * (len(secao.identificacao) - 1)
    if usados and no_topo:
        _legenda_no_topo(sheet, usados, inicio, total, larguras)
    elif usados:
        linha = _legenda(sheet, linha + 2, usados, total)

    for tabela in [t for t in secao.tabelas if t.anexo]:
        sheet.row_breaks.append(Break(id=linha + 1))
        linha += 2
        _, linha = _tabela(sheet, linha, tabela, total, usados)

    if primeira:
        cabecalho, fim, colunas = primeira
        sheet.freeze_panes = f"A{cabecalho + 1}"
        sheet.auto_filter.ref = f"A{cabecalho}:{get_column_letter(colunas)}{fim}"
        # Com uma so tabela o cabecalho dela se repete; com varias, so a identificacao.
        repetir = cabecalho if len(secao.tabelas) == 1 else fim_identificacao
        sheet.print_title_rows = f"1:{repetir}"

    sheet.print_area = f"A1:{get_column_letter(total)}{linha}"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.orientation = "landscape" if total > 6 else "portrait"
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_options.horizontalCentered = True
    sheet.page_margins.left = sheet.page_margins.right = 0.4
    sheet.page_margins.top = sheet.page_margins.bottom = 0.6
    sheet.oddFooter.center.text = "Planejamento SLOp — página &P de &N"
    sheet.oddFooter.center.size = 8


def gerar_xlsx(secoes, quando):
    livro = Workbook()
    livro.remove(livro.active)
    for secao in secoes:
        sheet = livro.create_sheet(_nome_aba(secao.aba, livro.sheetnames))
        sheet.sheet_view.showGridLines = False
        _planilha(sheet, secao, quando)
    saida = BytesIO()
    livro.save(saida)
    return saida.getvalue()
