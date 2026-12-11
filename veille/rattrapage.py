"""Mise au nouveau format des anciennes fiches « À lire » (créées avant le 12/12/2026).

Nouveau format (voir notion.py) : cadres « fait », « Implication » et « Contexte », puis le
texte reçu et les liens cités REPLIÉS (titres dépliables). Les anciennes fiches affichaient
le texte en clair dans la vue flux « À lire » : ce module le replie.

Méthode, sans rien perdre :
  1. lire les blocs de la page ;
  2. AJOUTER d'abord les nouveaux blocs (encadré et contexte s'ils manquent, puis les
     titres dépliables qui contiennent une copie du texte) ;
  3. seulement si l'ajout a réussi, supprimer les anciens blocs de texte (Notion les garde
     dans l'historique de la page ; le texte d'origine reste aussi dans Gmail ou le flux).
Les blocs que le robot ne sait pas copier (image, tableau…) sont laissés en place.

Bases techniques :
  - L'API Notion n'insère pas de bloc en tête de page ; elle ajoute en fin de page, ou
    juste après un bloc donné (paramètre `after`). D'où l'ordre « ajouter, puis supprimer ».
  - Chaque page traitée est notée dans la mémoire du robot : elle n'est plus relue.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import httpx

from . import notion
from .memoire import Memoire
from .modeles import Axe, Canal, Fiche

API = "https://api.notion.com/v1"
AVANT = date(2026, 12, 12)  # les fiches créées à partir de cette date naissent au format à trois cadres
MAX_PAGES = 40  # par passage (environ 10 min) : chaque page demande des dizaines de requêtes, ~3 par seconde
COPIABLES = {
    "paragraph",
    "bulleted_list_item",
    "numbered_list_item",
    "quote",
    "heading_1",
    "heading_2",
    "heading_3",
}


def _texte_brut(bloc: dict[str, Any]) -> str:
    contenu = bloc.get(bloc.get("type", ""), {})
    return "".join(r.get("plain_text", "") for r in contenu.get("rich_text", []))


def _riche(bloc: dict[str, Any]) -> list[dict[str, Any]]:
    """Copie du texte (liens et gras gardés ; mentions converties en texte simple)."""
    copie = []
    for morceau in bloc.get(bloc["type"], {}).get("rich_text", [])[:100]:
        texte = {"content": morceau.get("plain_text", "")[: notion.TAILLE_TEXTE]}
        lien = morceau.get("href") or ""
        if lien.startswith(("http://", "https://")):
            texte["link"] = {"url": lien}
        annotations = {k: v for k, v in morceau.get("annotations", {}).items() if k in {"bold", "italic"} and v}
        copie.append({"text": texte, "annotations": annotations} if annotations else {"text": texte})
    return copie


def _copie(bloc: dict[str, Any]) -> dict[str, Any]:
    """Bloc simple équivalent (un titre devient un paragraphe en gras)."""
    type_ = bloc["type"]
    if type_.startswith("heading_"):
        riche = [{**r, "annotations": {"bold": True}} for r in _riche(bloc)]
        return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": riche}}
    return {"object": "block", "type": type_, type_: {"rich_text": _riche(bloc)}}


@dataclass
class Plan:
    """Ce qu'il faut faire d'une page (calculé sans réseau par `plan`)."""

    encadre: dict[str, Any] | None  # cadre « fait » déjà présent (premier bloc)
    implication: bool  # cadre « Implication » déjà présent
    contexte: bool  # cadre « Contexte » déjà présent
    contexte_ancien: dict[str, Any] | None  # ancien paragraphe « 🔎 Contexte » à mettre en cadre
    groupes: dict[str, list[dict[str, Any]]]  # texte à replier
    a_supprimer: list[str]


def _icone(bloc: dict[str, Any]) -> str:
    return str(bloc.get("callout", {}).get("icon", {}).get("emoji", "")) if bloc.get("type") == "callout" else ""


def plan(blocs: list[dict[str, Any]]) -> Plan | None:
    """Ce qu'il faut faire d'une page (fonction pure, testée sans réseau), ou None si elle est au format."""
    encadre = blocs[0] if blocs and blocs[0].get("type") == "callout" else None
    implication = any(_icone(b) == "👉" for b in blocs)
    contexte = any(_icone(b) == "🔎" for b in blocs)
    contexte_ancien = next(
        (b for b in blocs[:4] if b.get("type") == "paragraph" and _texte_brut(b).startswith("🔎")),
        None,
    )
    groupes: dict[str, list[dict[str, Any]]] = {"Texte reçu (privé, ne pas republier tel quel)": []}
    courant = next(iter(groupes))
    a_supprimer: list[str] = []
    for bloc in blocs:
        contenu = bloc.get(bloc.get("type", ""), {})
        if bloc is encadre or bloc is contexte_ancien or bloc.get("type") not in COPIABLES:
            continue
        if contenu.get("is_toggleable"):  # titre déjà dépliable : gardé tel quel, avec son contenu
            continue
        a_supprimer.append(bloc["id"])
        texte = _texte_brut(bloc)
        if bloc["type"].startswith("heading_") and texte.startswith("Texte reçu"):
            continue
        if bloc["type"].startswith("heading_") and texte.startswith("Liens cités"):
            courant = "Liens cités (non ouverts par le robot)"
            groupes.setdefault(courant, [])
            continue
        if texte.strip():
            groupes[courant].append(_copie(bloc))
    texte = next(iter(groupes))
    if groupes[texte]:  # le texte reçu est remis en page (titres en gras, rubriques en gris)
        brut = "\n".join("".join(r["text"]["content"] for r in b[b["type"]]["rich_text"]) for b in groupes[texte])
        groupes[texte] = notion.mise_en_page(brut)
    groupes = {nom: enfants for nom, enfants in groupes.items() if enfants}
    if encadre is not None and implication and contexte and not a_supprimer and contexte_ancien is None:
        return None
    return Plan(encadre, implication, contexte, contexte_ancien, groupes, a_supprimer)


def _cadre_contexte(ancien: dict[str, Any]) -> dict[str, Any]:
    """L'ancien paragraphe « 🔎 Contexte — … » devient un cadre gris (liens gardés)."""
    riche = _riche(ancien)
    if riche and riche[0]["text"]["content"].startswith("🔎"):
        riche[0]["text"]["content"] = riche[0]["text"]["content"].removeprefix("🔎").lstrip()
    return {
        "object": "block",
        "type": "callout",
        "callout": {
            "rich_text": [r for r in riche if r["text"]["content"]],
            "icon": {"type": "emoji", "emoji": "🔎"},
            "color": notion.COULEUR_CONTEXTE,
        },
    }


