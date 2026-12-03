"""Conteudo das exportacoes: uma Secao por area do app, com os valores das telas.

Nenhum calculo novo: tudo vem do estado do planejamento e das mesmas funcoes que
as abas usam. Campo sem dado fica vazio (aparece como "—").
"""
import re

import streamlit as st

import estado
from camadas import CANOPY, FREE_FALL, justifications
from camadas_ui import current_classification, study_profile
from export_excel import Coluna, Secao, Tabela
from planning_ui import (SecaoIndisponivel, alertas_da_sugestao, calcular_daa, calcular_dkva,
                         calcular_equipes, sugerir_maximo, texto_da_sugestao)
from ventos import DOG_LEG, FORECAST_ERROR

PREFIXO = "PLANEJAMENTO SLOp — "


def itens(titulo, linhas):
    """Tabela Item/Valor em que cada valor tem o proprio formato numerico."""
    formatos = {
        indice: (linha[2], linha[3] if len(linha) > 3 else 0)
        for indice, linha in enumerate(linhas) if len(linha) > 2
    }
    return Tabela(
        titulo, [Coluna("Item"), Coluna("Valor")], [list(linha[:2]) for linha in linhas],
        formatos=formatos,
    )


def _da_tela(texto):
    """"12.000 ft", "4.200 m" ou "86°" como numero com formato; outro texto fica como esta."""
    achado = re.fullmatch(r"(-?\d{1,3}(?:\.\d{3})*|-?\d+) ?(ft|m|°)", str(texto))
    if not achado:
        return (texto,)
    formato = {"ft": "ft_unidade", "m": "m_unidade", "°": "azimute"}[achado[2]]
    return int(achado[1].replace(".", "")), formato


# colunas da memoria de calculo que a tela monta como texto
COLUNAS_DA_MEMORIA = {
    "Trecho": ("int", 0), "A (kft)": ("decimal", 3), "V (kt)": ("decimal", 3),
    "Direção (° V)": ("azimute", 0), "D (m)": ("metros", 0),
}


def _celula_da_memoria(coluna, valor):
    if coluna not in COLUNAS_DA_MEMORIA or not isinstance(valor, str):
        return valor
    try:
        return int(valor) if COLUNAS_DA_MEMORIA[coluna][0] == "azimute" else float(valor)
    except ValueError:
        return valor


def _numero_preenchido(nome, dominio):
    """Altura mostrada nas telas: a digitada ou a que a ultima aba aberta gravou."""
    digitada = estado.preenchido(nome)
    return st.session_state.get(dominio) if digitada is None else digitada


def identificacao(aeronave=None, comandamento=None, lancamento=None):
    state = st.session_state
    if comandamento is None:
        comandamento = _numero_preenchido("missao__comandamento", "altura_comandamento_ft")
    if lancamento is None:
        lancamento = _numero_preenchido("missao__saida", "altura_saida_ft")
    return [
        ("Área de salto", state.get("localidade_alvo")),
        ("Altitude da área (ft MSL)", state.get("altitude_ft"), "ft"),
        ("Altura de lançamento (ft AGL)", lancamento, "ft"),
        ("Altura de comandamento (ft AGL)", comandamento, "ft"),
        ("Aeronave", aeronave),
    ]


def _aeronave_escolhida():
    for nome in ("dkva_aircraft", "equipes_aeronave", "sel_aero_folder", "sel_aero_kmz"):
        escolhida = estado.preenchido(nome)
        if escolhida:
            return escolhida
    return None


def _secao(aba, titulo, tabelas, observacoes=(), **cabecalho):
    cabecalho.setdefault("aeronave", _aeronave_escolhida())
    return Secao(aba, PREFIXO + titulo, identificacao(**cabecalho), tabelas, list(observacoes))


def _indisponivel(aba, titulo, motivo):
    return _secao(aba, titulo, [Tabela("Situação", [Coluna("Item"), Coluna("Valor")],
                                       [["Seção sem resultado", motivo]])])


