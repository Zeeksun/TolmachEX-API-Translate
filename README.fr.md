[English](README.md) · [Русский](README.ru.md) · [Español](README.es.md) · [Français](README.fr.md) · [简体中文](README.zh-CN.md) · [العربية](README.ar.md)

# TolmachEX 2.0.0

**Traduction littéraire avec glossaires et fiches de personnages**

Traduisez des livres entiers, harmonisez les noms dans une série et vérifiez chaque dialogue avec l’original. Corrigez le texte final à côté du brouillon et choisissez des modèles locaux ou une API externe pour les étapes compatibles.

[Télécharger Portable pour Windows 11 x64](https://github.com/Zeeksun/TolmachEX-API-Translate/releases/latest) · [Ollama](https://ollama.com/download) · [WebView2](https://developer.microsoft.com/microsoft-edge/webview2/)

## Jusqu’à 87,5 % d’erreurs d’accord en moins

Deux relecteurs ont comparé à l’aveugle et indépendamment les traductions de l’anglais vers le russe réalisées par **GPT-6 Luna High**. Le corpus comprend 48 scènes tirées de 12 mini-livres, soit 2 707 mots anglais.

| Observations | Relecteur | 1.2.1 | 2.0.0¹ | Baisse |
| --- | :---: | ---: | ---: | ---: |
| Erreurs d’accord | 1 | 8 | **1** | 87,5 % |
| Erreurs d’accord | 2 | 11 | **2** | 81,8 % |
| Problèmes majeurs et critiques | 1 | 18 | **7** | 61,1 % |
| Problèmes majeurs et critiques | 2 | 27 | **17** | 37 % |

Les deux relecteurs ont préféré la traduction de **2.0.0** pour **31 scènes** et celle de **1.2.1** pour **11 scènes**. Leurs avis ont divergé sur 6 scènes.

> ¹ Les résultats de 2.0.0 proviennent de la préversion beta.17 avec des fiches de référence pour les personnages. Les deux versions utilisaient le même glossaire. Ces chiffres concernent uniquement ce corpus. Les fiches générées automatiquement peuvent donner d’autres résultats.

![Préparer et vérifier les fiches](assets/screenshots/05-characters.jpg)

Les captures utilisent un livre fictif et des réponses simulées.

## Installation et premier démarrage

Sous Windows 11 x64, téléchargez le ZIP Portable et le fichier .sha256 de la version officielle. Vérifiez le SHA-256 du ZIP, décompressez tout dans un dossier accessible en écriture et lancez `TolmachEX.exe`. Python est inclus. Installez Microsoft Edge WebView2 Runtime si nécessaire. Choisissez votre langue près du numéro de version.

`TolmachEX-v2.0.0-Windows-x64-Portable.zip`

```powershell
Get-FileHash .\TolmachEX-v2.0.0-Windows-x64-Portable.zip -Algorithm SHA256
```

Fermez Portable et copiez tout son dossier. Les livres et traductions sont dans data, les réglages dans config et les journaux dans logs. Gardez les copies privées. Les clés enregistrées dépendent du compte Windows et peuvent devoir être ressaisies ailleurs. Pour passer de 1.2.1 à la nouvelle version, utilisez le bouton de mise à jour après sauvegarde. Voir `PORTABLE.md` pour la méthode manuelle.

Pour la mise à jour depuis la version 1.2.1, utilisez une copie dans un dossier au chemin court, par exemple `D:\Books\TX`. L’ancien programme de mise à jour pourra ainsi nettoyer les fichiers temporaires sans dépasser la limite de Windows.

## Votre premier livre

1. Configurez les modèles avec le parcours local ou API et enregistrez les réglages. À l’accueil, choisissez les langues et le genre. Chargez un TXT, EPUB, DOCX ou PDF avec texte sélectionnable. Appliquez d’abord la reconnaissance optique aux scans. Les images et la mise en page PDF sont perdues. Dans un DOCX, Titre 1 sépare les chapitres. Vérifiez l’aperçu.
2. Ouvrez le glossaire et préparez la terminologie. Vérifiez les noms, supprimez les faux résultats et ajoutez les termes manquants. Le glossaire est lié au livre et à la paire de langues. Vous pouvez activer et préparer les fiches des personnages et vérifier les citations avant la traduction.
3. Démarrez la traduction par fragments avec les indications approuvées. Continuer lance le mode de révision choisi. Comparez l’original, le brouillon et le texte final dans l’éditeur, enregistrez les corrections, lancez les contrôles qualité et exportez en TXT, PDF ou EPUB. Ouvrez le fichier pour vérifier les chapitres.

![Votre premier livre](assets/screenshots/01-translated-book.jpg)

## Travailler en local avec Ollama

1. Installez et lancez Ollama. Téléchargez un modèle d’instructions avec `ollama pull` suivi du nom du modèle. Vérifiez avec `ollama list` et rouvrez les réglages. Pour travailler hors ligne, évitez les modèles cloud. Si la liste est vide, vérifiez le service local sur le port 11434 et les modèles installés.
2. Choisissez séparément la préparation et la traduction locales. Utilisez un modèle d’instructions pour les termes et les fiches. Réservez TranslateGemma à la traduction. Choisissez un modèle de révision et un autre pour en vérifier les corrections. Le modèle d’évaluation de la qualité doit différer du traducteur. Enregistrez.
3. Dans Portable, installez les composants demandés pour l’extraction locale des termes ou les tests neuronaux. Prévoyez Internet et de l’espace disque. À l’accueil, choisissez Ollama pour les deux rôles des fiches et suivez le parcours du premier livre. Évitez les vérifications en ligne pour garder le texte en local.

## Traduire avec une API externe

1. Dans les réglages, sélectionnez une API personnalisée séparément pour la préparation et la traduction. Saisissez pour chaque rôle l’URL de base (souvent terminée par /v1), l’identifiant exact du modèle et la clé. Choisissez Responses ou Chat Completions. Le programme ajoute /responses ou /chat/completions. N’incluez ni ces suffixes ni la clé dans l’URL.
2. Pour les contrôles facultatifs, choisissez dans la section de vérification un fournisseur proposé ou un service compatible. Indiquez le modèle et la clé. Pour vérifier le glossaire avec une API personnalisée, il faut Responses avec recherche web. Sélectionnez API pour les fiches afin d’utiliser les profils de préparation et de vérification. Les fournisseurs peuvent recevoir des extraits et facturer les requêtes.
3. Sans Ollama, désactivez la révision et évitez les tests utilisant des modèles locaux. Enregistrez et essayez un fichier court. Pour 401 ou 403, vérifiez la clé et les droits. Pour 404, vérifiez l’URL, le format et le modèle. Pour 429, vérifiez le quota ou attendez avant de réessayer.

L’éditeur dispose d’un champ de clé API distinct. Enregistrez les réglages. Par défaut les clés durent une session.

![Traduire avec une API externe](assets/screenshots/02-api-settings.jpg)

## Raisonnement, contexte et délais

Commencez avec le réglage par défaut du fournisseur pour chaque profil API. Un effort de raisonnement plus élevé peut coûter plus cher et prendre plus de temps. Le niveau envoyé ne prouve pas son utilisation. En cas de refus, revenez au réglage par défaut ou choisissez un niveau accepté. Les fiches et l’éditeur utilisent aussi le profil de vérification.

Laissez la fenêtre de contexte vide pour la sélection automatique. Pour une API inconnue, l’estimation est de 8192 jetons. Si une requête trop longue est refusée, indiquez la limite réelle inférieure et reprenez. Le programme réserve de la place pour la réponse, réduit le contexte précédent et peut diviser un passage en plusieurs requêtes.

Le délai de lecture de l’API des fiches concerne uniquement leur vérification. Le mode automatique prévoit 300 secondes, ou 600 avec l’effort max. Vous pouvez choisir 300, 600 ou 900 secondes. Un dépassement de délai peut entraîner une facturation.

## Format et application des règles

La préparation regroupe les noms récurrents et propose des traductions. Ouvrez la proposition enregistrée si un glossaire existe déjà. Comparez les variantes et corrigez les noms avant de démarrer. La progression par API dépend du texte et des réglages.

- `exact` — Conservez la graphie exacte du glossaire, par exemple pour les codes et les libellés fixes. Le contrôle terminologique signale les écarts.
- `inflectable` — Gardez la traduction convenue en adaptant les terminaisons à la phrase. Ce mode convient généralement aux noms.
- `preferred` — Privilégiez la traduction proposée quand elle convient. Le modèle peut choisir une autre formulation selon le contexte.

```text
L-04 => Л-04 | exact
Marin Vale => Марин Вейл | inflectable
the beacon => маяк | preferred
```

## Traduire une série

1. Dans le gestionnaire, créez un glossaire partagé pour la série et la paire de langues. Sélectionnez-le avant de préparer le premier tome puis synchronisez. Les traductions partagées sont prioritaires en cas de correspondance. Si la forme de la série est erronée, corrigez la fiche partagée.
2. La mise à jour du glossaire partagé sépare les nouveautés des conflits. Les nouveaux termes sont cochés. Décochez ceux propres au tome et traitez chaque conflit. Vérifiez séparément les ajouts aux fiches puis confirmez le transfert. L’aperçu porte sur tout le livre, même avec un filtre. Le lancement de la traduction ne modifie pas la série.
3. Au tome suivant, choisissez le même glossaire et activez les fiches. Synchronisez les termes et les fiches, vérifiez les identités et la grammaire héritée. La valeur partagée prévaut sauf dérogation explicite pour le tome. Vérifiez les limites par chapitre et séparez les identités incertaines.

![Gestionnaire de glossaires](assets/screenshots/03-glossary-manager.jpg)

## Préparer et vérifier les fiches

Chargez l’original, ouvrez le glossaire et activez les fiches. Choisissez les modèles de préparation et de vérification. Lancez la préparation des personnages, attendez la fin de l’analyse et vérifiez la couverture. Chaque brouillon regroupe noms possibles, pronoms et citations. Recherchez un nom ou filtrez les cas en attente.

Lancez la vérification automatique et contrôlez le nombre de requêtes avant de confirmer. Les décisions validées peuvent modifier le livre immédiatement. Lisez le rapport. Revérifiez les cas litigieux ensemble ou un seul depuis sa fiche. Réservez la vérification étendue aux cas où des citations supplémentaires seraient utiles.

Ouvrez la fiche et relisez les citations en contexte. Distinguez la personne qui parle, celle qui agit et le destinataire. Acceptez ou écartez les indices, corrigez l’accord, le nombre et les pronoms, puis enregistrez. Limitez les exceptions aux chapitres ou au passage concernés. Dans le doute, différez la décision pour éviter une attribution erronée.

Ouvrez le contexte des personnages depuis le livre ou l’éditeur. Sélectionnez le fragment et le personnage. Comparez les données incluses, leurs sources, les omissions et le bloc du brouillon. Le contrôle avant envoi confirme uniquement le contenu de la requête. Un résultat en cache ne génère aucun envoi. Relancez une nouvelle traduction pour utiliser les fiches modifiées.

![Personnages de la traduction](assets/screenshots/06-context.jpg)

Pseudonymes, titres transmis et changements d’indicatif peuvent tromper l’analyse. Le programme sélectionne les données approuvées pour les mentions visibles et peut écarter les cas ambigus. Une note du glossaire est prioritaire. Le modèle peut ignorer une indication juste ou attribuer une réplique à tort. Relisez surtout les changements de locuteur.

## Suspendre, arrêter et reprendre

La pause prend effet à la fin de l’unité en cours. Reprenez dans la même fenêtre. Pour arrêter la préparation, demandez l’arrêt et attendez la confirmation et la sauvegarde de la réponse en cours. Le pourcentage peut rester fixe pendant l’attente. Fermer trop tôt risque de perdre la réponse.

Après une coupure, consultez l’historique du fournisseur. Appliquez les décisions enregistrées des fiches et poursuivez séparément les lots non envoyés. Vérifiez les frais avant de renvoyer une requête incertaine. Rétablissez l’accès à l’API et reprenez la traduction interrompue depuis les archives.

La préparation via une API personnalisée enregistre localement chaque passage vérifié, lot de décisions et lot de traductions. En cas d’arrêt, sélectionnez le même livre et les mêmes paramètres, cliquez sur Préparer, puis sur Reprendre la préparation. Recommencer supprime la progression sélectionnée après confirmation. Les autres paramètres conservent leur propre progression.

## Révision et exportation

Dans l’espace de révision, sélectionnez **Besoin de révision**. Comparez la source, le brouillon et le texte final. Corrigez le texte à la main ou choisissez **Réviser automatiquement le segment**. Le fournisseur décide des corrections à retenir et le logiciel enregistre aussitôt le résultat. Le bouton **Tout réviser automatiquement (API)** traite tous les segments en attente qui ont des corrections applicables. Vous pouvez aussi générer deux ou trois variantes et en choisir une.

Dans le contrôle qualité, cliquez sur la flèche de chaque vérification à lancer. Corrigez les erreurs importantes et enregistrez les modifications. Copiez le texte ou exportez-le au format TXT, PDF ou EPUB. Dans les archives locales, vous pouvez ouvrir, reprendre, télécharger ou supprimer une traduction.

![Espace de révision](assets/screenshots/04-review-editor.jpg)

Dans le gestionnaire, exportez les termes enregistrés ou prévisualisez l’import TXT, TSV ou CSV. Transférez les fiches séparément en JSON pour le même livre ou la même série et la même paire de langues. Vérifiez les entrées avant import. Les fiches peuvent contenir des citations. Importez et enregistrez les réglages séparément, puis ressaisissez les clés.

## Compiler à partir des sources

Pour utiliser les sources, installez Python 3.10 ou plus récent et lancez `python launch.py` dans le dossier du projet. Pour une API sans Ollama, lancez `python launch.py --external-api`. Le premier démarrage nécessite Internet pour les dépendances. Prévoyez assez de mémoire et d’espace disque pour les modèles locaux choisis.

Pour créer la version Windows x64, installez Python 3.12 ou plus récent, pip 25.3 ou plus récent et le compilateur C# de .NET Framework. Lancez la commande suivante à la racine du projet.

```powershell
python portable/build.py --zip
```

Le dossier dist contient le ZIP et son SHA-256. Le guide intégré propose quatre parcours détaillés.

[Portable](portable/PORTABLE.md) · [GitHub Issues](https://github.com/Zeeksun/TolmachEX-API-Translate/issues) · [SECURITY](SECURITY.md) · [CHANGELOG](CHANGELOG.md) · [AGPL-3.0-only](LICENSE) · [DISCLAIMER](DISCLAIMER.md)

TolmachEX © 2026 [Zeeksun](https://github.com/Zeeksun) · [Tolmach Book Translator](https://github.com/KazKozDev/book-translator) © 2024–2026 Artem Kazakov Kozlov (KazKozDev)
