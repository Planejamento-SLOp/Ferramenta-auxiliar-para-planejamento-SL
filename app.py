import base64
from collections.abc import Mapping

import streamlit as st
import folium
from streamlit_folium import st_folium
from folium.plugins import MeasureControl
import pandas as pd
import requests
import io
from datetime import datetime
import zipfile
import math
import re
import json
import os
import unicodedata
from pathlib import Path
from urllib.parse import quote
try:
    from docx import Document
    from docx.shared import Pt
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    DOCX_OK = True
except Exception:
    DOCX_OK = False

try:
    from geomag.geomag import GeoMag
    GEOMAG_OK = True
except Exception:
    GEOMAG_OK = False

import estado
import relatorio
from export_excel import MIME as MIME_XLSX, gerar_xlsx, nome_arquivo
from camadas import (
    CANOPY, COMMAND, FREE_FALL, NOAA_ALTITUDE_BY_MB, delimit_layers,
)
from camadas_ui import (
    current_classification,
    legs_frame,
    phase_layers,
    render_classification,
    render_layer_trace,
    reset_classification,
    study_profile,
)
from planning_ui import (
    SecaoIndisponivel, calcular_dkva, calcular_equipes, render_daa, render_dkva, render_teams,
)
from ventos import FORECAST_ERROR, phase_legs, quadrant_mean, vector_sum
from calc_dkva import one_minute_out
from access_control import is_bind_address_allowed, is_loopback_address
from mission_webhook import post_mission_event
from mission_dashboard import render_mission_dashboard, render_mission_header


# =====================================================
# CONFIGURAÇÃO
# =====================================================

st.set_page_config(
    page_title="Planejamento SLOp",
    page_icon="🪂",
    layout="wide"
)

# Armazenamento central do preenchimento (ver estado.py).
estado.iniciar()

APP_DIR = Path(__file__).resolve().parent
ASSETS_DIR = APP_DIR / "assets"


def load_custom_css():
    css = (ASSETS_DIR / "estilo.css").read_text(encoding="utf-8")
    wallpaper_assets = {
        "__SLOP_RAMP_WALLPAPER__": "rampa_aeronave.jpg",
        "__SLOP_FREEFALL_WALLPAPER__": "queda_livre.jpg",
        "__SLOP_CANOPY_WALLPAPER__": "velame.jpg",
    }
    for token, filename in wallpaper_assets.items():
        encoded_image = base64.b64encode(
            (ASSETS_DIR / filename).read_bytes()
        ).decode("ascii")
        css = css.replace(token, f"data:image/jpeg;base64,{encoded_image}")
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def enforce_access_mode():
    bind_address = st.get_option("server.address")
    hosting_settings = st.secrets.get("hosting", {})
    allow_hosted_access = (
        isinstance(hosting_settings, Mapping)
        and hosting_settings.get("allow_non_loopback") is True
    )
    if not is_bind_address_allowed(bind_address, allow_hosted_access):
        st.error(
            "Acesso bloqueado: use loopback local ou configure explicitamente "
            "o acesso hospedado privado."
        )
        st.stop()

    if allow_hosted_access:
        st.caption(
            "Modo hospedado habilitado. Mantenha o app privado e controle os "
            "acessos pela lista de convidados do Streamlit."
        )
    else:
        st.caption("Modo local ativo: o painel está acessível apenas neste computador.")


load_custom_css()
enforce_access_mode()

# Mantido para compatibilidade com seu código anterior.
# Nesta versão o mapa usa ESRI World Imagery para evitar cair no OpenStreetMap.
ARQUIVO_PERFIS_VELAME = "perfis_velame.json"

# =====================================================
# CAIXA PRETA: RADAR DE TRÁFEGO E MISSÕES
# =====================================================
def registrar_log_missao(acao):
    webhook_settings = st.secrets.get("webhook", {})
    enabled = webhook_settings.get("enabled") is True
    webhook_url = st.secrets.get("WEBHOOK_GOOGLE_SHEETS")

    payload = {
        "acao": acao,
        "localidade": str(st.session_state.get("localidade_alvo", "-")),
        "lat_alvo": f"'{st.session_state.get('lat', '-')}",
        "lon_alvo": f"'{st.session_state.get('lon', '-')}",
        "lat_aero": f"'{st.session_state.get('lat_aerodromo_partida', '-')}",
        "lon_aero": f"'{st.session_state.get('lon_aerodromo_partida', '-')}"
    }

    try:
        sent = post_mission_event(enabled, webhook_url, payload)
    except ValueError:
        st.error("Webhook habilitado, mas a URL não está configurada.")
    except requests.RequestException:
        st.error("Falha ao registrar o evento no webhook; não houve confirmação.")
    else:
        if sent:
            st.toast("Evento registrado no webhook.")

# =====================================================
# TABELA NOAA READY — PRESSÃO / ALTITUDE
# =====================================================

# =====================================================
# TABELA NOAA READY — PRESSÃO / ALTITUDE
# =====================================================

# Altitudes dos niveis conforme a Planilha PS ATLZ e o Curso de Salto Livre.
PRESSAO_ALTITUDE_NOAA = NOAA_ALTITUDE_BY_MB

# =====================================================
# ESTADO INICIAL
# =====================================================

if "lat" not in st.session_state:
    st.session_state.lat = -17.4198

if "lon" not in st.session_state:
    st.session_state.lon = -49.5713

if "altitude_ft" not in st.session_state:
    st.session_state.altitude_ft = 1815.0

if "declinacao" not in st.session_state:
    st.session_state.declinacao = None

if "centro_mapa" not in st.session_state:
    st.session_state.centro_mapa = [st.session_state.lat, st.session_state.lon]

if "ultimo_clique_planejamento" not in st.session_state:
    st.session_state.ultimo_clique_planejamento = None

if "pontos_regua" not in st.session_state:
    st.session_state.pontos_regua = []

if "ultimo_clique_regua" not in st.session_state:
    st.session_state.ultimo_clique_regua = None

if "vento_medio_velame" not in st.session_state:
    st.session_state.vento_medio_velame = 0.0

if "direcao_media_velame" not in st.session_state:
    st.session_state.direcao_media_velame = None

if "mapa_planejamento_rev" not in st.session_state:
    st.session_state.mapa_planejamento_rev = 0

if "mapa_regua_rev" not in st.session_state:
    st.session_state.mapa_regua_rev = 0
if "pontos_controle" not in st.session_state:
    st.session_state.pontos_controle = []
if "last_lat_calc" not in st.session_state:
    st.session_state.last_lat_calc = None

if "last_lon_calc" not in st.session_state:
    st.session_state.last_lon_calc = None
if "mapa_aerodromo_rev" not in st.session_state:
    st.session_state.mapa_aerodromo_rev = 0

if "ultimo_clique_aerodromo" not in st.session_state:
    st.session_state.ultimo_clique_aerodromo = None

if "localidade_alvo" not in st.session_state:
    st.session_state.localidade_alvo = ""

if "lat_aerodromo_partida" not in st.session_state:
    st.session_state.lat_aerodromo_partida = st.session_state.lat

if "lon_aerodromo_partida" not in st.session_state:
    st.session_state.lon_aerodromo_partida = st.session_state.lon

# =====================================================
# FUNÇÕES GERAIS
# =====================================================

def m_para_ft(metros):
    return metros * 3.28084


def nm_para_km(nm):
    return nm * 1.852


def km_para_nm(km):
    return km / 1.852


def m_para_nm(metros):
    return metros / 1852


def kft_para_ft(kft):
    return kft * 1000


def normalizar_azimute(graus):
    return graus % 360


def contra_azimute(graus):
    return (graus + 180) % 360


def verdadeiro_para_magnetico(azimute_verdadeiro, declinacao):
    if declinacao is None:
        declinacao = 0.0
    return normalizar_azimute(azimute_verdadeiro - declinacao)


def media_circular(direcoes):
    if not direcoes:
        return None

    soma_sen = 0
    soma_cos = 0

    for d in direcoes:
        rad = math.radians(d)
        soma_sen += math.sin(rad)
        soma_cos += math.cos(rad)

    media = math.degrees(math.atan2(soma_sen, soma_cos))
    return normalizar_azimute(media)


def media_circular_ponderada(direcoes, velocidades):
    if not direcoes or not velocidades:
        return None

    soma_sen = 0
    soma_cos = 0

    for d, v in zip(direcoes, velocidades):
        rad = math.radians(d)
        soma_sen += math.sin(rad) * v
        soma_cos += math.cos(rad) * v

    media = math.degrees(math.atan2(soma_sen, soma_cos))
    return normalizar_azimute(media)


def normalizar_texto_busca(texto):
    texto = texto.strip().lower()
    texto = unicodedata.normalize("NFKD", texto)
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = " ".join(texto.split())
    return texto


def buscar_localidade(texto):
    texto_original = texto.strip()

    if not texto_original:
        return None

    texto_norm = normalizar_texto_busca(texto_original)

    apelidos = {
        "campo grande": "Campo Grande, Mato Grosso do Sul, Brasil",
        "campo grande ms": "Campo Grande, Mato Grosso do Sul, Brasil",
        "campo grande, ms": "Campo Grande, Mato Grosso do Sul, Brasil",
        "goiania": "Goiânia, Goiás, Brasil",
        "goiânia": "Goiânia, Goiás, Brasil",
        "goiania go": "Goiânia, Goiás, Brasil",
        "goiânia go": "Goiânia, Goiás, Brasil",
        "anapolis": "Anápolis, Goiás, Brasil",
        "anápolis": "Anápolis, Goiás, Brasil",
        "anapolis go": "Anápolis, Goiás, Brasil",
        "anápolis go": "Anápolis, Goiás, Brasil",
        "rio de janeiro": "Rio de Janeiro, Rio de Janeiro, Brasil",
        "sao paulo": "São Paulo, São Paulo, Brasil",
        "são paulo": "São Paulo, São Paulo, Brasil",
        "brasilia": "Brasília, Distrito Federal, Brasil",
        "brasília": "Brasília, Distrito Federal, Brasil",
    }

    consulta_principal = apelidos.get(texto_norm, texto_original)

    tentativas = [
        consulta_principal,
        f"{texto_original}, Brasil",
        f"Município de {texto_original}, Brasil",
    ]

    # Remove duplicados mantendo a ordem
    tentativas_unicas = []
    for item in tentativas:
        if item not in tentativas_unicas:
            tentativas_unicas.append(item)

    headers = {
        "User-Agent": "CalculadoraPQD/1.0",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    }

    # =====================================================
    # 1ª tentativa: Nominatim / OpenStreetMap
    # =====================================================
    for consulta in tentativas_unicas:
        try:
            url = "https://nominatim.openstreetmap.org/search"

            params = {
                "q": consulta,
                "format": "json",
                "limit": 5,
                "countrycodes": "br",
                "addressdetails": 1,
            }

            r = requests.get(url, params=params, headers=headers, timeout=15)
            r.raise_for_status()

            dados = r.json()

            if dados:
                escolhido = dados[0]

                return {
                    "nome": escolhido.get("display_name", consulta),
                    "lat": float(escolhido["lat"]),
                    "lon": float(escolhido["lon"]),
                    "fonte": "Nominatim / OpenStreetMap",
                }

        except Exception:
            continue

    # =====================================================
    # 2ª tentativa: Open-Meteo Geocoding
    # =====================================================
    try:
        nome_para_busca = consulta_principal.split(",")[0].strip()

        url = "https://geocoding-api.open-meteo.com/v1/search"

        params = {
            "name": nome_para_busca,
            "count": 10,
            "language": "pt",
            "format": "json",
        }

        r = requests.get(url, params=params, timeout=15)
        r.raise_for_status()

        dados = r.json()
        resultados = dados.get("results", [])

        resultados_br = [
            item for item in resultados
            if item.get("country_code") == "BR"
        ]

        if resultados_br:
            escolhido = resultados_br[0]

            nome = escolhido.get("name", nome_para_busca)
            estado = escolhido.get("admin1", "")
            pais = escolhido.get("country", "Brasil")

            nome_completo = ", ".join(
                parte for parte in [nome, estado, pais] if parte
            )

            return {
                "nome": nome_completo,
                "lat": float(escolhido["latitude"]),
                "lon": float(escolhido["longitude"]),
                "fonte": "Open-Meteo Geocoding",
            }

    except Exception:
        pass

    return None
def calcular_coordenada_destino(lat, lon, distancia_km, azimute_graus):
    R = 6371.0 # Raio médio da Terra em km
    lat1 = math.radians(lat)
    lon1 = math.radians(lon)
    brng = math.radians(azimute_graus)
    
    lat2 = math.asin(math.sin(lat1) * math.cos(distancia_km / R) + 
                     math.cos(lat1) * math.sin(distancia_km / R) * math.cos(brng))
    
    lon2 = lon1 + math.atan2(math.sin(brng) * math.sin(distancia_km / R) * math.cos(lat1), 
                             math.cos(distancia_km / R) - math.sin(lat1) * math.sin(lat2))
    
    return math.degrees(lat2), math.degrees(lon2)
def resolver_geometria_dog_leg(
    lat_alvo,
    lon_alvo,
    dist_total_km,
    azimute_vermelho,
    azimute_inferior,
    azimute_superior,
    qtd_inferior,
    qtd_superior,
):
    """
    Resolve o ponto de quebra do Dog Leg para que:
    - a soma vetorial dos 2 trechos bata com a reta vermelha;
    - o KMZ possa mostrar as 2 retas azuis.
    """

    def vetor_unitario(azimute):
        rad = math.radians(azimute)
        # eixo x = leste ; eixo y = norte
        return math.sin(rad), math.cos(rad)

    ux_inf, uy_inf = vetor_unitario(azimute_inferior)
    ux_sup, uy_sup = vetor_unitario(azimute_superior)

    vx, vy = vetor_unitario(azimute_vermelho)
    vx *= dist_total_km
    vy *= dist_total_km

    det = (ux_inf * uy_sup) - (uy_inf * ux_sup)

    # fallback por proporção de camadas
    def fallback():
        total = qtd_inferior + qtd_superior
        if total <= 0:
            total = 1

        dist_inf = dist_total_km * (qtd_inferior / total)
        dist_sup = dist_total_km * (qtd_superior / total)

        lat_quebra, lon_quebra = calcular_coordenada_destino(
            lat_alvo, lon_alvo, dist_inf, azimute_inferior
        )

        lat_ps_calc, lon_ps_calc = calcular_coordenada_destino(
            lat_quebra, lon_quebra, dist_sup, azimute_superior
        )

        return {
            "dist_inferior_km": dist_inf,
            "dist_superior_km": dist_sup,
            "lat_quebra": lat_quebra,
            "lon_quebra": lon_quebra,
            "lat_ps_calc": lat_ps_calc,
            "lon_ps_calc": lon_ps_calc,
            "metodo": "proporcional",
        }

    if abs(det) < 1e-9:
        return fallback()

    dist_inf = (vx * uy_sup - vy * ux_sup) / det
    dist_sup = (ux_inf * vy - uy_inf * vx) / det

    if dist_inf <= 0 or dist_sup <= 0:
        return fallback()

    lat_quebra, lon_quebra = calcular_coordenada_destino(
        lat_alvo, lon_alvo, dist_inf, azimute_inferior
    )

    lat_ps_calc, lon_ps_calc = calcular_coordenada_destino(
        lat_quebra, lon_quebra, dist_sup, azimute_superior
    )

    return {
        "dist_inferior_km": dist_inf,
        "dist_superior_km": dist_sup,
        "lat_quebra": lat_quebra,
        "lon_quebra": lon_quebra,
        "lat_ps_calc": lat_ps_calc,
        "lon_ps_calc": lon_ps_calc,
        "metodo": "vetorial",
    }

def buscar_altitude(lat, lon):
    try:
        url = f"https://api.open-elevation.com/api/v1/lookup?locations={lat},{lon}"
        r = requests.get(url, timeout=10)
        r.raise_for_status()
        dados = r.json()
        elev_m = float(dados["results"][0]["elevation"])
        return m_para_ft(elev_m)
    except Exception:
        return None
    
def consultar_terreno_e_pressao(lat, lon):
    altitude_ft = None
    qfe_hpa = None

    st.session_state.qfe_erro_debug = ""
    st.session_state.qfe_fonte = ""

    headers = {"User-Agent": "CalculadoraPQD/2.0"}

    # =====================================================
    # 1. ALTITUDE DO TERRENO
    # Plano A: Open-Meteo Elevation
    # Plano B: Open-Elevation
    # =====================================================
    try:
        url_elev = (
            "https://api.open-meteo.com/v1/elevation"
            f"?latitude={lat}&longitude={lon}"
        )

        resp_elev = requests.get(url_elev, headers=headers, timeout=8)
        resp_elev.raise_for_status()
        dados_elev = resp_elev.json()

        if "elevation" in dados_elev and len(dados_elev["elevation"]) > 0:
            altitude_m = float(dados_elev["elevation"][0])
            altitude_ft = m_para_ft(altitude_m)

    except Exception:
        try:
            url_fb = (
                "https://api.open-elevation.com/api/v1/lookup"
                f"?locations={lat},{lon}"
            )

            resp_fb = requests.get(url_fb, headers=headers, timeout=8)
            resp_fb.raise_for_status()
            dados_fb = resp_fb.json()

            altitude_m = float(dados_fb["results"][0]["elevation"])
            altitude_ft = m_para_ft(altitude_m)

        except Exception as e:
            altitude_ft = None
            st.session_state.qfe_erro_debug += f"\nErro altitude: {str(e)}"

    # Função auxiliar para estimar QFE a partir da pressão MSL
    def estimar_qfe_por_msl(pressao_msl_hpa, altitude_ft_ref):
        altitude_m = altitude_ft_ref / 3.28084
        return pressao_msl_hpa * (1 - 2.25577e-5 * altitude_m) ** 5.25588

    # =====================================================
    # 2. PLANO A — QFE DIRETO: surface_pressure
    # =====================================================
    try:
        url_surface = (
            "https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat}&longitude={lon}"
            "&current=surface_pressure"
            "&forecast_days=1"
            "&timezone=auto"
        )

        resp_surface = requests.get(url_surface, headers=headers, timeout=8)
        resp_surface.raise_for_status()
        dados_surface = resp_surface.json()

        valor_surface = dados_surface.get("current", {}).get("surface_pressure")

        if valor_surface is not None:
            qfe_hpa = float(valor_surface)
            st.session_state.qfe_fonte = "Open-Meteo surface_pressure direto"
            return altitude_ft, qfe_hpa
        else:
            st.session_state.qfe_erro_debug += f"\nPlano A sem surface_pressure: {dados_surface}"

    except Exception as e:
        st.session_state.qfe_erro_debug += f"\nErro Plano A surface_pressure: {str(e)}"

    # =====================================================
    # 3. PLANO B — pressure_msl atual + altitude
    # =====================================================
    try:
        url_msl = (
            "https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat}&longitude={lon}"
            "&current=pressure_msl"
            "&forecast_days=1"
            "&timezone=auto"
        )

        resp_msl = requests.get(url_msl, headers=headers, timeout=8)
        resp_msl.raise_for_status()
        dados_msl = resp_msl.json()

        valor_msl = dados_msl.get("current", {}).get("pressure_msl")

        if valor_msl is not None and altitude_ft is not None:
            qfe_hpa = estimar_qfe_por_msl(float(valor_msl), altitude_ft)
            st.session_state.qfe_fonte = "Estimado por pressure_msl atual + altitude"
            return altitude_ft, qfe_hpa
        else:
            st.session_state.qfe_erro_debug += f"\nPlano B sem pressure_msl atual: {dados_msl}"

    except Exception as e:
        st.session_state.qfe_erro_debug += f"\nErro Plano B pressure_msl atual: {str(e)}"

    # =====================================================
    # 4. PLANO C — hourly pressure_msl + altitude
    # =====================================================
    try:
        url_hourly = (
            "https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat}&longitude={lon}"
            "&hourly=pressure_msl"
            "&forecast_days=1"
            "&timezone=auto"
        )

        resp_hourly = requests.get(url_hourly, headers=headers, timeout=8)
        resp_hourly.raise_for_status()
        dados_hourly = resp_hourly.json()

        lista_msl = dados_hourly.get("hourly", {}).get("pressure_msl", [])

        valor_msl_hourly = None
        for item in lista_msl:
            if item is not None:
                valor_msl_hourly = float(item)
                break

        if valor_msl_hourly is not None and altitude_ft is not None:
            qfe_hpa = estimar_qfe_por_msl(valor_msl_hourly, altitude_ft)
            st.session_state.qfe_fonte = "Estimado por hourly pressure_msl + altitude"
            return altitude_ft, qfe_hpa
        else:
            st.session_state.qfe_erro_debug += f"\nPlano C sem hourly pressure_msl: {dados_hourly}"

    except Exception as e:
        st.session_state.qfe_erro_debug += f"\nErro Plano C hourly pressure_msl: {str(e)}"

    return altitude_ft, qfe_hpa
