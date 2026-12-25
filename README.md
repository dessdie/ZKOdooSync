<p align="center">
  <img src="assets/logo_256.png" width="120" alt="Logo ZK Odoo Sync">
</p>

<h1 align="center">ZK Odoo Sync</h1>

<p align="center">
  Envoie automatiquement les pointages des pointeuses <b>ZKTeco</b> (via <b>ZKBio Time</b>) dans les présences
  <b>Odoo 18, 19 et 20</b>.<br>
  Logiciel Windows, sans module Odoo à installer.
</p>

<p align="center">
  <a href="https://github.com/dessdie/ZKOdooSync/raw/main/dist/ZKOdooSync-Setup-1.6.0.exe"><b>⬇ Télécharger l'installateur (version 1.6.0)</b></a>
</p>

---

## Sommaire

1. [Ce que fait le logiciel](#1-ce-que-fait-le-logiciel)
2. [Installation](#2-installation)
3. [Configuration](#3-configuration)
4. [Utilisation au quotidien](#4-utilisation-au-quotidien)
5. [Règles de calcul des présences](#5-règles-de-calcul-des-présences)
6. [Questions fréquentes](#6-questions-fréquentes)
7. [Pour les développeurs](#7-pour-les-développeurs)

---

## 1. Ce que fait le logiciel

```
Pointeuses ZKTeco  ──►  ZKBio Time (serveur du client)  ──►  ZK Odoo Sync  ──►  Odoo (Présences)
                          API REST                           chaque soir         hr.attendance
```

- Lit les pointages dans **ZKBio Time** et calcule les présences : entrée, sortie, pauses si besoin.
- Les crée ou les met à jour dans **Odoo** (module Présences), **sans jamais faire de doublon**.
- Tourne **tout seul chaque jour** (23:59 par défaut), même si personne n'est connecté au serveur.
- Gère les employés qui pointent **à distance dans Odoo** (télétravail, terrain) puis sur la pointeuse.
- Garde tout l'historique : ce qui a été envoyé, ce qui a échoué et pourquoi.

### Les écrans

| Onglet | À quoi il sert |
|---|---|
| **Tableau de bord** | Chiffres clés, boutons de synchronisation, déroulement en direct |
| **Présences** | Chaque présence avec son statut : *validé* (dans Odoo), *échec* (avec la raison) ou *ignoré*. Filtres, détail, export CSV |
| **Employés** | Correspondance entre le code ZKBio Time et l'employé Odoo, et bilan par employé |
| **Appareils** | Les pointeuses et le nom écrit comme lieu dans Odoo (ex. « Pointeuse Mariste ») |
| **Pointages ZKBio Time** | Les pointages bruts reçus |
| **Journaux** | Historique de chaque synchronisation, ligne par ligne |
| **Paramètres** | Accès Odoo et ZKBio Time, règles de calcul, heure de synchronisation |

---

## 2. Installation

**Prérequis**
- Un PC ou serveur **Windows 10 ou 11** qui voit ZKBio Time, en général le serveur où ZKBio Time est installé.
- Un **compte superutilisateur** dans ZKBio Time, dédié à la synchronisation (ex. `api_odoo`).
- Une **clé API Odoo** : *Odoo › Mon profil › Sécurité du compte › Nouvelle clé API*. L'utilisateur doit être
  administrateur des Présences. Sur Odoo Online, l'accès API demande le plan *Custom*.

**Étapes**
1. Télécharger [`ZKOdooSync-Setup-1.6.0.exe`](https://github.com/dessdie/ZKOdooSync/raw/main/dist/ZKOdooSync-Setup-1.6.0.exe)
   (aussi dans le dossier [`dist/`](dist)).
2. Le lancer et accepter les droits administrateur.
   > Windows SmartScreen peut afficher « éditeur inconnu », car l'exe n'est pas signé :
   > cliquer *Informations complémentaires › Exécuter quand même*.
3. Laisser cochée la case **« Synchroniser automatiquement chaque jour à 23:59 »**.
4. Le logiciel s'ouvre sur **Paramètres** (voir la section suivante).

Pour une **mise à jour**, lancer simplement le nouvel installateur par-dessus : les réglages et l'historique sont gardés.

---

## 3. Configuration

Dans l'onglet **Paramètres** :

| Section | À renseigner |
|---|---|
| **Odoo** | Version (18, 19 ou 20), URL, base de données, identifiant, clé API. Le protocole se règle tout seul : JSON-RPC pour la 18, JSON-2 pour la 19 et la 20 |
| **ZKBio Time** | URL vue depuis le serveur (ex. `http://localhost:8081`), utilisateur superutilisateur, mot de passe |
| **Code ZKBio Time = champ Odoo** | Par défaut, le code de l'employé dans ZKBio Time = son **ID dans Odoo**. Autres choix : Badge, N° d'identification, PIN |
| **Synchronisation quotidienne** | Heure (23:59 par défaut). Windows demande les droits administrateur à l'enregistrement |

Cliquer **Tester la connexion** pour Odoo et pour ZKBio Time, puis **Enregistrer**.
Pour vérifier la tâche de nuit sans attendre : **Tester la tâche maintenant**.

> Les mots de passe et la clé API sont **chiffrés** (DPAPI Windows) : ils ne sont lisibles que sur ce serveur.

---

## 4. Utilisation au quotidien

- **Rien à faire** : la synchronisation tourne chaque soir, même logiciel fermé et sans session ouverte.
- Le logiciel reste actif près de l'horloge Windows. Fermer la fenêtre ne le quitte pas, et il démarre avec Windows.
  Clic droit sur l'icône : *Synchroniser maintenant* ou *Quitter*.
- **Synchroniser à la main** depuis le Tableau de bord : les derniers jours, une période choisie, ou relancer les échecs.
- **Relancer autant de fois qu'on veut** : aucun doublon n'est créé dans Odoo.
- **En cas d'échec**, la raison est affichée dans *Présences*. Corriger dans Odoo, puis **Relancer les échecs**.

---

## 5. Règles de calcul des présences

Toutes ces règles se règlent dans *Paramètres*. Les choix par défaut sont en **gras**.

### Calcul de base
- **Premier pointage du jour = entrée, dernier = sortie**, ou paires entrée/sortie successives (pauses déduites).
- Deux badgeages à moins de **2 minutes** comptent pour un seul.
- Chaque synchronisation reprend les **3 derniers jours**, pour rattraper un pointage arrivé en retard.

### Jour avec un seul pointage
Odoo exige toujours une heure d'entrée : une sortie seule est impossible.

| Pointage seul | Résultat |
|---|---|
| Avant **13:00** | **Entrée seule**, sortie vide (complétée si la sortie arrive plus tard) |
| À partir de 13:00 | **Non envoyé**, raison affichée, à saisir dans Odoo |

> Odoo n'accepte qu'une présence ouverte par employé. Activer le **départ automatique** d'Odoo
> (*Présences › Configuration*) évite qu'une entrée restée ouverte bloque la suivante.

### Employés qui pointent aussi dans Odoo (à distance, télétravail)
Au lieu d'une erreur de chevauchement, la présence faite dans Odoo et les pointages de l'appareil sont **fusionnés** :

| Situation | Résultat |
|---|---|
| Entrée dans Odoo à 09:00, puis pointeuse 11:00 et 17:05 | Entrée Odoo gardée, **sortie 17:05** de la pointeuse |
| Sortie faite dans Odoo (ou départ automatique) | **Remplacée par la sortie de la pointeuse** |
| Un seul pointage sur l'appareil après l'entrée Odoo | Avant 13:00 : arrivée sur place, rien ne change. Après : c'est la sortie |
| Pointeuse plus tôt que l'entrée Odoo | **L'heure la plus tôt** est gardée |
| Présence Odoo terminée avant l'arrivée sur place | **Une 2e présence** est créée (ou prolongation, au choix) |

- Seul le côté pris sur la pointeuse reçoit son **lieu**, par exemple « Pointeuse Mariste ». Le lieu d'un pointage fait
  dans Odoo (« Télétravail »…) reste. Champs utilisés : `in_city`/`out_city` en Odoo 18,
  `in_location`/`out_location` en Odoo 19 et 20.
- Chaque fusion est notée dans *Présences* (origine « Fusion Odoo »), avec les valeurs d'avant.

### Employés absents d'Odoo
Un employé qui pointe sur ZKBio Time mais n'existe pas dans Odoo est **simplement écarté**, sans bloquer la
synchronisation. Il apparaît « non relié » dans l'onglet *Employés* et il est pris en compte dès qu'il existe dans Odoo.

---

## 6. Questions fréquentes

**La synchronisation ne s'est pas faite cette nuit ?**
Ouvrir *Paramètres › Diagnostic*. Le PC devait être allumé : si c'était l'arrêt ou la veille, la tâche est
rattrapée au redémarrage.

**Un employé n'est pas synchronisé ?**
Onglet *Employés* : s'il est « non relié », son code ZKBio Time ne correspond à aucun employé Odoo (ID ou badge, selon
le réglage). Corriger dans Odoo, puis cliquer **Vérifier dans Odoo**.

**Problème de fuseau horaire ?**
Les heures sont converties en UTC pour Odoo à partir du fuseau des pointeuses (`Africa/Dakar` par défaut).

**Où sont les données ?**
Dans `C:\ProgramData\ZK Odoo Sync` : base locale, journaux et diagnostic de la tâche planifiée.

---

## 7. Pour les développeurs

### Structure

```
main.py                     point d'entrée (fenêtre, --sync, tâche planifiée)
zkodoo/
  gui.py                    interface Tkinter (onglets)
  sync.py                   moteur : calcul des présences, fusion avec Odoo, anti-doublon
  biotime.py                client API ZKBio Time
  odoo.py                   client API Odoo (JSON-RPC et JSON-2)
  db.py                     base SQLite locale
  winTask.py                tâche planifiée Windows
  background.py             icône près de l'horloge, démarrage avec Windows
  secrets.py                chiffrement DPAPI
tests/                      faux serveurs ZKBio Time et Odoo, et tests
packaging/                  installateur Inno Setup et infos de version de l'exe
assets/                     logo (make_logo.py le régénère)
dist/                       ZKOdooSync.exe et l'installateur prêts à l'emploi
```

### Lancer depuis le code source
Python 3.10 ou plus récent : `installer.bat` (une seule fois), puis `lancer.bat`. Les données vont dans `data\`.

### Ligne de commande
```
ZKOdooSync.exe                                       ouvre le logiciel
ZKOdooSync.exe --sync                                synchro des derniers jours, sans fenêtre
ZKOdooSync.exe --sync --from 2026-12-01 --to 2026-12-15
ZKOdooSync.exe --retry                               relance les présences en échec
```
Code retour : 0 = succès, 1 = erreur, 2 = une synchronisation est déjà en cours.
(Depuis le code source : `python main.py …`.)

### Construire l'exe et l'installateur
`construire_installateur.bat` génère le logo, compile `dist\ZKOdooSync.exe` (PyInstaller) puis
`dist\ZKOdooSync-Setup-x.y.z.exe` ([Inno Setup 6](https://jrsoftware.org/isinfo.php)).
Pour une nouvelle version, changer le numéro dans `zkodoo\__init__.py`, `packaging\installer.iss`,
`packaging\version_info.txt` et `construire_installateur.bat`.

### Tests
Les tests tournent contre de faux serveurs ZKBio Time et Odoo, qui reproduisent les règles d'Odoo 18, 19 et 20 :
```
python tests\test_sync.py     synchronisation et fusion, pour Odoo 18, 19 et 20
python tests\test_gui.py      interface
python tests\test_task.py     tâche planifiée (simulée)
python tests\mock_servers.py  faux serveurs pour une démo
```
Démo : ZKBio Time `http://127.0.0.1:18081` (`admin` / `secret`), Odoo `http://127.0.0.1:18069`
(base `test`, `admin@test.sn`, clé `cle-odoo-test`).
