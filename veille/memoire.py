"""La mémoire du robot : un petit fichier SQLite.

Elle retient :
  - les infos déjà rangées dans Notion, pour ne jamais les envoyer deux fois ;
  - pour chaque flux, ce que le site a répondu la dernière fois (ETag,
    Last-Modified), pour lui demander ensuite « quoi de neuf depuis ? ».

Bases techniques :
  - SQLite est une base de données tenue dans un seul fichier, sans serveur.
    Python la sait lire et écrire sans bibliothèque supplémentaire.
  - Sur GitHub, ce fichier est gardé d'un passage à l'autre par le cache des
    Actions (voir .github/workflows/veille.yml).

Deux filtres de doublons, dans l'ordre :
  1. même identifiant (lien nettoyé, ou identifiant de l'e-mail) ;
  2. même titre normalisé vu dans les 30 derniers jours, pour les flux et
     vidéos seulement (le même article repris par deux sites). Les lettres et
     les posts LinkedIn ne sont pas comparés sur leur titre : « La lettre de la
     semaine » revient chaque semaine avec un contenu différent.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .modeles import Canal, Fiche
from .texte import normaliser_titre

FENETRE_TITRE_JOURS = 30
TITRE_MIN = 20  # un titre très court (« Édito ») n'est pas assez distinctif pour dédoublonner
OUBLI_JOURS = 365
SANS_TITRE = frozenset({Canal.LETTRE, Canal.LINKEDIN})  # dédoublonnés sur leur identifiant seulement


class Memoire:
    def __init__(self, chemin: Path | str = ":memory:") -> None:
        if str(chemin) != ":memory:":
            Path(chemin).parent.mkdir(parents=True, exist_ok=True)
        self.base = sqlite3.connect(str(chemin))
        self._creer_tables()

    def _creer_tables(self) -> None:
        self.base.executescript(
            """
            CREATE TABLE IF NOT EXISTS vues (
                identifiant TEXT PRIMARY KEY, titre TEXT NOT NULL, source TEXT NOT NULL,
                canal TEXT NOT NULL, vue_le TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS vues_titre ON vues (titre);
            CREATE TABLE IF NOT EXISTS http (
                url TEXT PRIMARY KEY, etag TEXT NOT NULL, modifie_le TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS rattrapees (page_id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS journal (cle TEXT PRIMARY KEY, valeur TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS liens (
                suivi TEXT NOT NULL, autre_url TEXT NOT NULL, autre_nom TEXT NOT NULL,
                autre_titre TEXT NOT NULL, nature TEXT NOT NULL, post TEXT NOT NULL, jour TEXT NOT NULL,
                PRIMARY KEY (suivi, autre_url, nature, post));
            """
        )

    @classmethod
    def copie(cls, chemin: Path) -> Memoire:
        """Copie en mémoire vive de la vraie mémoire, pour un passage d'essai : il voit les
        doublons réels, mais ce qu'il fait disparaît à la fin (le fichier n'est jamais modifié)."""
        memoire = cls()
        if chemin.is_file():
            source = sqlite3.connect(f"{chemin.resolve().as_uri()}?mode=ro", uri=True)
            try:
                source.backup(memoire.base)
            finally:
                source.close()
            memoire._creer_tables()  # une ancienne mémoire n'a pas les tables récentes
        return memoire

    def fermer(self) -> None:
        self.base.close()

    def deja_vue(self, fiche: Fiche) -> bool:
        if self.base.execute("SELECT 1 FROM vues WHERE identifiant = ?", (fiche.identifiant,)).fetchone():
            return True
        titre = normaliser_titre(fiche.titre)
        if fiche.canal in SANS_TITRE or len(titre) < TITRE_MIN:
            return False
        depuis = (datetime.now(UTC) - timedelta(days=FENETRE_TITRE_JOURS)).isoformat()
        return (
            self.base.execute(
                "SELECT 1 FROM vues WHERE titre = ? AND canal NOT IN (?, ?) AND vue_le >= ?",
                (titre, Canal.LETTRE.value, Canal.LINKEDIN.value, depuis),
            ).fetchone()
            is not None
        )

    def retenir(self, fiche: Fiche) -> None:
        """À appeler SEULEMENT après un envoi réussi : en cas d'échec, l'info sera retentée au passage suivant."""
        self.base.execute(
            "INSERT OR REPLACE INTO vues VALUES (?, ?, ?, ?, ?)",
            (
                fiche.identifiant,
                normaliser_titre(fiche.titre),
                fiche.source,
                fiche.canal.value,
                datetime.now(UTC).isoformat(),
            ),
        )
        self.base.commit()

    def validateurs(self, url: str) -> tuple[str, str]:
        ligne = self.base.execute("SELECT etag, modifie_le FROM http WHERE url = ?", (url,)).fetchone()
        return (ligne[0], ligne[1]) if ligne else ("", "")

    def noter_validateurs(self, url: str, etag: str, modifie_le: str) -> None:
        self.base.execute("INSERT OR REPLACE INTO http VALUES (?, ?, ?)", (url, etag, modifie_le))
        self.base.commit()

    def oublier_validateurs(self, url: str) -> None:
        self.base.execute("DELETE FROM http WHERE url = ?", (url,))
        self.base.commit()

    def rattrapee(self, page_id: str) -> bool:
        """La fiche Notion a-t-elle déjà été mise au nouveau format (voir rattrapage.py) ?"""
        return self.base.execute("SELECT 1 FROM rattrapees WHERE page_id = ?", (page_id,)).fetchone() is not None

    def noter_rattrapee(self, page_id: str) -> None:
        self.base.execute("INSERT OR IGNORE INTO rattrapees VALUES (?)", (page_id,))
        self.base.commit()

    def valeur(self, cle: str) -> str:
        """Petite note persistante du robot (ex. date du dernier passage LinkedIn), vide si absente."""
        ligne = self.base.execute("SELECT valeur FROM journal WHERE cle = ?", (cle,)).fetchone()
        return str(ligne[0]) if ligne else ""

    def noter(self, cle: str, valeur: str) -> None:
        self.base.execute("INSERT OR REPLACE INTO journal VALUES (?, ?)", (cle, valeur))
        self.base.commit()

    def noter_liens(self, liens: list[tuple[str, str, str, str, str, str]], jour: str) -> None:
        """Interactions LinkedIn (suivi, url, nom, titre, nature, post) ; un même lien n'est compté qu'une fois."""
        self.base.executemany(
            "INSERT OR IGNORE INTO liens VALUES (?, ?, ?, ?, ?, ?, ?)", [(*lien, jour) for lien in liens]
        )
        self.base.commit()

    def liens_depuis(self, jour: str) -> list[tuple[str, str, str, str]]:
        """(suivi, url, nom, titre) des interactions notées depuis `jour` (AAAA-MM-JJ)."""
        lignes = self.base.execute(
            "SELECT suivi, autre_url, autre_nom, autre_titre FROM liens WHERE jour >= ?", (jour,)
        ).fetchall()
        return [(str(a), str(b), str(c), str(d)) for a, b, c, d in lignes]

    def menage(self) -> int:
        """Oublie les infos de plus d'un an (la base reste petite). Renvoie le nombre de lignes retirées."""
        limite = (datetime.now(UTC) - timedelta(days=OUBLI_JOURS)).isoformat()
        retirees = self.base.execute("DELETE FROM vues WHERE vue_le < ?", (limite,)).rowcount
        self.base.commit()
        return retirees
