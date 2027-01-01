"""L'image Docker tourne en Python 3.11 : le code ne doit rien utiliser de plus récent."""
import ast
import re
import tokenize
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[2]
FICHIERS = [RACINE / "start_web.py", *(f for d in ("common", "moteur", "unit3dup", "view", "web")
                                       for f in sorted((RACINE / d).rglob("*.py")))]


def _guillemet(texte: str) -> str:
    texte = texte.lstrip("rRbBfFuU")
    return texte[:3] if texte[:3] in ('"""', "'''") else texte[:1]


def _refuses(fichier: Path) -> list:
    """f-strings refusées avant Python 3.12 : même guillemet ou antislash dans une expression."""
    debut, fin = getattr(tokenize, "FSTRING_START", None), getattr(tokenize, "FSTRING_END", None)
    if debut is None:
        return []       # Python 3.11 ou moins : ast.parse suffit
    pile, lignes = [], []
    with open(fichier, encoding="utf-8") as f:
        for t in tokenize.generate_tokens(f.readline):
            if t.type == fin:
                pile.pop()
            elif t.type in (debut, tokenize.STRING):
                g = _guillemet(t.string)
                if any(g[0] == p[0] and (len(p) == 1 or len(g) == 3) for p in pile) or (
                        pile and t.type == tokenize.STRING and "\\" in t.string):
                    lignes.append(t.start[0])
                if t.type == debut:
                    pile.append(g)
    return lignes


def test_version_de_l_image():
    assert re.search(r"FROM python:3\.11", (RACINE / "Dockerfile").read_text(encoding="utf-8"))


@pytest.mark.parametrize("fichier", FICHIERS, ids=lambda f: str(f.relative_to(RACINE)))
def test_code_lisible_par_python_3_11(fichier):
    ast.parse(fichier.read_text(encoding="utf-8"), feature_version=(3, 11))
    assert _refuses(fichier) == []


@pytest.mark.parametrize("code, bon", [
    ("f'{x[\"a\"]}'", True), ("f'{x['a']}'", False), ("f\"{'\\n'.join(x)}\"", False), ('f"""{x["a"]}"""', True),
])
def test_le_controle_voit_les_f_strings_recentes(tmp_path, code, bon):
    if not hasattr(tokenize, "FSTRING_START"):
        pytest.skip("Python 3.12 requis")
    (tmp_path / "a.py").write_text(code + "\n", encoding="utf-8")
    assert (_refuses(tmp_path / "a.py") == []) is bon
