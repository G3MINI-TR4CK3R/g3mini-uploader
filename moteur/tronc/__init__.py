"""Tronc commun, sous Linux et Windows.

Importables par le dashboard, sans lire la configuration ni créer de fichier : ``demande``,
``journal``, ``questions``, ``verrou``, ``processus``. Réservés au processus du moteur, car
ils lisent la configuration de la CLI : ``torrent``, ``envoi``, ``seed``, ``verification``,
``livraison``.
"""