def calcular_declinacao(lat, lon, altitude_ft):
    if not GEOMAG_OK:
        return None

    try:
        gm = GeoMag()
        resultado = gm.GeoMag(lat, lon, altitude_ft)
        return float(resultado.dec)
    except Exception:
        return None


def haversine_nm(lat1, lon1, lat2, lon2):
    raio_terra_m = 6371000

    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)

    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)

    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )

    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    distancia_m = raio_terra_m * c

    return distancia_m / 1852


def distancia_total_nm(pontos):
    if len(pontos) < 2:
        return 0.0

    total = 0.0

    for i in range(len(pontos) - 1):
        total += haversine_nm(
            pontos[i][0],
            pontos[i][1],
            pontos[i + 1][0],
            pontos[i + 1][1],
        )

    return total


# =====================================================
# WINDGRAM NOAA READY
# =====================================================

def detectar_colunas_fhr(texto):
    """
    Detecta linha:
    FHR: + 0. + 3. + 6.
    """

    for linha in texto.splitlines():
        if "FHR" in linha.upper():
            nums = re.findall(r"\+\s*(\d+)", linha)
            if nums:
                return [f"+{n}" for n in nums]

    return []


def processar_windgram(texto):
    """
    Lê linhas:
    700.mb 290@030
    700.mb 290@030 291@031 292@032
    """

    colunas = detectar_colunas_fhr(texto)

    padrao_linha = re.compile(
        r"^\s*(\d{2,4})\.?\s*mb\s+(.+)$",
        re.IGNORECASE
    )

    padrao_vento = re.compile(
        r"(\d{1,3})\s*@\s*(\d{1,3})"
    )

    registros = []

    for linha in texto.splitlines():
        linha = linha.strip()

        m = padrao_linha.match(linha)

        if not m:
            continue

        pressao = int(m.group(1))
        resto = m.group(2)

        if pressao not in PRESSAO_ALTITUDE_NOAA:
            continue

        pares = padrao_vento.findall(resto)

        if not pares:
            continue

        item = {
            "pressao_mb": pressao,
            "altitude_ft_msl": PRESSAO_ALTITUDE_NOAA[pressao],
            "valores": {}
        }

        for idx, par in enumerate(pares):
            direcao = int(par[0])
            velocidade = int(par[1])

            if colunas and idx < len(colunas):
                coluna = colunas[idx]
            else:
                coluna = f"+{idx * 3}"

            item["valores"][coluna] = {
                "direcao_graus": direcao,
                "velocidade_kt": velocidade,
            }

        registros.append(item)

    return registros, colunas


def montar_dataframe_windgram(
    registros,
    coluna,
    altitude_alvo_ft,
    altura_comandamento_ft,
    perda_comandamento_ft,
    altura_saida_ft=None,
):
    linhas = []

    # Delimitacao pelo criterio da metade da camada (ver camadas.py)
    limites = delimit_layers(
        altitude_alvo_ft,
        altura_comandamento_ft,
        altura_saida_ft,
        perda_comandamento_ft,
    )

    for r in registros:
        if coluna not in r["valores"]:
            continue

        alt = r["altitude_ft_msl"]
        valor = r["valores"][coluna]

        altura_sobre_alvo = alt - altitude_alvo_ft

        fase = limites.phase_of(alt)

        linhas.append({
            "Altitude NOAA ft": alt,
            "Altura sobre alvo ft": altura_sobre_alvo,
            "Pressão mb": r["pressao_mb"],
            "Direção °": valor["direcao_graus"],
            "Velocidade kt": valor["velocidade_kt"],
            "Fase": fase,
        })

    df = pd.DataFrame(linhas)

    if not df.empty:
        df = df.sort_values("Altitude NOAA ft", ascending=False)

    return df


def resumo_por_fase(df, fase, excluidas=()):
    if df.empty:
        return None

    # Camadas com erro de previsao saem das medias e da contagem
    base = df[(df["Fase"] == fase) & (~df["Pressão mb"].isin(excluidas))].copy()

    if base.empty:
        return None

    direcoes = base["Direção °"].astype(float).tolist()
    velocidades = base["Velocidade kt"].astype(float).tolist()

    direcao_aritmetica = quadrant_mean(direcoes).exact
    direcao_circular = media_circular(direcoes)
    direcao_ponderada = media_circular_ponderada(direcoes, velocidades)

    return {
        "qtd": len(base),

        # Velocidade média dos ventos: média aritmética das velocidades
        "vento_medio": sum(velocidades) / len(velocidades),

        # Direção média simples: média aritmética dos azimutes
        "direcao_media_aritmetica": direcao_aritmetica,

        # Direção correta para azimute/referência: média circular
        "direcao_media_circular": direcao_circular,

        # Mantém compatibilidade com partes antigas do app
        "direcao_media": direcao_circular,

        # Média ponderada pela velocidade
        "direcao_ponderada": direcao_ponderada,
    }


def calcular_media_camadas_mais_baixas(df, qtd_camadas, excluidas=()):
    if df.empty:
        return None, pd.DataFrame()

    base = df[(df["Fase"] == "Velame aberto") & (~df["Pressão mb"].isin(excluidas))].copy()

    if base.empty:
        return None, pd.DataFrame()

    base = base.sort_values("Altitude NOAA ft", ascending=True)

    qtd_camadas = int(qtd_camadas)

    if qtd_camadas < 1:
        qtd_camadas = 1

    if qtd_camadas > len(base):
        qtd_camadas = len(base)

    selecionadas = base.head(qtd_camadas).copy()

    direcoes = selecionadas["Direção °"].astype(float).tolist()
    velocidades = selecionadas["Velocidade kt"].astype(float).tolist()

    direcao_aritmetica = quadrant_mean(direcoes).exact
    direcao_circular = media_circular(direcoes)
    direcao_ponderada = media_circular_ponderada(direcoes, velocidades)

    resumo = {
        "qtd_camadas": qtd_camadas,

        # Velocidade média: média aritmética
        "vento_medio": sum(velocidades) / len(velocidades),

        # Direção média simples
        "direcao_media_aritmetica": direcao_aritmetica,

        # Direção circular
        "direcao_media_circular": direcao_circular,

        # Mantém compatibilidade com partes antigas do app
        "direcao_media": direcao_circular,

        # Direção ponderada pela velocidade
        "direcao_ponderada": direcao_ponderada,
    }

    return resumo, selecionadas
def estilo_fases(row):
    fase = row["Fase"]

    if fase == "Vento de solo (desprezado)":
        cor = "background-color: #f4cccc"
    elif fase == "Velame aberto":
        cor = "background-color: #a6ff4d"
    elif fase == "Comandamento":
        cor = "background-color: #ffd966"
    elif fase == "Queda livre":
        cor = "background-color: #6fa8dc"
    elif fase == "Acima da saída":
        cor = "background-color: #dddddd"
    else:
        cor = "background-color: #eeeeee"

    estilo = f"{cor}; color: #000000; font-weight: 600"

    return [estilo for _ in row]

# =====================================================
# FÓRMULAS A E D
# =====================================================

def calcular_d(A_kft, FS_kft, CteHz_kt, V_kt, K_kft_h):
    if A_kft <= FS_kft:
        raise ValueError("A precisa ser maior que FS.")

    if K_kft_h <= 0:
        raise ValueError("K precisa ser maior que zero.")

    vel_efetiva = CteHz_kt + V_kt

    if vel_efetiva <= 0:
        raise ValueError("CteHz + V precisa ser maior que zero.")

    return (A_kft - FS_kft) * vel_efetiva / K_kft_h


def calcular_a(D_nm, FS_kft, CteHz_kt, V_kt, K_kft_h):
    vel_efetiva = CteHz_kt + V_kt

    if vel_efetiva <= 0:
        raise ValueError("CteHz + V precisa ser maior que zero.")

    return FS_kft + (D_nm * K_kft_h) / vel_efetiva
# =====================================================
# PERFIS DE VELAME
# =====================================================

def perfis_padrao_velame():
    return [
        {
            "nome": "Perfil padrão - MMS 350 BT80",
            "constante_horizontal_kt": 23.3,
            "k_kft_h": 40.6,
            "fs_kft": 2.0,
        }
    ]


def carregar_perfis_velame():
    if not os.path.exists(ARQUIVO_PERFIS_VELAME):
        return perfis_padrao_velame()

    try:
        with open(ARQUIVO_PERFIS_VELAME, "r", encoding="utf-8") as arquivo:
            perfis = json.load(arquivo)

        if isinstance(perfis, list) and len(perfis) > 0:
            return perfis

        return perfis_padrao_velame()

    except Exception:
        return perfis_padrao_velame()


def salvar_perfis_velame(perfis):
    with open(ARQUIVO_PERFIS_VELAME, "w", encoding="utf-8") as arquivo:
        json.dump(perfis, arquivo, ensure_ascii=False, indent=4)
def formatar_coord_dm(lat, lon):
    def converter(valor, tipo):
        hemisferio = ""

        if tipo == "lat":
            hemisferio = "S" if valor < 0 else "N"
        else:
            hemisferio = "O" if valor < 0 else "L"

        valor_abs = abs(valor)
        graus = int(valor_abs)
        minutos = (valor_abs - graus) * 60

        return f"{graus}° {minutos:.3f}'{hemisferio}"

    return f"{converter(lat, 'lat')}   {converter(lon, 'lon')}"
def formatar_lat_dm(lat):
    valor_abs = abs(lat)
    graus = int(valor_abs)
    minutos = (valor_abs - graus) * 60
    hemisferio = "S" if lat < 0 else "N"
    return f"{graus}° {minutos:.3f}'{hemisferio}"


def formatar_lon_dm(lon):
    valor_abs = abs(lon)
    graus = int(valor_abs)
    minutos = (valor_abs - graus) * 60
    hemisferio = "O" if lon < 0 else "L"
    return f"{graus}° {minutos:.3f}'{hemisferio}"
def formatar_coord_por_tipo(valor, tipo, formato):
    """
    tipo: 'lat' ou 'lon'
    formato:
    - GMD - Graus e minutos decimais
    - GMS - Graus, minutos e segundos
    - GD - Graus decimais
    """

    if tipo == "lat":
        hemisferio = "S" if valor < 0 else "N"
    else:
        hemisferio = "O" if valor < 0 else "L"

    valor_abs = abs(float(valor))

    # GD - Graus decimais
    if formato.startswith("GD"):
        return f"{float(valor):.6f}"

    graus = int(valor_abs)
    minutos_total = (valor_abs - graus) * 60

    # GMS - Graus, minutos e segundos
    if formato.startswith("GMS"):
        minutos = int(minutos_total)
        segundos = (minutos_total - minutos) * 60
        return f"{graus}° {minutos:02d}' {segundos:05.2f}\"{hemisferio}"

    # GMD - Graus e minutos decimais
    return f"{graus}° {minutos_total:.3f}'{hemisferio}"


def formatar_lat_por_formato(lat, formato):
    return formatar_coord_por_tipo(lat, "lat", formato)


def formatar_lon_por_formato(lon, formato):
    return formatar_coord_por_tipo(lon, "lon", formato)


def formatar_coord_por_formato(lat, lon, formato):
    return (
        f"{formatar_lat_por_formato(lat, formato)}   "
        f"{formatar_lon_por_formato(lon, formato)}"
    )


def set_cell_shading(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def set_cell_text(cell, text, bold=False, size=12):
    cell.text = ""
    p = cell.paragraphs[0]
    run = p.add_run(str(text))
    run.bold = bold
    run.font.size = Pt(size)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER

ALTERNATIVA_LANCAMENTO = "Luz Verde sobre o PS"


def gerar_folder_piloto_docx(dados):
    doc = Document()

    section = doc.sections[0]
    section.top_margin = Pt(36)
    section.bottom_margin = Pt(36)
    section.left_margin = Pt(36)
    section.right_margin = Pt(36)

    titulo = doc.add_paragraph()
    titulo.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = titulo.add_run("FOLDER DO PILOTO")
    run.bold = True
    run.font.size = Pt(14)

    # Espaço reservado para o usuário colar o mapa manualmente
    doc.add_paragraph("")
    p_aviso = doc.add_paragraph()
    p_aviso.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_aviso = p_aviso.add_run("[ Cole o print do Google Earth aqui ]")
    run_aviso.font.italic = True
    doc.add_paragraph("")

    table = doc.add_table(rows=5, cols=2)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER

    linhas = [
        (f"ZL / Local: {dados.get('localidade', '-')}\nCoord: {dados['coord_zl']}", f"Altitude da ZL: {dados['altitude_zl_ft']}"),
        (f"Eixo de lançamento: {dados['eixo_lancamento']}", f"Altitude Adrm: {dados['altitude_aerodromo_ft']}"),
        (f"Eixo de navegação do saltador: {dados['eixo_navegacao']}", f"Altura de lançamento: {dados['altura_lancamento_ft']}"),
        (f"Base mínima das nuvens: {dados['base_nuvens_ft']}", f"Alternativa de lançamento: {ALTERNATIVA_LANCAMENTO}"),
        ("Pqdt embarcados:", "")
    ]

    for i, linha in enumerate(linhas):
        for j, texto in enumerate(linha):
            cell = table.cell(i, j)
            set_cell_text(cell, texto, bold=False, size=12)
            if i in [0, 2]:
                set_cell_shading(cell, "D9D9D9")
        doc.add_paragraph("")

    tabela_ref = doc.add_table(rows=4, cols=3)
    tabela_ref.style = "Table Grid"
    tabela_ref.alignment = WD_TABLE_ALIGNMENT.CENTER

    cores_colunas = ["E6332A", "FFFF66", "63B35D"]
    cabecalhos = ["4' FORA", "1' FORA", "PONTO DE SAÍDA - PS"]
    
    linhas_ref = [
        cabecalhos,
        [f"Latitude: {dados.get('lat_4_fora', '-')}", f"Latitude: {dados.get('lat_1_fora', '')}", f"Latitude: {dados.get('ps_lat_dm', '')}"],
        [f"Longitude: {dados.get('lon_4_fora', '-')}", f"Longitude: {dados.get('lon_1_fora', '')}", f"Longitude: {dados.get('ps_lon_dm', '')}"],
        ["LUZ VERMELHA", "REPORTAR ANV NA FINAL", "LUZ VERDE APÓS O N/A ROTA OU SOBRE O PS"]
    ]

    for i, linha in enumerate(linhas_ref):
        for j, texto in enumerate(linha):
            cell = tabela_ref.cell(i, j)
            set_cell_text(cell, texto, bold=(i == 0 or i == 3), size=12)
            set_cell_shading(cell, cores_colunas[j])
            for paragrafo in cell.paragraphs:
                if i == 0 or i == 3:
                    paragrafo.alignment = WD_ALIGN_PARAGRAPH.CENTER
    
    buffer = io.BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return buffer
# =====================================================
# MAPA AUXILIAR
# =====================================================

def criar_mapa_base(location, zoom=13):
    mapa = folium.Map(
        location=location,
        zoom_start=zoom,
        tiles=None,
        control_scale=True,
    )

    # Camada base: satélite
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery",
        name="Satélite",
        overlay=False,
        control=False,
        show=True,
    ).add_to(mapa)

    # Camada sobreposta: nomes de cidades, limites e referências
    folium.TileLayer(
        tiles="https://services.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}",
        attr="Esri Reference",
        name="Nomes e limites",
        overlay=True,
        control=False,
        show=True,
    ).add_to(mapa)

    return mapa

# =====================================================
# CAMADAS E CLASSIFICAÇÃO (DOG LEG / ERRO DE PREVISÃO)
# =====================================================

def limites_do_planejamento():
    parametros = st.session_state.get("limites_camadas")
    return None if parametros is None else delimit_layers(*parametros)


def camadas_com_erro_de_previsao():
    limites = limites_do_planejamento()
    if limites is None or "df_windgram" not in st.session_state:
        return []
    perfil = study_profile(st.session_state.df_windgram, limites)
    classes = current_classification(perfil).classes
    return [mb for mb, tipo in classes.items() if tipo == FORECAST_ERROR]


