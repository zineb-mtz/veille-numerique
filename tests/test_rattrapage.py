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


def cadre(id_, emoji, texte):
    return bloc(id_, "callout", texte, icon={"type": "emoji", "emoji": emoji})


def test_plan_ancienne_fiche():
    p = rattrapage.plan(ANCIENNE)
    assert p.encadre is None and not p.implication and not p.contexte
    assert [len(v) for v in p.groupes.values()] == [2, 1]
    assert p.a_supprimer == ["t", "p1", "p2", "l", "b1"]  # l'image n'est pas touchée


def test_plan_fiche_deja_au_format():
    blocs = [
        cadre("c", "🔐", "Fait"),
        cadre("i", "👉", "Implication"),
        cadre("k", "🔎", "Contexte — …"),
        bloc("x", "heading_3", "Texte reçu", is_toggleable=True),
    ]
    assert rattrapage.plan(blocs) is None


def test_plan_fiche_d_hier_sans_cadres():
    # format du 11/12 : contexte en paragraphe, texte déjà replié (gardé tel quel)
    blocs = [
        cadre("c", "🔐", "Fait"),
        bloc("k", "paragraph", "🔎 Contexte — Arcom…"),
        bloc("x", "heading_3", "Texte reçu", is_toggleable=True),
    ]
    p = rattrapage.plan(blocs)
    assert p.encadre["id"] == "c" and p.contexte_ancien["id"] == "k"
    assert p.a_supprimer == [] and p.groupes == {}
    nouveau = rattrapage._cadre_contexte(p.contexte_ancien)
    assert nouveau["callout"]["rich_text"][0]["text"]["content"].startswith("Contexte")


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
            types = [b["type"] for b in corps["children"]]
            assert types == ["callout", "callout", "callout", "heading_3", "heading_3"]
            assert corps["children"][1]["callout"]["rich_text"][0]["text"]["content"] == "enjeu."  # implication
            assert corps["children"][3]["heading_3"]["is_toggleable"] is True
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
