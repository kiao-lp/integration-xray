---
name: managed-xray
description: Lire et modifier les tests, plans, exécutions et résultats Xray Cloud d’un projet autorisé via le socket HTTP de KIAO. Utiliser aussi pour valider les rapports de test avant import.
---

# Xray · accès contrôlé

Lancer les commandes depuis le paquet installé, dans l’exécution qui possède le droit. Le premier argument désigne une opération nommée. Le fichier fournit les objets `resource` et `parameters`. L’entrée standard accepte le même JSON.

```sh
python3 scripts/client.py list
python3 scripts/client.py test.get --input examples/test-get.json
python3 scripts/client.py results.import_xray --validate-only --report examples/results.json
python3 scripts/client.py results.import_xray --input examples/import.json --report examples/results.json
python3 scripts/client.py results.import_junit --input examples/import-junit.json --report examples/junit.xml
python3 scripts/client.py features.export --input examples/export.json --output checkout.zip
```

Retrouver la correspondance avec la commande historique et les opérations disponibles dans [l’inventaire](inventory.json). Pour les formes précises, ouvrir le contrat indiqué dans [le catalogue des appels](operations.json). Les documents GraphQL, sélections et filtres de projet sont fixés par le contrat. Les variables publiques sont bornées et les valeurs autorisées dépendent du profil. Les pages GraphQL utilisent `start` et `limit`. Avancer de la longueur de `results` tant que le total le justifie.

Pour les défauts et les relations, utiliser les identités Jira réconciliées avec le projet. Un changement de lien de couverture passe par le droit distinct `jira.issue.link`, avec les deux clés et la direction de `testCoverageSettings`. Une édition des champs Jira d’un ticket existant passe par `jira.issue.edit`. Relire le résultat dans Jira et la couverture dans Xray.

La connexion du worker échange la clé API contre un bearer sur son origine régionale. Le client lit uniquement les données de l’appel et `KIAO_CHANNEL_SOCKET`. Après une écriture à l’issue incertaine, relire l’objet ou le job avant de décider de la suite.

[Installation, connexion et qualification](references.md)
