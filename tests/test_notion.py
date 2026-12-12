import json

import httpx
import pytest

from veille import notion
from veille.modeles import Axe, Canal, Fiche

from .conftest import MAINTENANT

FICHE = Fiche(
    "Titre",
    "https://a.fr/1",
    "Mistral AI",
    Canal.RSS,
    Axe.IA,
    MAINTENANT.date(),
    MAINTENANT,
    extrait="Résumé",
    cle="https://a.fr/1",
)


def test_page_colonnes():
    page = notion.page(FICHE, "base")
    proprietes = page["properties"]
    assert proprietes["Statut"] == {"select": {"name": "À lire"}}
    assert proprietes["Canal"] == {"select": {"name": "RSS"}}
    assert proprietes["Publié le"] == {"date": {"start": "2026-11-24"}}
    assert proprietes["Identifiant"]["rich_text"][0]["text"]["content"] == FICHE.identifiant
    assert "À retenir" not in proprietes  # colonne remplie seulement si Mistral a écrit une phrase


def test_page_a_retenir():
    from dataclasses import replace

    proprietes = notion.page(replace(FICHE, a_retenir="Le fait : l'enjeu."), "base")["properties"]
    assert proprietes["À retenir"]["rich_text"][0]["text"]["content"] == "Le fait : l'enjeu."
    assert proprietes["Hors sujet"] == {"checkbox": False}
    hors_sujet = notion.page(replace(FICHE, a_retenir="Hors sujet : robotique."), "base")["properties"]
    assert hors_sujet["Hors sujet"] == {"checkbox": True}


def test_lettre_longue_decoupee_et_bornee():
    lettre = Fiche(
        "Lettre",
        "",
        "Localtis",
        Canal.LETTRE,
        Axe.PUBLIC,
        None,
        MAINTENANT,
        texte="ligne\n" * 60_000,
        liens_cites=tuple(f"https://a.fr/{i}" for i in range(50)),
        cle="mail:1",
    )
    page = notion.page(lettre, "base")
    blocs = page["children"]
    assert len(blocs) <= notion.MAX_BLOCS
    enfants = [e for b in blocs for e in b.get("heading_3", {}).get("children", [])]
    assert all(len(json.dumps(e)) < 4000 for e in enfants)  # aucun bloc au-delà de la limite Notion
    assert all(len(b["heading_3"]["children"]) <= notion.MAX_BLOCS for b in blocs if "heading_3" in b)
    assert len(json.dumps(page)) < 500_000  # taille maximale d'un envoi Notion
    assert page["properties"]["Lien"] == {"url": None}


def test_identifiant_base(monkeypatch):
    monkeypatch.setenv("NOTION_BASE_ID", "https://www.notion.so/moi/Veille-0123456789abcdef0123456789abcdef?v=1")
    assert notion.identifiant_base() == "0123456789abcdef0123456789abcdef"


def test_jeton_nettoye(monkeypatch):
    monkeypatch.setenv("NOTION_TOKEN", "  Bearer ntn_abc\n")
    assert notion.jeton() == "ntn_abc"


def test_ranger_respecte_le_429(monkeypatch):
    appels = []

    def api(requete: httpx.Request) -> httpx.Response:
        appels.append(1)
        return httpx.Response(429, headers={"Retry-After": "0"}) if len(appels) == 1 else httpx.Response(200, json={})

    boite = notion.Boite(httpx.Client(transport=httpx.MockTransport(api)), "base", pause_s=0)
    boite.ranger(FICHE)
    assert len(appels) == 2


def test_refus_sans_fuite_de_cle(monkeypatch):
    monkeypatch.setenv("NOTION_TOKEN", "ntn_tres_secret")

    def api(requete: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"bad token {requete.headers['Authorization']}")

    boite = notion.Boite(httpx.Client(transport=httpx.MockTransport(api)), "base", pause_s=0)
    with pytest.raises(notion.ErreurNotion) as erreur:
        boite.ranger(FICHE)
    assert "ntn_tres_secret" not in str(erreur.value) and "partagée" in str(erreur.value)


def test_identifiant_base_formes(monkeypatch):
    for forme in (
        "0123456789abcdef0123456789abcdef",
        "01234567-89ab-cdef-0123-456789abcdef",
        "https://www.notion.so/0123456789abcdef0123456789abcdef",
    ):
        monkeypatch.setenv("NOTION_BASE_ID", forme)
        assert notion.identifiant_base() == "0123456789abcdef0123456789abcdef"
    monkeypatch.setenv("NOTION_BASE_ID", "pas-un-identifiant")
    assert notion.identifiant_base() == ""


