"""Lecture des posts LinkedIn : rotation, tri, faux Notion et faux Apify. Aucun appel réseau."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from veille.config import LinkedIn, lire
from veille.memoire import Memoire
from veille.modeles import Axe, Canal
from veille.robot import passage
from veille.sources import linkedin
from veille.sources.contacts import decouper_titre, personnes, raison_cible, selectionner
from veille.sources.linkedin import Lecteur, Profil, adresse_profil, choisir, trier

from .conftest import MAINTENANT
from .test_robot import FauxNotion

AUJOURDHUI = MAINTENANT.date()
BASE = "0123456789abcdef0123456789abcdef"
CANDIDATURES = "fedcba9876543210fedcba9876543210"


@pytest.fixture(autouse=True)
def environnement(monkeypatch):
    monkeypatch.setenv("APIFY_TOKEN", "jeton-de-test-apify")
    monkeypatch.setenv("NOTION_PROFILS_ID", f"https://www.notion.so/Profils-{BASE}?v=1")
    monkeypatch.setenv("NOTION_TOKEN", "ntn_secret123")
    monkeypatch.setenv("NOTION_CANDIDATURES_ID", CANDIDATURES)
    monkeypatch.setattr("veille.robot.maintenant", lambda: MAINTENANT)
    monkeypatch.setattr("veille.notion.PAUSE_S", 0)


def profil(nom: str, jours: int | None, url: str = "") -> Profil:
    derniere = None if jours is None else AUJOURDHUI - timedelta(days=jours)
    return Profil(f"page-{nom}", nom, url or f"https://www.linkedin.com/in/{nom.lower()}/", derniere)


def post(auteur: str, texte: str, jours: int = 1, likes: int = 0, ident: str = "") -> dict:
    horodatage = datetime(AUJOURDHUI.year, AUJOURDHUI.month, AUJOURDHUI.day, tzinfo=UTC) - timedelta(days=jours)
    return {
        "type": "post",
        "id": ident or f"{auteur}-{jours}-{likes}",
        "linkedinUrl": f"https://www.linkedin.com/posts/{auteur}_{ident or jours}?utm_source=share",
        "content": texte,
        "author": {"name": auteur.title(), "linkedinUrl": f"https://www.linkedin.com/in/{auteur}"},
        "postedAt": {"timestamp": int(horodatage.timestamp() * 1000)},
        "engagement": {"likes": likes, "comments": 0, "shares": 0},
    }


LONG_IA = "Retour d'expérience : notre collectivité déploie une IA pour répondre aux usagers. " * 2
LONG_HORS = "Très heureux d'annoncer mon nouveau poste dans une belle entreprise de logistique, merci à tous ! " * 2


def test_adresse_profil():
    assert adresse_profil("https://fr.linkedin.com/in/jean-dupont?trk=x") == "https://www.linkedin.com/in/jean-dupont/"
    assert adresse_profil("https://www.linkedin.com/company/dinum/posts/") == "https://www.linkedin.com/company/dinum/"
    assert adresse_profil("https://linkedin.evil.com/in/x") == ""
    assert adresse_profil("https://www.linkedin.com/feed/") == ""
    assert adresse_profil("pas une adresse") == ""


def test_rotation_un_septieme_par_jour_jamais_lus_d_abord():
    profils = [profil(f"P{i}", 7 - (i % 7)) for i in range(12)] + [profil("Nouveau", None)]
    choisis = choisir(profils, AUJOURDHUI, plafond=30)
    assert len(choisis) == 2  # 13 profils / 7 jours, arrondi au-dessus
    assert choisis[0].nom == "Nouveau"


def test_rotation_profil_lu_recemment_attend():
    assert choisir([profil("A", 2), profil("B", 6)], AUJOURDHUI, plafond=30) == []
    assert [p.nom for p in choisir([profil("A", 7)], AUJOURDHUI, plafond=30)] == ["A"]


def test_rotation_plafond_de_cout():
    profils = [profil(f"P{i}", None) for i in range(700)]
    assert len(choisir(profils, AUJOURDHUI, plafond=30)) == 30


def test_semaine_complete_chaque_profil_lu_une_fois():
    profils = [profil(f"P{i:02d}", None) for i in range(20)]
    lus: dict[str, int] = {}
    for jour in range(7):
        aujourdhui = AUJOURDHUI + timedelta(days=jour)
        for p in choisir(profils, aujourdhui, plafond=30):
            lus[p.nom] = lus.get(p.nom, 0) + 1
            profils = [Profil(x.page_id, x.nom, x.url, aujourdhui) if x == p else x for x in profils]
    assert len(lus) == 20 and set(lus.values()) == {1}


def test_tri_mots_cles_reactions_et_plafond():
    profils = [profil("alice", None), profil("bob", None)]
    items = [
        post("alice", LONG_IA, likes=3, ident="a1"),
        post("alice", LONG_HORS, likes=5, ident="a2"),  # ni mot-clé ni réactions : écarté
        post("bob", LONG_HORS, likes=500, ident="b1"),  # beaucoup de réactions : gardé
        post("bob", "Bravo !", likes=900, ident="b2"),  # trop court : écarté
        post("bob", LONG_IA, jours=20, ident="b3"),  # trop ancien : écarté
        {"type": "comment", "content": LONG_IA},  # pas un post : ignoré
    ]
    fiches, ecartes = trier(items, profils, LinkedIn(), AUJOURDHUI, MAINTENANT)
    assert [f.cle for f in fiches] == ["a1", "b1"]  # le post avec mots-clés passe en premier
    assert ecartes == 3
    premiere = fiches[0]
    assert premiere.canal is Canal.LINKEDIN and premiere.axe is Axe.IA
    assert premiere.source == "LinkedIn · alice" and premiere.titre.startswith("alice : Retour")
    assert "utm_source" not in premiere.lien
    _, ecartes = trier(items, profils, LinkedIn(max_par_jour=1), AUJOURDHUI, MAINTENANT)
    assert ecartes == 4


def test_axe_du_post():
    assert linkedin.axe_du_post("Une cyberattaque et le RGPD") is Axe.CONFIANCE
    assert linkedin.axe_du_post("L'IA générative en mairie") is Axe.IA
    assert linkedin.axe_du_post("La dématérialisation des démarches") is Axe.PUBLIC


def test_config_section_linkedin():
    cfg = lire({"flux": [{"nom": "a", "url": "https://a.fr/f", "axe": "IA"}], "linkedin": {"max_par_jour": 5}})
    assert cfg.linkedin.max_par_jour == 5
    with pytest.raises(ValueError, match="max_par_jour"):
        lire({"flux": [{"nom": "a", "url": "https://a.fr/f", "axe": "IA"}], "linkedin": {"max_par_jour": 0}})


def page_profil(nom: str, url: str, derniere: str | None) -> dict:
    return {
        "id": f"page-{nom}",
        "properties": {
            "Nom": {"title": [{"plain_text": nom}]},
            "Profil LinkedIn": {"url": url},
            "Dernière extraction": {"date": {"start": derniere} if derniere else None},
        },
    }


class FauxServices:
    """Simule Notion (base des profils) et Apify."""

    def __init__(self, posts: list[dict], apify_statut: int = 200) -> None:
        self.posts = posts
        self.apify_statut = apify_statut
        self.entree_apify: dict | None = None
        self.dates: dict[str, str] = {}
        self.creees: list[dict] = []

    def __call__(self, requete: httpx.Request) -> httpx.Response:
        url = str(requete.url)
        if url == f"https://api.notion.com/v1/databases/{BASE}/query":
            pages = [
                page_profil("alice", "https://www.linkedin.com/in/alice", None),
                page_profil("bob", "https://www.linkedin.com/in/bob", "2026-11-20"),
                page_profil("cassé", "https://exemple.fr/pas-linkedin", None),
            ]
            if "filter" not in json.loads(requete.content):  # toute la base : profils non suivis compris
                pages.append(page_profil("Déjà Connue", "https://www.linkedin.com/in/autre-lien", None))
            return httpx.Response(200, json={"results": pages, "has_more": False})
        if url == f"https://api.notion.com/v1/databases/{CANDIDATURES}/query":
            entite = {"Entité": {"rich_text": [{"plain_text": "Ville de Lyon"}]}}
            return httpx.Response(200, json={"results": [{"properties": entite}], "has_more": False})
        if url == "https://api.notion.com/v1/pages" and requete.method == "POST":
            self.creees.append(json.loads(requete.content))
            return httpx.Response(200, json={"id": "nouvelle"})
        if url.startswith("https://api.apify.com/"):
            assert requete.headers["Authorization"] == "Bearer jeton-de-test-apify"
            self.entree_apify = json.loads(requete.content)
            if self.apify_statut != 200:
                return httpx.Response(self.apify_statut, text="quota dépassé")
            return httpx.Response(200, json=self.posts)
        if url.startswith("https://api.notion.com/v1/pages/") and requete.method == "PATCH":
            corps = json.loads(requete.content)
            self.dates[url.rsplit("/", 1)[-1]] = corps["properties"]["Dernière extraction"]["date"]["start"]
            return httpx.Response(200, json={})
        return httpx.Response(404)


def test_passage_complet_avec_linkedin(cfg):
    services = FauxServices([post("alice", LONG_IA, ident="a1")])
    session = httpx.Client(transport=httpx.MockTransport(services))
    boite = FauxNotion()
    lecteur = Lecteur(session, cfg.linkedin)
    bilan = passage(cfg, session, Memoire(), boite, lambda libelle, jours: [], lecteur_linkedin=lecteur)
    assert any(t.startswith("alice : ") for t in boite.rangees)
    assert services.entree_apify is not None
    assert services.entree_apify["targetUrls"] == ["https://www.linkedin.com/in/alice/"]  # 2 profils valides / 7 → 1
    assert services.entree_apify["includeReposts"] is False
    assert services.dates == {"page-alice": AUJOURDHUI.isoformat()}
    ligne = next(lg for lg in bilan.lignes if lg.source == "LinkedIn (Apify)")
    assert ligne.etat == "ok" and "1 sans adresse LinkedIn valide" in ligne.detail


def test_essai_ne_note_aucune_date(cfg):
    services = FauxServices([post("alice", LONG_IA, ident="a1")])
    session = httpx.Client(transport=httpx.MockTransport(services))
    passage(
        cfg,
        session,
        Memoire(),
        None,
        lambda libelle, jours: [],
        lecteur_linkedin=Lecteur(session, cfg.linkedin, essai=True),
    )
    assert services.entree_apify is not None and services.dates == {}


def test_panne_apify_non_bloquante_et_secret_masque(cfg):
    services = FauxServices([], apify_statut=402)
    session = httpx.Client(transport=httpx.MockTransport(services))
    boite = FauxNotion()
    lecteur = Lecteur(session, cfg.linkedin)
    bilan = passage(cfg, session, Memoire(), boite, lambda libelle, jours: [], lecteur_linkedin=lecteur)
    ligne = next(lg for lg in bilan.lignes if lg.source == "LinkedIn (Apify)")
    assert ligne.etat == "erreur" and "402" in ligne.detail and "jeton-de-test" not in ligne.detail
    assert services.dates == {}  # profils relus demain


def test_echec_rangement_aucune_date_notee(cfg):
    services = FauxServices([post("alice", LONG_IA, ident="a1")])
    session = httpx.Client(transport=httpx.MockTransport(services))
    lecteur = Lecteur(session, cfg.linkedin)
    passage(cfg, session, Memoire(), FauxNotion(echoue_apres=0), lambda libelle, jours: [], lecteur_linkedin=lecteur)
    assert services.dates == {}


def test_configure(monkeypatch):
    assert linkedin.configure()
    assert linkedin.identifiant_profils() == BASE
    monkeypatch.delenv("APIFY_TOKEN")
    assert not linkedin.configure()


def test_date_hors_fenetre_au_premier_passage():
    vieux = post("alice", LONG_IA, jours=9, ident="v")
    fiches, _ = trier([vieux], [profil("alice", None)], LinkedIn(), AUJOURDHUI, MAINTENANT)
    assert fiches == []


# ------------------------------------------------------------ profils à suivre (D13)


def commentaire(post_id: str, nom: str, lien: str, titre: str) -> dict:
    return {"type": "comment", "postId": post_id, "actor": {"name": nom, "linkedinUrl": lien, "position": titre}}


def test_decouper_titre():
    assert decouper_titre("Chef de projet SI chez Ville de Lyon | ITIL") == ("Chef de projet SI", "Ville de Lyon")
    assert decouper_titre("DSI @ Métropole de Rouen - Normandie") == ("DSI", "Métropole de Rouen")
    assert decouper_titre("Consultante secteur public | Data") == ("Consultante secteur public", "")


def test_raison_cible():
    vide: tuple[str, ...] = ()
    assert raison_cible("Chargée de mission chez Ville de Lyon", vide, ["Ville de Lyon"]).startswith("employeur")
    assert raison_cible("Manager chez Espelia", ["Espelia"], vide).startswith("conseil public")
    assert raison_cible("Consultant senior Secteur Public", vide, vide).startswith("conseil public")
    assert raison_cible("DSI adjoint · Conseil départemental du Rhône", vide, vide).startswith("DSI publique")
    assert raison_cible("Directrice des finances, Mairie de Dijon", vide, vide).startswith("collectivité")
    assert raison_cible("Head of Sales EMEA region chez Salesforce", vide, vide) == ""
    assert raison_cible("Directeur du département marketing", vide, vide) == ""
    assert raison_cible("", vide, vide) == ""


def test_detection_sans_doublon_et_plafond():
    items = [
        post("alice", LONG_IA, ident="p1"),
        commentaire("p1", "Jeanne Martin", "https://www.linkedin.com/in/jeanne", "DSI chez Métropole de Lyon"),
        commentaire("p1", "Déjà Connue", "https://www.linkedin.com/in/x", "DSI chez Métropole de Lyon"),  # nom connu
        commentaire("p1", "Autre Nom", "https://www.linkedin.com/in/alice", "Mairie de Lyon"),  # lien connu
        commentaire("p1", "Paul Privé", "https://www.linkedin.com/in/paul", "Commercial chez Leroy Merlin"),
        commentaire("p1", "Jeanne Martin", "https://www.linkedin.com/in/jeanne", "DSI chez Métropole de Lyon"),
        commentaire("p1", "Moi Même", "https://www.linkedin.com/in/moi", "Cheffe de projet, Mairie de X"),
        commentaire("p1", "Une Entreprise", "https://www.linkedin.com/company/acme", "Mairie de Lyon"),
    ]
    trouvees = personnes(items)
    assert trouvees[0].role == "auteur" and len(trouvees) == 7  # la page entreprise est ignorée
    nouveaux = selectionner(
        trouvees, {"deja connue"}, {"https://www.linkedin.com/in/alice/"}, (), (), ["Moi Même"], plafond=10
    )
    assert [c.nom for c in nouveaux] == ["Jeanne Martin"]
    contact = nouveaux[0]
    assert contact.organisation == "Métropole de Lyon" and contact.poste == "DSI"
    assert "commentaire sous un post de Alice" in contact.raison and "DSI publique" in contact.raison
    autres = [commentaire("p1", f"Agent {i}", f"https://www.linkedin.com/in/a{i}", "Mairie de Lyon") for i in range(5)]
    assert len(selectionner(personnes(autres), set(), set(), (), (), (), plafond=2)) == 2


def test_passage_cree_les_profils_a_suivre(cfg):
    items = [
        post("alice", LONG_IA, ident="a1"),
        commentaire(
            "a1", "Jeanne Martin", "https://www.linkedin.com/in/jeanne", "Chargée de mission chez Ville de Lyon"
        ),
        commentaire("a1", "Déjà Connue", "https://www.linkedin.com/in/nouveau-lien", "DSI chez Métropole de Lyon"),
    ]
    services = FauxServices(items)
    session = httpx.Client(transport=httpx.MockTransport(services))
    bilan = passage(
        cfg,
        session,
        Memoire(),
        FauxNotion(),
        lambda libelle, jours: [],
        lecteur_linkedin=Lecteur(session, cfg.linkedin),
    )
    assert services.entree_apify is not None and services.entree_apify["scrapeComments"] is True
    assert services.entree_apify["maxComments"] == 5
    assert len(services.creees) == 1
    proprietes = services.creees[0]["properties"]
    assert services.creees[0]["parent"] == {"database_id": BASE}
    assert proprietes["Nom"]["title"][0]["text"]["content"] == "Jeanne Martin"
    assert proprietes["Action"] == {"select": {"name": "À suivre"}}
    assert proprietes["Organisation"]["rich_text"][0]["text"]["content"] == "Ville de Lyon"
    assert proprietes["Profil LinkedIn"] == {"url": "https://www.linkedin.com/in/jeanne/"}
    assert (
        "employeur où tu as postulé (Ville de Lyon)" in proprietes["Raison du suivi"]["rich_text"][0]["text"]["content"]
    )
    assert proprietes["Date ajout"] == {"date": {"start": AUJOURDHUI.isoformat()}}
    ligne = next(lg for lg in bilan.lignes if lg.source == "LinkedIn · profils à suivre")
    assert ligne.etat == "ok" and "1 nouveau(x)" in ligne.detail


def test_essai_ne_cree_aucun_profil(cfg):
    items = [
        post("alice", LONG_IA, ident="a1"),
        commentaire("a1", "Jeanne", "https://www.linkedin.com/in/j", "Mairie de Lyon"),
    ]
    services = FauxServices(items)
    session = httpx.Client(transport=httpx.MockTransport(services))
    bilan = passage(
        cfg,
        session,
        Memoire(),
        None,
        lambda libelle, jours: [],
        lecteur_linkedin=Lecteur(session, cfg.linkedin, essai=True),
    )
    assert services.creees == []
    ligne = next(lg for lg in bilan.lignes if lg.source == "LinkedIn · profils à suivre")
    assert "essai : rien créé" in ligne.detail and "1 nouveau(x)" in ligne.detail


def test_contacts_desactives(cfg):
    services = FauxServices([post("alice", LONG_IA, ident="a1")])
    session = httpx.Client(transport=httpx.MockTransport(services))
    reglages = replace(cfg.linkedin, contacts=False)
    bilan = passage(
        cfg, session, Memoire(), FauxNotion(), lambda libelle, jours: [], lecteur_linkedin=Lecteur(session, reglages)
    )
    assert services.entree_apify is not None and services.entree_apify["scrapeComments"] is False
    assert "maxComments" not in services.entree_apify
    assert not any(lg.source == "LinkedIn · profils à suivre" for lg in bilan.lignes)