def dados_do_salto(ctx):
    state = st.session_state
    linhas = [
        ("Localidade / Nome da ZL", state.get("localidade_alvo")),
        ("Latitude do alvo (°)", state.get("lat"), "decimal", 6),
        ("Longitude do alvo (°)", state.get("lon"), "decimal", 6),
        ("Altitude do alvo (ft MSL)", state.get("altitude_ft"), "ft"),
        ("Declinação magnética (°)", state.get("declinacao"), "decimal", 2),
        ("Altura de comandamento (ft)",
         _numero_preenchido("missao__comandamento", "altura_comandamento_ft"), "ft"),
        ("Perda no comandamento (ft)",
         estado.valor("perda_comandamento", state.get("perda_comandamento_ft")), "ft"),
        ("Altura de saída (ft)", _numero_preenchido("missao__saida", "altura_saida_ft"), "ft"),
        ("Latitude do aeródromo de partida (°)", state.get("lat_aerodromo_partida"), "decimal", 6),
        ("Longitude do aeródromo de partida (°)", state.get("lon_aerodromo_partida"), "decimal", 6),
        ("Altitude do aeródromo de partida (ft)", state.get("altitude_aerodromo_partida_ft"), "ft"),
        ("Diferença altimétrica (ft)", state.get("altimetro_aerodromo_alvo_ft"), "ft"),
        ("GDH da missão (Zulu)", estado.valor("dkva_gdh")),
    ]
    return _secao("Dados do Salto", "DADOS DO SALTO", [itens("Dados informados", linhas)])


def camadas_e_ventos(ctx):
    frame = st.session_state.get("df_windgram")
    aba, titulo = "Camadas e Ventos", "CAMADAS E VENTOS"
    if frame is None or frame.empty:
        return _indisponivel(aba, titulo, "Processe o Windgram na aba Planejamento / Windgram.")
    limites = ctx["limites"]()
    perfil = study_profile(frame, limites) if limites is not None else []
    classes = current_classification(perfil).classes if perfil else {}
    linhas, destaques = [], {}
    for numero, (_, camada) in enumerate(frame.iterrows()):
        mb = int(camada["Pressão mb"])
        classe = classes.get(mb)
        linhas.append([
            mb, camada["Altitude NOAA ft"], camada["Altura sobre alvo ft"], camada["Direção °"],
            camada["Velocidade kt"], camada["Fase"], classe,
        ])
        destaques[numero] = camada["Fase"] if camada["Fase"] in ctx["fases"] else None
        if classe == FORECAST_ERROR:
            destaques[(numero, 6)] = "previsao"
        elif classe == DOG_LEG:
            destaques[(numero, 6)] = "dogleg"
        if camada["Fase"] == CANOPY and camada["Velocidade kt"] > 18:
            destaques[(numero, 4)] = "vento_forte"
    tabelas = [Tabela(
        "Camadas do Windgram",
        [Coluna("Pressão (mb)", "mb"), Coluna("Altitude NOAA (ft MSL)", "ft"),
         Coluna("Altura sobre o alvo (ft)", "ft"), Coluna("Direção (°V)", "azimute"),
         Coluna("Velocidade (kt)", "int"), Coluna("Fase"), Coluna("Classificação")],
        linhas, {k: v for k, v in destaques.items() if v},
    )]
    medias = []
    for fase, chave in (("Velame aberto", "resumo_velame"), ("Queda livre", "resumo_queda")):
        resumo = st.session_state.get(chave)
        if resumo:
            medias.append([
                fase, resumo["qtd"], resumo["vento_medio"], resumo["direcao_ponderada"],
                resumo["direcao_media_circular"], resumo["direcao_media_aritmetica"],
            ])
    tabelas.append(Tabela(
        "Médias por fase",
        [Coluna("Fase"), Coluna("Camadas", "int"), Coluna("Vento médio (kt)", "decimal", 1),
         Coluna("Direção ponderada (°V)", "azimute"), Coluna("Média circular (°V)", "azimute"),
         Coluna("Média aritmética (°V)", "azimute")],
        medias,
    ))
    observacoes = []
    trechos_linhas = []
    if limites is not None:
        try:
            for fase, base, topo in (
                (CANOPY, limites.area_ft, limites.canopy.y_ft),
                (FREE_FALL, limites.command.y_ft, limites.launch.y_ft),
            ):
                for indice, trecho in enumerate(ctx["trechos"](fase, base, topo)):
                    trechos_linhas.append([
                        fase, indice + 1, f"{trecho.bottom_ft:.0f}–{trecho.top_ft:.0f}",
                        round(trecho.a_kft, 3), ", ".join(map(str, trecho.used_mb)),
                        ", ".join(map(str, trecho.excluded_mb)),
                        ", ".join(map(str, trecho.corrected_mb)),
                        round(trecho.speed_kt, 3), trecho.direction,
                    ])
        except ValueError as exc:
            observacoes.append(str(exc))
        observacoes += justifications(limites)
    tabelas.append(Tabela(
        "Médias por trecho",
        [Coluna("Fase"), Coluna("Trecho", "int"), Coluna("Altitude (ft MSL)"),
         Coluna("A (kft)", "decimal", 3), Coluna("Camadas na média (mb)"),
         Coluna("Erro de previsão (mb)"), Coluna("+360° em (mb)"),
         Coluna("V (kt)", "decimal", 3), Coluna("Direção (°V)", "azimute")],
        trechos_linhas,
    ))
    texto = st.session_state.get("windgram_processado")
    if texto:
        tabelas.append(Tabela("Windgram carregado (texto original)", [Coluna("Linha")],
                              [[linha] for linha in texto.splitlines() if linha.strip()],
                              anexo=True))
    return _secao(aba, titulo, tabelas, observacoes)


