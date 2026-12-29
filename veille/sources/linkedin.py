"""Posts LinkedIn des profils suivis, lus par Apify, sans le compte de l'utilisatrice (décision D12).

Déroulé, à chaque passage quotidien :
  1. lire dans Notion la base « Profils LinkedIn — Veille Réseau » : seuls les
     profils dont la case « Veille posts » est cochée sont suivis ;
  2. rotation : chaque jour, environ 1/7 de la liste, en commençant par les
     profils jamais lus ou lus il y a le plus longtemps. Chaque profil est ainsi
     lu une fois par semaine, quelle que soit la taille de la liste ;
  3. demander à Apify les posts récents de ces profils (un seul appel) ;
  4. trier SANS IA : on garde les posts qui contiennent un mot-clé ou qui ont
     beaucoup de réactions, les plus pertinents d'abord, avec un plafond par jour ;
  5. après un passage réussi, noter la date du jour dans « Dernière extraction ».

Bases techniques :
  - Apify est une plateforme qui fait tourner des « acteurs » : de petits
    programmes de collecte. L'acteur utilisé ici (harvestapi/linkedin-profile-posts)
    lit les posts publics d'une liste de profils sans cookie ni compte LinkedIn :
    son compte n'est jamais utilisé, donc jamais exposé à un blocage.
  - L'adresse « run-sync-get-dataset-items » lance l'acteur, attend la fin
    (5 minutes au plus) et renvoie directement la liste des posts en JSON.
  - Coût : environ 2 $ les 1 000 posts, facturés par Apify (pas par Claude).
"""

from __future__ import annotations

import math
import os
import re
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx

from .. import notion
from ..config import LinkedIn as Reglages
from ..memoire import Memoire
from ..modeles import Axe, Canal, Fiche, extrait
from ..texte import masquer, nettoyer_lien, normaliser_titre
from . import contacts as detection

ACTEUR = "harvestapi~linkedin-profile-posts"
API_APIFY = f"https://api.apify.com/v2/acts/{ACTEUR}/run-sync-get-dataset-items"
API_NOTION = "https://api.notion.com/v1"
DELAI_APIFY_S = 330.0  # Apify coupe l'attente à 300 s : on attend un peu plus
JOURS_ROTATION = 7
FENETRE_MAX_JOURS = 8  # jamais plus de 8 jours en arrière (pas d'avalanche au premier passage)
MAX_PROFILS_ESSAI = 3  # un passage d'essai ne lit que 3 profils (test peu coûteux)

# Rangement par axe (décision D2), par mots du post. Par défaut : Numérique public.
_AXE_IA = ("ia", "intelligence artificielle", "ia generative", "llm", "chatgpt", "mistral", "agent ia", "agents ia")
_AXE_CONFIANCE = ("cyber", "cybersecurite", "rgpd", "cnil", "souverainete", "secnumcloud", "nis2", "ransomware")


class ErreurLinkedIn(RuntimeError):
    pass


def jeton_apify() -> str:
    return re.sub(r"[\s\"'«»]", "", os.environ.get("APIFY_TOKEN", ""))


def identifiant_profils() -> str:
    """Les 32 caractères de la base des profils, même si on a collé son adresse complète."""
    valeur = os.environ.get("NOTION_PROFILS_ID", "").strip().split("?")[0].rstrip("/").rsplit("/", 1)[-1]
    trouve = re.search(r"[0-9a-f]{32}$", valeur.replace("-", ""), re.I)
    return trouve.group(0).lower() if trouve else ""


def identifiant_candidatures() -> str:
    """Base « Suivi Candidatures » (facultative) : employeurs où l'utilisatrice a postulé."""
    valeur = os.environ.get("NOTION_CANDIDATURES_ID", "").strip().split("?")[0].rstrip("/").rsplit("/", 1)[-1]
    trouve = re.search(r"[0-9a-f]{32}$", valeur.replace("-", ""), re.I)
    return trouve.group(0).lower() if trouve else ""


def configure() -> bool:
    return bool(jeton_apify() and identifiant_profils() and notion.jeton())


@dataclass(frozen=True, slots=True)
class Profil:
    page_id: str
    nom: str
    url: str
    derniere: date | None


