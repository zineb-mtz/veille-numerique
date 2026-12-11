import json

import httpx

from veille import notion, rattrapage
from veille.memoire import Memoire


def bloc(id_, type_, texte, **extra):
    contenu = {"rich_text": [{"plain_text": texte, "href": None, "annotations": {}}], **extra}
    return {"id": id_, "type": type_, type_: contenu}


ANCIENNE = [
    bloc("t", "heading_3", "Texte reçu (privé, ne pas republier tel quel)"),
    bloc("p1", "paragraph", "Premier paragraphe"),
    bloc("p2", "paragraph", "Second"),
    bloc("l", "heading_3", "Liens cités (non ouverts par le robot)"),
    bloc("b1", "bulleted_list_item", "https://a.fr"),
    {"id": "img", "type": "image", "image": {}},
]


def test_plan_ancienne_fiche():
    encadre, contexte, groupes, a_supprimer = rattrapage.plan(ANCIENNE)
    assert encadre is None and contexte is None
    assert [len(v) for v in groupes.values()] == [2, 1]
    assert a_supprimer == ["t", "p1", "p2", "l", "b1"]  # l'image n'est pas touchée


def test_plan_fiche_deja_au_format():
    blocs = [bloc("c", "callout", "Fait"), bloc("x", "heading_3", "Texte reçu", is_toggleable=True)]
    assert rattrapage.plan(blocs) is None


def test_plan_garde_encadre_et_contexte():
    blocs = [
        bloc("c", "callout", "Fait"),
        bloc("k", "paragraph", "🔎 Contexte — Arcom…"),
        bloc("p", "paragraph", "texte"),
    ]
    encadre, contexte, groupes, a_supprimer = rattrapage.plan(blocs)
    assert encadre["id"] == "c" and contexte["id"] == "k"
    assert a_supprimer == ["p"]


def test_convertir_ajoute_avant_de_supprimer(monkeypatch):
    monkeypatch.setenv("NOTION_TOKEN", "x")
    monkeypatch.setenv("NOTION_BASE_ID", "0" * 32)
    appels = []

    def api(requete: httpx.Request) -> httpx.Response:
        appels.append((requete.method, requete.url.path))
        if requete.method == "POST":
            page = {
                "id": "pg",
                "icon": None,
                "properties": {"À retenir": {"rich_text": [{"plain_text": "Une cyberattaque : enjeu."}]}},
            }
            return httpx.Response(200, json={"results": [page], "has_more": False})
        if requete.method == "GET":
            return httpx.Response(200, json={"results": ANCIENNE, "has_more": False})
        if requete.method == "PATCH" and requete.url.path.endswith("/children"):
            corps = json.loads(requete.content)
            assert corps["children"][0]["type"] == "callout"
            assert corps["children"][2]["heading_3"]["is_toggleable"] is True
        return httpx.Response(200, json={})

    memoire = Memoire()
    with httpx.Client(transport=httpx.MockTransport(api)) as session:
        bilan = rattrapage.Rattrapage(session, memoire, pause_s=0).passer()
    methodes = [m for m, _ in appels]
    assert methodes.index("PATCH") < methodes.index("DELETE")  # rien n'est supprimé avant l'ajout
    assert methodes.count("DELETE") == 5
    assert memoire.rattrapee("pg") and bilan.startswith("1 fiche")
    assert appels[-1] == ("PATCH", "/v1/pages/pg")  # icône posée
    assert notion.ATTENTE_CONTEXTE  # repère présent pour la tâche du matin
