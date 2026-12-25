# ZK Odoo Sync

Logiciel Windows (Python + Tkinter) qui synchronise les présences de **ZKBio Time** vers **Odoo 18, 19 ou 20**
(modèle `hr.attendance`), sans module Odoo personnalisé.

## Ce que fait le logiciel

| Onglet | Contenu |
|---|---|
| Tableau de bord | Compteurs (validées, échecs, ignorées, pointages reçus), boutons de synchro (derniers jours, période choisie, relance des échecs), déroulement en direct |
| Présences | Toutes les présences calculées, avec leur statut : **validé** (dans Odoo, avec son n°), **échec** (avec la raison), **ignoré**. Filtres, recherche, détail par double-clic, export CSV |
| Employés | Chaque code vu dans ZKBio Time et sa correspondance Odoo : **relié** (id et nom Odoo), **non relié**, **archivé** dans Odoo, ou non vérifié. Par employé : pointages, présences validées, échecs, ignorées, dernier envoi, dernier pointage. Filtres, bouton « Vérifier dans Odoo », double-clic pour voir ses présences |
| Appareils | Pointeuses vues dans ZKBio Time (n° de série), nom affiché modifiable et lieu écrit dans Odoo (ex. « Pointeuse Mariste ») |
| Pointages ZKBio Time | Pointages bruts reçus de ZKBio Time |
| Journaux | Historique des synchros (origine, période, créées, mises à jour, échecs…) et journal détaillé de chacune, exportable |
| Paramètres | Accès Odoo (version, protocole, URL, base, identifiant, clé API), accès ZKBio Time (URL, superutilisateur, mot de passe), règles de synchro, tâche planifiée |

## Installation sur le serveur (installateur)

1. Copier `dist\ZKOdooSync-Setup-1.3.0.exe` sur le serveur et le lancer (droits administrateur).
2. L'assistant installe le logiciel dans `Program Files\ZK Odoo Sync`, crée les raccourcis (menu Démarrer, Bureau)
   et, si la case est cochée, la **tâche planifiée** qui synchronise chaque jour à 23:59 (compte SYSTÈME, même
   sans session ouverte).
3. Au premier lancement, le logiciel s'ouvre sur **Paramètres** : remplir, **Tester la connexion** pour Odoo et pour
   ZKBio Time, puis **Enregistrer**.

Les données (paramètres, présences, journaux) sont dans `C:\ProgramData\ZK Odoo Sync`. Elles sont conservées à la
désinstallation, sauf si on accepte de les supprimer. Une réinstallation (mise à jour) les garde.

## Arrière-plan

- Fermer la fenêtre ne quitte pas le logiciel : il reste actif, avec une icône près de l'horloge. Clic sur l'icône :
  ouvrir ; clic droit : Synchroniser maintenant, Quitter.
- Le logiciel démarre avec Windows directement en arrière-plan (option dans Paramètres, activée par défaut).
- Une notification résume chaque synchro faite pendant que la fenêtre est cachée.
- Un seul exemplaire tourne à la fois : relancer le logiciel réaffiche simplement sa fenêtre.
- La synchro quotidienne reste assurée par la tâche planifiée Windows, même si personne n'a ouvert de session.

## Construire l'installateur

`construire_installateur.bat` dessine le logo (`assets\make_logo.py`), compile `dist\ZKOdooSync.exe` avec
PyInstaller, puis `dist\ZKOdooSync-Setup-1.3.0.exe` avec Inno Setup 6. Pour une nouvelle version, changer le numéro
dans `packaging\installer.iss` et `packaging\version_info.txt`.

## Lancer depuis le code source

