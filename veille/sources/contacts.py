"""Profils à suivre repérés dans les posts LinkedIn (décision D13).

Dans les posts lus par Apify, on regarde les personnes : l'auteur du post et,
si Apify les renvoie, les auteurs des commentaires. Une personne devient une
fiche « À suivre » dans la base « Profils LinkedIn — Veille Réseau » si son titre
LinkedIn (la ligne sous son nom, ex. « Chef de projet SI chez Ville de Lyon »)
la rattache à une cible de Zineb :
  - collectivité (mairie, métropole, département, région, intercommunalité…) ;
  - DSI publique (systèmes d'information / numérique dans un organisme public) ;
  - conseil public (cabinet connu, ou consultant « secteur public ») ;
  - employeur où Zineb a postulé (base « Suivi Candidatures », colonne « Entité »).

Pas de doublon : une personne déjà présente dans la base (même nom ou même lien)
n'est jamais recréée. Tout ici est une fonction pure, testée sans réseau ; les
appels à Notion sont dans linkedin.Lecteur.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..texte import nettoyer_lien, normaliser_titre

# Mots (déjà normalisés : minuscules, sans accents) qui rattachent un titre à une cible.
COLLECTIVITE = (
    "mairie",
    "ville de",
    "ville d",
    "commune",
    "metropole",
    "eurometropole",
    "conseil departemental",
    "conseil regional",
    "departement de",
    "region bourgogne franche comte",
    "communaute d agglomeration",
    "agglomeration",
    "agglo",
    "communaute de communes",
    "communaute urbaine",
    "collectivite",
    "collectivites",
    "epci",
    "centre de gestion",
    "syndicat mixte",
    "sdis",
    "grand chalon",
)
PUBLIC = COLLECTIVITE + (
    "ministere",
    "administration",
    "services de l etat",
    "prefecture",
    "fonction publique",
    "service public",
    "secteur public",
    "chu",
    "hopital",
    "gip",
    "etablissement public",
    "dinum",
    "anssi",
    "anct",
    "caisse des depots",
    "banque des territoires",
    "france travail",
    "urssaf",
    "cnam",
    "secretariat general",
)
NUMERIQUE = (
    "dsi",
    "dsn",
    "dnum",
    "dsin",
    "systemes d information",
    "systeme d information",
    "numerique",
    "transformation digitale",
    "transformation numerique",
    "si",
    "rssi",
    "cio",
    "cdo",
    "data",
)
CONSEIL = ("consultant", "consultante", "conseil", "manager", "associe", "associee", "partner", "directeur de mission")
SECTEUR_PUBLIC = ("secteur public", "public sector", "acteurs publics", "collectivites", "sphere publique")


@dataclass(frozen=True, slots=True)
class Personne:
    nom: str
    url: str  # adresse propre du profil (/in/…)
    titre: str  # la ligne sous le nom sur LinkedIn
    role: str  # « auteur » ou « commentaire »
    post_url: str
    post_auteur: str


@dataclass(frozen=True, slots=True)
class Contact:
    nom: str
    url: str
    poste: str
    organisation: str
    raison: str


def _contient(texte: str, mots: Iterable[str]) -> str:
    """Le premier mot trouvé (comparaison sur mots entiers, sans accents), ou vide."""
    cadre = f" {texte} "
    for mot in mots:
        mot_n = normaliser_titre(mot)
        if mot_n and f" {mot_n} " in cadre:
            return mot
    return ""


def decouper_titre(titre: str) -> tuple[str, str]:
    """(poste, organisation) à partir de « Poste chez Organisation | autre chose »."""
    titre = re.sub(r"\s+", " ", titre).strip()
    morceaux = re.split(r"\s+(?:chez|at|@)\s+", titre, maxsplit=1, flags=re.I)
    if len(morceaux) == 2:
        poste, reste = morceaux
        organisation = re.split(r"\s+[|·•–—-]\s+|\s*\|\s*", reste, maxsplit=1)[0]
        return poste.strip(" ,|-"), organisation.strip(" ,|-")
    poste = re.split(r"\s*\|\s*", titre, maxsplit=1)[0]
    return poste.strip(" ,|-"), ""


def raison_cible(titre: str, cabinets: Iterable[str], employeurs: Iterable[str]) -> str:
    """Pourquoi ce titre correspond à une cible ; vide sinon."""
    t = normaliser_titre(titre)
    if not t:
        return ""
    for employeur in employeurs:
        employeur_n = normaliser_titre(employeur)
        if len(employeur_n) >= 4 and f" {employeur_n} " in f" {t} ":
            return f"employeur où tu as postulé ({employeur})"
    cabinet = _contient(t, cabinets)
    if cabinet:
        return f"conseil public ({cabinet})"
    if _contient(t, CONSEIL) and (mot := _contient(t, SECTEUR_PUBLIC)):
        return f"conseil public (« {mot} »)"
    numerique, public = _contient(t, NUMERIQUE), _contient(t, PUBLIC)
    if numerique and public:
        return f"DSI publique (« {numerique} » + « {public} »)"
    collectivite = _contient(t, COLLECTIVITE)
    if collectivite:
        return f"collectivité (« {collectivite} »)"
    return ""


def _texte(*valeurs: Any) -> str:
    for valeur in valeurs:
        if isinstance(valeur, str) and valeur.strip():
            return valeur.strip()
    return ""


def _personne_de(brut: Any, role: str, post_url: str, post_auteur: str) -> Personne | None:
    from .linkedin import adresse_profil  # import ici : linkedin importe déjà ce module

    if not isinstance(brut, dict):
        return None
    url = adresse_profil(_texte(brut.get("linkedinUrl"), brut.get("url"), brut.get("profileUrl")))
    if "/in/" not in url:  # une page entreprise n'est pas une personne à contacter
        return None
    nom = _texte(brut.get("name"), f"{brut.get('firstName') or ''} {brut.get('lastName') or ''}")
    titre = _texte(brut.get("position"), brut.get("headline"), brut.get("info"), brut.get("occupation"))
    if not nom:
        return None
    return Personne(nom, url, titre, role, post_url, post_auteur)


def personnes(items: list[dict[str, Any]]) -> list[Personne]:
    """Auteurs des posts et des commentaires renvoyés par Apify."""
    posts: dict[str, tuple[str, str]] = {}  # identifiant du post -> (lien, auteur)
    trouvees: list[Personne] = []
    for item in items:
        if isinstance(item, dict) and item.get("type", "post") == "post":
            auteur = item.get("author") if isinstance(item.get("author"), dict) else {}
            lien = nettoyer_lien(_texte(item.get("linkedinUrl")))
            nom_auteur = _texte(auteur.get("name")) if isinstance(auteur, dict) else ""
            posts[str(item.get("id") or "")] = (lien, nom_auteur)
            if personne := _personne_de(auteur, "auteur", lien, nom_auteur):
                trouvees.append(personne)
    for item in items:
        if not (isinstance(item, dict) and item.get("type") == "comment"):
            continue
        brut_post = item.get("post") if isinstance(item.get("post"), dict) else {}
        post_id = str(item.get("postId") or (brut_post.get("id") if isinstance(brut_post, dict) else "") or "")
        lien, nom_auteur = posts.get(post_id, (nettoyer_lien(_texte(item.get("postUrl"), item.get("linkedinUrl"))), ""))
        auteur = item.get("actor") or item.get("author") or item.get("commenter")
        if personne := _personne_de(auteur, "commentaire", lien, nom_auteur):
            trouvees.append(personne)
    return trouvees


def selectionner(
    trouvees: list[Personne],
    noms_connus: set[str],
    liens_connus: set[str],
    cabinets: Iterable[str],
    employeurs: Iterable[str],
    ignorer: Iterable[str],
    plafond: int,
) -> list[Contact]:
    """Les nouvelles fiches à créer, sans doublon (nom ou lien déjà connus), au plus `plafond`."""
    cabinets, employeurs = tuple(cabinets), tuple(employeurs)
    noms = set(noms_connus) | {normaliser_titre(n) for n in ignorer}
    liens = set(liens_connus)
    contacts: list[Contact] = []
    for p in trouvees:
        nom_n = normaliser_titre(p.nom)
        if nom_n in noms or p.url in liens:
            continue
        raison = raison_cible(p.titre, cabinets, employeurs)
        if not raison:
            continue
        poste, organisation = decouper_titre(p.titre)
        if p.role == "auteur":
            origine = f"auteur d'un post : {p.post_url}"
        else:
            origine = f"commentaire sous un post de {p.post_auteur or 'un profil suivi'} : {p.post_url}"
        contacts.append(
            Contact(p.nom, p.url, poste[:200], organisation[:200], f"Repéré par le robot · {raison} · {origine}"[:1900])
        )
        noms.add(nom_n)
        liens.add(p.url)
        if len(contacts) >= plafond:
            break
    return contacts
