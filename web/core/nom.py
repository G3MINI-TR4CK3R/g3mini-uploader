"""Le nom et la version affichés, définis ici et nulle part ailleurs dans le web.

Sans aucun import : le lanceur le lit avant la création du virtualenv.
"""
NOM = "G3MINI Uploader"
# Aussi dans pyproject.toml et Dockerfile, qui ne peuvent pas lire ce fichier (test_docker.py)
VERSION = "1.0.0"