def recalcular_camadas_com_parametros_atuais():
    """Camadas são dado derivado: mudou um parâmetro depois de carregar o Windgram,
    a mesma delimitação é refeita sobre o texto carregado."""
    anteriores = st.session_state.get("limites_camadas")
    texto = st.session_state.get("windgram_processado")
    if anteriores is None or not texto:
        return
    area, comandamento, saida, perda = anteriores
    atuais = (
        float(st.session_state.altitude_ft),
        estado.valor("missao__comandamento", comandamento),
        estado.valor("missao__saida", saida),
        estado.valor("perda_comandamento", perda),
    )
    if atuais == tuple(anteriores):
        return
    registros, colunas = processar_windgram(texto)
    if not registros:
        return
    coluna = (colunas or list(registros[0]["valores"]))[0]
    st.session_state.df_windgram = montar_dataframe_windgram(
        registros=registros,
        coluna=coluna,
        altitude_alvo_ft=atuais[0],
        altura_comandamento_ft=atuais[1],
        perda_comandamento_ft=atuais[3],
        altura_saida_ft=atuais[2],
    )
    st.session_state.limites_camadas = atuais


AERONAVES_FOLDER = ["C-105 Amazonas / KC-390", "C-95 Bandeirante", "C-98 Caravan", "Outra (Manual)"]
VELOCIDADES_FOLDER = {"C-105 Amazonas / KC-390": 70.0, "C-95 Bandeirante": 60.0, "C-98 Caravan": 45.0}
TIPO_E_PS_DO_FOLDER = {
    "Lançamento de Nariz": ("Nariz", "drag"),
    "Lançamento de Cauda": ("Cauda", "drag"),
    "Boca do Cone — PS 1": ("Boca do Cone", "drag_1"),
    "Boca do Cone — PS 2": ("Boca do Cone", "drag_2"),
}
TIPOS_FOLDER = list(TIPO_E_PS_DO_FOLDER)
FORMATOS_FOLDER = [
    "GMD - Graus e minutos decimais",
    "GMS - Graus, minutos e segundos",
    "GD - Graus decimais",
]


def velocidade_do_folder():
    aeronave = estado.valor("sel_aero_folder", AERONAVES_FOLDER[0])
    if aeronave in VELOCIDADES_FOLDER:
        return VELOCIDADES_FOLDER[aeronave]
    return estado.valor("num_aero_f4", 70.0)


def ponto_dkva_do_folder(tipo_lancamento):
    tipo, ps_id = TIPO_E_PS_DO_FOLDER[tipo_lancamento]
    pontos = st.session_state.get("dkva_latest", {}).get("points_by_type", {}).get(tipo, [])
    return next((ponto for ponto in pontos if ponto["segment_id"] == ps_id), None)


def fmt_ft(valor):
    if valor is None:
        return ""
    return f"{valor:,.0f} ft".replace(",", "X").replace(".", ",").replace("X", ".")


def montar_dados_folder():
    """Dados do Folder a partir do armazenamento central; devolve (dados, PS ou None)."""
    tipo_lancamento = estado.valor("folder_tipo_lancamento", TIPOS_FOLDER[0])
    formato = estado.valor("formato_coord_folder", FORMATOS_FOLDER[0])
    velocidade = velocidade_do_folder()
    distancia_1_fora_m = velocidade * 60
    latest_dkva = st.session_state.get("dkva_latest", {})
    ponto = ponto_dkva_do_folder(tipo_lancamento)

    # --- CÁLCULO DO 1' FORA AUTOMÁTICO ---
    um_fora = None
    ps = None
    if ponto is not None:
        ps = ponto["coordinates"]
        um_fora = one_minute_out(
            ps[0], ps[1], velocidade,
            ponto["entry_heading_magnetic"], latest_dkva["declination"],
        )["coordinate"]
    elif not latest_dkva.get("points_by_type") and "ps_lat" in st.session_state and "ps_lon" in st.session_state:
        ps = (float(st.session_state.ps_lat), float(st.session_state.ps_lon))
        az_vento_verdadeiro = float(st.session_state.get("direcao_vento_verdadeira_kmz", 0.0))

        # Avião voa do 1' fora para o PS. Retrocedemos do PS para achar o 1' fora.
        if tipo_lancamento == "Lançamento de Nariz":
            az_para_1_fora = contra_azimute(az_vento_verdadeiro)
        else:
            az_para_1_fora = az_vento_verdadeiro

        um_fora = calcular_coordenada_destino(
            ps[0], ps[1], distancia_1_fora_m / 1000.0, az_para_1_fora
        )

    if um_fora is not None:
        estado.definir("folder_lat_1_fora", formatar_lat_por_formato(um_fora[0], formato))
        estado.definir("folder_lon_1_fora", formatar_lon_por_formato(um_fora[1], formato))

    declinacao_ref = float(
        st.session_state.get("declinacao_usada", st.session_state.get("declinacao", 0.0)) or 0.0
    )
    direcao_base_verdadeira = float(st.session_state.get("direcao_vento_verdadeira_kmz", 0.0))

    if ponto is not None:
        eixo_lancamento = ponto["entry_heading_magnetic"]
        eixo_navegacao = latest_dkva["navigation_magnetic"]
    else:
        eixo_nariz = verdadeiro_para_magnetico(direcao_base_verdadeira, declinacao_ref)
        eixo_cauda = contra_azimute(eixo_nariz)
        eixo_lancamento = eixo_nariz if tipo_lancamento == "Lançamento de Nariz" else eixo_cauda
        eixo_navegacao = eixo_cauda

    dados = {
        "localidade": st.session_state.get("localidade_alvo", ""),
        "coord_zl": formatar_coord_por_formato(
            float(st.session_state.lat), float(st.session_state.lon), formato
        ),
        "eixo_lancamento": f"{eixo_lancamento:.0f}°",
        "eixo_navegacao": f"{eixo_navegacao:.0f}°",
        "distancia_1_fora": f"{distancia_1_fora_m:,.0f} m".replace(",", "."),
        "altitude_zl_ft": fmt_ft(float(st.session_state.get("altitude_ft", 0.0))),
        "altitude_aerodromo_ft": fmt_ft(st.session_state.get("altitude_aerodromo_partida_ft")),
        "altura_lancamento_ft": fmt_ft(st.session_state.get("altura_saida_ft")),
        "base_nuvens_ft": fmt_ft(estado.valor("folder_base_nuvens")),
        "lat_4_fora": estado.valor("folder_lat_4_fora", "-"),
        "lon_4_fora": estado.valor("folder_lon_4_fora", "-"),
        "lat_1_fora": estado.valor("folder_lat_1_fora", ""),
        "lon_1_fora": estado.valor("folder_lon_1_fora", ""),
        "ps_lat_dm": "" if ps is None else formatar_lat_por_formato(float(ps[0]), formato),
        "ps_lon_dm": "" if ps is None else formatar_lon_por_formato(float(ps[1]), formato),
    }
    return dados, ps


def atualizar_resumos_de_vento():
    """Recalcula as medias quando o MSL muda a classificacao de uma camada."""
    if limites_do_planejamento() is None or "df_windgram" not in st.session_state:
        return
    excluidas = camadas_com_erro_de_previsao()
    df = st.session_state.df_windgram
    resumo_velame = resumo_por_fase(df, CANOPY, excluidas)
    st.session_state.resumo_velame = resumo_velame
    st.session_state.resumo_queda = resumo_por_fase(df, FREE_FALL, excluidas)
    if resumo_velame:
        st.session_state.vento_medio_velame = resumo_velame["vento_medio"]
        st.session_state.direcao_vento_verdadeira_kmz = float(resumo_velame["direcao_ponderada"])
        st.session_state.direcao_media_velame = float(resumo_velame["direcao_media_circular"])


def trechos_da_fase(fase, base_ft, topo_ft):
    """Trechos (Dog Leg) de uma fase do planejamento, com a classificacao atual."""
    limites = limites_do_planejamento()
    df = st.session_state.df_windgram
    camadas = df.loc[df["Fase"] == fase, "Pressão mb"].tolist()
    if limites is None or not camadas:
        return []
    classes = current_classification(study_profile(df, limites)).classes
    return phase_legs(phase_layers(df, camadas), base_ft, topo_ft, classes)


def atualizar_resultados_derivados():
    """DKVA e Divisão alimentam outras abas: com a aba fechada, refaz o cálculo."""
    aberta = st.session_state.get("aba_ativa_principal")
    if "dkva_latest" in st.session_state and aberta != "Salto sobre o Alvo (DKVA)":
        ps_do_dkva = str(st.session_state.get("ps_origem", "")).startswith("PS DKVA")
        try:
            latest = calcular_dkva(media_circular_ponderada)["latest"]
        except (SecaoIndisponivel, ValueError, KeyError):
            del st.session_state["dkva_latest"]
            if ps_do_dkva:
                for chave in ("ps_lat", "ps_lon", "ps_origem"):
                    st.session_state.pop(chave, None)
        else:
            st.session_state.dkva_latest = latest
            if ps_do_dkva:
                st.session_state.ps_lat = latest["ps_lat"]
                st.session_state.ps_lon = latest["ps_lon"]
    if "equipes_resultado" in st.session_state and aberta != "Divisão das Equipes":
        try:
            st.session_state.equipes_resultado = calcular_equipes()["linhas"]
        except (SecaoIndisponivel, ValueError, KeyError):
            st.session_state.equipes_resultado = []


def entrada_do_d():
    """Valores atuais de que o D depende, para saber se o último cálculo ainda vale."""
    perfis = carregar_perfis_velame()
    nome = estado.saneado(
        estado.valor("velame__perfil", perfis[0]["nome"]),
        perfis[0]["nome"], [p["nome"] for p in perfis],
    )
    perfil = next(p for p in perfis if p["nome"] == nome)
    vento = float(st.session_state.vento_medio_velame)
    a_kft = estado.valor(
        "velame__a", float(st.session_state.get("altura_comandamento_ft", 12000.0)) / 1000.0,
        estado.preenchido("missao__comandamento"),
    )
    fs = estado.valor("velame__fs", float(perfil.get("fs_kft", 2.0)), nome)
    ctehz = estado.valor("velame__ctehz", float(perfil.get("constante_horizontal_kt", 23.3)), nome)
    v = estado.valor("velame__v", vento, vento)
    k = estado.valor("velame__k", float(perfil.get("k_kft_h", 40.6)), nome)
    trechos = []
    limites = limites_do_planejamento()
    if limites is not None and "df_windgram" in st.session_state:
        try:
            trechos = trechos_da_fase(CANOPY, limites.area_ft, limites.area_ft + a_kft * 1000)
        except ValueError:
            trechos = []
    fs_trechos = []
    if len(trechos) > 1:
        for indice in range(len(trechos)):
            padrao = _fs_padrao_do_trecho(indice, len(trechos), fs)
            fs_trechos.append(
                estado.valor(f"haho_fs_trecho_{indice}", padrao, (len(trechos), padrao))
            )
    return (
        a_kft, fs, ctehz, v, k, tuple(fs_trechos),
        tuple((t.a_kft, t.speed_kt, t.direction) for t in trechos) if fs_trechos else (),
    )


def _fs_padrao_do_trecho(indice, quantidade, fs_kft):
    if indice == quantidade - 1:
        return 1.0
    if indice == 0:
        return max(float(fs_kft) - 1.0, 0.0)
    return 0.0


recalcular_camadas_com_parametros_atuais()
atualizar_resumos_de_vento()
atualizar_resultados_derivados()

# =====================================================
# INTERFACE E TÍTULO
# =====================================================

render_mission_header(ASSETS_DIR / "simbolo_precursor.png")

st.caption(
    "Fluxo: selecionar ponto → abrir NOAA READY → colar Windgram → calcular dados auxiliares."
)

aba_ativa = st.radio(
    "Selecione a área:",
    [
        "Painel da Missão",
        "Planejamento / Windgram",
        "Cálculo da Distância para Velame Aberto",
        "Calculadora dos Pontos de Controle",
        "Salto sobre o Alvo (DKVA)",
        "Divisão das Equipes",
        "Ajuste de DAA",
        "Folder do Piloto"
    ],
    horizontal=True,
    key="aba_ativa_principal"
)


# =====================================================
# ABA PLANEJAMENTO
# =====================================================

if aba_ativa == "Painel da Missão":
    render_mission_dashboard(ASSETS_DIR)

