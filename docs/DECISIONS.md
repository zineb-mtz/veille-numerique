# Journal des décisions

Chaque décision, sa date et sa raison. Le dossier projet complet est l'artefact
« Veille sur le numérique — principes ».

| N° | Date | Décision | Raison |
|---|---|---|---|
| D1 | 23/11/2026 | S'inspirer de la méthode de Romy Alula et des dépôts Latest-developments, radar et veilleur ; tech-news-digest seulement pour ses astuces | Reprendre ce qui marche, sans dépendre d'un outil tiers |
| D2 | 23/11/2026 | Trois axes adaptés au secteur public : IA et innovation, Numérique public, Confiance et cadre | Une veille IA sans angle collectivités ressemblerait à mille autres |
| D3 | 23/11/2026 | Collecte sans IA ; l'IA n'arrive qu'au tri et à l'analyse (voir D10) | Gratuité, et le jugement de l'IA réservé à ce qui a passé un filtre (leçon de career-ops) |
| D4 | 23/11/2026 | Robot sur GitHub Actions ; transcription YouTube sur le NAS (plus tard) | YouTube bloque les transcriptions depuis les serveurs cloud (Azure) |
| D5 | 23/11/2026 | Boîte de veille dans Notion, module isolé | Migration prévue vers Obsidian : seul `notion.py` changera |
| D7 | 24/11/2026 | Un passage par jour jusqu'à la démo du 1er décembre, puis le dimanche | Avoir assez de recul pour la démo |
| D8 | 23/11/2026 | Instagram par l'API officielle de Meta (après le MVP) | Lecture sans API interdite par les conditions d'Instagram |
| D9 | 23/11/2026 | Le robot choisit les vidéos (chaînes suivies, puis recherche par mots-clés) | Libérer le temps de sélection |
| D10 | 25/11/2026 | Phrase « À retenir » par info, écrite par Mistral (offre gratuite), facultative | Un titre ne dit pas ce qu'il faut comprendre ; Mistral : fournisseur français, argument de souveraineté. Offre gratuite : textes possiblement utilisés pour l'entraînement, donc contenus publics seulement |
| D11 | 25/11/2026 | CERT-FR retiré des sources | Alertes techniques quotidiennes, hors besoin ; les grandes fuites arrivent par les lettres d'info |
| D12 | 06/12/2026 | Posts LinkedIn des profils suivis lus par Apify (acteur harvestapi/linkedin-profile-posts, sans cookie), rotation quotidienne : chaque profil une fois par semaine ; liste des profils dans Notion (case « Veille posts ») ; le robot reste quotidien | Le fil LinkedIn est la source la plus riche, mais l'automatiser avec le compte de l’utilisatrice l'exposerait à un blocage ; sans compte, aucun risque pour lui. Coût faible (environ 2 $ les 1 000 posts), tri sans IA avant rangement |
| D13 | 07/12/2026 | Profils à suivre repérés dans les posts LinkedIn : auteurs et commentateurs dont le titre les rattache à une cible (collectivité, DSI publique, conseil public, employeur où l’utilisatrice a postulé) deviennent des fiches « À suivre » dans « Profils LinkedIn — Veille Réseau » ; pas de doublon (nom ou lien) ; 10 par jour au plus ; rien en essai | Élargir le réseau à partir des conversations des profils déjà suivis, sans action sur LinkedIn : le robot propose, l’utilisatrice décide qui contacter. Correspondance par mots du titre, sans IA |
| D14 | 29/12/2026 | Audit de sécurité : authenticité des lettres par DMARC ou DKIM aligné (SPF seul refusé) ; mémoire du robot chiffrée dans le cache ; aucun nom de profil suivi dans les journaux ; cibles personnelles déplacées dans la liste privée ; permissions GitHub à zéro par défaut ; délai de 7 jours sur Dependabot | Dépôt public : journaux, cache et code sont lisibles ; un filtre Gmail par adresse « De » laissait passer une usurpation sans DMARC |
| T1 | 24/11/2026 | Même boîte Gmail et mêmes clés que la veille emploi pour le MVP ; libellé dédié « Veille numérique » | Aller vite ; nouvelles clés dédiées plus tard pour réduire l'impact d'une fuite |
| T2 | 24/11/2026 | Réglages en TOML (comme la veille emploi) plutôt qu'en YAML | Lisible, lu par Python sans dépendance |
| T3 | 24/11/2026 | Une page Notion par lettre d'information (texte complet + liens cités), pas une par article | Les formats des lettres varient trop pour découper chaque article de façon fiable dans le MVP |
| T4 | 24/11/2026 | Un flux n'est marqué « lu » que si toutes ses infos ont été rangées | Une panne Notion ne doit jamais faire perdre d'info |