Python 3.10 ou plus récent, puis `installer.bat` (une fois) et `lancer.bat`. Les données vont alors dans `data\`.

## Paramètres

**Odoo**
- Odoo 18 : protocole **JSON-RPC** (`/jsonrpc`) avec base + identifiant + clé API.
- Odoo 19 et 20 : protocole **JSON-2** (`/json/2/...`) avec la clé API en jeton. JSON-RPC y est déprécié, mais il reste
  forçable dans « Protocole de l'API ».
- Clé API : Odoo › Mon profil › Sécurité du compte › Nouvelle clé API. L'utilisateur doit avoir les droits Présences
  (administrateur) et pouvoir lire les employés.
- Sur Odoo Online, l'accès API demande le plan Custom.
- « Code ZKBio Time = champ Odoo » : **ID de l'employé** par défaut (`emp_code` = `id` de `hr.employee`). On peut aussi
  choisir Badge, N° d'identification ou PIN.

**ZKBio Time** : URL vue depuis le serveur (ex. `http://localhost:8081`) et un compte **superutilisateur** dédié
(l'API refuse les autres comptes).

**Synchronisation**
- Règle : *premier pointage = entrée, dernier = sortie* (par défaut), ou *paires successives* (pauses comptées).
- Jour avec un seul pointage, selon une heure limite (13:00 par défaut) :
  - avant la limite : envoyé en **entrée seule**, la sortie reste vide dans Odoo (par défaut) ;
  - à partir de la limite : **non envoyé** (statut « ignoré », raison affichée), à saisir à la main dans Odoo (par défaut).
  - Chaque cas peut passer à l'autre choix dans Paramètres.
  - Odoo 18, 19 et 20 exigent une heure d'entrée : une présence avec seulement une sortie est impossible.
  - Odoo n'accepte qu'une présence ouverte par employé. Une 2e entrée seule est marquée en échec avec la date de la
    présence ouverte ; activer le « départ automatique » d'Odoo (Présences › Configuration) évite ce cas.
  - Si la sortie arrive plus tard, la présence ouverte est complétée.
- Présences déjà pointées dans Odoo (à distance, télétravail) le même jour que la pointeuse : fusion au lieu d'une
  erreur de chevauchement. Réglages (par défaut en premier) :
  - Entrée : garder celle d'Odoo sauf si la pointeuse est plus tôt · toujours garder Odoo · toujours la pointeuse.
  - Sortie : prendre la pointeuse · la plus tard des deux · garder Odoo (compléter si elle manque).
  - Présence Odoo terminée avant l'arrivée sur place : créer une 2e présence · prolonger la présence Odoo.
  - Un seul pointage sur l'appareil après une entrée Odoo suit l'heure limite : avant = arrivée sur place (rien ne
    change), après = sortie. Une sortie « départ automatique » d'Odoo est toujours remplacée par l'appareil.
  - Seul le côté pris sur la pointeuse reçoit son lieu (in_city/out_city en Odoo 18, in_location/out_location en
    19 et 20) et le mode « Kiosque » ; le lieu d'un pointage fait dans Odoo reste.
  - Chaque fusion est notée (origine « Fusion Odoo », note, valeurs Odoo d'avant) ; une 2e synchro ne réécrit rien.
- Employé qui pointe sur ZKBio Time mais n'existe pas dans Odoo : ses présences sont **écartées sans échec**, la
  synchro continue pour les autres. Il apparaît « non relié » dans l'onglet Employés et il est pris en compte dès
  qu'il existe dans Odoo (synchro suivante, ou « Synchroniser la période » pour les jours plus anciens).
- Écart minimum : deux badgeages à moins de N minutes comptent pour un seul.
- Synchronisation quotidienne : heure réglable (23:59 par défaut). À l'enregistrement, la tâche planifiée Windows est créée, mise à jour ou supprimée (droits administrateur demandés par Windows).
- Jours repris : chaque synchro retraite les N derniers jours, aujourd'hui inclus (la veille si la synchro est lancée avant midi).
- Fuseau horaire des pointeuses : `Africa/Dakar` (UTC+0). Les heures sont converties en UTC pour Odoo.

Mots de passe et clé API sont chiffrés avec DPAPI Windows dans `data\zkodoo.db` : ils ne sont lisibles que sur ce
serveur.

## Pas de doublons

- Un pointage est identifié par code employé + heure : un pointage reçu deux fois n'est gardé qu'une fois.
- Une présence est identifiée par employé + heure d'entrée. Avant d'écrire, le logiciel lit les présences existantes
  dans Odoo :
  - présence déjà dans Odoo et inchangée → rien n'est envoyé ;
  - sortie changée (pointage arrivé plus tard) → la présence Odoo est **mise à jour**, pas recréée ;
  - présence absente d'Odoo (jamais envoyée, ou supprimée à la main) → elle est créée.
- Une seule synchro à la fois (logiciel et tâche planifiée compris).

Une synchro peut donc être relancée autant de fois qu'on veut.

## Ligne de commande

```
python main.py                                       ouvre le logiciel
python main.py --sync                                synchro des derniers jours, sans fenêtre
python main.py --sync --from 2026-12-01 --to 2026-12-15
python main.py --retry                               relance les présences en échec
```

Code retour : 0 = succès ou succès partiel, 1 = erreur bloquante, 2 = une synchro est déjà en cours.

## Tests

Les tests utilisent de faux serveurs ZKBio Time et Odoo (JSON-RPC et JSON-2) :

```
python tests\test_sync.py     scénario complet pour Odoo 18, 19 et 20
python tests\test_gui.py      interface : formulaire, synchro, onglets
python tests\mock_servers.py  faux serveurs à brancher sur le logiciel pour une démo
```

Pour la démo : ZKBio Time `http://127.0.0.1:18081` (admin / secret), Odoo `http://127.0.0.1:18069`
(base `test`, `admin@test.sn`, clé `cle-odoo-test`).