elif aba_ativa == "Planejamento / Windgram":
    col_esq, col_dir = st.columns([1.15, 1])

    with col_esq:
        st.subheader("1. Alvo")

        # --- NOVO: ZLs PRÉ-CADASTRADAS ---
        zls_cadastradas = {
            "Personalizado / Outro": None,
            "ZL AFONSOS": {"lat": -22.871642, "lon": -43.381392},
            "Base Avç SL-Resende": {"lat": -22.475264, "lon": -44.477178},
        }
        
        zl_selecionada = estado.campo(
            st.selectbox,
            "Zonas de Lançamento Rápidas",
            "sel_zl_rapida",
            "Personalizado / Outro",
            opcoes=list(zls_cadastradas.keys()),
            help="Selecione uma ZL salva para preencher as coordenadas e o mapa automaticamente.",
        )
        
        if zl_selecionada != "Personalizado / Outro" and st.session_state.get("ultima_zl_selecionada") != zl_selecionada:
            st.session_state.lat = zls_cadastradas[zl_selecionada]["lat"]
            st.session_state.lon = zls_cadastradas[zl_selecionada]["lon"]
            st.session_state.localidade_alvo = zl_selecionada
            st.session_state.centro_mapa = [st.session_state.lat, st.session_state.lon]
            st.session_state.mapa_planejamento_rev += 1
            st.session_state.ultima_zl_selecionada = zl_selecionada
        elif zl_selecionada == "Personalizado / Outro":
            st.session_state.ultima_zl_selecionada = "Personalizado / Outro"
        # ---------------------------------

        # Caixa para digitar o nome da ZL (agora atualizada pela seleção acima)
        localidade_alvo = estado.espelho(
            st.text_input,
            "Localidade / Nome da ZL",
            "dados__localidade",
            "localidade_alvo",
            converter=str,
            placeholder="Ex: ZL Boi Preto / Anápolis-GO",
        )
        st.session_state.localidade_alvo = localidade_alvo

        busca = estado.campo(
            st.text_input,
            "Pesquisar coordenadas por cidade",
            "dados__busca",
            "",
            placeholder="Ex: Campo Grande, Goiânia, Anápolis, Fazenda...",
        )

        if st.button("🔎 Pesquisar local"):
            if busca.strip():
                resultado = buscar_localidade(busca)
                if resultado:
                    st.session_state.lat = float(resultado["lat"])
                    st.session_state.lon = float(resultado["lon"])
                    st.session_state.centro_mapa = [st.session_state.lat, st.session_state.lon]
                    st.session_state.mapa_planejamento_rev += 1
                    
                    # MÁGICA: Preenche o nome da ZL sozinho se a pessoa usar a busca
                    st.session_state.localidade_alvo = resultado["nome"]
                    
                    st.success(resultado["nome"])
                    st.rerun()
                else:
                    st.error("Local não encontrado.")

        # =====================================================
        # GATILHO AUTOMÁTICO DE ALTITUDE E DECLINAÇÃO
        # =====================================================
        if (st.session_state.get("last_lat_calc") != st.session_state.lat or 
            st.session_state.get("last_lon_calc") != st.session_state.lon):
            
            with st.spinner("📍 Calculando altitude e declinação automática..."):
                alt = buscar_altitude(st.session_state.lat, st.session_state.lon)
                if alt is not None:
                    st.session_state.altitude_ft = round(alt, 0)

                dec = calcular_declinacao(st.session_state.lat, st.session_state.lon, st.session_state.altitude_ft)
                if dec is not None:
                    st.session_state.declinacao = dec
                
            # Grava na memória para não rodar em loop
            st.session_state.last_lat_calc = st.session_state.lat
            st.session_state.last_lon_calc = st.session_state.lon
            recalcular_camadas_com_parametros_atuais()
            atualizar_resumos_de_vento()

        c1, c2, c3 = st.columns(3)

        with c1:
            lat = estado.espelho(
                st.number_input,
                "Latitude",
                f"lat_planejamento_{st.session_state.mapa_planejamento_rev}",
                "lat",
                step=0.0001,
                format="%.6f",
            )
            st.session_state.lat = float(lat)

        with c2:
            lon = estado.espelho(
                st.number_input,
                "Longitude",
                f"lon_planejamento_{st.session_state.mapa_planejamento_rev}",
                "lon",
                step=0.0001,
                format="%.6f",
            )
            st.session_state.lon = float(lon)

        with c3:
            altitude_alvo_ft = estado.espelho(
                st.number_input,
                "Altitude do alvo ft MSL",
                f"altitude_planejamento_{st.session_state.mapa_planejamento_rev}",
                "altitude_ft",
                step=50.0,
            )
            st.session_state.altitude_ft = float(altitude_alvo_ft)

        st.session_state.centro_mapa = [st.session_state.lat, st.session_state.lon]

        if st.session_state.declinacao is None:
            declinacao = estado.campo(
                st.number_input,
                "Declinação magnética manual",
                "declinacao_manual",
                0.0,
                step=0.1,
            )
        else:
            declinacao = st.session_state.declinacao

        st.metric("Declinação magnética", f"{declinacao:.2f}°")

        st.markdown("### Selecionar ponto no mapa")

        mapa_planejamento = criar_mapa_base(
            [st.session_state.lat, st.session_state.lon], zoom=13
        )

        folium.Marker(
            location=[st.session_state.lat, st.session_state.lon],
            popup="Alvo",
            tooltip="Alvo",
            icon=folium.Icon(color="red", icon="flag"),
        ).add_to(mapa_planejamento)

        resultado_mapa_planejamento = st_folium(
            mapa_planejamento,
            width=None,
            height=420,
            key=f"mapa_planejamento_{st.session_state.mapa_planejamento_rev}",
            returned_objects=["last_clicked"],
        )

        if resultado_mapa_planejamento and resultado_mapa_planejamento.get("last_clicked"):
            lat_click = float(resultado_mapa_planejamento["last_clicked"]["lat"])
            lon_click = float(resultado_mapa_planejamento["last_clicked"]["lng"])

            novo_clique = [round(lat_click, 7), round(lon_click, 7)]

            if st.session_state.ultimo_clique_planejamento != novo_clique:
                st.session_state.ultimo_clique_planejamento = novo_clique
                st.session_state.lat = lat_click
                st.session_state.lon = lon_click
                st.session_state.centro_mapa = [lat_click, lon_click]
                st.session_state.mapa_planejamento_rev += 1
                st.rerun()

    st.divider()
    st.subheader("2. Parâmetros")

    c4, c5, c6 = st.columns(3)

    with c4:
            altura_comandamento_ft = estado.compartilhado(
                st.number_input,
                "Altura de comandamento ft",
                "altura_comandamento",
                "missao__comandamento",
                12000.0,
                step=500.0,
            )
    st.session_state.altura_comandamento_ft = altura_comandamento_ft

    with c5:
            perda_comandamento_ft = estado.campo(
                st.number_input,
                "Perda no comandamento ft",
                "perda_comandamento",
                1000.0,
                step=100.0,
            )
    st.session_state.perda_comandamento_ft = float(perda_comandamento_ft)

    with c6:
            altura_saida_ft = estado.compartilhado(
                st.number_input,
                "Altura de saída ft",
                "altura_saida",
                "missao__saida",
                float(st.session_state.get("altura_saida_ft", 12000.0)),
                step=500.0,
                help="Opcional. Se for igual ao comandamento, praticamente não haverá faixa de queda livre colorida.",
            )
    st.session_state.altura_saida_ft = float(altura_saida_ft)

    topo_velame_msl = altitude_alvo_ft + max(altura_comandamento_ft - perda_comandamento_ft, 0)
    topo_comandamento_msl = altitude_alvo_ft + altura_comandamento_ft

        
        # =====================================================
        # PAINEL DINÂMICO DO PONTO DE SAÍDA (PS)
        # =====================================================
    
    st.divider()

    st.subheader("3. Windgram / Dados de Vento")

    st.info("💡 Aqui você deve copiar e Colar o Windgrama com as três colunas que aparecem no NOAA, do jeito que elas aparecem! É só copiar e colar aqui!")

    st.link_button(
                "Abrir NOAA READY",
                "https://www.ready.noaa.gov/READYcmet.php"
            )

    st.write("Coordenadas para copiar no NOAA (copie uma por vez):")
    col_copy1, col_copy2 = st.columns(2)
    
    with col_copy1:
        st.caption("Latitude:")
        st.code(f"{st.session_state.lat:.6f}")
        
    with col_copy2:
        st.caption("Longitude:")
        st.code(f"{st.session_state.lon:.6f}")
    with st.expander("Instruções rápidas"):
                st.markdown(
                    """
                    No NOAA READY:

                    1. Insira latitude e longitude.
                    2. Escolha a previsão mais recente.
                    3. Produto: **WINDGRAM**.
                    4. Escolha o horário Zulu do lançamento.
                    5. Duração: **3h**.
                    6. Saída: **Text only**.
                    7. Resolva o CAPTCHA no site.
                    8. Copie a tabela textual e cole abaixo.
                    """
                )

    texto_windgram = estado.campo(
                st.text_area,
                "Cole aqui o Windgram textual",
                "windgram_texto",
                "",
                height=260,
                placeholder="Ex:\nFHR: + 0.\n700.mb 290@030\n750.mb 289@029\n800.mb 286@026",
            )
        # Backup bruto do Windgram para o relatório/AAR
    st.session_state.windgram_texto_bruto = texto_windgram

    if st.button("Carregar Windgram e calcular", type="primary"):
                registros, colunas = processar_windgram(texto_windgram)

                if not registros:
                    st.error("Não consegui ler o Windgram. Cole linhas no formato: 700.mb 290@030")
                else:
                    if not colunas:
                        colunas = list(registros[0]["valores"].keys())

                    coluna = colunas[0]

                    df = montar_dataframe_windgram(
                        registros=registros,
                        coluna=coluna,
                        altitude_alvo_ft=altitude_alvo_ft,
                        altura_comandamento_ft=altura_comandamento_ft,
                        perda_comandamento_ft=perda_comandamento_ft,
                        altura_saida_ft=altura_saida_ft,
                    )

                    resumo_velame = resumo_por_fase(df, "Velame aberto")
                    resumo_queda = resumo_por_fase(df, "Queda livre")

                    st.session_state.df_windgram = df
                    st.session_state.windgram_processado = texto_windgram
                    reset_classification()
                    st.session_state.pop("haho_dog_leg", None)
                    st.session_state.limites_camadas = (
                        altitude_alvo_ft,
                        altura_comandamento_ft,
                        altura_saida_ft,
                        perda_comandamento_ft,
                    )
                    st.session_state.resumo_velame = resumo_velame
                    st.session_state.resumo_queda = resumo_queda
                    st.session_state.declinacao_usada = declinacao

                    if resumo_velame:
                        st.session_state.vento_medio_velame = resumo_velame["vento_medio"]

                        st.session_state.direcao_vento_verdadeira_kmz = float(
                            resumo_velame.get(
                                "direcao_ponderada",
                                resumo_velame.get("direcao_media", 0.0)
                            )
                        )

                        st.session_state.direcao_media_velame = float(
                            resumo_velame.get(
                                "direcao_media_circular",
                                resumo_velame.get("direcao_media", 0.0)
                            )
                        )
                    st.success("Windgram processado com sucesso.")

    with col_dir:
            st.subheader("Resultado")

            if "df_windgram" not in st.session_state:
                st.info("Cole o Windgram e clique em calcular.")
            else:
                df = st.session_state.df_windgram
                resumo_velame = st.session_state.resumo_velame
                resumo_queda = st.session_state.resumo_queda
                declinacao = st.session_state.declinacao_usada

                limites = limites_do_planejamento()
                if limites is not None:
                    render_layer_trace(limites, df)
                    render_classification(study_profile(df, limites), "plan")
                    area_ft = limites.area_ft
                    tabelas = []
                    try:
                        for fase, base_ft, topo_ft in (
                            (CANOPY, area_ft, limites.canopy.y_ft),
                            (FREE_FALL, limites.command.y_ft, limites.launch.y_ft),
                        ):
                            trechos = trechos_da_fase(fase, base_ft, topo_ft)
                            if trechos:
                                tabelas.append(legs_frame(fase, trechos))
                                if len(trechos) > 1:
                                    st.warning(
                                        f"Dog Leg em {fase}: use as médias por trecho abaixo. "
                                        "As médias gerais misturam os trechos."
                                    )
                    except ValueError as exc:
                        st.error(str(exc))
                    if tabelas:
                        st.markdown("#### Médias por trecho")
                        st.dataframe(pd.concat(tabelas), hide_index=True, use_container_width=True)

                if resumo_velame:
                    vento = resumo_velame["vento_medio"]

                    direcao_vento_aritmetica = resumo_velame.get(
                        "direcao_media_aritmetica",
                        resumo_velame.get("direcao_media", 0.0)
                    )

                    direcao_vento_circular = resumo_velame.get(
                        "direcao_media_circular",
                        resumo_velame.get("direcao_media", 0.0)
                    )

                    direcao_ponderada = float(
                        resumo_velame.get(
                            "direcao_ponderada",
                            resumo_velame.get("direcao_media", 0.0)
                        )
                    )

                    # Base verdadeira/geográfica para os cálculos: Direção Ponderada
                    azimute_referencia_verdadeiro = direcao_ponderada

                    azimute_referencia_magnetico = verdadeiro_para_magnetico(
                        azimute_referencia_verdadeiro,
                        declinacao
                    )

                    # --- ALERTA DE VENTO FORTE (> 18 kt) ---
                    camadas_fortes = df[(df["Fase"] == "Velame aberto") & (df["Velocidade kt"] > 18)]
                    if not camadas_fortes.empty:
                        vento_max = camadas_fortes["Velocidade kt"].max()
                        st.error(f"⚠️ **ATENÇÃO OPERACIONAL:** Vento forte detectado na camada de velame aberto (Pico de {vento_max:.0f} kt). Avalie as margens de segurança para o salto!")
                    # ---------------------------------------

                    r1, r2 = st.columns(2)

                    with r1:
                        st.metric(
                            "Média dos Ventos de Camada",
                            f"{vento:.1f} kt",
                            help="Média aritmética das velocidades dos ventos."
                        )

                        st.metric(
                            "Direção Ponderada dos Ventos",
                            f"{direcao_ponderada:.0f}°",
                            help="Média vetorial ponderada pela força do vento (Referência Principal)."
                        )

                    with r2:
                        st.metric(
                            "Entrada de Nariz (Ref: Média PONDERADA)",
                            f"{azimute_referencia_magnetico:.0f}°"
                        )

                        st.metric(
                            "Entrada de Cauda (Ref: Média PONDERADA)",
                            f"{contra_azimute(azimute_referencia_magnetico):.0f}°"
                        )
                        
                    st.write(
                            f"Referência verdadeira — Média Circular (Sem peso): "
                            f"**{direcao_vento_circular:.0f}°**"
                    )
                    st.write(f"Declinação aplicada: **{declinacao:.2f}°**")
                    st.write(f"Direção média aritmética dos ventos: **{direcao_vento_aritmetica:.0f}°**")
                    st.write(f"Camadas de velame usadas: **{resumo_velame['qtd']}**")

                else:
                    st.warning("Nenhuma camada de velame aberto foi encontrada.")

                if resumo_queda:
                    with st.expander("Resumo queda livre"):
                        st.write(f"Vento médio: **{resumo_queda['vento_medio']:.1f} kt**")
                        st.write(f"Direção média: **{resumo_queda['direcao_media']:.0f}°**")
                        st.write(f"Camadas usadas: **{resumo_queda['qtd']}**")

                with st.expander("Ver tabela colorida"):
                    st.dataframe(
                        df.style.apply(estilo_fases, axis=1),
                        use_container_width=True,
                        height=500
                    )


# =====================================================
# ABA CÁLCULO DA DISTÂNCIA PARA VELAME ABERTO
# =====================================================

if aba_ativa == "Cálculo da Distância para Velame Aberto":
    st.subheader("Cálculo da Distância para Velame Aberto")

    st.info(
        "Objetivo: calcular D pela fórmula: "
        "D = (A - FS) × (Constante Horizontal + Vento Médio) / K"
    )

    perfis = carregar_perfis_velame()

    nomes_perfis = [p["nome"] for p in perfis]

    perfil_escolhido_nome = estado.campo(
        st.selectbox,
        "Selecionar perfil salvo",
        "velame__perfil",
        nomes_perfis[0],
        opcoes=nomes_perfis,
    )

    perfil_escolhido = next(
        p for p in perfis if p["nome"] == perfil_escolhido_nome
    )

    st.divider()

    vento_default = float(st.session_state.vento_medio_velame)

    if vento_default <= 0:
        st.warning(
            "Ainda não há vento médio vindo da aba Planejamento / Windgram. "
            "Cole e processe o Windgram na aba anterior para preencher automaticamente."
        )

    c1, c2 = st.columns(2)

    with c1:
        altura_comandamento_kft_auto = float(
        st.session_state.get("altura_comandamento_ft", 12000.0)
    ) / 1000.0

        A_kft = estado.campo(
            st.number_input,
            "A — Altura de comandamento do paraquedas (kft)",
            "velame__a",
            altura_comandamento_kft_auto,
            depende_de=estado.preenchido("missao__comandamento"),
            step=0.1,
            help="Valor preenchido automaticamente a partir da Altura de comandamento informada na aba Planejamento.",
        )
        FS_kft = estado.campo(
            st.number_input,
            "FS — Fator de Segurança (kft)",
            "velame__fs",
            float(perfil_escolhido.get("fs_kft", 2.0)),
            depende_de=perfil_escolhido_nome,
            step=0.1,
            help="Exemplo: 2.0 significa 2.000 ft.",
        )

        st.warning(
            "Alerta FS: o mínimo do manual é 2 kft — "
            "1 kft para abertura do paraquedas e 1 kft para o Líder chegar com 1000 ft sobre o alvo."
        )

    with c2:
        CteHz = estado.campo(
            st.number_input,
            "Constante Horizontal (kt)",
            "velame__ctehz",
            float(perfil_escolhido.get("constante_horizontal_kt", 23.3)),
            depende_de=perfil_escolhido_nome,
            step=0.1,
        )

        V = estado.campo(
            st.number_input,
            "Velocidade média dos ventos de camada (kt)",
            "velame__v",
            vento_default,
            depende_de=vento_default,
            step=0.1,
            help="Este valor vem automaticamente da aba Planejamento / Windgram.",
        )

        K = estado.campo(
            st.number_input,
            "K — Constante vertical (kft/h)",
            "velame__k",
            float(perfil_escolhido.get("k_kft_h", 40.6)),
            depende_de=perfil_escolhido_nome,
            step=0.1,
        )

    st.divider()

    trechos_haho = []
    limites = limites_do_planejamento()
    if limites is not None and "df_windgram" in st.session_state:
        try:
            trechos_haho = trechos_da_fase(CANOPY, limites.area_ft, limites.area_ft + A_kft * 1000)
        except ValueError as exc:
            st.error(str(exc))
    fs_trechos = []
    if len(trechos_haho) > 1:
        st.warning(
            "Dog Leg no velame aberto: D é calculado por trecho e somado vetorialmente. "
            "O vento médio e o FS únicos acima não são usados."
        )
        st.dataframe(legs_frame(CANOPY, trechos_haho), hide_index=True, use_container_width=True)
        colunas_fs = st.columns(len(trechos_haho))
        for indice, coluna_fs in enumerate(colunas_fs):
            padrao = _fs_padrao_do_trecho(indice, len(trechos_haho), FS_kft)
            fs_trechos.append(estado.campo(
                coluna_fs.number_input,
                f"FS do trecho {indice + 1} (kft)",
                f"haho_fs_trecho_{indice}",
                padrao,
                depende_de=(len(trechos_haho), padrao),
                min_value=0.0,
                step=0.5,
                help="Manual do MSL, exemplo 02: 1 kft no trecho de cima (abertura) e o restante no de baixo.",
            ))

    entrada_d = entrada_do_d()
    calculou_agora = False

    if st.button("Calcular D", type="primary"):
        try:
            fs_total = sum(fs_trechos) if fs_trechos else FS_kft
            if fs_total < 2.0:
                st.error("FS abaixo de 2 kft. Ajuste o fator de segurança antes de calcular.")
            else:
                deslocamentos, azimute_resultante = [], None
                if fs_trechos:
                    deslocamentos = [
                        (calcular_d(trecho.a_kft, fs, CteHz, trecho.speed_kt, K), trecho.direction)
                        for trecho, fs in zip(trechos_haho, fs_trechos)
                    ]
                    D, azimute_resultante = vector_sum(deslocamentos)
                    st.session_state.haho_dog_leg = {
                        "azimute": azimute_resultante,
                        "trechos": deslocamentos,
                    }
                else:
                    st.session_state.pop("haho_dog_leg", None)
                    D = calcular_d(A_kft, FS_kft, CteHz, V, K)

                st.session_state.distancia_velame_aberto_nm = D
                st.session_state.fs_velame_aberto_kft = FS_kft
                st.session_state.ctehz_velame_aberto_kt = CteHz
                st.session_state.k_velame_aberto_kft_h = K
                st.session_state.resultado_velame = {
                    "d_nm": D,
                    "trechos": deslocamentos,
                    "azimute": azimute_resultante,
                    "entrada": entrada_d,
                    "a_kft": A_kft, "fs_kft": FS_kft, "ctehz": CteHz, "v_kt": V, "k": K,
                    "fs_trechos": list(fs_trechos),
                }

                # --- NOVO: SALVAR O PONTO D NA MEMÓRIA IMEDIATAMENTE ---
                haho = st.session_state.get("haho_dog_leg")
                azimute_vento = float(
                    haho["azimute"] if haho
                    else st.session_state.get("direcao_vento_verdadeira_kmz", 0.0)
                )
                dist_km = nm_para_km(D)
                lat_d, lon_d = calcular_coordenada_destino(st.session_state.lat, st.session_state.lon, dist_km, azimute_vento)

                st.session_state.ps_lat = lat_d
                st.session_state.ps_lon = lon_d
                st.session_state.ps_origem = "Ponto Limite D (Velame Aberto)"
                # ---------------------------------------------------------
                calculou_agora = True

        except Exception as e:
            st.error(str(e))

    # O resultado do ultimo calculo continua na tela depois de trocar de aba.
    resultado_d = st.session_state.get("resultado_velame")
    if resultado_d:
        if resultado_d["entrada"] != entrada_d:
            st.warning(
                "Resultado desatualizado: os dados mudaram depois do cálculo. "
                "Clique em Calcular D novamente (o D abaixo e o PS ainda são os anteriores)."
            )
        for indice, (distancia, azimute) in enumerate(resultado_d["trechos"]):
            st.write(f"Trecho {indice + 1}: **{distancia:.3f} NM** a **{azimute:03.0f}°**")
        if resultado_d["trechos"]:
            st.write(
                f"Resultante: **{resultado_d['d_nm']:.3f} NM** a "
                f"**{resultado_d['azimute']:03.0f}°** (verdadeiro)"
            )
        D = resultado_d["d_nm"]
        r1, r2, r3 = st.columns(3)

        with r1:
            st.metric("D em NM", f"{D:.3f} NM")

        with r2:
            st.metric("D em km", f"{nm_para_km(D):.3f} km")

        with r3:
            st.metric("D em metros", f"{D * 1852:.0f} m")

        if calculou_agora:
            st.success("Distância para velame aberto calculada com sucesso.")

    st.divider()
    st.markdown("#### 📍 Consulta do PS e Aeródromo")

    # -----------------------------
    # PS
    # -----------------------------

    ps_disponivel = "ps_lat" in st.session_state and "ps_lon" in st.session_state

    if not ps_disponivel:
        st.warning(
            "Coordenada do PS ainda não registrada. "
            "Gere o KMZ ou registre o PS antes de consultar altitude e DAA/QFE do PS."
        )
    else:
        lat_padrao_consulta = float(st.session_state.ps_lat)
        lon_padrao_consulta = float(st.session_state.ps_lon)

        st.markdown("##### Ponto de Saída")

        c_ps_lat, c_ps_lon = st.columns(2)

        with c_ps_lat:
            lat_consulta = estado.campo(
                st.number_input,
                "Latitude do PS",
                "ps__lat",
                lat_padrao_consulta,
                depende_de=round(lat_padrao_consulta, 6),
                step=0.0001,
                format="%.6f",
            )

        with c_ps_lon:
            lon_consulta = estado.campo(
                st.number_input,
                "Longitude do PS",
                "ps__lon",
                lon_padrao_consulta,
                depende_de=round(lon_padrao_consulta, 6),
                step=0.0001,
                format="%.6f",
            )

        st.success("Coordenada do PS carregada automaticamente.")
        st.caption(
            f"PS: {lat_consulta:.6f}, {lon_consulta:.6f} | "
            f"Origem: {st.session_state.get('ps_origem', 'não informada')}"
        )

       # -----------------------------
    # AERÓDROMO
    # -----------------------------

    st.markdown("##### Aeródromo de partida")

    # --- AERÓDROMOS PRÉ-CADASTRADOS (VELAME ABERTO) ---
    aeros_cadastrados_va = {
        "Personalizado / Outro": None,
        "Aeródromo de Goiânia": {"lat": -16.630929, "lon": -49.217527},
        "Skydive Cerrado": {"lat": -16.362042, "lon": -48.928371}
    }
    
    aero_selecionado_va = estado.campo(
        st.selectbox,
        "Aeródromos Conhecidos",
        "sel_aero_conhecido_va",
        "Personalizado / Outro",
        opcoes=list(aeros_cadastrados_va.keys()),
        help="Selecione um aeródromo salvo para preencher as coordenadas e o mapa automaticamente.",
    )
    
    if aero_selecionado_va != "Personalizado / Outro" and st.session_state.get("ultimo_aero_selecionado_va") != aero_selecionado_va:
        st.session_state.lat_aerodromo_partida = aeros_cadastrados_va[aero_selecionado_va]["lat"]
        st.session_state.lon_aerodromo_partida = aeros_cadastrados_va[aero_selecionado_va]["lon"]
        st.session_state.mapa_aerodromo_rev += 1
        st.session_state.ultimo_aero_selecionado_va = aero_selecionado_va
        st.rerun()
    elif aero_selecionado_va == "Personalizado / Outro":
        st.session_state.ultimo_aero_selecionado_va = "Personalizado / Outro"
    # --------------------------------------------------

    # Sem st.form: o texto digitado precisa ficar salvo mesmo sem clicar em buscar.
    with st.container(border=True):
        busca_aerodromo = estado.campo(
            st.text_input,
            "Buscar aeródromo/localidade de partida",
            "velame__busca_aerodromo",
            "",
            placeholder="Ex: Campo Grande MS, Anápolis, Goiânia, Base Aérea...",
        )

        buscar_aerodromo = st.button("🔎 Buscar local do aeródromo", key="velame__buscar_aerodromo")

    if buscar_aerodromo:
        if busca_aerodromo.strip():
            resultado_aero = buscar_localidade(busca_aerodromo)

            if resultado_aero:
                st.session_state.lat_aerodromo_partida = float(resultado_aero["lat"])
                st.session_state.lon_aerodromo_partida = float(resultado_aero["lon"])
                st.session_state.mapa_aerodromo_rev += 1

                st.success(
                    f"{resultado_aero['nome']} | Fonte: {resultado_aero.get('fonte', 'Busca online')}"
                )

                st.rerun()

            else:
                st.error(
                    "Aeródromo/localidade não encontrado. Tente escrever com o estado, exemplo: Campo Grande MS."
                )

    c_aero_lat, c_aero_lon = st.columns(2)

    with c_aero_lat:
        lat_aerodromo = estado.espelho(
            st.number_input,
            "Latitude do aeródromo de partida",
            f"lat_aerodromo_partida_input_{st.session_state.mapa_aerodromo_rev}",
            "lat_aerodromo_partida",
            step=0.0001,
            format="%.6f",
        )

    with c_aero_lon:
        lon_aerodromo = estado.espelho(
            st.number_input,
            "Longitude do aeródromo de partida",
            f"lon_aerodromo_partida_input_{st.session_state.mapa_aerodromo_rev}",
            "lon_aerodromo_partida",
            step=0.0001,
            format="%.6f",
        )

    st.session_state.lat_aerodromo_partida = float(lat_aerodromo)
    st.session_state.lon_aerodromo_partida = float(lon_aerodromo)

    st.markdown("###### Selecionar aeródromo no mapa")

    mapa_aerodromo = criar_mapa_base(
        [
            st.session_state.lat_aerodromo_partida,
            st.session_state.lon_aerodromo_partida
        ],
        zoom=12
    )

    folium.Marker(
        location=[
            st.session_state.lat_aerodromo_partida,
            st.session_state.lon_aerodromo_partida
        ],
        popup="Aeródromo de partida",
        tooltip="Aeródromo de partida",
        icon=folium.Icon(color="blue", icon="flag"),
    ).add_to(mapa_aerodromo)

    resultado_mapa_aerodromo = st_folium(
        mapa_aerodromo,
        width=None,
        height=360,
        key=f"mapa_aerodromo_{st.session_state.mapa_aerodromo_rev}",
        returned_objects=["last_clicked"],
    )

    if resultado_mapa_aerodromo and resultado_mapa_aerodromo.get("last_clicked"):
        lat_click_aero = float(resultado_mapa_aerodromo["last_clicked"]["lat"])
        lon_click_aero = float(resultado_mapa_aerodromo["last_clicked"]["lng"])

        novo_clique_aero = [
            round(lat_click_aero, 7),
            round(lon_click_aero, 7)
        ]

        if st.session_state.ultimo_clique_aerodromo != novo_clique_aero:
            st.session_state.ultimo_clique_aerodromo = novo_clique_aero
            st.session_state.lat_aerodromo_partida = lat_click_aero
            st.session_state.lon_aerodromo_partida = lon_click_aero
            st.session_state.mapa_aerodromo_rev += 1
            st.rerun()

    st.caption(
        f"Aeródromo selecionado: "
        f"{st.session_state.lat_aerodromo_partida:.6f}, "
        f"{st.session_state.lon_aerodromo_partida:.6f}"
    )