def calculo_do_ps(ctx):
    state = st.session_state
    resultado = state.get("resultado_velame") or {}
    d_nm = resultado.get("d_nm")
    parametros = [
        ("A — altura de comandamento (kft)", resultado.get("a_kft"), "decimal", 1),
        ("FS — fator de segurança (kft)", resultado.get("fs_kft"), "decimal", 1),
        ("Constante horizontal (kt)", resultado.get("ctehz"), "decimal", 1),
        ("Velocidade média dos ventos (kt)", resultado.get("v_kt"), "decimal", 1),
        ("K — constante vertical (kft/h)", resultado.get("k"), "decimal", 1),
        ("D (NM)", d_nm, "decimal", 3),
        ("D (km)", None if d_nm is None else d_nm * 1.852, "decimal", 3),
        ("D (m)", None if d_nm is None else d_nm * 1852, "metros"),
        ("Latitude do PS (°)", state.get("ps_lat"), "decimal", 6),
        ("Longitude do PS (°)", state.get("ps_lon"), "decimal", 6),
        ("Origem do PS", state.get("ps_origem")),
        ("Altitude do terreno no PS (ft)", state.get("altitude_consulta_ft"), "ft"),
        ("DAA / QFE no PS (hPa)", state.get("qfe_consulta_hpa"), "decimal", 1),
    ]
    tabelas = [itens("Distância para velame aberto e PS", parametros)]
    if resultado.get("trechos"):
        tabelas.append(Tabela(
            "Trechos (Dog Leg)",
            [Coluna("Trecho", "int"), Coluna("D (NM)", "decimal", 3), Coluna("Azimute (°V)", "azimute")],
            [[i + 1, d, a] for i, (d, a) in enumerate(resultado["trechos"])],
            {i: "dogleg" for i in range(len(resultado["trechos"]))},
        ))
    pontos = state.get("pontos_controle", [])
    tabelas.append(Tabela(
        "Pontos de Controle",
        [Coluna("Ponto", "int"), Coluna("Distância (km)", "decimal", 3),
         Coluna("Altura P Ctle (ft)", "ft", 2), Coluna("Vento médio (kt)", "decimal", 1),
         Coluna("Camadas", "int"), Coluna("Observação / referência visual")],
        [[p["ID"], p["Dist (km)"], p["Alt P Ctle (ft)"], p["Vento Médio (kt)"], p["Camadas"],
          p.get("Observação")] for p in pontos],
    ))
    observacoes = []
    if resultado and ctx["d_desatualizado"]():
        observacoes.append(
            "ATENÇÃO: os dados mudaram depois do último cálculo de D. Recalcule na aba "
            "Cálculo da Distância para Velame Aberto."
        )
    if not resultado:
        observacoes.append("D ainda não calculado.")
    return _secao("Cálculo do PS", "CÁLCULO DO PS", tabelas, observacoes)


