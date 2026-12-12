"""Rangement dans la base Notion « Veille numérique » (la boîte de veille).

Colonnes attendues (noms exacts) : Titre (titre) · Lien (URL) · Source (sélection)
· Canal (sélection) · Axe (sélection) · Publié le (date) · Collecté le (date)
· Extrait (texte) · Statut (sélection) · Identifiant (texte).

Corps de la page (ce qu'affiche la vue « À lire » en mode flux) :
  1. un encadré « À retenir » avec un pictogramme du thème (aussi icône de la page),
     pour comprendre l'info en une seconde ;
  2. deux cadres colorés : « Implication » (vert) et « Contexte » (gris : qui est l'acteur,
     antécédents, échos LinkedIn) ; tant que la tâche du matin ne les a pas écrits, les cadres
     portent des repères fixes (ATTENTE_…) qu'elle remplace ;
  3. le texte reçu (ou l'extrait du flux) et les liens cités, repliés (titres dépliables), pour ne pas
     noyer l'encadré. Ce contenu reste privé : il n'est jamais republié.
La vignette fournie par la source (flux, YouTube) devient la couverture de la page.

Ce module est isolé exprès : le jour de la migration vers Obsidian, seul ce
fichier sera remplacé (décision D5).

Bases techniques :
  - Notion se pilote par une API web : on envoie une page décrite en JSON
    (un format texte de données) à une adresse, avec la clé de l'intégration.
  - Une intégration Notion ne voit que les pages et bases qu'on lui a
    partagées (menu « … » de la base, puis « Connexions »).
  - Notion accepte environ 3 requêtes par seconde ; au-delà, il répond 429
    « trop de requêtes » avec un délai d'attente, que le robot respecte.
"""

from __future__ import annotations

import os
import re
import time

import httpx

from .modeles import Fiche
from .texte import masquer

API_PAGES = "https://api.notion.com/v1/pages"
VERSION = "2022-06-28"
TAILLE_TEXTE = 1900  # Notion refuse plus de 2000 caractères par bloc de texte
MAX_BLOCS = 100  # et plus de 100 blocs par envoi
PAUSE_S = 0.35  # environ 3 requêtes par seconde
STATUT_INITIAL = "À lire"


class ErreurNotion(RuntimeError):
    pass


def jeton() -> str:
    """La clé Notion, nettoyée des erreurs de copier-coller (« Bearer », espaces, retours à la ligne)."""
    valeur = re.sub(r"^\s*bearer\s+", "", os.environ.get("NOTION_TOKEN", ""), flags=re.I)
    return re.sub(r"[\s\"'«»]", "", valeur)


def identifiant_base() -> str:
    """Les 32 caractères hexadécimaux de la base, même si on a collé son adresse complète."""
    valeur = os.environ.get("NOTION_BASE_ID", "").strip()
    if "notion" in valeur:
        valeur = valeur.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
    # L'identifiant est à la FIN (« Veille-0123…cdef ») : chercher au début prendrait le « e » de « Veille ».
    trouve = re.search(r"[0-9a-f]{32}$", valeur.replace("-", ""), re.I)
    return trouve.group(0).lower() if trouve else ""


def configure() -> bool:
    return bool(jeton() and identifiant_base())


def _texte(valeur: str) -> list[dict[str, object]]:
    return [{"text": {"content": valeur[:TAILLE_TEXTE]}}] if valeur else []


def _paragraphe(valeur: str) -> dict[str, object]:
    return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": _texte(valeur)}}


def _titre(valeur: str) -> dict[str, object]:
    return {"object": "block", "type": "heading_3", "heading_3": {"rich_text": _texte(valeur)}}


def _titre_repliable(valeur: str, enfants: list[dict[str, object]]) -> dict[str, object]:
    """Titre dépliable : son contenu est caché tant qu'on ne clique pas dessus (100 enfants au plus)."""
    titre = {"rich_text": _texte(valeur), "is_toggleable": True, "children": enfants[:MAX_BLOCS]}
    return {"object": "block", "type": "heading_3", "heading_3": titre}