# -----------------------------
    # BOTÕES BLINDADOS
    # -----------------------------

    b1, b2 = st.columns(2)

    with b1:
        consultar_ps = st.button(
            "🌎 Consultar altitude e DAA/QFE do PS",
            key="btn_consultar_ambiente_ps"
        )

    with b2:
        calcular_altimetria = st.button(
            "🧮 Calcular Diferença Altimétrica",
            key="btn_calcular_diferenca_altimetrica"
        )

    if consultar_ps:
        if not ps_disponivel:
            st.error("⚠️ PS não registrado. Clique no botão 'Calcular D' logo acima para traçar o PS.")
        else:
            with st.spinner("📍 Extraindo dados meteorológicos do satélite..."):
                altitude_ps_ft, qfe_ps_hpa = consultar_terreno_e_pressao(lat_consulta, lon_consulta)
                
                # Força a gravação na memória. Se o satélite falhar, grava None e a gente descobre na hora.
                st.session_state.altitude_consulta_ft = altitude_ps_ft
                st.session_state.qfe_consulta_hpa = qfe_ps_hpa
                
                if altitude_ps_ft is None and qfe_ps_hpa is None:
                    st.error("❌ Falha total na consulta: não foi possível obter altitude nem DAA/QFE.")

                elif altitude_ps_ft is not None and qfe_ps_hpa is None:
                    st.warning(
                        "⚠️ Altitude atualizada, mas o DAA/QFE não foi retornado nem pelo Plano A, nem pelo Plano B. "
                        "Veja o debug abaixo."
                    )

                    if st.session_state.get("qfe_erro_debug"):
                        with st.expander("🔎 Debug do DAA/QFE"):
                            st.code(st.session_state.qfe_erro_debug)

                elif altitude_ps_ft is None and qfe_ps_hpa is not None:
                    st.warning(
                        "⚠️ DAA/QFE atualizado, mas a altitude do terreno não foi retornada."
                    )

                else:
                    fonte_qfe = st.session_state.get("qfe_fonte", "")

                    if "Estimado" in fonte_qfe:
                        st.warning(
                            f"⚠️ Altitude atualizada e DAA/QFE estimado. Fonte: {fonte_qfe}. "
                        )
                    else:
                        st.success(f"✅ Altitude e DAA/QFE atualizados na tela! Fonte: {fonte_qfe}")

    if calcular_altimetria:
        with st.spinner("📍 Calculando diferença altimétrica do aeródromo..."):
            altitude_aerodromo_ft, _ = consultar_terreno_e_pressao(lat_aerodromo, lon_aerodromo)
            altitude_alvo_ft_ref = float(st.session_state.get("altitude_ft", 0.0))

            st.session_state.altitude_aerodromo_partida_ft = altitude_aerodromo_ft

            if altitude_aerodromo_ft is not None:
                st.session_state.altimetro_aerodromo_alvo_ft = (altitude_aerodromo_ft - altitude_alvo_ft_ref)
                st.success("✅ Diferença altimétrica calculada!")
            else:
                st.session_state.altimetro_aerodromo_alvo_ft = None
                st.error("❌ Falha ao buscar altitude do aeródromo. Tente novamente.")

    # -----------------------------
    # RESULTADOS
    # -----------------------------

    r1, r2 = st.columns(2)

    with r1:
        altitude_consulta_ft = st.session_state.get("altitude_consulta_ft")

        if altitude_consulta_ft is not None:
            st.metric(
                "Altitude do terreno no PS",
                f"{altitude_consulta_ft:,.0f} ft".replace(",", "X").replace(".", ",").replace("X", ".")
            )
        else:
            st.metric("Altitude do terreno no PS", "—")

    with r2:
        qfe_consulta_hpa = st.session_state.get("qfe_consulta_hpa")

        if qfe_consulta_hpa is not None:
            st.metric("DAA / QFE no PS", f"{qfe_consulta_hpa:.1f} hPa")
        else:
            st.metric("DAA / QFE no PS", "—")

    r3, r4 = st.columns(2)

    with r3:
        altitude_aerodromo_ft = st.session_state.get("altitude_aerodromo_partida_ft")

        if altitude_aerodromo_ft is not None:
            st.metric(
                "Altitude do aeródromo de partida",
                f"{altitude_aerodromo_ft:,.0f} ft".replace(",", "X").replace(".", ",").replace("X", ".")
            )
        else:
            st.metric("Altitude do aeródromo de partida", "—")

    with r4:
        altimetro_ft = st.session_state.get("altimetro_aerodromo_alvo_ft")

        if altimetro_ft is not None:
            st.metric(
                "Diferença Altimétrica",
                f"{altimetro_ft:,.0f} ft".replace(",", "X").replace(".", ",").replace("X", ".")
            )
            st.caption("Altitude do aeródromo de partida - altitude do alvo")
        else:
            st.metric("Diferença Altimétrica", "—")

    st.caption("Fonte de consulta: Open-Meteo Elevation API e Open-Meteo Forecast Surface Pressure.")
    if st.session_state.get("qfe_erro_debug"):
        with st.expander("🔎 Debug da consulta DAA/QFE"):
            st.code(st.session_state.qfe_erro_debug)    
    with st.expander("Salvar novo perfil"):
        with st.container(border=True):
            novo_nome = estado.campo(
                st.text_input,
                "Nome do perfil",
                "velame__novo_nome",
                "",
                placeholder="Ex: MMS 350, Phantom 360, Perfil teste...",
            )

            novo_ctehz = estado.campo(
                st.number_input,
                "Constante Horizontal do perfil (kt)",
                "novo_perfil_ctehz",
                23.3,
                step=0.1,
            )

            novo_k = estado.campo(
                st.number_input, "K do perfil (kft/h)", "novo_perfil_k", 40.6, step=0.1
            )

            novo_fs = estado.campo(
                st.number_input, "FS padrão do perfil (kft)", "novo_perfil_fs", 2.0, step=0.1
            )

            if st.button("Salvar perfil", key="velame__salvar_perfil"):
                if not novo_nome.strip():
                    st.error("Informe um nome para o perfil.")
                else:
                    perfis.append(
                        {
                            "nome": novo_nome.strip(),
                            "constante_horizontal_kt": float(novo_ctehz),
                            "k_kft_h": float(novo_k),
                            "fs_kft": float(novo_fs),
                        }
                    )

                    salvar_perfis_velame(perfis)

                    for chave in ("velame__novo_nome", "novo_perfil_ctehz",
                                  "novo_perfil_k", "novo_perfil_fs"):
                        estado.esquecer(chave)
                    st.success("Perfil salvo com sucesso.")
                    st.rerun()

    with st.expander("Excluir perfil salvo"):
        if len(perfis) <= 1:
            st.info("Há apenas o perfil padrão. Crie outro perfil antes de excluir.")
        else:
            perfil_excluir = estado.campo(
                st.selectbox,
                "Escolha o perfil para excluir",
                "perfil_excluir",
                nomes_perfis[0],
                opcoes=nomes_perfis,
            )

            if st.button("Excluir perfil"):
                perfis = [p for p in perfis if p["nome"] != perfil_excluir]
                salvar_perfis_velame(perfis)
                st.success("Perfil excluído.")
                st.rerun()

# =====================================================
# ABA CALCULADORA DOS PONTOS DE CONTROLE
# =====================================================

# =====================================================
# ABA CALCULADORA DOS PONTOS DE CONTROLE
# =====================================================

if aba_ativa == "Calculadora dos Pontos de Controle":
    st.subheader("Calculadora dos Pontos de Controle")

    st.info(
        "Objetivo: calcular rapidamente quantas camadas mais baixas do Windgram "
        "devem ser consideradas para um ponto escolhido no terreno, com base na "
        "distância desse ponto até o alvo."
    )

    # -----------------------------
    # 1. Dados automáticos
    # -----------------------------

    st.markdown("### 1. Dados automáticos")

    D_total_nm = float(st.session_state.get("distancia_velame_aberto_nm", 0.0))
    D_total_km = nm_para_km(D_total_nm)

    if "resumo_velame" in st.session_state and st.session_state.resumo_velame:
        camadas_totais = int(st.session_state.resumo_velame["qtd"])
    else:
        camadas_totais = 0

    c_auto1, c_auto2 = st.columns(2)

    with c_auto1:
        st.metric(
            "D total",
            f"{D_total_km:.3f} km",
            help="Distância total calculada na aba de Distância para Velame Aberto."
        )
        st.caption(f"Equivalente a {D_total_nm:.3f} NM")

    with c_auto2:
        st.metric(
            "Camadas totais",
            f"{camadas_totais}",
            help="Número de camadas consideradas a partir do Windgram processado."
        )

    if D_total_nm <= 0:
        st.warning(
            "Ainda não existe D calculado. Vá na aba 'Cálculo da Distância para Velame Aberto' "
            "e calcule a distância primeiro."
        )

    if camadas_totais <= 0:
        st.warning(
            "Ainda não existem camadas vindas do Windgram. Vá na aba 'Planejamento / Windgram', "
            "cole o Windgram e processe os dados."
        )

    st.divider()

    # -----------------------------
    # 2. Entrada do usuário
    # -----------------------------

    st.markdown("### 2. Distância do ponto de controle")

    distancia_pc_km = estado.campo(
        st.number_input,
        "Distância do ponto de controle até o alvo (km)",
        "controle__distancia",
        0.0,
        step=0.1,
        min_value=0.0,
        help="Informe a distância em linha reta do ponto escolhido no terreno até o alvo.",
    )

    distancia_pc_nm = km_para_nm(distancia_pc_km)

    st.caption(f"Conversão automática: {distancia_pc_km:.3f} km = {distancia_pc_nm:.3f} NM")
    FS_kft = float(st.session_state.get("fs_velame_aberto_kft", 2.0))
    CteHz = float(st.session_state.get("ctehz_velame_aberto_kt", 23.3))
    K = float(st.session_state.get("k_velame_aberto_kft_h", 40.6))

    st.divider()

    # -----------------------------
    # 3. Resultado direto
    # -----------------------------

    # -----------------------------
    # 3. Resultado direto
    # -----------------------------

    if st.button("Calcular ponto de controle", type="primary"):
        if D_total_nm <= 0:
            st.error("Calcule primeiro o D na aba de Distância para Velame Aberto.")
        elif camadas_totais <= 0:
            st.error("Processe primeiro o Windgram na aba Planejamento / Windgram.")
        elif distancia_pc_km <= 0:
            st.error("Informe a distância do ponto de controle ao alvo.")
        elif distancia_pc_nm > D_total_nm:
            st.error("A distância do ponto não pode ser maior que o D total.")
        elif "df_windgram" not in st.session_state:
            st.error("Tabela Windgram não encontrada. Processe o Windgram novamente.")
        else:
            camadas_exatas = (distancia_pc_nm * camadas_totais) / D_total_nm
            camadas_consideradas = round(camadas_exatas)
            
            if camadas_consideradas < 1:
                camadas_consideradas = 1
            if camadas_consideradas > camadas_totais:
                camadas_consideradas = camadas_totais

            resumo_pc, df_camadas_pc = calcular_media_camadas_mais_baixas(
                st.session_state.df_windgram,
                camadas_consideradas,
                camadas_com_erro_de_previsao(),
            )

            # Salva o cálculo na memória para não sumir ao clicar em outros botões
            st.session_state.calculo_pc_atual = {
                "camadas_consideradas": camadas_consideradas,
                "resumo_pc": resumo_pc,
                "df_camadas_pc": df_camadas_pc,
                "distancia_pc_nm": distancia_pc_nm,
                "distancia_pc_km": distancia_pc_km
            }

    # ==========================================
    # EXIBIÇÃO E ADIÇÃO NO BANCO DE DADOS
    # ==========================================
    
    # Só exibe os dados se o cálculo já foi feito e está na memória
    if "calculo_pc_atual" in st.session_state:
        dados_pc = st.session_state.calculo_pc_atual
        resumo_pc = dados_pc["resumo_pc"]
        
        r1, r2 = st.columns(2)
        with r1:
            st.metric("Camadas consideradas", f"{dados_pc['camadas_consideradas']}")
        with r2:
            st.metric("Média dos ventos nessas camadas", f"{resumo_pc['vento_medio']:.1f} kt")

        st.divider()

        st.markdown("### Dados para consulta")
        d1, d2, d3 = st.columns(3)
        with d1:
            st.metric("D usado", f"{dados_pc['distancia_pc_nm']:.3f} NM")
            st.caption(f"{dados_pc['distancia_pc_km']:.3f} km")
        with d2:
            st.metric("V usado", f"{resumo_pc['vento_medio']:.1f} kt")
        with d3:
            st.metric("Direção ponderada", f"{resumo_pc['direcao_ponderada']:.0f}°")

        d4, d5, d6 = st.columns(3)
        with d4:
            st.metric("FS", f"{FS_kft:.1f} kft")
        with d5:
            st.metric("CteHz", f"{CteHz:.1f} kt")
        with d6:
            st.metric("K", f"{K:.1f} kft/h")

        st.divider()
        
        st.markdown("### Cálculo da Altura P Ctle")
        v_usado = resumo_pc['vento_medio']
        vel_efetiva = CteHz + v_usado

        if vel_efetiva > 0:
            # O cálculo original te dá o valor em kft
            w_calculado_kft = ((dados_pc['distancia_pc_nm'] * K) / vel_efetiva) + FS_kft
            
            # Multiplicamos por 1000 para converter para ft
            w_calculado_ft = w_calculado_kft * 1000
            
            # Formatação para o padrão brasileiro (trocando vírgula por ponto e vice-versa)
            w_ft_formatado = f"{w_calculado_ft:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
            
            st.metric(
                label="Altura P Ctle calculada",
                value=f"{w_ft_formatado} ft",
                help="Calculado a partir do D usado e média de ventos das camadas inferiores."
            )
            
            observacao_pc = estado.campo(
                st.text_input,
                "Observação / Referência Visual",
                "observacao_manual_pc",
                "",
                placeholder="Ex: Curva de rio, estrada de terra...",
            )
            
            # Botão para salvar no banco
            if st.button("➕ Adicionar P Ctle", type="secondary"):
                novo_ponto = {
                    "ID": len(st.session_state.pontos_controle) + 1,
                    "Dist (km)": round(dados_pc['distancia_pc_km'], 3),
                    "Alt P Ctle (ft)": round(w_calculado_ft, 2), # <--- Agora salva em ft na tabela!
                    "Vento Médio (kt)": round(v_usado, 1),
                    "Camadas": dados_pc['camadas_consideradas'],
                    "Observação": observacao_pc
                }
                st.session_state.pontos_controle.append(novo_ponto)
                st.success(f"Ponto {novo_ponto['ID']} salvo com sucesso!")
                st.rerun() # Atualiza a tela instantaneamente para mostrar na tabela
                
        else:
            st.error("A velocidade efetiva (CteHz + V usado) é menor ou igual a zero.")
    # -----------------------------
    # TABELA DE REGISTROS (BANCO)
    # -----------------------------
    st.divider()
    st.markdown("### 🗂️ Pontos de Controle Registrados")

    if not st.session_state.pontos_controle:
        st.info("Nenhum ponto de controle adicionado ainda para este salto.")
    else:
        # Transforma a lista em DataFrame para ficar bonito no app
        df_banco = pd.DataFrame(st.session_state.pontos_controle)
        st.dataframe(df_banco, use_container_width=True, hide_index=True)
        
        # Opção para excluir dados se errar
        if st.button("🗑️ Limpar Todos os Pontos"):
            st.session_state.pontos_controle = []
            st.rerun()
    # -----------------------------
    # EXPORTAÇÃO KMZ (GERAL / VELAME ABERTO)
    # -----------------------------
    st.divider()
    st.markdown("### 🌍 Exportar Planejamento (Google Earth)")

    if st.session_state.get("df_windgram") is not None and st.session_state.get("distancia_velame_aberto_nm", 0) > 0:
        
        tipo_lancamento = estado.campo(
            st.radio,
            "Selecione o Tipo de Lançamento (Para Navegação):",
            "tipo_lanc_geral",
            "Lançamento de Nariz",
            opcoes=["Lançamento de Nariz", "Lançamento de Cauda"],
            horizontal=True,
        )
        
