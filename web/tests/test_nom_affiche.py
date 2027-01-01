"""Le nom affiché : défini une fois pour le web, l'ancien nom n'apparaît plus."""
import json
import re
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RACINE / "web"))

from core.nom import NOM  # noqa: E402

ANCIENS = re.compile(r"Unit3Dup (WEB|Dashboard|G3MINI|Settings|Einstellungen|—)"
                     r"|(Paramètres|Configuración|Impostazioni) Unit3Dup", re.IGNORECASE)


def test_ancien_nom_absent_de_ce_qui_est_affiche():
    fichiers = [RACINE / "start_web.py", RACINE / "view" / "custom_console.py",
                RACINE / "web" / "app.py", RACINE / "web" / "core" / "job.py",
                *(RACINE / "web" / "templates").glob("*.html"),
                *(RACINE / "web" / "static" / "js").glob("*.js"),
                *(RACINE / "web" / "static" / "locales").glob("*.json")]
    assert len(fichiers) > 15
    trouves = [f"{f.name} : {m.group()}" for f in fichiers
               for m in ANCIENS.finditer(f.read_text(encoding="utf-8"))]
    assert trouves == []


def test_pages_rendues_avec_le_nom(monkeypatch):
    from flask import Flask
    from routes.auth_bp import bp as auth_bp
    from routes.pages import bp as pages_bp

    app = Flask(__name__, template_folder=str(RACINE / "web" / "templates"))
    app.context_processor(lambda: {"nom": NOM, "show_logout_btn": False})
    app.register_blueprint(pages_bp)
    app.register_blueprint(auth_bp)
    client = app.test_client()
    monkeypatch.setattr("routes.auth_bp.etat_acces", lambda: "protege")
    for page in ("/", "/config", "/history", "/inventory", "/login"):
        html = client.get(page).get_data(as_text=True)
        assert f"<title>{NOM} — " in html, page
        assert html.count(NOM) == 2, page  # titre de l'onglet et barre du haut


def test_les_vraies_pages_recoivent_le_nom():
    """create_app() fournit bien ``nom`` aux gabarits."""
    source = (RACINE / "web" / "app.py").read_text(encoding="utf-8")
    assert '"nom": NOM' in source


def test_la_banniere_de_la_cli_porte_le_meme_nom():
    """La CLI n'importe rien du web : son texte doit suivre le nom."""
    source = (RACINE / "view" / "custom_console.py").read_text(encoding="utf-8")
    assert f'Text(f"{NOM}\\n' in source


def test_licence_d_origine_gardee():
    """La licence MIT demande de garder ses mentions."""
    assert "31December99" in (RACINE / "LICENSE").read_text(encoding="utf-8")


def test_titre_de_la_configuration_traduit():
    for langue in ("fr", "en", "es", "it", "de"):
        cles = json.loads((RACINE / "web" / "static" / "locales" / f"{langue}.json")
                          .read_text(encoding="utf-8"))
        assert cles["config.title"].strip()