COULEUR_AXE = {
    "IA et innovation": "purple_background",
    "Numérique public": "blue_background",
    "Confiance et cadre": "yellow_background",
}
PICTO_AXE = {"IA et innovation": "💡", "Numérique public": "🏛️", "Confiance et cadre": "🛡️"}

# Pictogramme du thème : première règle dont un mot apparaît dans le titre ou la phrase « À retenir ».
# Mots entourés de \b : « IA » ne doit pas être trouvé dans « social ».
THEMES: tuple[tuple[str, str], ...] = (
    (
        "🔐",
        r"cyber|ransomware|rançongiciel|faille|vulnérabilit|piratage|nis ?2|anssi|fuites? de données|vols? de données",
    ),
    ("🤖", r"\bia\b|intelligence artificielle|\bllm\b|chatgpt|mistral|openai|claude|gemini|agents? ia|agentique"),
    ("💶", r"budget|milliard|millions? d|financ|dotation|fctva|fiscal|\bplf|€"),
    ("⚖️", r"rgpd|cnil|\bai act\b|décret|\bloi\b|juridique|conformité|sénat|assemblée|députés"),
    ("♿", r"accessibilit|handicap|inclusion|rgaa"),
    ("📊", r"\bdata\b|données|open ?data|baromètre|statistique"),
    ("☁️", r"cloud|souverain|hébergement|datacenter|centres? de données"),
    ("👤", r"nomination|nommée?|succède|prend la tête|nouveau directeur|nouvelle directrice"),
    ("📅", r"save the date|forum|congrès|salon|webinaire|rencontres?\b|candidatez|appel à projets"),
    ("📑", r"rapport|étude|enquête|guide"),
)


def picto(fiche: Fiche) -> str:
    """Le pictogramme qui dit le thème de l'info d'un coup d'œil (fonction pure)."""
    phrase = fiche.a_retenir.lower()
    if phrase.startswith("hors sujet"):
        return "🚫"
    if phrase.startswith("texte trop mince"):
        return "🫥"
    cible = f"{fiche.titre} {fiche.a_retenir}".lower()
    for emoji, motif in THEMES:
        if re.search(motif, cible):
            return emoji
    return PICTO_AXE.get(fiche.axe.value, "📰")


def decouper(phrase: str) -> tuple[str, str]:
    """« Le fait : ce que ça implique » -> (fait, implication). Coupe au dernier « : ».

    Même règle que la formule Notion « Implication » : le fait seul va dans l'encadré,
    l'implication s'affiche dans sa propre colonne (pas de doublon sur la carte).
    """
    fait, separateur, implication = phrase.rpartition(" : ")
    return (fait, implication) if separateur and fait else (phrase, "")


# Repères fixes : la tâche du matin (Claude) les remplace par la phrase « À retenir » et par le contexte.
ATTENTE_A_RETENIR = "⏳ À retenir : en attente"
ATTENTE_IMPLICATION = "Implication : en attente"
ATTENTE_CONTEXTE = "Contexte : en attente"
# Trois cadres de couleur, toujours dans cet ordre : le fait (couleur de l'axe), l'implication, le contexte.
COULEUR_IMPLICATION = "green_background"
COULEUR_CONTEXTE = "gray_background"


def cadre(texte: str, emoji: str, couleur: str, *, gras: bool = False) -> dict[str, object]:
    """Encadré Notion (callout) : icône, fond coloré, texte."""
    contenu = {
        "rich_text": [{"text": {"content": texte[:TAILLE_TEXTE]}, "annotations": {"bold": gras}}],
        "icon": {"type": "emoji", "emoji": emoji},
        "color": couleur,
    }
    return {"object": "block", "type": "callout", "callout": contenu}