def dkva(ctx):
    aba, titulo = "DKVA", "SALTO SOBRE O ALVO (DKVA)"
    try:
        r = calcular_dkva(ctx["direcao_ponderada"])
    except SecaoIndisponivel as exc:
        return _indisponivel(aba, titulo, str(exc))
    latest = r["latest"]
    geometria = r["geometry_table"]
    segmentos = Tabela(
        f"Segmentos — lançamento {latest['launch_type']}",
        [Coluna("Segmento"), Coluna("Azimute (°V)", "azimute"), Coluna("Distância (m)", "metros"),
         Coluna("Lat início", "decimal", 7), Coluna("Lon início", "decimal", 7),
         Coluna("Lat fim", "decimal", 7), Coluna("Lon fim", "decimal", 7)],
        geometria.values.tolist(),
    )
    pontos = r["ps_rows"]
    # Pontos de saida transpostos: um item por linha, um PS por coluna (cabe no A4).
    nomes = [p["Ponto"] for p in pontos]
    saida = Tabela(
        "Pontos de saída e azimutes",
        [Coluna("Ponto"), *[Coluna(nome) for nome in nomes]],
        [[campo, *[p[campo] for p in pontos]] for campo in pontos[0] if campo != "Ponto"],
    )
    resumo = itens("Parâmetros e resultados", [
        ("Tipo de lançamento", latest["launch_type"]),
        ("Paraquedas", r["parachute"]),
        ("Velocidade do velame V (kt)", r["va_speed"], "decimal", 2),
        ("Razão de planeio G", r["glide"], "decimal", 2),
        ("Altura mínima sobre o alvo (ft)", r["minimum_over_target"], "ft"),
        ("Velame aberto (m)", latest["va_m"], "metros"),
        ("Queda livre (m)", latest["ql_m"], "metros"),
        ("Dispersão total (m)", r["dispersion"], "metros"),
        ("Arrasto (m)", r["drag_m"], "metros"),
        ("Vento velame aberto (°M)", latest["va_direction_magnetic"], "azimute"),
        ("Vento velame aberto (kt)", r["va_summary"]["speed_kt"], "decimal", 1),
        ("Vento queda livre (°M)", latest["ql_direction_magnetic"], "azimute"),
        ("Vento queda livre (kt)", r["ql_summary"]["speed_kt"], "decimal", 1),
        ("Eixo de navegação (°M)", latest["navigation_magnetic"], "azimute"),
        ("Declinação aplicada (°)", latest["declination"], "decimal", 1),
        ("Velocidade de lançamento (m/s)", r["aircraft_speed"], "decimal", 0),
        ("NB — número de blocos", r["blocks"], "int"),
        ("I — intervalo entre blocos (s)", r["interval"], "decimal", 1),
        ("Camadas do velame (mb)", ", ".join(map(str, r["selected_va"]))),
        ("Camadas da queda livre (mb)", ", ".join(map(str, r["selected_ql"]))),
        ("GDH da missão (Zulu)", r["gdh"]),
    ])
    observacoes = [
        f"Dog Leg em {nome}: {n} trechos. Resultante vetorial {total:.1f} m / {azimute:03.0f}° V."
        for nome, (total, azimute, _, n) in r["resultants"].items()
    ]
    if "dkva_latest" not in st.session_state:
        observacoes.append(
            "A aba DKVA ainda não foi aberta nesta sessão: valores calculados com os padrões da tela."
        )
    tabelas = [segmentos, saida, resumo]
    if r["trace"] is not None:
        trace = r["trace"]
        tabelas.append(Tabela(
            "Memória de cálculo por trecho",
            [Coluna(nome, *COLUNAS_DA_MEMORIA.get(nome, ("texto", 0))) for nome in trace.columns],
            [[_celula_da_memoria(c, v) for c, v in zip(trace.columns, linha)]
             for linha in trace.values.tolist()],
            {i: "dogleg" for i in range(len(trace))} if r["resultants"] else {},
        ))
    return _secao(aba, titulo, tabelas, observacoes, aeronave=r["aircraft"],
                  comandamento=r["command_ft"], lancamento=r["launch_ft"])


