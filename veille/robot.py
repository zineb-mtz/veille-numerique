"""Le chef d'orchestre : un passage complet du robot de veille.

    python -m veille.robot           passage normal (range dans Notion)
    python -m veille.robot --essai   passage d'essai : rien n'est envoyé ni retenu

Déroulé :
  1. lire et vérifier la liste des sources (arrêt immédiat si elle est fausse) ;
  2. lire chaque flux RSS / YouTube, l'un après l'autre ;
  3. lire les lettres d'information du libellé Gmail ;
  4. lire les posts LinkedIn des profils suivis (via Apify, rotation sur 7 jours) ;
  5. écarter les doublons, ranger le reste dans Notion ;
  6. publier le bilan de santé.

Aucune IA ici : la collecte est mécanique et gratuite (décision D3).
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import httpx

from . import config as configuration
from . import notion, rattrapage, reseau, resume
from .memoire import SANS_TITRE, TITRE_MIN, Memoire
from .modeles import Canal, Fiche
from .sante import Bilan
from .sources import flux as lecteur_flux
from .sources import gmail, linkedin
from .texte import maintenant, masquer, normaliser_titre

DONNEES = configuration.RACINE / "donnees"


def collecter_flux(
    cfg: configuration.Config, session: httpx.Client, memoire: Memoire, bilan: Bilan
) -> dict[str, tuple[list[Fiche], tuple[str, str]]]:
    """Lit chaque flux. Renvoie, par adresse de flux : (fiches, validateurs à retenir si tout est rangé)."""
    resultats: dict[str, tuple[list[Fiche], tuple[str, str]]] = {}
    reglages = cfg.reglages
    for source in cfg.flux:
        etag, modifie_le = memoire.validateurs(source.url)
        try:
            reponse = reseau.telecharger(
                session, source.url, etag=etag, modifie_le=modifie_le, taille_max=reglages.taille_max_octets
            )
            if reponse.inchangee:
                bilan.noter(source.nom, "rien de neuf", "le site confirme : aucune nouveauté (304)")
                continue
            fiches = lecteur_flux.lire(
                reponse.contenu,
                source,
                bilan.debut,
                reglages.fraicheur_jours,
                source.maximum or reglages.max_par_source,
            )
        except (reseau.ErreurReseau, lecteur_flux.FluxIllisible) as erreur:
            bilan.noter(source.nom, "erreur", masquer(str(erreur))[:200])
            continue
        except Exception as erreur:  # bug ou cas imprévu sur UNE source : signalé, le passage continue
            bilan.noter(source.nom, "erreur", masquer(f"{type(erreur).__name__} : {erreur}")[:200])
            continue
        bilan.noter(source.nom, "ok", f"{len(fiches)} info(s) récente(s) dans le flux")
        resultats[source.url] = (fiches, (reponse.etag, reponse.modifie_le))
    return resultats


def passage(
    cfg: configuration.Config,
    session: httpx.Client,
    memoire: Memoire,
    boite: notion.Boite | None,
    lire_boite: gmail.LireBoite | None = None,
    resumeur: resume.Resumeur | None = None,
    lecteur_linkedin: linkedin.Lecteur | None = None,
) -> Bilan:
    """Un passage complet. `boite` vaut None en mode essai. Testable avec de faux sites et une fausse boîte."""
    bilan = Bilan(debut=maintenant(), essai=boite is None)
    par_flux = collecter_flux(cfg, session, memoire, bilan)
    lettres, sante_gmail = gmail.collecter(cfg, bilan.debut, lire_boite)
    for nom, detail in sante_gmail.items():
        etat = "erreur" if detail.startswith(("ERREUR", "non configuré")) else ("info" if "libellé" in nom else "ok")
        bilan.noter(nom, etat, detail)

    a_traiter: list[tuple[str, Fiche]] = [(url, f) for url, (fiches, _) in par_flux.items() for f in fiches]
    a_traiter += [("gmail", f) for f in lettres]
    if lecteur_linkedin is not None:
        try:
            posts, detail = lecteur_linkedin.collecter(bilan.debut.date(), bilan.debut)
            bilan.noter("LinkedIn (Apify)", "ok", detail)
            a_traiter += [("linkedin", f) for f in posts]
        except (linkedin.ErreurLinkedIn, httpx.HTTPError, ValueError) as erreur:
            lecteur_linkedin.lus = []  # rien n'est marqué « lu » : les profils seront relus demain
            bilan.noter("LinkedIn (Apify)", "erreur", masquer(str(erreur))[:200])
    incomplets: set[str] = set()  # flux dont une info n'a pas pu être rangée
    vus_ce_passage: set[str] = set()
    titres_ce_passage: set[str] = set()
    nouvelles_par_source: dict[str, int] = defaultdict(int)

    for origine, fiche in a_traiter:
        titre = normaliser_titre(fiche.titre)
        if (
            fiche.identifiant in vus_ce_passage
            or memoire.deja_vue(fiche)
            or (fiche.canal not in SANS_TITRE and len(titre) >= TITRE_MIN and titre in titres_ce_passage)
        ):
            bilan.doublons += 1
            continue
        vus_ce_passage.add(fiche.identifiant)
        titres_ce_passage.add(titre)
        bilan.nouvelles += 1
        nouvelles_par_source[fiche.source] += 1
        if boite is None:
            # Le journal des Actions d'un dépôt public est lisible par tous : pas de nom de personne suivie.
            if fiche.canal is Canal.LINKEDIN:
                print(f"[essai] {fiche.canal.value} · (post d'un profil suivi, détail masqué)")
            else:
                print(f"[essai] {fiche.canal.value} · {fiche.source} · {fiche.titre}")
            continue
        if bilan.erreur_rangement:
            incomplets.add(origine)
            continue
        if resumeur is not None:
            fiche = replace(fiche, a_retenir=resumeur.phrase(fiche))
        try:
            boite.ranger(fiche)
        except (notion.ErreurNotion, httpx.HTTPError) as erreur:
            bilan.erreur_rangement = masquer(str(erreur))[:300]
            incomplets.add(origine)
            continue
        memoire.retenir(fiche)  # seulement après un rangement réussi
        bilan.rangees += 1

    if resumeur is not None:
        ecrites = bilan.rangees - resumeur.echecs
        detail = f"{max(ecrites, 0)} phrase(s) écrite(s)"
        if resumeur.echecs:
            detail += f", {resumeur.echecs} échec(s) : {masquer(resumeur.derniere_erreur)[:150]}"
        bilan.noter("Mistral · À retenir", "info", detail)

    if boite is not None:
        # Un flux n'est marqué « lu jusqu'ici » que si toutes ses infos ont été rangées.
        # Sinon, au passage suivant, il sera relu en entier (les doublons seront écartés).
        for url, (_, (etag, modifie_le)) in par_flux.items():
            if url in incomplets:
                memoire.oublier_validateurs(url)
            elif etag or modifie_le:
                memoire.noter_validateurs(url, etag, modifie_le)
        memoire.menage()
        if lecteur_linkedin is not None and "linkedin" not in incomplets and not bilan.erreur_rangement:
            try:
                lecteur_linkedin.noter_lus(bilan.debut.date())
            except (linkedin.ErreurLinkedIn, httpx.HTTPError) as erreur:
                bilan.noter("LinkedIn · dates", "erreur", masquer(str(erreur))[:200])
    if lecteur_linkedin is not None and lecteur_linkedin.items and lecteur_linkedin.reglages.contacts:
        try:
            _, detail = lecteur_linkedin.contacts(bilan.debut.date(), memoire)
            bilan.noter("LinkedIn · profils à suivre", "ok", detail)
        except (linkedin.ErreurLinkedIn, httpx.HTTPError, ValueError) as erreur:
            bilan.noter("LinkedIn · profils à suivre", "erreur", masquer(str(erreur))[:200])
    for ligne in bilan.lignes:
        if ligne.source in nouvelles_par_source:
            ligne.detail += f" · {nouvelles_par_source[ligne.source]} nouvelle(s)"
    return bilan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Robot de veille sur le numérique (collecte).")
    parser.add_argument("--essai", action="store_true", help="passage d'essai : rien n'est envoyé ni retenu")
    parser.add_argument("--sources", type=Path, help="fichier de sources (par défaut config/ puis config.exemple/)")
    args = parser.parse_args(argv)

    try:
        cfg = configuration.charger(args.sources)
    except configuration.ErreurConfig as erreur:
        print(f"ERREUR de configuration : {erreur}", file=sys.stderr)
        return 2

    essai = args.essai or not notion.configure()
    if essai and not args.essai:
        print("Notion non configuré (NOTION_TOKEN / NOTION_BASE_ID) : passage d'essai.")
    chemin = DONNEES / "memoire.sqlite"
    memoire = Memoire.copie(chemin) if essai else Memoire(chemin)
    try:
        with reseau.client(cfg.reglages.delai_s) as session:
            boite = None if essai else notion.Boite(session)
            resumeur = resume.Resumeur(session) if boite is not None and resume.configure() else None
            # Le robot passe toutes les 2 heures, mais LinkedIn (Apify, payant) une seule fois par jour :
            # la rotation « 1/7 des profils par jour » reste vraie.
            aujourdhui = datetime.now(UTC).date().isoformat()
            linkedin_du_jour = linkedin.configure() and memoire.valeur("linkedin_jour") != aujourdhui
            lecteur = linkedin.Lecteur(session, cfg.linkedin, essai=boite is None) if linkedin_du_jour else None
            bilan = passage(cfg, session, memoire, boite, resumeur=resumeur, lecteur_linkedin=lecteur)
            if lecteur is not None and boite is not None:
                memoire.noter("linkedin_jour", aujourdhui)
            if boite is not None:  # anciennes fiches « À lire » : texte replié (une quarantaine par passage)
                print("Rattrapage :", rattrapage.Rattrapage(session, memoire).passer())
    finally:
        memoire.fermer()
    bilan.publier(DONNEES)
    return 1 if bilan.echec else 0


if __name__ == "__main__":
    sys.exit(main())
