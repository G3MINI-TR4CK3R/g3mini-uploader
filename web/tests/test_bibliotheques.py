"""Les bibliothèques du dashboard sont servies par l'application, jamais de l'extérieur."""
import hashlib
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent
VENDOR = WEB / "static" / "vendor"
TEMPLATES = sorted((WEB / "templates").glob("*.html"))

# src d'un script, href d'une feuille de style, url() et @import d'une CSS, import d'un module
_EXTERIEUR = re.compile(
    r"""<script\b[^>]*\bsrc\s*=\s*["']?\s*(?:https?:)?//"""
    r"""|<link\b[^>]*\bhref\s*=\s*["']?\s*(?:https?:)?//"""
    r"""|url\(\s*["']?\s*(?:https?:)?//"""
    r"""|(?:@import|\bfrom|\bimport\s*\(|\.src\s*=)\s*["'`](?:https?:)?//""",
    re.IGNORECASE,
)


def _references():
    refs = set()
    for page in TEMPLATES:
        refs.update(re.findall(r"""["']/static/vendor/([^"'?#]+)""", page.read_text(encoding="utf-8")))
    return refs


def test_aucune_adresse_exterieure_dans_les_pages():
    fichiers = TEMPLATES + sorted((WEB / "static" / "js").glob("*.js")) \
        + sorted((WEB / "static" / "css").glob("*.css"))
    fautifs = [f.name for f in fichiers if _EXTERIEUR.search(f.read_text(encoding="utf-8"))]
    assert not fautifs


def test_csp_sans_adresse_exterieure():
    source = (WEB / "app.py").read_text(encoding="utf-8")
    csp = re.search(r"csp = \((.*?)\n        \)", source, re.DOTALL).group(1)
    assert "script-src 'self'" in csp
    assert "http" not in csp


def test_fichiers_references_presents():
    refs = _references()
    assert refs
    assert not [r for r in refs if not (VENDOR / r).is_file()]


def test_url_des_css_presentes():
    css = list(VENDOR.rglob("*.css"))
    assert css
    for feuille in css:
        for cible in re.findall(r"""url\(\s*["']?([^"')]+)""", feuille.read_text(encoding="utf-8")):
            if cible.startswith("data:"):
                continue
            assert (feuille.parent / re.split(r"[?#]", cible)[0]).is_file(), cible


def test_empreintes_du_readme():
    notees = {
        nom: empreinte for empreinte, nom in re.findall(
            r"^([0-9a-f]{64})  (\S+)$", (VENDOR / "README.md").read_text(encoding="utf-8"), re.MULTILINE)
    }
    presents = {
        f.relative_to(VENDOR).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in VENDOR.rglob("*") if f.is_file() and f != VENDOR / "README.md"
    }
    assert notees == presents


def test_licence_de_chaque_bibliotheque():
    dossiers = [d for d in VENDOR.iterdir() if d.is_dir()]
    assert dossiers
    assert not [d.name for d in dossiers if not list(d.glob("LICENSE*"))]