def divisao_das_equipes(ctx):
    aba, titulo = "Divisão das Equipes", "DIVISÃO DAS EQUIPES"
    try:
        r = calcular_equipes()
    except SecaoIndisponivel as exc:
        return _indisponivel(aba, titulo, str(exc))
    parametros = itens("Parâmetros", [
        ("Tipo de lançamento", r["tipo"]),
        ("Tipo de salto", r["situacao"]),
        ("Intervalo entre blocos (s)", r["intervalo"], "decimal", 1),
        ("Máximo por passagem", r["maximo"], "int"),
        ("Número de passagens (0 = pela capacidade)", r["passagens"], "int"),
    ])
    if r["preliminar"] is not None:
        nomes = list(r["preliminar"][0])
        tabelas = [Tabela(
            "Ordem preliminar (passagens e alturas pendentes)",
            [_coluna_equipe(n) for n in nomes], [[l[n] for n in nomes] for l in r["preliminar"]],
        ), parametros]
        observacoes = ["Informe o máximo por passagem (ou o número de passagens) para atribuir alturas."]
    else:
        nomes = list(r["linhas"][0])
        tabelas = [Tabela(
            "Ordem de saída e comandamento por passagem",
            [_coluna_equipe(n) for n in nomes], [[l[n] for n in nomes] for l in r["linhas"]],
            {i: "abaixo" for i, l in enumerate(r["linhas"]) if l["Situação"] != "OK"},
        ), Tabela(
            "Resumo por passagem",
            [_coluna_equipe(n) for n in r["resumo"][0]], [list(l.values()) for l in r["resumo"]],
        ), parametros]
        observacoes = list(r["alertas"])
        if r["ordem_pendente"]:
            observacoes.append(
                "ATENÇÃO: há alturas de comandamento ainda não aplicadas à ordem de saída."
            )
    if r["incompletos"]:
        observacoes.append(
            "ATENÇÃO: Fora da divisão por dados incompletos: " + ", ".join(r["incompletos"])
        )
    sugestao = sugerir_maximo(
        r["membros"], r["tipo"], r["intervalo"], r["aeronave"], ctx["direcao_ponderada"]
    )
    observacoes.append(texto_da_sugestao(sugestao, r["intervalo"], r["aeronave"]).replace("**", ""))
    observacoes += [
        f"{numero}ª passagem — {texto}"
        for numero, texto in alertas_da_sugestao(sugestao, r["resumo"]).items()
    ]
    return _secao(aba, titulo, tabelas, observacoes, aeronave=r["aeronave"],
                  lancamento=r["altura_saida"])


def _coluna_equipe(nome):
    if "(ft" in nome:
        return Coluna(nome, "ft")
    if nome in ("Passagem", "Bloco", "Ordem", "Saltadores", "Blocos (NB)"):
        return Coluna(nome, "int")
    if "(m)" in nome:
        return Coluna(nome, "metros")
    if "(s)" in nome:
        return Coluna(nome, "decimal", 0)
    if "(kg)" in nome:
        return Coluna(nome, "decimal", 0)
    return Coluna(nome)