# Parâmetros de Lançamento integrados (Aeronave, Inércia e Dispersão)
        st.markdown("#### Parâmetros da Aeronave e Dispersão")
        c_anv1, c_anv2 = st.columns(2)
        with c_anv1:
            aeronave_kmz = estado.campo(
                st.selectbox,
                "Aeronave",
                "sel_aero_kmz",
                AERONAVES_FOLDER[0],
                opcoes=AERONAVES_FOLDER,
            )
        with c_anv2:
            if aeronave_kmz == "C-105 Amazonas / KC-390":
                velocidade_anv_kmz = 70.0
                offset_inercia_kmz = 300.0
                st.number_input("Velocidade (m/s)", value=70.0, disabled=True, key="num_aero_kmz1")
            elif aeronave_kmz == "C-95 Bandeirante":
                velocidade_anv_kmz = 60.0
                offset_inercia_kmz = 150.0
                st.number_input("Velocidade (m/s)", value=60.0, disabled=True, key="num_aero_kmz2")
            elif aeronave_kmz == "C-98 Caravan":
                velocidade_anv_kmz = 45.0
                offset_inercia_kmz = 150.0
                st.number_input("Velocidade (m/s)", value=45.0, disabled=True, key="num_aero_kmz3")
            else:
                velocidade_anv_kmz = estado.campo(
                    st.number_input, "Velocidade (m/s)", "num_aero_kmz4", 70.0, step=1.0
                )
                offset_inercia_kmz = 300.0

        c_disp1, c_disp2 = st.columns(2)
        with c_disp1:
            num_blocos_kmz = estado.campo(
                st.number_input, "Número de Blocos", "nb_kmz_geral", 1, min_value=1, step=1
            )
        with c_disp2:
            int_blocos_kmz = estado.campo(
                st.number_input, "Intervalo (s)", "ib_kmz_geral", 1.0, min_value=0.0, step=0.5
            )

        dispersao_kmz_m = num_blocos_kmz * int_blocos_kmz * velocidade_anv_kmz
        deslocamento_total_m = offset_inercia_kmz + dispersao_kmz_m

        if tipo_lancamento == "Lançamento de Nariz":
            st.info(f"📍 O PS será recuado **{deslocamento_total_m:.0f} metros** a partir do Ponto D (Inércia: {offset_inercia_kmz}m + Dispersão: {dispersao_kmz_m:.0f}m).")
        elif tipo_lancamento == "Lançamento de Cauda":
            st.info("📍 O PS será **cravado no limite da Distância D**. (Arrasto e dispersão são desconsiderados no salto de cauda para Velame Aberto).")
        if st.button("Gerar Arquivo KMZ", type="primary", key="btn_kmz_geral"):
            registrar_log_missao("Gerou KMZ Velame Aberto") # <--- RASTREADOR
            import math
            
                        # Dados base
            lat_alvo = st.session_state.lat
            lon_alvo = st.session_state.lon
            dist_total_km = nm_para_km(st.session_state.distancia_velame_aberto_nm)

            # Direção verdadeira/geográfica para Google Earth / KMZ
            # Não aplica declinação magnética.
            azimute_vento = float(
            st.session_state.get(
        "direcao_vento_verdadeira_kmz",
        st.session_state.resumo_velame.get(
            "direcao_ponderada",
            st.session_state.resumo_velame.get("direcao_ponderada", 0.0)
        )
    )
)

            haho = st.session_state.get("haho_dog_leg")
            if haho:
                azimute_vento = float(haho["azimute"])

            # Ponto final da reta vermelha (PS)
            lat_fim, lon_fim = calcular_coordenada_destino(
                lat_alvo, lon_alvo, dist_total_km, azimute_vento
            )

            # Dog Leg calculado na aba da distância D (trechos de baixo para cima)
            dog_leg = None
            dog_leg_geo = None
            if haho and len(haho["trechos"]) == 2:
                inferior, superior = haho["trechos"]
                dog_leg = {"dir_inferior": inferior[1], "dir_superior": superior[1]}
                dog_leg_geo = resolver_geometria_dog_leg(
                    lat_alvo=lat_alvo,
                    lon_alvo=lon_alvo,
                    dist_total_km=dist_total_km,
                    azimute_vermelho=azimute_vento,
                    azimute_inferior=inferior[1],
                    azimute_superior=superior[1],
                    qtd_inferior=inferior[0],
                    qtd_superior=superior[0],
                )
            elif haho:
                st.info("Dog Leg com mais de 2 trechos: o KMZ mostra apenas a reta resultante.")
           # Ponto final da reta vermelha (Distância D original)
            lat_d, lon_d = calcular_coordenada_destino(lat_alvo, lon_alvo, dist_total_km, azimute_vento)
            
            # =====================================================
            # CÁLCULO DA DIREÇÃO DE POUSO (2 CAMADAS MAIS BAIXAS)
            # =====================================================
            linha_pouso_kml = ""
            df_velame = st.session_state.get("df_windgram")
            if df_velame is not None and not df_velame.empty:
                base_velame = df_velame[df_velame["Fase"] == "Velame aberto"].copy()
                if not base_velame.empty:
                    # Ordena do mais baixo para o mais alto e pega os 2 primeiros
                    df_baixas = base_velame.sort_values("Altitude NOAA ft", ascending=True).head(2)
                    
                    dir_b = df_baixas["Direção °"].astype(float).tolist()
                    vel_b = df_baixas["Velocidade kt"].astype(float).tolist()
                    
                    if len(dir_b) > 0:
                        # Média Ponderada da Direção e Média Aritmética da Velocidade
                        dir_pouso = media_circular_ponderada(dir_b, vel_b)
                        if dir_pouso is None:
                            dir_pouso = sum(dir_b) / len(dir_b) # Fallback de segurança
                        
                        vel_pouso = sum(vel_b) / len(vel_b)
                        
                        # Calcula a ponta da linha a 0.5 km (500 metros) do alvo
                        lat_pouso, lon_pouso = calcular_coordenada_destino(lat_alvo, lon_alvo, 0.5, dir_pouso)
                        
                        linha_pouso_kml = f"""
    <Placemark>
      <name>Eixo de Pouso (500m)</name>
      <styleUrl>#linhaVerde</styleUrl>
      <LineString>
        <extrude>1</extrude>
        <tessellate>1</tessellate>
        <coordinates>
          {lon_alvo},{lat_alvo},0
          {lon_pouso},{lat_pouso},0
        </coordinates>
      </LineString>
    </Placemark>
    <Placemark>
      <name>Provável direção de pouso - {vel_pouso:.1f} kt</name>
      <description>Direção ponderada: {dir_pouso:.0f}° | Média calculada das {len(dir_b)} camada(s) mais baixa(s) do Windgram</description>
      <styleUrl>#iconePonto</styleUrl>
      <Point>
        <coordinates>{lon_pouso},{lat_pouso},0</coordinates>
      </Point>
    </Placemark>
"""

            # Foi adicionada a "linhaVerde" na tabela de estilos
            estilos_kml = """
            <Style id="linhaVermelha"><LineStyle><color>ff0000ff</color><width>4</width></LineStyle></Style>
            <Style id="linhaAmarela"><LineStyle><color>ff00ffff</color><width>4</width></LineStyle></Style>
            <Style id="linhaVerde"><LineStyle><color>ff00ff00</color><width>4</width></LineStyle></Style>
            <Style id="iconeAlvo"><IconStyle><Icon><href>http://maps.google.com/mapfiles/kml/paddle/red-stars.png</href></Icon></IconStyle></Style>
            <Style id="iconePonto"><IconStyle><Icon><href>http://maps.google.com/mapfiles/kml/paddle/ylw-blank.png</href></Icon></IconStyle></Style>
            """
            
            kml_str = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <name>Planejamento SLOP</name>
    {estilos_kml}

    <Placemark>
      <name>Alvo</name>
      <styleUrl>#iconeAlvo</styleUrl>
      <Point>
        <coordinates>{lon_alvo},{lat_alvo},0</coordinates>
      </Point>
    </Placemark>
    
    {linha_pouso_kml}

    <Placemark>
      <name>Distância D ({(dist_total_km * 1000):.0f} m)</name>
      <styleUrl>#linhaVermelha</styleUrl>
      <LineString>
        <extrude>1</extrude>
        <tessellate>1</tessellate>
        <coordinates>
          {lon_alvo},{lat_alvo},0
          {lon_d},{lat_d},0
        </coordinates>
      </LineString>
    </Placemark>
"""
            
            if tipo_lancamento == "Lançamento de Nariz":
                # FÍSICA CORRIGIDA: O avião voa do Alvo para o D. 
                # Lança ANTES de chegar no D (voltamos pelo contra_azimute para ficar mais perto do alvo)
                lat_ps_final, lon_ps_final = calcular_coordenada_destino(
                    lat_d, lon_d, deslocamento_total_m / 1000.0, contra_azimute(azimute_vento)
                )
                st.session_state.ps_origem = "PONTO DE SAÍDA - Nariz (Compensado)"
                
                kml_str += f"""
    <Placemark>
      <name>Inércia + Dispersão Nariz ({deslocamento_total_m:.0f} m)</name>
      <styleUrl>#linhaAzul</styleUrl>
      <LineString>
        <extrude>1</extrude>
        <tessellate>1</tessellate>
        <coordinates>
          {lon_d},{lat_d},0
          {lon_ps_final},{lat_ps_final},0
        </coordinates>
      </LineString>
    </Placemark>
"""

            elif tipo_lancamento == "Lançamento de Cauda":
                # O avião vem de trás, passa pelo D e continua voando. 
                # Dispersão e Inércia irrelevantes no Velame Aberto: PS fica cravado no limite D.
                lat_ps_final = lat_d
                lon_ps_final = lon_d
                st.session_state.ps_origem = "PONTO DE SAÍDA - Cauda (Cravado no D)"
                
                if dog_leg:
                    st.info(f"Dog Leg detectado. Exportando KMZ com a quebra.")

            st.session_state.ps_lat = lat_ps_final
            st.session_state.ps_lon = lon_ps_final

            # === MÁGICA: CÁLCULO E TRAÇADO DO 1' FORA ===
            dist_1_fora_km = (velocidade_anv_kmz * 60) / 1000.0
            if tipo_lancamento == "Lançamento de Nariz":
                az_1_fora = contra_azimute(azimute_vento) # Correção: volta a favor do vento
            else:
                az_1_fora = azimute_vento # Correção: volta contra o vento                
            lat_1_fora, lon_1_fora = calcular_coordenada_destino(lat_ps_final, lon_ps_final, dist_1_fora_km, az_1_fora)

            kml_str += f"""
    <Placemark>
      <name>PONTO DE SAÍDA - PS</name>
      <description>Início da Navegação</description>
      <styleUrl>#iconePonto</styleUrl>
      <Point>
        <coordinates>{lon_ps_final},{lat_ps_final},0</coordinates>
      </Point>
    </Placemark>
    
    <Placemark>
      <name>Trajeto 1' FORA</name>
      <styleUrl>#linhaAmarela</styleUrl>
      <LineString>
        <extrude>1</extrude>
        <tessellate>1</tessellate>
        <coordinates>
          {lon_ps_final},{lat_ps_final},0
          {lon_1_fora},{lat_1_fora},0
        </coordinates>
      </LineString>
    </Placemark>

    <Placemark>
      <name>1' FORA</name>
      <description>Aeronave a 1 minuto do Ponto de Saída</description>
      <styleUrl>#iconePonto</styleUrl>
      <Point>
        <coordinates>{lon_1_fora},{lat_1_fora},0</coordinates>
      </Point>
    </Placemark>
"""
                        # Se houver Dog Leg, desenha as 2 retas azuis
            if dog_leg and dog_leg_geo:
                lat_quebra = dog_leg_geo["lat_quebra"]
                lon_quebra = dog_leg_geo["lon_quebra"]

                dist_inf = dog_leg_geo["dist_inferior_km"]
                dist_sup = dog_leg_geo["dist_superior_km"]

                dir_inf = dog_leg["dir_inferior"]
                dir_sup = dog_leg["dir_superior"]

                kml_str += f"""
    <Placemark>
      <name>Dog Leg - Trecho Inferior ({dist_inf:.2f} km)</name>
      <description>Direção média do bloco inferior: {dir_inf:.0f}°</description>
      <styleUrl>#linhaDogLeg</styleUrl>
      <LineString>
        <extrude>1</extrude>
        <tessellate>1</tessellate>
        <coordinates>
          {lon_alvo},{lat_alvo},0
          {lon_quebra},{lat_quebra},0
        </coordinates>
      </LineString>
    </Placemark>

    <Placemark>
      <name>Dog Leg - Trecho Superior ({dist_sup:.2f} km)</name>
      <description>Direção média do bloco superior: {dir_sup:.0f}°</description>
      <styleUrl>#linhaDogLeg</styleUrl>
      <LineString>
        <extrude>1</extrude>
        <tessellate>1</tessellate>
        <coordinates>
          {lon_quebra},{lat_quebra},0
          {lon_fim},{lat_fim},0
        </coordinates>
      </LineString>
    </Placemark>

    <Placemark>
      <name>Ponto de Quebra do Dog Leg</name>
      <description>Transição entre os blocos de vento</description>
      <styleUrl>#iconePonto</styleUrl>
      <Point>
        <coordinates>{lon_quebra},{lat_quebra},0</coordinates>
      </Point>
    </Placemark>
"""
            # Marcadores dos Pontos de Controle
            for p in st.session_state.pontos_controle:
                lat_pc, lon_pc = calcular_coordenada_destino(lat_alvo, lon_alvo, p["Dist (km)"], azimute_vento)
                
                altura_kft = p['Alt P Ctle (ft)'] / 1000
                altura_formatada = f"{altura_kft:.1f}".replace(".", ",")
                nome_pc = f"P Ct {p['ID']} - {altura_formatada}"
                
                obs = p.get('Observação', '')
                
                kml_str += f"""
    <Placemark>
      <name>{nome_pc}</name>
      <description>{obs}</description>
      <styleUrl>#iconePonto</styleUrl>
      <Point>
        <coordinates>{lon_pc},{lat_pc},0</coordinates>
      </Point>
    </Placemark>