def adresse_profil(url: str) -> str:
    """Adresse LinkedIn propre d'un profil ou d'une page entreprise ; vide si ce n'en est pas une."""
    try:
        morceaux = urlsplit(url.strip())
    except ValueError:
        return ""
    hote = (morceaux.hostname or "").lower()
    chemin = [m for m in morceaux.path.split("/") if m]
    if not (hote == "linkedin.com" or hote.endswith(".linkedin.com")) or len(chemin) < 2:
        return ""
    if chemin[0] not in {"in", "company"}:
        return ""
    return f"https://www.linkedin.com/{chemin[0]}/{chemin[1]}/"


def choisir(profils: list[Profil], aujourdhui: date, plafond: int) -> list[Profil]:
    """Les profils à lire aujourd'hui (fonction pure, testée sans réseau).

    Quota du jour = 1/7 de la liste (arrondi au-dessus). Un profil lu il y a moins
    de 7 jours attend : chaque profil est lu une fois par semaine au plus.
    """
    if not profils:
        return []
    quota = min(math.ceil(len(profils) / JOURS_ROTATION), plafond)
    eligibles = [p for p in profils if p.derniere is None or (aujourdhui - p.derniere).days >= JOURS_ROTATION]
    eligibles.sort(key=lambda p: (p.derniere or date.min, p.nom.lower()))
    return eligibles[:quota]


def _contient(texte_normalise: str, mot: str) -> bool:
    mot = normaliser_titre(mot)
    return bool(mot) and f" {mot} " in f" {texte_normalise} "


def axe_du_post(texte: str) -> Axe:
    normalise = normaliser_titre(texte)
    if any(_contient(normalise, m) for m in _AXE_CONFIANCE):
        return Axe.CONFIANCE
    if any(_contient(normalise, m) for m in _AXE_IA):
        return Axe.IA
    return Axe.PUBLIC


def _date_post(item: dict[str, Any]) -> date | None:
    poste = item.get("postedAt")
    if isinstance(poste, dict):
        horodatage = poste.get("timestamp")
        if isinstance(horodatage, int | float) and horodatage > 0:
            return datetime.fromtimestamp(horodatage / 1000, UTC).date()
        valeur = poste.get("date")
        if isinstance(valeur, str):
            try:
                return datetime.fromisoformat(valeur.replace("Z", "+00:00")).date()
            except ValueError:
                return None
    return None


def _reactions(item: dict[str, Any]) -> int:
    engagement = item.get("engagement")
    if not isinstance(engagement, dict):
        return 0
    total = 0
    for cle in ("likes", "comments", "shares"):
        valeur = engagement.get(cle)
        if isinstance(valeur, int) and valeur > 0:
            total += valeur
    return total


@dataclass(frozen=True, slots=True)
class _Candidat:
    fiche: Fiche
    mots_trouves: int
    reactions: int


def trier(
    items: list[dict[str, Any]],
    profils: list[Profil],
    reglages: Reglages,
    aujourdhui: date,
    collecte_le: datetime,
) -> tuple[list[Fiche], int]:
    """(fiches gardées, les plus pertinentes d'abord ; nombre de posts écartés). Fonction pure."""
    par_adresse = {adresse_profil(p.url): p for p in profils}
    mots = tuple(normaliser_titre(m) for m in reglages.mots_cles)
    candidats: list[_Candidat] = []
    ecartes = 0
    for item in items:
        if not isinstance(item, dict) or item.get("type", "post") != "post":
            continue
        contenu = str(item.get("content") or "").strip()
        brut_auteur = item.get("author")
        auteur: dict[str, Any] = brut_auteur if isinstance(brut_auteur, dict) else {}
        profil = par_adresse.get(adresse_profil(str(auteur.get("linkedinUrl") or "")))
        publie = _date_post(item)
        depuis = profil.derniere if profil and profil.derniere else aujourdhui - timedelta(days=FENETRE_MAX_JOURS)
        depuis = max(depuis, aujourdhui - timedelta(days=FENETRE_MAX_JOURS))
        lien = nettoyer_lien(str(item.get("linkedinUrl") or ""))
        if len(contenu) < reglages.longueur_min or not lien or (publie is not None and publie < depuis):
            ecartes += 1
            continue
        normalise = normaliser_titre(contenu)
        trouves = sum(1 for m in mots if m and f" {m} " in f" {normalise} ")
        reactions = _reactions(item)
        if not trouves and reactions < reglages.reactions_min:
            ecartes += 1
            continue
        nom = profil.nom if profil else str(auteur.get("name") or "Profil inconnu")
        premiere_ligne = next((ligne for ligne in contenu.splitlines() if ligne.strip()), contenu)
        fiche = Fiche(
            titre=f"{nom} : {extrait(premiere_ligne, 90)}",
            lien=lien,
            source=f"LinkedIn · {nom}",
            canal=Canal.LINKEDIN,
            axe=axe_du_post(contenu),
            publie_le=publie,
            collecte_le=collecte_le,
            extrait=extrait(contenu),
            texte=contenu,
            cle=str(item.get("id") or lien),
        )
        candidats.append(_Candidat(fiche, trouves, reactions))
    candidats.sort(key=lambda c: (c.mots_trouves, c.reactions), reverse=True)
    gardes = [c.fiche for c in candidats[: reglages.max_par_jour]]
    return gardes, ecartes + max(len(candidats) - reglages.max_par_jour, 0)


