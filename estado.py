"""Armazenamento central do planejamento, separado das chaves dos widgets.

O Streamlit apaga do session_state a chave de todo widget que nao foi desenhado
numa execucao (por exemplo, ao trocar de aba). Por isso o preenchimento fica em
st.session_state["plan"] e cada widget e carregado de la antes de ser desenhado.
Nenhum widget recebe value=/index= fixo.
"""
import streamlit as st

PLANO = "plan"
GERACAO = "plano_geracao"      # muda a cada limpeza, para recriar as tabelas
TABELAS = "plano_tabelas"      # base congelada de cada st.data_editor
PEDINDO = "plano_pedindo_limpar"


def iniciar():
    if PLANO not in st.session_state:
        st.session_state[PLANO] = {}


def _plano():
    iniciar()
    return st.session_state[PLANO]


def valor(nome, padrao=None, depende_de=None):
    """Valor preenchido pelo MSL ou o padrao, se nao houver (ou se a origem mudou)."""
    entrada = _plano().get(nome)
    if entrada is None or entrada[0] != depende_de:
        return padrao
    return entrada[1]


def preenchido(nome):
    """Valor digitado pelo MSL, qualquer que seja a origem; None se nunca digitado."""
    entrada = _plano().get(nome)
    return None if entrada is None else entrada[1]


def definir(nome, novo, depende_de=None):
    _plano()[nome] = (depende_de, novo)


def esquecer(nome):
    _plano().pop(nome, None)


def saneado(atual, padrao, opcoes):
    """Descarta selecoes que deixaram de existir nas opcoes."""
    if isinstance(atual, (list, tuple)):
        return [item for item in atual if item in opcoes]
    return atual if atual in opcoes else padrao


def campo(widget, rotulo, chave, padrao, *, nome=None, depende_de=None, opcoes=None, **kwargs):
    """Desenha um widget ligado ao armazenamento central.

    nome: entrada no armazenamento (padrao: a propria chave); duas abas com o
    mesmo nome compartilham o valor.
    depende_de: quando muda, o valor digitado e descartado e vale o novo padrao.
    """
    nome = nome or chave
    entrada = _plano().get(nome)
    if entrada is not None and entrada[0] != depende_de:
        esquecer(nome)
    atual = valor(nome, padrao, depende_de)
    if opcoes is not None:
        opcoes = list(opcoes)
        atual = saneado(atual, padrao, opcoes)
    if isinstance(atual, (list, tuple)):
        atual = list(atual)
    st.session_state[chave] = atual
    if atual is None:
        kwargs.setdefault("value", None)

    def gravar():
        definir(nome, st.session_state[chave], depende_de)

    posicionais = (rotulo,) if opcoes is None else (rotulo, opcoes)
    return widget(*posicionais, key=chave, on_change=gravar, **kwargs)


def compartilhado(widget, rotulo, chave, nome, padrao, **kwargs):
    """Mesmo dado editado em mais de uma aba; cada aba mantem o seu padrao inicial."""
    return campo(widget, rotulo, chave, padrao, nome=nome, **kwargs)


def espelho(widget, rotulo, chave, fonte, *, converter=float, **kwargs):
    """Widget que edita uma chave de dominio que o app tambem altera por conta propria."""
    st.session_state[chave] = converter(st.session_state[fonte])

    def gravar():
        st.session_state[fonte] = converter(st.session_state[chave])

    return widget(rotulo, key=chave, on_change=gravar, **kwargs)


def tabela(nome, dados, *, depende_de=None, ajustar=None, **kwargs):
    """st.data_editor que preserva linhas adicionadas, removidas e editadas.

    O estado do widget guarda so as edicoes sobre a base recebida; por isso a base
    fica congelada enquanto o widget existe e passa a ser a tabela salva quando ele
    precisa ser recriado.

    ajustar(antes, depois): preenchimento automatico depois de uma edicao; devolve a
    tabela ajustada (o editor e recriado com ela) ou None se nao ha o que mudar.
    """
    if TABELAS not in st.session_state:
        st.session_state[TABELAS] = {}
    controles = st.session_state[TABELAS]
    geracao = st.session_state.get(GERACAO, 0)
    controle = controles.get(nome)
    vivo = (
        controle is not None
        and controle["depende_de"] == depende_de
        and controle["chave"] is not None
        and controle["chave"] in st.session_state
    )
    if not vivo:
        guardada = valor(nome, None, depende_de)
        revisao = 1 if controle is None else controle["revisao"] + 1
        controle = {
            "base": (dados if guardada is None else guardada).copy().reset_index(drop=True),
            "depende_de": depende_de,
            "revisao": revisao,
            "chave": f"{nome}__{geracao}_{revisao}",
        }
        controles[nome] = controle
    antes = valor(nome, None, depende_de) if vivo else None
    editada = st.data_editor(controle["base"], key=controle["chave"], **kwargs)
    if ajustar is not None and antes is not None:
        ajustada = ajustar(antes, editada)
        if ajustada is not None:
            recriar_tabela(nome, ajustada, depende_de)
            st.rerun()
    definir(nome, editada.copy(), depende_de)
    return editada


def recriar_tabela(nome, dados, depende_de=None):
    """Substitui a tabela salva (ex.: colunas calculadas) e recria o editor."""
    definir(nome, dados.copy(), depende_de)
    controle = st.session_state.get(TABELAS, {}).get(nome)
    if controle is not None:
        controle["chave"] = None


def _pedir(valor_pedido):
    st.session_state[PEDINDO] = valor_pedido


def limpar(preservar=()):
    geracao = st.session_state.get(GERACAO, 0) + 1
    for chave in list(st.session_state.keys()):
        if chave not in preservar:
            del st.session_state[chave]
    st.session_state[GERACAO] = geracao
    st.session_state[PLANO] = {}


def botao_limpar(preservar=()):
    """Unica forma intencional de apagar o planejamento, sempre com confirmacao."""
    if not st.session_state.get(PEDINDO):
        st.button("🗑️ Limpar planejamento", key="plano_limpar", on_click=_pedir, args=(True,))
        return
    st.warning("Apagar todo o preenchimento desta sessão? Não é possível desfazer.")
    esquerda, direita = st.columns(2)
    esquerda.button("Confirmar limpeza", key="plano_confirmar", type="primary",
                    on_click=limpar, args=(tuple(preservar),))
    direita.button("Cancelar", key="plano_cancelar", on_click=_pedir, args=(False,))
