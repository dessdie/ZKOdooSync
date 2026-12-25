"""Logique de la tâche planifiée, sans toucher au planificateur Windows (schtasks simulé).

Cas réel reproduit : une tâche SYSTÈME créée en administrateur est invisible pour le logiciel non élevé.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["ZKODOO_DATA"] = tempfile.mkdtemp()

from zkodoo import db, winTask  # noqa: E402

db.init()
TASK = {}          # la « vraie » tâche Windows
VISIBLE = {"on": True}  # False = processus non administrateur


def install_direct(t):
    TASK.clear()
    TASK.update(time=t, next=f"23/12/2026 {t}:00", last="", result="")
    return 0, "OPÉRATION RÉUSSIE"


def remove_direct():
    if not TASK:
        return 1, "Erreur : introuvable"
    TASK.clear()
    return 0, "OPÉRATION RÉUSSIE"


winTask.install_direct = install_direct
winTask.remove_direct = remove_direct
winTask.query = lambda: dict(TASK) if TASK and VISIBLE["on"] else None


def elevated(args):
    VISIBLE["on"] = True  # le processus administrateur voit la tâche
    code = winTask.apply_elevated(args[1] if args[0] == "--install-task" else None)
    VISIBLE["on"] = False
    return code


winTask._elevated = elevated
winTask.is_admin = lambda: False


def check(cond, label):
    print(("  OK   " if cond else "  ÉCHEC ") + label)
    if not cond:
        raise SystemExit(1)


VISIBLE["on"] = False
check(winTask.status() is None, "aucune tâche au départ")
ok, msg = winTask.install("23:59")
check(ok, f"création via administrateur réussie même si la tâche est invisible ensuite ({msg or 'ok'})")
check(TASK.get("time") == "23:59", "tâche réellement créée à 23:59")
st = winTask.status()
check(st and st["time"] == "23:59" and st["next"].endswith("23:59:00"), f"état lu sans droits admin : {st}")
ok, _ = winTask.install("22:30")
check(ok and winTask.status()["time"] == "22:30", "changement d'heure pris en compte")
ok, _ = winTask.remove()
check(ok and not TASK and winTask.status() is None, "suppression : tâche et état effacés")

winTask.install_direct = lambda t: (1, "ERREUR : Accès refusé.")
ok, msg = winTask.install("23:59")
check(not ok and "Accès refusé" in msg, f"échec réel : message de Windows affiché ({msg})")
import re  # noqa: E402
from datetime import datetime  # noqa: E402

xml = winTask.task_xml("00:01")
start = datetime.strptime(re.search(r"<StartBoundary>(.+?)</StartBoundary>", xml).group(1), "%Y-%m-%dT%H:%M:%S")
check(start > datetime.now() and start.strftime("%H:%M") == "00:01", f"premier lancement dans le futur ({start})")
check("<DisallowStartIfOnBatteries>false" in xml and "<StopIfGoingOnBatteries>false" in xml,
      "tâche autorisée sur batterie")
check("<StartWhenAvailable>true" in xml, "synchro manquée rattrapée au démarrage du PC")
check("<UserId>S-1-5-18</UserId>" in xml and "--sync" in xml, "compte SYSTÈME, commande --sync")
print("Tâche planifiée OK.")
