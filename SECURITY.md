# Sécurité

🇫🇷 Français · [🇬🇧 English](SECURITY.en.md)

## Ce que ce dépôt ne contient volontairement pas

- aucun secret, clé ou jeton ;
- aucun identifiant de base Notion, aucune adresse e-mail réelle ;
- aucune liste personnelle (profils suivis, employeurs, organismes ciblés) : elle vit dans la
  liste privée `config/sources.toml`, donnée au robot par le secret `SOURCES_TOML` ;
- aucune donnée collectée (textes, posts, mémoire du robot).

## Modèle de menace (résumé)

| Menace | Hypothèse | Parade |
|---|---|---|
| Fausse lettre d'info (usurpation d'un expéditeur listé) | Possible : un filtre Gmail range par adresse « De » | DMARC valide exigé, ou signature DKIM du domaine affiché ; SPF seul refusé |
| Texte piégé pour une IA (« ignore tes consignes… ») | Possible dans un post ou une lettre | Collecte sans IA ; texte encadré comme donnée pour Mistral ; réponse réduite à une ligne jamais exécutée |
| Fuite d'un secret | Erreur humaine, message d'erreur bavard | Secrets donnés à la seule étape du robot ; valeurs masquées (`masquer`) ; gitleaks sur tout l'historique ; push protection |
| Lecture du cache par un workflow de pull request | Possible sur un dépôt public | Mémoire chiffrée (GPG, AES-256) avec `MEMOIRE_CLE` ; sans la clé, le passage s'arrête |
| Journaux publics (onglet Actions) | Lisibles par tous sur un dépôt public | Seulement des compteurs ; aucun nom de profil suivi, même en essai |
| Dépendance ou action piégée | Possible | Empreintes figées, actions épinglées par SHA, pip-audit, Dependabot avec 7 jours de délai |
| Flux XML ou réponse géante | Possible | defusedxml, taille plafonnée après décompression, délai maximal, https obligatoire |
| Mot de passe d'application Gmail volé | Faible, mais impact large | Voir « À faire dans les réglages » : boîte dédiée |

## À faire dans les réglages (hors code)

1. **`MEMOIRE_CLE`** : créer ce secret (longue phrase aléatoire, 30 caractères ou plus, gardée
   aussi dans un gestionnaire de mots de passe). Le robot refuse de tourner sans elle.
2. **Boîte Gmail dédiée à la veille** : un mot de passe d'application ouvre TOUTE la boîte.
   Une adresse réservée aux lettres d'info limite l'impact d'une fuite.
3. **Adresse e-mail privée sur GitHub** : Settings → Emails → « Keep my email addresses private »
   et « Block command line pushes that expose my email ». Sinon, les fusions faites sur le site
   publient l'adresse principale du compte dans l'historique.
4. **Protection de `main`** : pull request obligatoire, contrôles « Contrôles » au vert,
   pas de suppression ni de réécriture forcée.
5. **Actions → General** : « Require approval for all external contributors » pour les pull
   requests venues d'un fork.
6. **Alertes et correctifs Dependabot** : activer « Dependabot security updates ».
7. Authentification à deux facteurs sur GitHub, Notion, Google, Apify et Mistral.

## Signaler un problème

Ouvrir une issue **sans** journaux bruts, adresses ni configuration réelle.