class Rattrapage:
    def __init__(self, session: httpx.Client, memoire: Memoire, pause_s: float = notion.PAUSE_S) -> None:
        self.session = session
        self.memoire = memoire
        self.pause_s = pause_s
        self.entetes = {"Authorization": f"Bearer {notion.jeton()}", "Notion-Version": notion.VERSION}
        self.faites = 0
        self.erreurs = 0
        self.derniere_erreur = ""

    def _appel(self, methode: str, chemin: str, json: dict[str, Any] | None = None) -> dict[str, Any]:
        for tentative in range(4):
            reponse = self.session.request(methode, f"{API}{chemin}", headers=self.entetes, json=json)
            if reponse.status_code == 429 and tentative < 3:
                time.sleep(2.0)
                continue
            time.sleep(self.pause_s)
            reponse.raise_for_status()
            resultat: dict[str, Any] = reponse.json()
            return resultat
        raise httpx.HTTPError("Notion répond « trop de requêtes » de façon répétée")

    def _pages(self) -> list[dict[str, Any]]:
        filtre = {
            "and": [
                {"property": "Statut", "select": {"equals": notion.STATUT_INITIAL}},
                {"property": "Hors sujet", "checkbox": {"equals": False}},
                {"timestamp": "created_time", "created_time": {"before": AVANT.isoformat()}},
            ]
        }
        pages, curseur = [], None
        while True:
            corps: dict[str, object] = {
                "filter": filtre,
                "sorts": [{"timestamp": "created_time", "direction": "descending"}],  # les plus récentes d'abord
                "page_size": 100,
            }
            if curseur:
                corps["start_cursor"] = curseur
            reponse = self._appel("POST", f"/databases/{notion.identifiant_base()}/query", json=corps)
            pages += reponse.get("results", [])
            curseur = reponse.get("next_cursor")
            if not reponse.get("has_more") or not curseur:
                return pages

    def _blocs(self, page_id: str) -> list[dict[str, Any]]:
        blocs, curseur = [], None
        while True:
            suite = f"&start_cursor={curseur}" if curseur else ""
            reponse = self._appel("GET", f"/blocks/{page_id}/children?page_size=100{suite}")
            blocs += reponse.get("results", [])
            curseur = reponse.get("next_cursor")
            if not reponse.get("has_more") or not curseur:
                return blocs

    def convertir(self, page: dict[str, Any]) -> None:
        proprietes = page.get("properties", {})
        a_retenir = "".join(r.get("plain_text", "") for r in proprietes.get("À retenir", {}).get("rich_text", []))
        titre = "".join(r.get("plain_text", "") for r in proprietes.get("Titre", {}).get("title", []))
        axe = (proprietes.get("Axe", {}).get("select") or {}).get("name", Axe.PUBLIC.value)
        p = plan(self._blocs(page["id"]))
        if p is None:
            return
        fiche = Fiche(titre, "", "", Canal.LETTRE, Axe(axe), None, datetime.now(UTC), a_retenir=a_retenir)
        emoji = notion.picto(fiche)
        implication, contexte = notion.cadres_haut(fiche, emoji)
        if p.contexte_ancien is not None:
            contexte = _cadre_contexte(p.contexte_ancien)
            p.a_supprimer.append(p.contexte_ancien["id"])
        cadres = ([] if p.implication else [implication]) + ([] if p.contexte else [contexte])
        repliables = [notion._titre_repliable(nom, enfants) for nom, enfants in p.groupes.items()]
        chemin = f"/blocks/{page['id']}/children"
        if p.encadre is None:
            self._appel("PATCH", chemin, json={"children": [notion._encadre(fiche, emoji), *cadres, *repliables]})
        else:
            if cadres:  # juste sous le cadre « fait » (l'API n'insère pas en tête de page)
                self._appel("PATCH", chemin, json={"children": cadres, "after": p.encadre["id"]})
            if repliables:
                self._appel("PATCH", chemin, json={"children": repliables})
        for identifiant in p.a_supprimer:
            self._appel("DELETE", f"/blocks/{identifiant}")
        if not page.get("icon"):
            self._appel("PATCH", f"/pages/{page['id']}", json={"icon": {"type": "emoji", "emoji": emoji}})

    def passer(self, maximum: int = MAX_PAGES) -> str:
        """Convertit au plus `maximum` pages ; une erreur sur une page n'arrête pas les autres."""
        try:
            pages = [p for p in self._pages() if not self.memoire.rattrapee(p["id"])]
        except httpx.HTTPError as erreur:
            return f"lecture impossible ({type(erreur).__name__})"
        for page in pages[:maximum]:
            try:
                self.convertir(page)
                self.memoire.noter_rattrapee(page["id"])
                self.faites += 1
            except (httpx.HTTPError, ValueError, KeyError) as erreur:
                self.erreurs += 1
                self.derniere_erreur = f"{type(erreur).__name__} : {erreur}"[:150]
        restantes = max(len(pages) - self.faites, 0)
        bilan = f"{self.faites} fiche(s) mise(s) au nouveau format, {self.erreurs} erreur(s), {restantes} restante(s)"
        return f"{bilan} ; dernière erreur : {self.derniere_erreur}" if self.erreurs else bilan