def cadres_haut(fiche: Fiche, emoji: str) -> list[dict[str, object]]:
    """Les deux cadres sous l'encadré « fait » : implication (vert) et contexte (gris)."""
    implication = decouper(fiche.a_retenir)[1] if fiche.a_retenir else ""
    return [
        cadre(
            implication or ATTENTE_IMPLICATION, "👉", COULEUR_IMPLICATION, gras=True
        ),  # gras : plus lisible sur le vert
        cadre(ATTENTE_CONTEXTE, "🔎", COULEUR_CONTEXTE),
    ]


def _encadre(fiche: Fiche, emoji: str) -> dict[str, object]:
    texte = decouper(fiche.a_retenir)[0] if fiche.a_retenir else ATTENTE_A_RETENIR
    contenu = {
        "rich_text": [{"text": {"content": texte[:TAILLE_TEXTE]}, "annotations": {"bold": True}}],
        "icon": {"type": "emoji", "emoji": emoji},
        "color": COULEUR_AXE.get(fiche.axe.value, "gray_background"),
    }
    return {"object": "block", "type": "callout", "callout": contenu}


def _puce_lien(adresse: str) -> dict[str, object]:
    texte = {"text": {"content": adresse[:TAILLE_TEXTE], "link": {"url": adresse}}}
    return {"object": "block", "type": "bulleted_list_item", "bulleted_list_item": {"rich_text": [texte]}}


def _morceaux(texte: str) -> list[str]:
    """Découpe un long texte en blocs de moins de 1900 caractères, sur les fins de ligne si possible."""
    blocs, courant = [], ""
    for ligne in texte.splitlines():
        while len(ligne) > TAILLE_TEXTE:
            blocs.append(ligne[:TAILLE_TEXTE])
            ligne = ligne[TAILLE_TEXTE:]
        if len(courant) + len(ligne) + 1 > TAILLE_TEXTE:
            blocs.append(courant)
            courant = ""
        courant = f"{courant}\n{ligne}" if courant else ligne
    if courant:
        blocs.append(courant)
    return blocs


# Lignes de service des lettres d'info, inutiles à la lecture.
BRUIT = re.compile(
    r"^(lire la suite|se désabonner|désinscription|mentions légales|régie publicitaire|contact|\||"
    r"voir la version en ligne|copyright|©).{0,40}$",
    re.IGNORECASE,
)
FIN_DE_PHRASE = (".", "!", "?", "»", "…", ":", ";", '"', ")")
COURTE = 90  # caractères : en dessous, sans ponctuation finale, une ligne est un titre ou une rubrique


def _ligne(texte: str, *, gras: bool = False, gris: bool = False) -> dict[str, object]:
    morceau: dict[str, object] = {"text": {"content": texte[:TAILLE_TEXTE]}}
    if gras or gris:
        morceau["annotations"] = {"bold": gras, "color": "gray" if gris else "default"}
    return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": [morceau]}}


def mise_en_page(texte: str) -> list[dict[str, object]]:
    """Texte intégral lisible (fonction pure) : un paragraphe par ligne de fond, titres d'article
    en gras, rubriques en gris, lignes de service retirées. 100 blocs au plus (limite Notion).

    Repère : une ligne courte sans ponctuation finale est un titre ; si la ligne suivante est
    aussi courte, c'est une rubrique (ex. « Budget de l'État » au-dessus du titre de l'article).
    """
    lignes = [ligne.strip() for ligne in texte.splitlines()]
    lignes = [ligne for ligne in lignes if ligne and not BRUIT.match(ligne)]
    blocs: list[dict[str, object]] = []
    for i, ligne in enumerate(lignes):
        courte = len(ligne) <= COURTE and not ligne.endswith(FIN_DE_PHRASE)
        suivante = lignes[i + 1] if i + 1 < len(lignes) else ""
        suivante_courte = bool(suivante) and len(suivante) <= COURTE and not suivante.endswith(FIN_DE_PHRASE)
        if courte and suivante_courte:
            blocs.append(_ligne(ligne, gris=True))
        elif courte:
            blocs.append(_ligne(ligne, gras=True))
        else:
            blocs.extend(_paragraphe(m) for m in _morceaux(ligne))
    if len(blocs) > MAX_BLOCS:
        blocs = blocs[: MAX_BLOCS - 1] + [_paragraphe("… texte tronqué : voir l'e-mail d'origine (colonne Lien).")]
    return blocs