def test_virgule_retiree_de_la_source():
    from dataclasses import replace

    page = notion.page(replace(FICHE, source="Banque, Territoires"), "base")
    assert page["properties"]["Source"] == {"select": {"name": "Banque  Territoires"}}


def test_encadre_a_retenir_et_picto():
    from dataclasses import replace

    fiche = replace(FICHE, titre="Budget 2027", a_retenir="Le Sénat réduit la ponction : marge pour investir.")
    page = notion.page(fiche, "base")
    encadre = page["children"][0]
    assert encadre["type"] == "callout"
    assert encadre["callout"]["rich_text"][0]["text"]["content"].startswith("Le Sénat")
    assert page["icon"] == {"type": "emoji", "emoji": "💶"}
    assert notion.picto(replace(FICHE, titre="Une cyberattaque")) == "🔐"
    assert notion.picto(replace(FICHE, titre="Réforme sociale")) == "💡"  # « IA » pas trouvé dans « sociale »
    assert notion.picto(replace(FICHE, a_retenir="Hors sujet : robotique.")) == "🚫"
    assert notion.picto(replace(FICHE, titre="Former les agents publics")) == "💡"  # « agents » seul n'est pas l'IA


def test_texte_replie_et_couverture():
    from dataclasses import replace

    lettre = replace(
        FICHE, texte="ligne\n" * 10, liens_cites=("https://a.fr/x",), image="https://i.ytimg.com/vi/a/hq.jpg"
    )
    page = notion.page(lettre, "base")
    types = [b["type"] for b in page["children"]]
    assert types == ["callout", "callout", "callout", "heading_3", "heading_3"]
    assert page["children"][3]["heading_3"]["is_toggleable"] is True
    assert page["cover"]["external"]["url"].startswith("https://")


def test_decouper():
    assert notion.decouper("Budget 2027 : l'AMF chiffre 7,7 Md€ : forte contrainte.") == (
        "Budget 2027 : l'AMF chiffre 7,7 Md€",
        "forte contrainte.",
    )
    assert notion.decouper("Texte sans implication.") == ("Texte sans implication.", "")


def test_reperes_en_attente():
    page = notion.page(FICHE, "base")  # sans « À retenir » : repères pour la tâche du matin
    assert page["children"][0]["callout"]["rich_text"][0]["text"]["content"] == notion.ATTENTE_A_RETENIR
    assert page["children"][1]["callout"]["rich_text"][0]["text"]["content"] == notion.ATTENTE_IMPLICATION
    assert page["children"][2]["callout"]["rich_text"][0]["text"]["content"] == notion.ATTENTE_CONTEXTE
    assert page["children"][2]["callout"]["color"] == "gray_background"
    assert page["children"][3]["heading_3"]["is_toggleable"] is True  # l'extrait du flux est replié


def test_mise_en_page_lettre():
    texte = (
        "Budget de l'état\n"
        "Budget 2027 : le Sénat divise l'effort\n"
        "Les sénateurs ont ramené la ponction sur les collectivités à quelque 2,2 milliards d'euros, au lieu des 5,5.\n"
        "Lire la suite\n"
        "Se désabonner\n"
    )
    blocs = notion.mise_en_page(texte)
    assert len(blocs) == 3  # « Lire la suite » et « Se désabonner » retirés
    rubrique, titre, corps = (b["paragraph"]["rich_text"][0] for b in blocs)
    assert rubrique["annotations"]["color"] == "gray"
    assert titre["annotations"]["bold"] is True
    assert "annotations" not in corps
    assert len(notion.mise_en_page("ligne de fond assez longue pour un paragraphe.\n" * 300)) == notion.MAX_BLOCS


def test_implication_en_gras():
    from dataclasses import replace

    page = notion.page(replace(FICHE, a_retenir="Le fait : l'enjeu."), "base")
    texte = page["children"][1]["callout"]["rich_text"][0]
    assert texte["text"]["content"] == "l'enjeu." and texte["annotations"]["bold"] is True


def test_date_future_ramenee_a_la_collecte():
    from dataclasses import replace
    from datetime import date, timedelta

    future = FICHE.collecte_le.date() + timedelta(days=8)
    page = notion.page(replace(FICHE, publie_le=future), "base")
    assert page["properties"]["Publié le"]["date"]["start"] == FICHE.collecte_le.date().isoformat()
    assert date.fromisoformat(page["properties"]["Publié le"]["date"]["start"]) < future


def test_titre_d_origine_garde():
    page = notion.page(FICHE, "base")
    assert page["properties"]["Titre d'origine"]["rich_text"][0]["text"]["content"] == FICHE.titre[:2000]
