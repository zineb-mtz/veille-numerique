"""Profils à suivre repérés dans les posts LinkedIn (décision D13).

Dans les posts lus par Apify, on regarde les personnes : l'auteur du post et,
si Apify les renvoie, les auteurs des commentaires. Une personne devient une
fiche « À suivre » dans la base « Profils LinkedIn — Veille Réseau » si son titre
LinkedIn (la ligne sous son nom, ex. « Chef de projet SI chez Ville de Lyon »)
la rattache à une cible de l'utilisatrice :
  - collectivité (mairie, métropole, département, région, intercommunalité…) ;
  - DSI publique (systèmes d'information / numérique dans un organisme public) ;
  - conseil public (cabinet connu, ou consultant « secteur public ») ;
  - employeur où l'utilisatrice a postulé (base « Suivi Candidatures », colonne « Entité »).

Pas de doublon : une personne déjà présente dans la base (même nom ou même lien)
n'est jamais recréée.

Découvertes réseau (12/12/2026) : chaque interaction entre un profil suivi et une autre
personne (commentaire sous son post, mention, post cité) est notée dans la mémoire du
robot. Une personne en lien avec au moins 2 profils suivis, ou 3 fois avec le même, sur
60 jours, est proposée en « À suivre » même si son titre ne correspond à aucune cible :
c'est le réseau de tes profils suivis qui la désigne. La colonne « Liens réseau »
(« Romy Alula (3), Alex Martin (1) ») sert aussi à dessiner la carte de la communauté.

Tout ici est une fonction pure, testée sans réseau ; les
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


def raison_cible(titre: str, cabinets: Iterable[str], employeurs: Iterable[str], cibles: Iterable[str] = ()) -> str:
    """Pourquoi ce titre correspond à une cible ; vide sinon.

    `cibles` : organismes en plus, propres à l'utilisatrice (liste privée, réglage [linkedin] « cibles »).
    """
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
    collectivite = _contient(t, (*COLLECTIVITE, *cibles))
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
    cibles: Iterable[str] = (),
) -> list[Contact]:
    """Les nouvelles fiches à créer, sans doublon (nom ou lien déjà connus), au plus `plafond`."""
    cabinets, employeurs, cibles = tuple(cabinets), tuple(employeurs), tuple(cibles)
    noms = set(noms_connus) | {normaliser_titre(n) for n in ignorer}
    liens = set(liens_connus)
    contacts: list[Contact] = []
    for p in trouvees:
        nom_n = normaliser_titre(p.nom)
        if nom_n in noms or p.url in liens:
            continue
        raison = raison_cible(p.titre, cabinets, employeurs, cibles)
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


# ---------------------------------------------------------------- découvertes réseau

SEUIL_SUIVIS = 2  # en lien avec au moins 2 profils suivis…
SEUIL_INTERACTIONS = 3  # … ou au moins 3 interactions au total
FENETRE_JOURS = 60


@dataclass(frozen=True, slots=True)
class Lien:
    """Une interaction : `suivi` (profil de la base dont on lit les posts) ↔ `autre`."""

    suivi: str
    autre: Personne
    nature: str  # « commentaire », « mention » ou « citation »


def liens_reseau(items: list[dict[str, Any]]) -> list[Lien]:
    """Interactions visibles dans la réponse d'Apify (fonction pure)."""
    liens: list[Lien] = []
    for p in personnes(items):
        if p.role == "commentaire" and p.post_auteur and normaliser_titre(p.nom) != normaliser_titre(p.post_auteur):
            liens.append(Lien(p.post_auteur, p, "commentaire"))
    for item in items:
        if not (isinstance(item, dict) and item.get("type", "post") == "post"):
            continue
        auteur = item.get("author") if isinstance(item.get("author"), dict) else {}
        nom_auteur = _texte(auteur.get("name")) if isinstance(auteur, dict) else ""
        if not nom_auteur:
            continue
        lien_post = nettoyer_lien(_texte(item.get("linkedinUrl")))
        brut_mentions = item.get("mentions")
        mentions: list[Any] = brut_mentions if isinstance(brut_mentions, list) else []
        for brut in mentions:
            mentionne = _personne_de(brut, "mention", lien_post, nom_auteur)
            if mentionne is not None and mentionne.nom != nom_auteur:
                liens.append(Lien(nom_auteur, mentionne, "mention"))
        for cle in ("resharedPost", "quotedPost", "sharedPost"):
            cite = item.get(cle)
            if isinstance(cite, dict) and isinstance(cite.get("author"), dict):
                auteur_cite = _personne_de(cite["author"], "citation", lien_post, nom_auteur)
                if auteur_cite is not None and auteur_cite.nom != nom_auteur:
                    liens.append(Lien(nom_auteur, auteur_cite, "citation"))
    return liens


@dataclass(frozen=True, slots=True)
class Voisin:
    """Une personne vue autour des profils suivis, avec ses liens comptés."""

    nom: str
    url: str
    titre: str
    par_suivi: dict[str, int]  # profil suivi -> nombre d'interactions

    @property
    def total(self) -> int:
        return sum(self.par_suivi.values())

    def resume(self) -> str:
        """« Romy Alula (3), Alex Martin (1) » : les arêtes de la carte de communauté."""
        tries = sorted(self.par_suivi.items(), key=lambda kv: (-kv[1], kv[0]))
        return ", ".join(f"{nom} ({n})" for nom, n in tries)


def voisins(lignes: Iterable[tuple[str, str, str, str]]) -> list[Voisin]:
    """Regroupe les interactions (suivi, url, nom, titre) par personne (fonction pure)."""
    par_url: dict[str, dict[str, Any]] = {}
    for suivi, url, nom, titre in lignes:
        v = par_url.setdefault(url, {"nom": nom, "titre": titre, "par_suivi": {}})
        v["titre"] = v["titre"] or titre
        v["par_suivi"][suivi] = v["par_suivi"].get(suivi, 0) + 1
    return [Voisin(d["nom"], url, d["titre"], d["par_suivi"]) for url, d in par_url.items()]


def decouvertes(
    tous: list[Voisin], noms_connus: set[str], liens_connus: set[str], ignorer: Iterable[str], plafond: int
) -> list[Contact]:
    """Personnes à proposer : beaucoup d'interactions avec les profils suivis, pas encore dans la base."""
    exclus = set(noms_connus) | {normaliser_titre(n) for n in ignorer}
    retenus = [
        v
        for v in tous
        if (len(v.par_suivi) >= SEUIL_SUIVIS or v.total >= SEUIL_INTERACTIONS)
        and v.url not in liens_connus
        and normaliser_titre(v.nom) not in exclus
    ]
    retenus.sort(key=lambda v: (len(v.par_suivi), v.total), reverse=True)
    contacts = []
    for v in retenus[:plafond]:
        poste, organisation = decouper_titre(v.titre)
        raison = f"Découverte réseau · en lien avec {v.resume()} · {v.total} interaction(s) en {FENETRE_JOURS} jours"
        contacts.append(Contact(v.nom, v.url, poste[:200], organisation[:200], raison[:1900]))
    return contacts
