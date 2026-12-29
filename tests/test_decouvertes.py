from veille.memoire import Memoire
from veille.sources import contacts as d


def auteur(nom, slug, titre="Consultant"):
    return {"name": nom, "linkedinUrl": f"https://www.linkedin.com/in/{slug}/", "position": titre}


ITEMS = [
    {
        "type": "post",
        "id": "p1",
        "linkedinUrl": "https://www.linkedin.com/posts/p1",
        "author": auteur("Romy Alula", "romy"),
        "mentions": [auteur("Lea Data", "lea", "Data officer")],
    },
    {
        "type": "post",
        "id": "p2",
        "linkedinUrl": "https://www.linkedin.com/posts/p2",
        "author": auteur("Alex Martin", "alex"),
        "quotedPost": {"author": auteur("Lea Data", "lea", "Data officer")},
    },
    {"type": "comment", "postId": "p1", "actor": auteur("Lea Data", "lea", "Data officer")},
    {"type": "comment", "postId": "p1", "actor": auteur("Romy Alula", "romy")},  # l'auteur qui se répond : ignoré
    {"type": "comment", "postId": "p2", "actor": auteur("Max Unique", "max")},
]


def test_liens_reseau():
    liens = d.liens_reseau(ITEMS)
    natures = sorted((lien.suivi, lien.autre.nom, lien.nature) for lien in liens)
    assert natures == [
        ("Alex Martin", "Lea Data", "citation"),
        ("Alex Martin", "Max Unique", "commentaire"),
        ("Romy Alula", "Lea Data", "commentaire"),
        ("Romy Alula", "Lea Data", "mention"),
    ]


def test_decouvertes_via_la_memoire():
    memoire = Memoire()
    liens = d.liens_reseau(ITEMS)
    lignes = [
        (lien.suivi, lien.autre.url, lien.autre.nom, lien.autre.titre, lien.nature, lien.autre.post_url)
        for lien in liens
    ]
    memoire.noter_liens(lignes, "2026-12-12")
    memoire.noter_liens(lignes, "2026-12-12")  # relu : pas compté deux fois
    voisins = d.voisins(memoire.liens_depuis("2026-10-13"))
    lea = next(v for v in voisins if v.nom == "Lea Data")
    assert lea.total == 3 and lea.resume() == "Romy Alula (2), Alex Martin (1)"
    proposes = d.decouvertes(voisins, noms_connus=set(), liens_connus=set(), ignorer=["Camille Exemple"], plafond=10)
    assert [c.nom for c in proposes] == ["Lea Data"]  # Max : 1 seule interaction, pas proposé
    assert "en lien avec Romy Alula (2), Alex Martin (1)" in proposes[0].raison
    assert d.decouvertes(voisins, set(), {lea.url}, [], 10) == []  # déjà dans la base : jamais recréé


def test_cibles_privees():
    """Les organismes propres à l'utilisatrice viennent de la liste privée, pas du code public."""
    from veille.sources.contacts import raison_cible

    titre = "Cheffe de projet SI au Grand Exemple"
    assert raison_cible(titre, (), ()) == ""
    assert raison_cible(titre, (), (), cibles=("Grand Exemple",)) == "collectivité (« Grand Exemple »)"
