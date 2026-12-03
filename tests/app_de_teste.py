"""Apoio dos testes: o app inteiro em AppTest, sem rede e sem webhook."""
from pathlib import Path

import requests
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app.py")

PAINEL = "Painel da Missão"
PLANEJAMENTO = "Planejamento / Windgram"
VELAME = "Cálculo da Distância para Velame Aberto"
CONTROLE = "Calculadora dos Pontos de Controle"
DKVA = "Salto sobre o Alvo (DKVA)"
EQUIPES = "Divisão das Equipes"
DAA = "Ajuste de DAA"
FOLDER = "Folder do Piloto"

# Windgram inventado para teste.
WINDGRAM = """FHR: + 0.
500.mb 300@025
550.mb 295@024
600.mb 295@022
650.mb 291@021
700.mb 288@020
750.mb 283@015
800.mb 268@008
850.mb 260@007
900.mb 255@006
925.mb 250@006
950.mb 245@005
975.mb 240@004"""


def sem_rede(monkeypatch):
    def recusar(*args, **kwargs):
        raise requests.ConnectionError("rede desligada no teste")

    monkeypatch.setattr(requests, "get", recusar)
    monkeypatch.setattr(requests, "post", recusar)


def novo_app():
    app = AppTest.from_file(APP, default_timeout=120)
    app.secrets["webhook"] = {"enabled": False}
    app.secrets["hosting"] = {"allow_non_loopback": True}
    return conferir(app.run())


def conferir(app):
    assert not app.exception, app.exception
    return app


def aba(app, nome):
    return conferir(app.radio(key="aba_ativa_principal").set_value(nome).run())


def botao(app, rotulo):
    achados = [b for b in app.button if b.label == rotulo]
    assert achados, f"botão {rotulo!r} não encontrado: {[b.label for b in app.button]}"
    return conferir(achados[0].click().run())


def carregar_windgram(app, comandamento=5500.0):
    aba(app, PLANEJAMENTO)
    conferir(app.number_input(key="altura_comandamento").set_value(comandamento).run())
    conferir(app.text_area(key="windgram_texto").set_value(WINDGRAM).run())
    return botao(app, "Carregar Windgram e calcular")
