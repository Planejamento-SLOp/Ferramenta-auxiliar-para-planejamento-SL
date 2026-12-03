import base64
import re
from pathlib import Path

from streamlit.testing.v1 import AppTest

ASSETS = Path(__file__).resolve().parents[1] / "assets"
CSS = (ASSETS / "estilo.css").read_text(encoding="utf-8")


def _dashboard():
    # Roda dentro do AppTest: o fonte desta funcao vira o script, sem acentos.
    from pathlib import Path
    import mission_dashboard

    mission_dashboard.render_mission_dashboard(Path(mission_dashboard.__file__).parent / "assets")


def test_dashboard_no_longer_shows_the_two_reference_photos():
    app = AppTest.from_function(_dashboard, default_timeout=60).run()

    assert not app.exception
    assert [e.label for e in app.expander] == []
    assert any("Planejamento claro." in m.value for m in app.markdown)


def test_css_embeds_everything_and_stays_light():
    photos = ("rampa_aeronave.jpg", "queda_livre.jpg", "velame.jpg")
    embedded = len(CSS.encode()) + sum(len(base64.b64encode((ASSETS / p).read_bytes())) for p in photos)
    external = set(re.findall(r"https?://([^/\"')]+)", CSS)) - {"www.w3.org"}  # w3.org: xmlns de SVG

    assert embedded < 2_000_000
    assert external == {"fonts.googleapis.com"}
    assert "data:image/png;base64," in CSS  # marca d'agua do precursor


def test_css_uses_only_stable_selectors():
    assert ".st-emotion" not in CSS
    assert 'data-testid="column"' not in CSS  # nome antigo, nao existe no Streamlit atual


def test_photos_are_still_used_and_model_c_covers_first_and_last_tab():
    for token in ("__SLOP_RAMP_WALLPAPER__", "__SLOP_FREEFALL_WALLPAPER__", "__SLOP_CANOPY_WALLPAPER__"):
        assert token in CSS
    for position in (1, 3, 7, 8):
        assert f'[role="radiogroup"] > :nth-child({position}) input:checked' in CSS


def test_botao_de_csv_cru_das_tabelas_fica_escondido():
    # O CSV da barra das tabelas sai com virgula e nomes internos; a exportacao e em Excel.
    assert '[data-testid="stElementToolbarButton"]:has(button[aria-label="Download as CSV"])' in CSS