class Lecteur:
    """Lecture des profils (Notion) et des posts (Apify). `session` est simulable dans les tests."""

    def __init__(self, session: httpx.Client, reglages: Reglages, essai: bool = False) -> None:
        self.session = session
        self.reglages = reglages
        self.essai = essai
        self.lus: list[Profil] = []
        self.items: list[dict[str, Any]] = []

    def _notion(self, methode: str, chemin: str, corps: dict[str, Any]) -> dict[str, Any]:
        entetes = {"Authorization": f"Bearer {notion.jeton()}", "Notion-Version": notion.VERSION}
        for tentative in range(4):
            reponse = self.session.request(methode, f"{API_NOTION}{chemin}", json=corps, headers=entetes)
            if reponse.status_code == 429 and tentative < 3:
                time.sleep(1.0)
                continue
            if reponse.is_error:
                aide = (
                    " : partager la base des profils avec l'intégration"
                    if reponse.status_code in {401, 403, 404}
                    else ""
                )
                raise ErreurLinkedIn(masquer(f"Notion ({reponse.status_code}){aide} : {reponse.text[:200]}"))
            time.sleep(notion.PAUSE_S)
            resultat: dict[str, Any] = reponse.json()
            return resultat
        raise ErreurLinkedIn("Notion répond « trop de requêtes » de façon répétée")

    def profils_suivis(self) -> tuple[list[Profil], int]:
        """(profils cochés « Veille posts » avec une adresse valide ; nombre d'adresses invalides)."""
        corps: dict[str, Any] = {"filter": {"property": "Veille posts", "checkbox": {"equals": True}}, "page_size": 100}
        profils, invalides = [], 0
        while True:
            reponse = self._notion("POST", f"/databases/{identifiant_profils()}/query", corps)
            for page in reponse.get("results", []):
                proprietes = page.get("properties", {})
                titre = proprietes.get("Nom", {}).get("title", [])
                nom = "".join(t.get("plain_text", "") for t in titre).strip() or "Sans nom"
                url = adresse_profil(proprietes.get("Profil LinkedIn", {}).get("url") or "")
                valeur = (proprietes.get("Dernière extraction", {}).get("date") or {}).get("start") or ""
                try:
                    derniere = date.fromisoformat(valeur[:10]) if valeur else None
                except ValueError:
                    derniere = None
                if not url:
                    invalides += 1
                    continue
                profils.append(Profil(page["id"], nom, url, derniere))
            if not reponse.get("has_more"):
                return profils, invalides
            corps["start_cursor"] = reponse.get("next_cursor")

    def posts(self, profils: list[Profil], aujourdhui: date) -> list[dict[str, Any]]:
        plus_ancien = min((p.derniere for p in profils if p.derniere), default=None)
        limite = aujourdhui - timedelta(days=FENETRE_MAX_JOURS)
        depuis = max(plus_ancien, limite) if plus_ancien and all(p.derniere for p in profils) else limite
        entree = {
            "targetUrls": [p.url for p in profils],
            "maxPosts": self.reglages.max_posts_par_profil,
            "postedLimitDate": depuis.isoformat(),
            "includeReposts": False,
            "includeQuotePosts": True,
            "scrapeReactions": False,
            "scrapeComments": self.reglages.contacts and self.reglages.commentateurs,
        }
        if entree["scrapeComments"]:
            entree["maxComments"] = self.reglages.max_commentaires
            entree["commentsPostedLimit"] = "week"
        try:
            reponse = self.session.post(
                API_APIFY,
                json=entree,
                headers={"Authorization": f"Bearer {jeton_apify()}"},
                timeout=DELAI_APIFY_S,
            )
        except httpx.HTTPError as erreur:
            raise ErreurLinkedIn(masquer(f"Apify injoignable : {type(erreur).__name__}")) from erreur
        if reponse.is_error:
            raise ErreurLinkedIn(masquer(f"Apify a répondu {reponse.status_code} : {reponse.text[:200]}"))
        donnees = reponse.json()
        if not isinstance(donnees, list):
            raise ErreurLinkedIn("Apify : réponse inattendue (liste de posts attendue)")
        return donnees

    def collecter(self, aujourdhui: date, collecte_le: datetime) -> tuple[list[Fiche], str]:
        """(fiches à ranger ; détail pour le bilan). Lève ErreurLinkedIn en cas de panne."""
        profils, invalides = self.profils_suivis()
        plafond = MAX_PROFILS_ESSAI if self.essai else self.reglages.max_profils_par_jour
        choisis = choisir(profils, aujourdhui, plafond)
        detail = f"{len(profils)} profil(s) suivi(s), {len(choisis)} lu(s) aujourd'hui"
        if invalides:
            detail += f", {invalides} sans adresse LinkedIn valide"
        if not choisis:
            return [], detail
        items = self.posts(choisis, aujourdhui)
        fiches, ecartes = trier(items, choisis, self.reglages, aujourdhui, collecte_le)
        self.lus = choisis
        self.items = items
        return fiches, f"{detail} · {len(items)} post(s) reçu(s), {len(fiches)} gardé(s), {ecartes} écarté(s)"

    def _toutes_les_pages(self, base: str, filtre: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        corps: dict[str, Any] = {"page_size": 100}
        if filtre:
            corps["filter"] = filtre
        pages: list[dict[str, Any]] = []
        while True:
            reponse = self._notion("POST", f"/databases/{base}/query", corps)
            pages += reponse.get("results", [])
            if not reponse.get("has_more"):
                return pages
            corps["start_cursor"] = reponse.get("next_cursor")

    @staticmethod
    def _texte_propriete(propriete: dict[str, Any]) -> str:
        morceaux = propriete.get("title") or propriete.get("rich_text") or []
        return "".join(m.get("plain_text", "") for m in morceaux).strip()

    def employeurs(self) -> list[str]:
        """Les « Entité » des candidatures envoyées (jamais « À traiter ») ; vide si la base n'est pas branchée."""
        base = identifiant_candidatures()
        if not base:
            return []
        filtre = {"property": "Statut", "select": {"does_not_equal": "À traiter"}}
        noms = {
            self._texte_propriete(p.get("properties", {}).get("Entité", {}))
            for p in self._toutes_les_pages(base, filtre)
        }
        return sorted(n for n in noms if n)

    def contacts(self, aujourdhui: date, memoire: Memoire | None = None) -> tuple[list[detection.Contact], str]:
        """(nouvelles fiches « À suivre » ; détail du bilan). Crée les fiches, sauf en essai.

        Deux sources de nouveaux profils : le titre LinkedIn (cible reconnue) et, si `memoire`
        est donnée, le réseau (personnes en lien répété avec les profils suivis).
        """
        if not self.reglages.contacts or not self.items:
            return [], "aucun post lu"
        noms, liens = set(), set()
        pages_par_lien: dict[str, tuple[str, str]] = {}  # lien -> (page, « Liens réseau » actuel)
        for page in self._toutes_les_pages(identifiant_profils()):
            proprietes = page.get("properties", {})
            noms.add(normaliser_titre(self._texte_propriete(proprietes.get("Nom", {}))))
            lien = adresse_profil(proprietes.get("Profil LinkedIn", {}).get("url") or "")
            liens.add(lien)
            if lien:
                pages_par_lien[lien] = (page["id"], self._texte_propriete(proprietes.get("Liens réseau", {})))
        noms.discard("")
        liens.discard("")
        employeurs = self.employeurs()
        trouvees = detection.personnes(self.items)
        nouveaux = detection.selectionner(
            trouvees,
            noms,
            liens,
            self.reglages.cabinets,
            employeurs,
            self.reglages.ignorer,
            self.reglages.max_contacts_par_jour,
            self.reglages.cibles,
        )
        detail = f"{len(trouvees)} personne(s) vue(s), {len(nouveaux)} nouveau(x) profil(s) à suivre"
        tous: list[detection.Voisin] = []
        if memoire is not None:
            vus = detection.liens_reseau(self.items)
            memoire.noter_liens(
                [
                    (lien.suivi, lien.autre.url, lien.autre.nom, lien.autre.titre, lien.nature, lien.autre.post_url)
                    for lien in vus
                ],
                aujourdhui.isoformat(),
            )
            depuis = (aujourdhui - timedelta(days=detection.FENETRE_JOURS)).isoformat()
            tous = detection.voisins(memoire.liens_depuis(depuis))
            deja = noms | {normaliser_titre(c.nom) for c in nouveaux}
            reste = max(self.reglages.max_contacts_par_jour - len(nouveaux), 0)
            reseau = detection.decouvertes(tous, deja, liens | {c.url for c in nouveaux}, self.reglages.ignorer, reste)
            nouveaux += reseau
            detail += f" · réseau : {len(vus)} interaction(s) lue(s), {len(reseau)} découverte(s)"
        if not identifiant_candidatures():
            detail += " (employeurs non vérifiés : base des candidatures non branchée)"
        if self.essai:
            return nouveaux, detail + " (essai : rien créé)"
        par_url = {v.url: v for v in tous}
        for contact in nouveaux:
            self._notion("POST", "/pages", self._page_contact(contact, aujourdhui, par_url.get(contact.url)))
        mises_a_jour = 0
        for url, (page_id, actuel) in pages_par_lien.items():  # carte de la communauté à jour
            voisin = par_url.get(url)
            if voisin is not None and voisin.resume() != actuel:
                self._notion("PATCH", f"/pages/{page_id}", {"properties": self._proprietes_reseau(voisin)})
                mises_a_jour += 1
        if mises_a_jour:
            detail += f" · {mises_a_jour} profil(s) existant(s) : liens réseau mis à jour"
        return nouveaux, detail

    @staticmethod
    def _proprietes_reseau(voisin: detection.Voisin) -> dict[str, Any]:
        return {
            "Liens réseau": {"rich_text": [{"text": {"content": voisin.resume()[:1900]}}]},
            "Score réseau": {"number": voisin.total},
        }

    @staticmethod
    def _page_contact(
        contact: detection.Contact, aujourdhui: date, voisin: detection.Voisin | None = None
    ) -> dict[str, Any]:
        def texte(valeur: str) -> dict[str, Any]:
            return {"rich_text": [{"text": {"content": valeur}}] if valeur else []}

        proprietes: dict[str, Any] = {
            "Nom": {"title": [{"text": {"content": contact.nom[:200]}}]},
            "Action": {"select": {"name": "À suivre"}},
            "Organisation": texte(contact.organisation),
            "Poste actuel": texte(contact.poste),
            "Profil LinkedIn": {"url": contact.url},
            "Raison du suivi": texte(contact.raison),
            "Date ajout": {"date": {"start": aujourdhui.isoformat()}},
        }
        if voisin is not None:
            proprietes |= Lecteur._proprietes_reseau(voisin)
        return {"parent": {"database_id": identifiant_profils()}, "properties": proprietes}

    def noter_lus(self, aujourdhui: date) -> None:
        """Écrit la date du jour dans « Dernière extraction » des profils lus (jamais en essai)."""
        if self.essai:
            return
        for profil in self.lus:
            self._notion(
                "PATCH",
                f"/pages/{profil.page_id}",
                {"properties": {"Dernière extraction": {"date": {"start": aujourdhui.isoformat()}}}},
            )