def page(fiche: Fiche, base_id: str) -> dict[str, object]:
    """La page Notion d'une fiche (fonction pure, testée sans réseau)."""
    proprietes: dict[str, object] = {
        "Titre": {"title": _texte(fiche.titre)},
        # Garde l'objet ou le titre reçu : la tâche du matin réécrit « Titre » en titre court et parlant.
        "Titre d'origine": {"rich_text": _texte(fiche.titre)},
        "Lien": {"url": fiche.lien or None},
        # Notion refuse les virgules dans une option de sélection.
        "Source": {"select": {"name": fiche.source.replace(",", " ")[:100]}},
        "Canal": {"select": {"name": fiche.canal.value}},
        "Axe": {"select": {"name": fiche.axe.value}},
        "Collecté le": {"date": {"start": fiche.collecte_le.date().isoformat()}},
        "Extrait": {"rich_text": _texte(fiche.extrait)},
        "Statut": {"select": {"name": STATUT_INITIAL}},
        "Identifiant": {"rich_text": _texte(fiche.identifiant)},
    }
    if fiche.a_retenir:
        proprietes["À retenir"] = {"rich_text": _texte(fiche.a_retenir)}
        # Range l'info dans l'onglet « Hors sujet » de Notion plutôt que dans « À lire ».
        proprietes["Hors sujet"] = {"checkbox": fiche.a_retenir.lower().startswith("hors sujet")}
    if fiche.publie_le:
        # Certains flux (ex. vie-publique.fr) annoncent une date future : la date de collecte la remplace.
        publie = min(fiche.publie_le, fiche.collecte_le.date())
        proprietes["Publié le"] = {"date": {"start": publie.isoformat()}}

    emoji = picto(fiche)
    blocs: list[dict[str, object]] = [_encadre(fiche, emoji), *cadres_haut(fiche, emoji)]
    texte = fiche.texte or fiche.extrait
    if texte:
        blocs.append(_titre_repliable("Texte reçu (privé, ne pas republier tel quel)", mise_en_page(texte)))
    if fiche.liens_cites:
        puces = [_puce_lien(lien) for lien in fiche.liens_cites[:MAX_BLOCS]]
        blocs.append(_titre_repliable("Liens cités (non ouverts par le robot)", puces))
    corps: dict[str, object] = {
        "parent": {"database_id": base_id},
        "icon": {"type": "emoji", "emoji": emoji},
        "properties": proprietes,
        "children": blocs,
    }
    if fiche.image:
        corps["cover"] = {"type": "external", "external": {"url": fiche.image}}
    return corps


class Boite:
    """La boîte de veille dans Notion. `session` est un client httpx (simulable dans les tests)."""

    def __init__(self, session: httpx.Client, base_id: str | None = None, pause_s: float = PAUSE_S) -> None:
        self.session = session
        self.base_id = base_id or identifiant_base()
        self.pause_s = pause_s

    def ranger(self, fiche: Fiche) -> None:
        entetes = {"Authorization": f"Bearer {jeton()}", "Notion-Version": VERSION}
        for tentative in range(4):
            reponse = self.session.post(API_PAGES, json=page(fiche, self.base_id), headers=entetes)
            if reponse.status_code == 429 and tentative < 3:
                attente = reponse.headers.get("Retry-After", "1")
                time.sleep(min(float(attente) if attente.replace(".", "", 1).isdigit() else 1.0, 30.0))
                continue
            if reponse.is_error:
                droits = reponse.status_code in {401, 403, 404}
                aide = " : vérifier que la base est partagée avec l'intégration" if droits else ""
                raise ErreurNotion(
                    masquer(
                        f"Notion a refusé « {fiche.titre[:60]} » ({reponse.status_code}){aide} : {reponse.text[:200]}"
                    )
                )
            time.sleep(self.pause_s)
            return
        raise ErreurNotion("Notion répond « trop de requêtes » de façon répétée")