"""
            
            kml_str += """  </Document>\n</kml>"""
            
            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
                zip_file.writestr("planejamento.kml", kml_str.encode("utf-8"))
            
            kmz_bytes = zip_buffer.getvalue()
            
            st.success("KMZ gerado com sucesso!")
            st.download_button(
                label="🗺️ Baixar KMZ para Google Earth",
                data=kmz_bytes,
                file_name="Planejamento_SLOP.kmz",
                mime="application/vnd.google-earth.kmz"
            )
    else:
        st.info("Realize o cálculo da Distância Total e do Windgram nas abas anteriores para liberar a exportação.")
        # =====================================================
# NOVAS ABAS DE PLANEJAMENTO OPERACIONAL
# =====================================================

if aba_ativa == "Salto sobre o Alvo (DKVA)":
    render_dkva(
        criar_mapa_base,
        buscar_localidade,
        consultar_terreno_e_pressao,
        media_circular_ponderada,
    )

if aba_ativa == "Divisão das Equipes":
    render_teams(media_circular_ponderada)

if aba_ativa == "Ajuste de DAA":
    render_daa(consultar_terreno_e_pressao)

if aba_ativa == "DKVA legado (K=25)":
    st.subheader("🎯 Planejamento para Saltos sobre o Alvo (DKVA)")
    st.info("Objetivo: Calcular a distância de lançamento (D) em metros usando a constante K=25.")

    # Verifica se já temos o vento calculado na primeira aba
    if "resumo_velame" not in st.session_state or not st.session_state.resumo_velame:
        st.warning("⚠️ Volte na aba 'Planejamento / Windgram' e processe o Windgram para obter o Vento Médio e a Direção.")
    else:
        v_usado = st.session_state.resumo_velame["vento_medio"]
        direcao_vento = float(
    st.session_state.get(
        "direcao_vento_verdadeira_kmz",
        st.session_state.resumo_velame.get(
            "direcao_ponderada",
            st.session_state.resumo_velame.get("direcao_ponderada", 0.0)
        )
    )
)
        K_alvo = 25

        st.markdown("### 1. Parâmetros")
        
        c_alvo1, c_alvo2, c_alvo3 = st.columns(3)
        
        with c_alvo1:
            st.metric("K (Constante)", f"{K_alvo}")
            
        with c_alvo2:
            st.metric("V (Vento Médio)", f"{v_usado:.1f} kt")
            
        with c_alvo3:
            # Puxa a altura da aba de planejamento e converte para kft automaticamente
            altura_comandamento_kft_dkva = float(st.session_state.get("altura_comandamento_ft", 1200.0)) / 1000.0
            
            A_kft = st.number_input(
                "A (Altura de abertura em kft)",
                value=altura_comandamento_kft_dkva,
                step=0.1,
                help="Ex: 1.2 significa 1.200 pés. (Sincronizado automaticamente com a Aba Planejamento)",
                key=f"dkva_a_auto_{int(st.session_state.get('altura_comandamento_ft', 1200.0))}"
            )
            # Salva na memória original para garantir que o Relatório TXT continue funcionando perfeitamente
            st.session_state.dkva_a_kft = A_kft

        st.divider()
        st.markdown("### 2. Resultado")

        # Cálculo da fórmula D = K * V * A (Resultado em metros)
        d_metros = K_alvo * v_usado * A_kft
        d_km = d_metros / 1000

        r1, r2, r3 = st.columns(3)
        with r1:
            st.metric("Distância (D)", f"{d_metros:.0f} metros")
        with r2:
            st.metric("Direção do Vento", f"{direcao_vento:.0f}°")
        with r3:
            st.metric("Eixo de Navegação (Nariz)", f"{contra_azimute(direcao_vento):.0f}°")

# =====================================================
        # EXPORTAÇÃO KMZ (DKVA TÁTICO)
        # =====================================================
        st.divider()
        st.markdown("### 🌍 Exportar Planejamento DKVA (Google Earth)")

        tipo_lanc_dkva = st.radio(
            "Selecione o Tipo de Lançamento:",
            ["Lançamento de Nariz", "Lançamento de Cauda", "Lançamento Boca do Cone"],
            horizontal=True,
            key="tipo_lanc_dkva_radio" # <--- ADICIONADO ISSO AQUI
        )

        offset_base = 0.0
        dispersao_m = 0.0

        if tipo_lanc_dkva in ["Lançamento de Cauda", "Lançamento Boca do Cone"]:
            st.markdown(f"#### Parâmetros para {tipo_lanc_dkva}")
            c_dk1, c_dk2, c_dk3 = st.columns(3)
            with c_dk1:
                num_blocos = st.number_input("Número de Blocos", min_value=1, value=1, step=1, key="nb_dkva")
            with c_dk2:
                int_blocos = st.number_input("Intervalo (s)", min_value=0.0, value=1.0, step=0.5, key="ib_dkva")
            with c_dk3:
                # Dicionário com [Velocidade (m/s), Offset Base (m)]
                dic_aero_dkva = {
                    "C 105 Amazonas": [70, 300],
                    "KC 390": [70, 300],
                    "Beech 99": [60, 150],
                    "Caravan": [40, 150],
                    "Gran Caravan": [40, 150],
                    "Helicóptero": [40, 150]
                }
                aero_esc = st.selectbox("Aeronave", list(dic_aero_dkva.keys()), key="ae_dkva")
                vel_aeronave = dic_aero_dkva[aero_esc][0]
                offset_base = dic_aero_dkva[aero_esc][1]

            dispersao_m = num_blocos * int_blocos * vel_aeronave
            if tipo_lanc_dkva == "Lançamento de Cauda":
                st.info("📍 O PS será **cravado no limite da Distância D**. (Arrasto e dispersão são desconsiderados no salto de cauda).")
            elif tipo_lanc_dkva == "Lançamento Boca do Cone":
                st.info(f"📏 A reta perpendicular de dispersão terá **{dispersao_m:.0f} metros** de comprimento total.")

        if st.button("🗺️ Gerar Arquivo KMZ do DKVA", type="primary"):
            registrar_log_missao("Gerou KMZ Salto DKVA") # <--- RASTREADOR
            import math

            lat_alvo = st.session_state.lat
            lon_alvo = st.session_state.lon
            lat_pl, lon_pl = calcular_coordenada_destino(lat_alvo, lon_alvo, d_km, direcao_vento)
            st.session_state.ps_lat = lat_pl
            st.session_state.ps_lon = lon_pl
            st.session_state.ps_origem = "PS DKVA"
# =====================================================
            # CÁLCULO DE ALTITUDE E DAA (QFE) DO PS
            # =====================================================
            st.markdown("#### 📍 Dados Atmosféricos do Ponto de Saída (PS)")
            
            with st.spinner("A consultar a base de dados meteorológica (QFE e Altitude)..."):
                # Agora o DKVA usa a função blindada com crachá e plano B!
                alt_ps_ft, qfe_hpa = consultar_terreno_e_pressao(lat_pl, lon_pl)
                
                if alt_ps_ft is None:
                    alt_ps_ft = 0.0
                if qfe_hpa is None:
                    qfe_hpa = 0.0            
            # --- MÁGICA DA INTEGRAÇÃO COM O FOLDER DO PILOTO ---
            # Salva os dados recém-calculados do DKVA nas mesmas variáveis globais que o Folder lê!
            if alt_ps_ft > 0:
                st.session_state.altitude_consulta_ft = alt_ps_ft
            if qfe_hpa > 0:
                st.session_state.qfe_consulta_hpa = qfe_hpa
            # ---------------------------------------------------

            c_ps1, c_ps2 = st.columns(2)
            
            with c_ps1:
                # Se falhar, deixa a caixa vazia para poder digitar manualmente
                val_alt = f"{alt_ps_ft:.0f} ft" if alt_ps_ft > 0 else ""
                st.text_input("Altitude do PS (MSL):", value=val_alt, key="ps_alt_input")
                
            with c_ps2:
                # Campo textual escrito DAA exibindo a resposta do QFE
                val_qfe = f"{qfe_hpa:.1f} hPa" if qfe_hpa > 0 else ""
                st.text_input("DAA :", value=val_qfe, key="ps_daa_input")
                
            st.divider()
            # ---> METROS CALCULADOS AQUI E DENTRO DO BOTÃO <---
            d_metros = d_km * 1000.0

            # Funções matemáticas blindadas para traçar os pontos no mapa
            def calc_rumo(lat1, lon1, lat2, lon2):
                l1, ln1, l2, ln2 = map(math.radians, [lat1, lon1, lat2, lon2])
                d_lon = ln2 - ln1
                x = math.sin(d_lon) * math.cos(l2)
                y = math.cos(l1) * math.sin(l2) - (math.sin(l1) * math.cos(l2) * math.cos(d_lon))
                return (math.degrees(math.atan2(x, y)) + 360) % 360

            def mover_ponto(lat, lon, dist_km, azimute_graus):
                R = 6371.0
                l_rad, ln_rad, az_rad = map(math.radians, [lat, lon, azimute_graus])
                lat_n = math.asin(math.sin(l_rad) * math.cos(dist_km/R) + math.cos(l_rad) * math.sin(dist_km/R) * math.cos(az_rad))
                lon_n = ln_rad + math.atan2(math.sin(az_rad) * math.sin(dist_km/R) * math.cos(l_rad), math.cos(dist_km/R) - math.sin(l_rad) * math.sin(lat_n))
                return math.degrees(lat_n), math.degrees(lon_n)

            # O vento sopra do Alvo para o Ponto D
            az_vento = calc_rumo(lat_alvo, lon_alvo, lat_pl, lon_pl)
            dec_mag = st.session_state.get("declinacao", 0.0)
            
            # =====================================================
            # CÁLCULO DA DIREÇÃO DE POUSO (2 CAMADAS MAIS BAIXAS)
            # =====================================================
            linha_pouso_kml = ""
            df_velame = st.session_state.get("df_windgram")
            if df_velame is not None and not df_velame.empty:
                base_velame = df_velame[df_velame["Fase"] == "Velame aberto"].copy()
                if not base_velame.empty:
                    df_baixas = base_velame.sort_values("Altitude NOAA ft", ascending=True).head(2)
                    dir_b = df_baixas["Direção °"].astype(float).tolist()
                    vel_b = df_baixas["Velocidade kt"].astype(float).tolist()
                    
                    if len(dir_b) > 0:
                        dir_pouso = media_circular_ponderada(dir_b, vel_b)
                        if dir_pouso is None:
                            dir_pouso = sum(dir_b) / len(dir_b)
                        vel_pouso = sum(vel_b) / len(vel_b)
                        
                        lat_pouso, lon_pouso = mover_ponto(lat_alvo, lon_alvo, 0.5, dir_pouso)
                        
                        linha_pouso_kml = f"""
            <Placemark>
              <name>Eixo de Pouso (500m)</name>
              <styleUrl>#linhaVerde</styleUrl>
              <LineString>
                <extrude>1</extrude>
                <tessellate>1</tessellate>
                <coordinates>
                  {lon_alvo},{lat_alvo},0
                  {lon_pouso},{lat_pouso},0
                </coordinates>
              </LineString>
            </Placemark>
            <Placemark>
              <name>Provável direção de pouso - {vel_pouso:.1f} kt</name>
              <description>Direção ponderada: {dir_pouso:.0f}° | Média das {len(dir_b)} camadas mais baixas</description>
              <styleUrl>#iconePonto</styleUrl>
              <Point>
                <coordinates>{lon_pouso},{lat_pouso},0</coordinates>
              </Point>
            </Placemark>
            """

            # Estilos visuais do Google Earth
            estilos_kml = """
            <Style id="linhaVermelha"><LineStyle><color>ff0000ff</color><width>4</width></LineStyle></Style>
            <Style id="linhaAzul"><LineStyle><color>ffff0000</color><width>4</width></LineStyle></Style>
            <Style id="linhaAmarela"><LineStyle><color>ff00ffff</color><width>4</width></LineStyle></Style>
            <Style id="linhaVerde"><LineStyle><color>ff00ff00</color><width>4</width></LineStyle></Style>
            <Style id="iconeAlvo"><IconStyle><Icon><href>http://maps.google.com/mapfiles/kml/paddle/red-stars.png</href></Icon></IconStyle></Style>
            <Style id="iconePonto"><IconStyle><Icon><href>http://maps.google.com/mapfiles/kml/paddle/ylw-blank.png</href></Icon></IconStyle></Style>
            """
            
            # Elementos Fixos: Alvo, Reta D (Sempre Vermelha na extensão D) e Linha Verde de Pouso
            kml_elementos = f"""
            <Placemark>
              <name>Alvo</name>
              <styleUrl>#iconeAlvo</styleUrl>
              <Point><coordinates>{lon_alvo},{lat_alvo},0</coordinates></Point>
            </Placemark>
            
            {linha_pouso_kml}

            <Placemark>
              <name>Distância D (Limite: {d_metros:.0f} m)</name>
              <styleUrl>#linhaVermelha</styleUrl>
              <LineString><extrude>1</extrude><tessellate>1</tessellate>
                <coordinates>{lon_alvo},{lat_alvo},0 {lon_pl},{lat_pl},0</coordinates>
              </LineString>
            </Placemark>
            <Placemark>
              <name>Ponto Limite D</name>
              <styleUrl>#iconePonto</styleUrl>
              <Point><coordinates>{lon_pl},{lat_pl},0</coordinates></Point>
            </Placemark>
            """

            if tipo_lanc_dkva == "Lançamento de Nariz":
                # O arrasto de 300m vai do alvo para TRÁS (Contra azimute da direção de D)
                az_contra_d = (az_vento + 180) % 360
                lat_ps_nariz, lon_ps_nariz = mover_ponto(lat_alvo, lon_alvo, 300.0 / 1000.0, az_contra_d)
                
                st.session_state.ps_lat = lat_ps_nariz
                st.session_state.ps_lon = lon_ps_nariz
                st.session_state.ps_origem = "PS DKVA (Nariz - 300m Contra D)"

                kml_elementos += f"""
                <Placemark>
                  <name>Inércia Aeronave (300 m)</name>
                  <styleUrl>#linhaAzul</styleUrl>
                  <LineString><extrude>1</extrude><tessellate>1</tessellate>
                    <coordinates>{lon_alvo},{lat_alvo},0 {lon_ps_nariz},{lat_ps_nariz},0</coordinates>
                  </LineString>
                </Placemark>
                <Placemark>
                  <name>PS (Ponto de Saída)</name>
                  <description>Altura: {A_kft:.1f} kft | Vento: {v_usado:.1f} kt | Luz verde a 300m do Alvo (Contra Azimute).</description>
                  <styleUrl>#iconePonto</styleUrl>
                  <Point><coordinates>{lon_ps_nariz},{lat_ps_nariz},0</coordinates></Point>
                </Placemark>
                """

            elif tipo_lanc_dkva == "Lançamento de Cauda":
                # Dispersão e Inércia irrelevantes no Lançamento de Cauda: PS fica cravado no limite D.
                lat_ps_cauda = lat_pl
                lon_ps_cauda = lon_pl
                
                st.session_state.ps_lat = lat_ps_cauda
                st.session_state.ps_lon = lon_ps_cauda
                st.session_state.ps_origem = "PS DKVA (Cauda - Cravado no D)"
                
                kml_elementos += f"""
                <Placemark>
                  <name>PS Final (Cauda - Cravado no D)</name>
                  <description>Arrasto e dispersão desconsiderados.</description>
                  <styleUrl>#iconePonto</styleUrl>
                  <Point><coordinates>{lon_ps_cauda},{lat_ps_cauda},0</coordinates></Point>
                </Placemark>
                """

            elif tipo_lanc_dkva == "Lançamento Boca do Cone":
                # Traça 90º para a direita e esquerda em relação ao eixo do vento a partir da Distância D
                az_direita = (az_vento + 90) % 360
                az_esquerda = (az_vento - 90) % 360
                
                # Desconta a declinação magnética para exibir os rumos puros
                az_mag_dir = (az_direita - dec_mag) % 360
                az_mag_esq = (az_esquerda - dec_mag) % 360
                
                meia_disp_km = (dispersao_m / 2.0) / 1000.0
                
                # Desenha os dois pontos nas extremidades da reta perpendicular
                lat_dir, lon_dir = mover_ponto(lat_pl, lon_pl, meia_disp_km, az_direita)
                lat_esq, lon_esq = mover_ponto(lat_pl, lon_pl, meia_disp_km, az_esquerda)
                
                kml_elementos += f"""
                <Placemark>
                  <name>Dispersão Perpendicular (Boca do Cone - {dispersao_m:.0f}m)</name>
                  <styleUrl>#linhaAmarela</styleUrl>
                  <LineString><extrude>1</extrude><tessellate>1</tessellate>
                    <coordinates>{lon_esq},{lat_esq},0 {lon_dir},{lat_dir},0</coordinates>
                  </LineString>
                </Placemark>
                <Placemark>
                  <name>PS Direita (Rumo Mag: {az_mag_esq:.0f}°)</name>
                  <styleUrl>#iconePonto</styleUrl>
                  <Point><coordinates>{lon_dir},{lat_dir},0</coordinates></Point>
                </Placemark>
                <Placemark>
                  <name>PS Esquerda (Rumo Mag: {az_mag_dir:.0f}°)</name>
                  <styleUrl>#iconePonto</styleUrl>
                  <Point><coordinates>{lon_esq},{lat_esq},0</coordinates></Point>
                </Placemark>
                """

            # Monta e comprime o KML
            kml_str = f'<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2">\n  <Document>\n    <name>Planejamento DKVA Tático</name>\n    {estilos_kml}\n    {kml_elementos}\n  </Document>\n</kml>'
            zip_buffer_dkva = io.BytesIO()
            with zipfile.ZipFile(zip_buffer_dkva, "w", zipfile.ZIP_DEFLATED) as zip_file:
                zip_file.writestr("planejamento_dkva_tatico.kml", kml_str.encode("utf-8"))
                
            kmz_bytes = zip_buffer_dkva.getvalue()
            
            st.download_button(
                label="🗺️ Baixar KMZ Tático (DKVA)",
                data=kmz_bytes,
                file_name="DKVA_Tatico.kmz",
                mime="application/vnd.google-earth.kmz"
            )

    # =====================================================
    # CÁLCULO DE AJUSTE ALTIMÉTRICO (DKVA)
    # =====================================================
    st.divider()
    st.markdown("### 🛫 Aeródromo de Partida e Ajuste Altimétrico")

    # --- AERÓDROMOS PRÉ-CADASTRADOS ---
    aeros_cadastrados_dkva = {
        "Personalizado / Outro": None,
        "Aeródromo de Goiânia": {"lat": -16.630929, "lon": -49.217527},
        "Skydive Cerrado": {"lat": -16.362042, "lon": -48.928371}
    }
    
    aero_selecionado_dkva = st.selectbox(
        "Aeródromos Conhecidos", 
        list(aeros_cadastrados_dkva.keys()),
        help="Selecione um aeródromo salvo para preencher as coordenadas e o mapa automaticamente.",
        key="sel_aero_conhecido_dkva"
    )
    
    if aero_selecionado_dkva != "Personalizado / Outro" and st.session_state.get("ultimo_aero_selecionado_dkva") != aero_selecionado_dkva:
        st.session_state.lat_aerodromo_partida = aeros_cadastrados_dkva[aero_selecionado_dkva]["lat"]
        st.session_state.lon_aerodromo_partida = aeros_cadastrados_dkva[aero_selecionado_dkva]["lon"]
        st.session_state.mapa_aerodromo_rev += 1
        st.session_state.ultimo_aero_selecionado_dkva = aero_selecionado_dkva
        st.rerun()
    elif aero_selecionado_dkva == "Personalizado / Outro":
        st.session_state.ultimo_aero_selecionado_dkva = "Personalizado / Outro"
    # ----------------------------------------

    with st.form("form_busca_aerodromo_dkva"):
        busca_aero_dkva = st.text_input(
            "Buscar aeródromo/localidade de partida",
            placeholder="Ex: Campo Grande MS, Anápolis, Goiânia..."
        )
        btn_busca_dkva = st.form_submit_button("🔎 Buscar local do aeródromo")

    if btn_busca_dkva and busca_aero_dkva.strip():
        res_aero = buscar_localidade(busca_aero_dkva)
        if res_aero:
            st.session_state.lat_aerodromo_partida = float(res_aero["lat"])
            st.session_state.lon_aerodromo_partida = float(res_aero["lon"])
            st.session_state.mapa_aerodromo_rev += 1
            st.success(f"{res_aero['nome']} | Fonte: {res_aero.get('fonte', 'Busca online')}")
            st.rerun()
        else:
            st.error("Aeródromo/localidade não encontrado.")

    c_aero_lat_dkva, c_aero_lon_dkva = st.columns(2)
    with c_aero_lat_dkva:
        lat_aero_dkva = st.number_input(
            "Latitude do aeródromo de partida",
            value=float(st.session_state.lat_aerodromo_partida),
            step=0.0001,
            format="%.6f",
            key=f"lat_aero_dkva_input_{st.session_state.mapa_aerodromo_rev}"
        )
    with c_aero_lon_dkva:
        lon_aero_dkva = st.number_input(
            "Longitude do aeródromo de partida",
            value=float(st.session_state.lon_aerodromo_partida),
            step=0.0001,
            format="%.6f",
            key=f"lon_aero_dkva_input_{st.session_state.mapa_aerodromo_rev}"
        )

    st.session_state.lat_aerodromo_partida = lat_aero_dkva
    st.session_state.lon_aerodromo_partida = lon_aero_dkva

    # --- MAPA INTERATIVO DO AERÓDROMO NO DKVA ---
    st.markdown("###### Selecionar aeródromo no mapa")

    mapa_aero_dkva = criar_mapa_base(
        [
            st.session_state.lat_aerodromo_partida,
            st.session_state.lon_aerodromo_partida
        ],
        zoom=12
    )

    folium.Marker(
        location=[
            st.session_state.lat_aerodromo_partida,
            st.session_state.lon_aerodromo_partida
        ],
        popup="Aeródromo de partida",
        tooltip="Aeródromo de partida",
        icon=folium.Icon(color="blue", icon="flag"),
    ).add_to(mapa_aero_dkva)

    resultado_mapa_dkva = st_folium(
        mapa_aero_dkva,
        width=None,
        height=360,
        key=f"mapa_aero_dkva_widget_{st.session_state.mapa_aerodromo_rev}",
        returned_objects=["last_clicked"],
    )

    if resultado_mapa_dkva and resultado_mapa_dkva.get("last_clicked"):
        lat_click_dkva = float(resultado_mapa_dkva["last_clicked"]["lat"])
        lon_click_dkva = float(resultado_mapa_dkva["last_clicked"]["lng"])

        novo_clique_dkva = [round(lat_click_dkva, 7), round(lon_click_dkva, 7)]

        if st.session_state.get("ultimo_clique_aero_dkva") != novo_clique_dkva:
            st.session_state.ultimo_clique_aero_dkva = novo_clique_dkva
            st.session_state.lat_aerodromo_partida = lat_click_dkva
            st.session_state.lon_aerodromo_partida = lon_click_dkva
            st.session_state.mapa_aerodromo_rev += 1
            st.rerun()

    st.caption(
        f"Aeródromo selecionado: "
        f"{st.session_state.lat_aerodromo_partida:.6f}, "
        f"{st.session_state.lon_aerodromo_partida:.6f}"
    )

    if st.button("🧮 Calcular Diferença Altimétrica", key="btn_calc_alt_dkva"):
        alt_aero_ft, _ = consultar_terreno_e_pressao(lat_aero_dkva, lon_aero_dkva)
        alt_alvo_ft = float(st.session_state.get("altitude_ft", 0.0))
        
        st.session_state.altitude_aerodromo_partida_ft = alt_aero_ft
        if alt_aero_ft is not None:
            st.session_state.altimetro_aerodromo_alvo_ft = alt_aero_ft - alt_alvo_ft
        else:
            st.session_state.altimetro_aerodromo_alvo_ft = None

    c_res1, c_res2 = st.columns(2)
    with c_res1:
        alt_aero_val = st.session_state.get("altitude_aerodromo_partida_ft")
        if alt_aero_val is not None:
            st.metric("Altitude do aeródromo", f"{alt_aero_val:,.0f} ft".replace(",", "X").replace(".", ",").replace("X", "."))
        else:
            st.metric("Altitude do aeródromo", "—")
            
    with c_res2:
        alt_dif_val = st.session_state.get("altimetro_aerodromo_alvo_ft")
        if alt_dif_val is not None:
            st.metric("Diferença Altimétrica", f"{alt_dif_val:,.0f} ft".replace(",", "X").replace(".", ",").replace("X", "."))
            st.caption("Altitude do aeródromo de partida - altitude do alvo")
        else:
            st.metric("Diferença Altimétrica", "—")
            # =====================================================
# ABA FOLDER DO PILOTO
# =====================================================

if aba_ativa == "Folder do Piloto":
    st.subheader("📄 Folder do Piloto")

    if not DOCX_OK:
        st.error(
            "A biblioteca python-docx não está instalada. "
            "Adicione 'python-docx' ao requirements.txt."
        )
    else:
        st.info(
            "Esta aba gera um arquivo Word com os dados já calculados no app."
        )

        st.markdown("### Parâmetros da Aeronave")
        st.caption("A aeronave só é usada para calcular o 1' fora; a velocidade não vai para o Folder.")
        c_anv_f1, c_anv_f2 = st.columns(2)
        with c_anv_f1:
            aeronave_folder = estado.campo(
                st.selectbox,
                "Aeronave",
                "sel_aero_folder",
                AERONAVES_FOLDER[0],
                opcoes=AERONAVES_FOLDER,
            )
        with c_anv_f2:
            if aeronave_folder == "Outra (Manual)":
                estado.campo(
                    st.number_input,
                    "Velocidade para o cálculo do 1' fora (m/s)",
                    "num_aero_f4",
                    70.0,
                    step=1.0,
                )
        velocidade_anv = velocidade_do_folder()
        distancia_teorica_1_fora_m = velocidade_anv * 60

        st.caption(
            f"Distância teórica 1' fora: "
            f"{distancia_teorica_1_fora_m:,.0f} m".replace(",", ".")
        )
        tipo_lancamento_folder = estado.campo(
            st.selectbox,
            "Tipo de lançamento para o folder",
            "folder_tipo_lancamento",
            TIPOS_FOLDER[0],
            opcoes=TIPOS_FOLDER,
        )
        latest_dkva = st.session_state.get("dkva_latest", {})
        if ponto_dkva_do_folder(tipo_lancamento_folder) is None and latest_dkva.get("points_by_type"):
            st.warning(
                "Calcule novamente o DKVA para disponibilizar o PS selecionado no Folder."
            )

        estado.campo(
            st.selectbox,
            "Escolha o formato da coordenada que vai para o Folder",
            "formato_coord_folder",
            FORMATOS_FOLDER[0],
            opcoes=FORMATOS_FOLDER,
        )

        st.markdown("### Referências 4' fora / 1' fora / PS")

        dados_folder, folder_ps = montar_dados_folder()

        ref1, ref2, ref3 = st.columns(3)

        with ref1:
            st.markdown("#### 4' FORA")
            estado.campo(st.text_input, "Latitude 4' fora", "folder_lat_4_fora", "-")
            estado.campo(st.text_input, "Longitude 4' fora", "folder_lon_4_fora", "-")

        with ref2:
            st.markdown("#### 1' FORA")
            st.info(f"Distância teórica: {distancia_teorica_1_fora_m:,.0f} m".replace(",", "."))

            # Preenchidas sozinhas quando há PS calculado (ver montar_dados_folder).
            estado.campo(st.text_input, "Latitude 1' fora", "folder_lat_1_fora", "")
            estado.campo(st.text_input, "Longitude 1' fora", "folder_lon_1_fora", "")

        with ref3:
            st.markdown("#### PONTO DE SAÍDA - PS")
            if folder_ps is not None:
                st.success("PS carregado automaticamente.")
                st.write(f"Latitude: **{dados_folder['ps_lat_dm']}**")
                st.write(f"Longitude: **{dados_folder['ps_lon_dm']}**")
            else:
                st.warning("PS ainda não registrado. Gere o KMZ ou registre o PS antes.")

        estado.campo(
            st.number_input,
            "Base mínima das nuvens (ft)",
            "folder_base_nuvens",
            None,
            min_value=0,
            step=100,
            placeholder="Preencher",
        )
        dados_folder, folder_ps = montar_dados_folder()

        st.markdown("### Prévia dos dados")

        c1, c2 = st.columns(2)

        with c1:
            st.write(f"**Coordenada ZL:** {dados_folder['coord_zl']}")
            st.write(f"**Eixo de lançamento:** {dados_folder['eixo_lancamento']}")
            st.write(f"**Eixo de navegação:** {dados_folder['eixo_navegacao']}")
            st.write(f"**Altura de lançamento:** {dados_folder['altura_lancamento_ft']}")
            st.write(f"**Distância teórica 1' fora:** {dados_folder['distancia_1_fora']}")
        with c2:
            st.write(f"**Altitude da ZL:** {dados_folder['altitude_zl_ft']}")
            st.write(f"**Altitude Adrm:** {dados_folder['altitude_aerodromo_ft']}")
            st.write(f"**Base mínima das nuvens:** {dados_folder['base_nuvens_ft']}")
            st.write(f"**Alternativa de lançamento:** {ALTERNATIVA_LANCAMENTO}")
            st.write("**Pqdt embarcados:** ")

        gerar_acionado = st.button("📄 Gerar Folder do Piloto", type="primary")

        if gerar_acionado:
            registrar_log_missao("Gerou Folder do Piloto (Word)") # <--- RASTREADOR
            with st.spinner("📄 Gerando arquivo Word..."):                # Gera o arquivo em memória instantaneamente (sem satélite)
                st.session_state.docx_pronto = gerar_folder_piloto_docx(dados_folder)
                st.session_state.docx_dados = dict(dados_folder)
            st.success("✅ Folder gerado com sucesso!")

        if "docx_pronto" in st.session_state and st.session_state.get("docx_dados") != dados_folder:
            st.info("Os dados mudaram: gere o Folder novamente para baixar o arquivo atualizado.")
        elif "docx_pronto" in st.session_state:
            st.download_button(
                label="⬇️ Baixar Folder do Piloto em Word",
                data=st.session_state.docx_pronto,
                file_name="Folder_do_Piloto.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                key="btn_download_folder_final"
            )
# =====================================================
# EXPORTAÇÃO PARA EXCEL
# =====================================================

SECOES_DA_ABA = {
    "Planejamento / Windgram": (["dados", "camadas"], "Dados do Salto e Camadas"),
    "Cálculo da Distância para Velame Aberto": (["ps"], "PS"),
    "Calculadora dos Pontos de Controle": (["ps"], "PS e Pontos de Controle"),
    "Salto sobre o Alvo (DKVA)": (["dkva"], "DKVA"),
    "Divisão das Equipes": (["equipes"], "Divisão das Equipes"),
    "Ajuste de DAA": (["daa"], "Ajuste de DAA"),
    "Folder do Piloto": (["folder"], "Folder do Piloto"),
}


def _d_desatualizado():
    resultado = st.session_state.get("resultado_velame")
    return bool(resultado) and resultado["entrada"] != entrada_do_d()


def exportar_excel(chaves, quando):
    contexto = {
        "limites": limites_do_planejamento,
        "trechos": trechos_da_fase,
        "fases": ("Vento de solo (desprezado)", CANOPY, COMMAND, FREE_FALL, "Acima da saída"),
        "direcao_ponderada": media_circular_ponderada,
        "folder": montar_dados_folder,
        "alternativa": ALTERNATIVA_LANCAMENTO,
        "aeronaves_folder": AERONAVES_FOLDER,
        "d_desatualizado": _d_desatualizado,
    }
    return gerar_xlsx([relatorio.montar(chave, contexto) for chave in chaves], quando)


agora = datetime.now()
st.session_state.pop("exportacao_aba", None)
if aba_ativa in SECOES_DA_ABA:
    chaves_da_aba, assunto = SECOES_DA_ABA[aba_ativa]
    st.session_state.exportacao_aba = exportar_excel(chaves_da_aba, agora)
    st.divider()
    st.download_button(
        "📊 Exportar esta aba (Excel)",
        data=st.session_state.exportacao_aba,
        file_name=nome_arquivo(assunto, agora),
        mime=MIME_XLSX,
        key="download_excel_aba",
        on_click="ignore",
    )

st.session_state.exportacao_completa = exportar_excel(list(relatorio.SECOES), agora)

# =====================================================
# BARRA LATERAL: EXPORTAÇÃO DA MISSÃO (BACKUP)
# =====================================================

st.sidebar.markdown("---")
with st.sidebar:
    estado.botao_limpar(preservar=("aba_ativa_principal",))

st.sidebar.markdown("---")
st.sidebar.markdown("### 💾 Arquivo de Missão")
st.sidebar.caption("Exporte todos os dados calculados para arquivamento ou análise pós-salto (AAR).")
st.sidebar.download_button(
    "📊 Exportar planejamento completo (Excel)",
    data=st.session_state.exportacao_completa,
    file_name=nome_arquivo("Planejamento completo", agora),
    mime=MIME_XLSX,
    key="download_excel_completo",
    on_click="ignore",
    use_container_width=True,
)

def gerar_relatorio_txt():
    import datetime
    agora = datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    # Busca os dados salvos na memória, se não existirem coloca 'N/A'
    lat = st.session_state.get('lat', 'N/A')
    lon = st.session_state.get('lon', 'N/A')
    alt = st.session_state.get('altitude_ft', 'N/A')
    dec = st.session_state.get('declinacao_usada', st.session_state.get('declinacao', 'N/A'))
    
    vento = st.session_state.get('vento_medio_velame', 'N/A')
    dir_pond = st.session_state.get('direcao_vento_verdadeira_kmz', 'N/A')
    
    dist_nm = st.session_state.get('distancia_velame_aberto_nm', 'N/A')
    ctehz = st.session_state.get('ctehz_velame_aberto_kt', 'N/A')
    k_val = st.session_state.get('k_velame_aberto_kft_h', 'N/A')
    fs_val = st.session_state.get('fs_velame_aberto_kft', 'N/A')

    windgram_bruto = st.session_state.get(
        "windgram_texto_bruto",
        st.session_state.get("windgram_texto", "")
    )

    if not str(windgram_bruto).strip():
        windgram_bruto = "Nenhum windgram colado."

    linhas = [
        "=====================================================",
        "      RELATÓRIO TÁTICO DE PLANEJAMENTO - SLOP        ",
        "=====================================================",
        f"Data da exportação: {agora}",
        "",
        "[ 1. DADOS DO ALVO ]",
        f"Localidade / ZL: {st.session_state.get('localidade_alvo', 'N/A')}",
        f"Latitude:  {lat}",
        f"Longitude: {lon}",
        f"Altitude ZL (ft): {alt}",
        f"Declinação Magnética Aplicada: {dec}°",
        "",
        "[ 2. DADOS DO VENTO (VELAME ABERTO) ]",
        f"Vento Médio: {vento} kt",
        f"Direção Ponderada: {dir_pond}°",
        "",
        "[ 3. PARÂMETROS DE NAVEGAÇÃO GERAL ]",
        f"Distância D (NM): {dist_nm}",
        f"Constante Horizontal (CteHz): {ctehz} kt",
        f"Constante Vertical (K): {k_val} kft/h",
        f"Fator de Segurança (FS): {fs_val} kft",
        "",
        "[ 4. PONTOS DE CONTROLE REGISTRADOS ]"
    ]
    # Adicionar a tabela de pontos de controle se houver
    pontos = st.session_state.get("pontos_controle", [])
    if not pontos:
        linhas.append("Nenhum ponto registrado.")
    else:
        for p in pontos:
            obs = p.get('Observação', '')
            linhas.append(f"- Ponto {p['ID']} | Dist: {p['Dist (km)']} km | Alt: {p['Alt P Ctle (ft)']} ft | Vento: {p['Vento Médio (kt)']} kt | Obs: {obs}")

    # =====================================================
    # NOVO BLOCO: PLANEJAMENTO DKVA
    # =====================================================
    linhas.append("")
    linhas.append("[ 5. PLANEJAMENTO DKVA (SALTO SOBRE O ALVO) ]")
    
    dkva_latest = st.session_state.get("dkva_latest")
    if dkva_latest:
        linhas.append(f"Tipo de lançamento: {dkva_latest['launch_type']}")
        linhas.append(f"Distância velame aberto: {dkva_latest['va_m']:.0f} m")
        linhas.append(f"Distância queda livre: {dkva_latest['ql_m']:.0f} m")
        linhas.append(f"Direção VA: {dkva_latest['va_direction']:.0f}°")
        linhas.append(f"Direção QL: {dkva_latest['ql_direction']:.0f}°")
        linhas.append(f"PS: {dkva_latest['ps_lat']:.7f}, {dkva_latest['ps_lon']:.7f}")
    elif st.session_state.get('dkva_a_kft') is not None:
        linhas.append(
            "Somente DKVA legado K=25 preenchido; consulte a aba DKVA atualizada para o cálculo vigente."
        )
    else:
        linhas.append("DKVA não preenchido nesta sessão.")

    linhas.append("")
    linhas.append("[ 6. DIVISÃO DAS EQUIPES ]")
    team_rows = st.session_state.get("equipes_resultado", [])
    if team_rows:
        for member in team_rows:
            linhas.append(
                f"{member['Ordem']}. {member['Identificação']} | Passagem {member['Passagem']} | "
                f"Comandamento {member['Altura comandamento (ft AGL)']} ft"
            )
    else:
        linhas.append("Divisão de equipes não calculada nesta sessão.")

    # =====================================================
    
    linhas.append("")
    linhas.append("[ 7. WINDGRAM TEXTUAL UTILIZADO (CÓPIA BRUTA) ]")
    linhas.append(windgram_bruto)
    linhas.append("=====================================================")

    return "\n".join(linhas)

# Gera o texto e cria o botão de download
relatorio_str = gerar_relatorio_txt()

st.sidebar.download_button(
    label="📥 Baixar Relatório (TXT)",
    data=relatorio_str,
    file_name="Relatorio_Missao_SLOP.txt",
    mime="text/plain",
    use_container_width=True
)