def ajuste_de_daa(ctx):
    r = calcular_daa()
    linhas = [
        ("Altitude do aeródromo de decolagem — Dep (ft AMSL)", r["dep_ft"], "ft"),
        ("Altitude da área de pouso (ft AMSL)", r["pouso_ft"], "ft"),
        ("Altitude do ponto de saída — PS (ft AMSL)", r["ps_ft"], "ft"),
        ("Equipamento", r["equipamento"]),
        ("QFE do PS (hPa)", r["qfe"], "decimal", 1),
        ("Origem do QFE", None if r["qfe"] is None else
         ("Estimativa ISA — confirmar" if r["isa"] else "Informado / consultado")),
        ("Ajuste de altímetro (Dep − Pouso) (ft)", r["ajuste_altimetro"], "ft"),
    ]
    equipamento = r["equipamento"]
    if equipamento == "Cypres":
        linhas.append(("Ajuste Cypres (ft)", r["cypres"], "ft"))
    elif equipamento == "Vigil":
        linhas.append(("Ajuste Vigil (ft)", r["vigil"], "ft"))
    elif equipamento == "Cypres Militar":
        linhas.append(("DAA Cypres Militar — QFE PS (hPa)", r["militar_qfe"], "decimal", 1))
    else:
        linhas.append(("Vigil Militar — QNH PS (hPa)", r["qnh_par"], "int"))
        linhas.append(("Vigil Militar — Alt PS (ft)", r["alt_ps"], "ft"))
    observacoes = ["Confirme o equipamento, a pressão e os resultados com a calculadora/dados oficiais."]
    tabela = itens("Ajuste de DAA", linhas)
    if r["isa"]:
        tabela.destaques = {4: "alerta", 5: "alerta"}
    return _secao("Ajuste de DAA", "AJUSTE DE DAA", [tabela], observacoes)


def folder_do_piloto(ctx):
    dados, _ = ctx["folder"]()
    geral = itens("Dados do Folder", [
        ("ZL / Local", dados["localidade"]),
        ("Coordenada ZL", dados["coord_zl"]),
        *[(rotulo, *_da_tela(dados[campo])) for rotulo, campo in (
            ("Eixo de lançamento", "eixo_lancamento"),
            ("Eixo de navegação do saltador", "eixo_navegacao"),
            ("Altitude da ZL", "altitude_zl_ft"),
            ("Altitude Adrm", "altitude_aerodromo_ft"),
            ("Altura de lançamento", "altura_lancamento_ft"),
            ("Distância teórica 1' fora", "distancia_1_fora"),
            ("Base mínima das nuvens", "base_nuvens_ft"),
        )],
        ("Alternativa de lançamento", ctx["alternativa"]),
        ("Pqdt embarcados", None),
    ])
    referencias = Tabela(
        "Referências",
        [Coluna("Referência"), Coluna("Latitude"), Coluna("Longitude"), Coluna("Procedimento")],
        [
            ["4' FORA", dados["lat_4_fora"], dados["lon_4_fora"], "LUZ VERMELHA"],
            ["1' FORA", dados["lat_1_fora"], dados["lon_1_fora"], "REPORTAR ANV NA FINAL"],
            ["PONTO DE SAÍDA - PS", dados["ps_lat_dm"], dados["ps_lon_dm"],
             "LUZ VERDE APÓS O N/A ROTA OU SOBRE O PS"],
        ],
        {0: "folder4", 1: "folder1", 2: "folderps"},
    )
    return _secao("Folder do Piloto", "FOLDER DO PILOTO", [referencias, geral],
                  aeronave=estado.valor("sel_aero_folder", ctx["aeronaves_folder"][0]))


TITULOS = {
    "dados": "Dados do Salto", "camadas": "Camadas e Ventos", "ps": "Cálculo do PS",
    "dkva": "DKVA", "equipes": "Divisão das Equipes", "daa": "Ajuste de DAA",
    "folder": "Folder do Piloto",
}

SECOES = {
    "dados": dados_do_salto,
    "camadas": camadas_e_ventos,
    "ps": calculo_do_ps,
    "dkva": dkva,
    "equipes": divisao_das_equipes,
    "daa": ajuste_de_daa,
    "folder": folder_do_piloto,
}


def montar(chave, ctx):
    """Uma secao nunca derruba o app: dados invalidos viram uma planilha explicativa."""
    try:
        return SECOES[chave](ctx)
    except (ValueError, KeyError, TypeError) as exc:
        nome = TITULOS[chave]
        return _indisponivel(nome, nome.upper(), f"Não foi possível montar a seção: {exc}")
