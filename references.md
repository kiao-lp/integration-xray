---
document:
  status: DRAFT
  role: PRIMARY_SOURCE
---

# Installer le paquet Xray

Le profil livré décrit le projet fictif QA sur l’origine européenne. Le propriétaire peut spécialiser une copie du dépôt depuis [les valeurs du périmètre](examples/scope.json). Vérifier les correspondances clé Jira, issue ID, projet, run, étape et job avec le propriétaire du projet. Vérifier aussi les deux extrémités des relations et le sous-arbre des dossiers. Utiliser une clé API dont le compte Jira a ses droits limités au projet. Une issue numérique peut changer de projet dans Jira. Révoquer les droits concernés si le rattachement change.

Après une modification du périmètre, exécuter `python3 tools/build.py`, relire les documents produits et créer un nouveau commit. Le worker importe les documents Git. La génération se fait chez le mainteneur.

Déclarer le chemin du paquet exporté par `git archive` dans `dependencies.apm` du consommateur, puis lancer `apm install --target codex,claude`. Pour le courtier, importer le dépôt Git et approuver son reçu sur le worker propriétaire.

```sh
worker http-broker import "$repo" "$commit"
worker http-broker approve xray "$commit" "$contract_sha256" "$manifest_sha256"
```

La connexion propriétaire utilise `type=xray`, `mode=xray` et `authScheme=xrayBearer`. Pour le candidat européen, `baseUrl` vaut `https://eu.xray.cloud.getxray.app` et `tokenUrl` vaut `https://eu.xray.cloud.getxray.app/api/v2/authenticate`. Le propriétaire transmet `user` et `secret` à `worker http-broker connection-set NOM` par son entrée standard privée. Les autres régions possibles à la génération sont `global`, `us` et `au`.

Le worker poste le couple `client_id` et `client_secret` en JSON. Il utilise le bearer sur la même origine. Il lit `exp` dans le JWT. Pour un jeton opaque, le propriétaire doit fixer `tokenLifetimeSeconds` entre 1 et 3600. Le cache est propre à l’exécution, au nom de connexion, à sa génération et à sa destination. La révocation empêche tout nouvel envoi. Le skill et le shell utilisent le socket Unix de leur exécution.

Dans `httpGrants`, inscrire le reçu entier, l’opération, la ressource exacte et le nom de connexion. Chaque liaison `fromParameters` doit avoir ses valeurs autorisées dans `parameterValues`, par pointeur. Pour un rapport, un tableau de cibles ou une pièce de preuve, l’autorisation porte sur la valeur complète. La taille totale de l’appel est limitée à 64 Kio. Le schéma d’import courant exige des clés de test déjà admises. La variante `xray.results.import_xray_create` a son propre droit et impose `allowCreateTests=true`.

L’import Xray JSON, les deux formats BDD, l’import de définitions et la lecture du job fonctionnent sur M3. Chaque scénario BDD doit porter un tag de test du projet et sa feature un tag d’exécution accordé. Les définitions en lot ont leurs propres droits de création. Un nouveau job doit être accordé avant consultation. L’export de features utilise la révision M3 `artefacts-1` du worker au commit `2f4f496b09bac4d7560d6c7ae3c8baab2171dc2d`. Le droit fixe la liste de clés ou le filtre Jira contrôlé, le projet et le SHA-256 attendu du ZIP. Le worker vérifie les octets sur au plus 1 Mio avant restitution. Utiliser une destination locale neuve. Un ZIP généré dont l’empreinte est inconnue demande une autre politique. Les cinq imports XML de R2 acceptent un rapport UTF-8 de 32 Kio au plus. Les exemples associent QA-17 à QA-31 et au plan QA-22. Le client encode les octets originaux en base64url. Le droit contient leur SHA-256 et les références sous `scope`. Le worker vérifie chaque cas et consulte séparément le type et le projet réels de chaque ticket par `VerifyReportIssue`. Une exécution existante, un nouvel identifiant de cas implicite et la création d’une exécution ont des effets différents. Accorder les créations uniquement en nommant le cas dans `implicitCases` ou en donnant `createExecution: true` avec l’exécution omise. Restreindre le compte Xray au projet. La lecture des références précède le POST. Après une réponse douteuse, relire les runs avant toute nouvelle soumission.

Pour reproduire la qualification, placer le dépôt du worker et ses deux modules Go voisins au commit R2 `dd0cce7dabc31193c5b4753b81f69431abf61b8c`. Utiliser Python 3, Go, OpenSSL et curl. Les tests redirigent uniquement le transport du worker de recette vers leur témoin TLS local. Les noms d’hôtes et les origines approuvées restent vérifiés. Le comparatif historique peut être régénéré depuis le checkout de `skill-xray` au commit `811d599336da9b2491ffb5e109b465735c7e6248`.

```sh
python3 -m unittest discover -s tests
sh tests/build-session.sh "$worker_source" "$tmp/session"
python3 tests/qualify.py --session "$tmp/session" --out "$tmp/xray.json"
python3 tests/xml_imports.py --session "$tmp/session" --out "$tmp/xml.json"
python3 tests/export.py --session "$tmp/session" --out "$tmp/export.json"
python3 tests/legacy.py "$legacy_xray" "$tmp/legacy.json"
cmp tests/legacy-wire.json "$tmp/legacy.json"
```

Les captures et les données de recette sont synthétiques. [Schéma GraphQL Xray](https://us.xray.cloud.getxray.app/doc/graphql/) · [Authentification Xray](https://getxraydocs.atlassian.net/wiki/spaces/XRAYCLOUD/pages/44577089/Authentication+-+REST+v2)

La qualification APM se rejoue par `sh tests/verify-apm.sh` avec APM 0.39.1. Le script exécute le client dans les projections Codex et Claude du même consommateur vierge.

Avec `graphql-core` installé dans un environnement de test, `python3 tests/check_graphql.py` vérifie les 70 sélections de l’inventaire, la lecture privée des références XML et leurs arguments contre les signatures publiées par Xray, conservées dans `tests/xray-schema.graphql`.

Le candidat 0.1.0 au commit `aff302311c9cc2dde8c14ca1366eb4910a56ad80` s’importe sur M3 initial. Le candidat 0.2.0 ajoute les deux sélecteurs d’archive et conserve le même échange Xray.
