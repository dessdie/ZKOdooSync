"""Tâche planifiée Windows qui lance la synchro chaque jour, sans ouvrir la fenêtre.

La tâche tourne sous le compte SYSTÈME (même sans session ouverte). La créer ou la modifier demande les droits
administrateur : si le logiciel ne les a pas, il se relance lui-même en administrateur (fenêtre UAC) juste pour
cette opération.
"""
import os
import subprocess
import sys

TASK_NAME = "ZK Odoo Sync"


def _self_command():
    """(programme, arguments de base) pour relancer ce logiciel."""
    if getattr(sys, "frozen", False):
        return sys.executable, []
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    main = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py")
    return exe, [main]


def command_line():
    exe, base = _self_command()
    return " ".join(f'"{x}"' for x in [exe] + base) + " --sync"


def _run(args):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    p = subprocess.run(args, capture_output=True, text=True, creationflags=flags)
    return p.returncode, (p.stdout + p.stderr).strip()


def is_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _elevated(args):
    """Relance ce logiciel en administrateur avec `args` et attend la fin. Renvoie le code retour."""
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
                    ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                    ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
                    ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    exe, base = _self_command()
    params = " ".join(f'"{a}"' for a in base + args)
    info = SHELLEXECUTEINFO(cbSize=ctypes.sizeof(SHELLEXECUTEINFO), fMask=0x40,  # SEE_MASK_NOCLOSEPROCESS
                            lpVerb="runas", lpFile=exe, lpParameters=params, nShow=0)
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        return -1  # UAC refusé ou impossible
    if not info.hProcess:
        return -2  # lancé, mais impossible d'attendre sa fin
    ctypes.windll.kernel32.WaitForSingleObject(info.hProcess, 120000)
    code = wintypes.DWORD()
    ctypes.windll.kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(info.hProcess)
    return code.value


def task_xml(time_hhmm):
    """Définition complète de la tâche. Par rapport à « schtasks /SC DAILY », elle :
    - tourne aussi sur batterie (Windows bloque sinon les tâches sur un portable débranché) ;
    - rattrape la synchro au démarrage si le PC était éteint ou en veille à l'heure prévue ;
    - n'est jamais lancée deux fois en même temps, et s'arrête au bout de 2 heures au maximum."""
    from datetime import datetime, timedelta
    from xml.sax.saxutils import escape
    h, m = (int(x) for x in time_hhmm.split(":"))
    now = datetime.now()
    start = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if start <= now:
        start += timedelta(days=1)  # jamais de début dans le passé : sinon Windows le prendrait pour un oubli
    exe, base = _self_command()
    args = " ".join(f'"{a}"' for a in base) + (" " if base else "") + "--sync"
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Synchronisation quotidienne des présences ZKBio Time vers Odoo (ZK Odoo Sync)</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>{start:%Y-%m-%dT%H:%M:%S}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>S-1-5-18</UserId>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT10M</Interval>
      <Count>3</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(exe)}</Command>
      <Arguments>{escape(args)}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def install_direct(time_hhmm):
    """Crée ou remplace la tâche (compte SYSTÈME). Nécessite d'être administrateur."""
    import tempfile
    fd, path = tempfile.mkstemp(suffix=".xml", prefix="zkodoo_task_")
    try:
        with os.fdopen(fd, "w", encoding="utf-16") as f:
            f.write(task_xml(time_hhmm))
        return _run(["schtasks", "/Create", "/TN", TASK_NAME, "/XML", path, "/F"])
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def run_direct():
    """Lance la tâche immédiatement (administrateur), puis note son dernier résultat."""
    import time
    code, out = _run(["schtasks", "/Run", "/TN", TASK_NAME])
    log(f"schtasks /Run → code {code} : {out}")
    if code == 0:
        time.sleep(5)
        log(f"état de la tâche 5 s après le lancement → {query()}")
    return code


def run_now():
    """Teste la vraie tâche Windows tout de suite. Renvoie (ok, message)."""
    code = run_direct() if is_admin() else _elevated(["--run-task"])
    if code == -1:
        return False, "Les droits administrateur ont été refusés."
    if code != 0:
        return False, f"La tâche n'a pas pu être lancée (code {code}).\n\n{log_tail()}"
    return True, ""


def remove_direct():
    return _run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"])


def log_path():
    from . import db
    return os.path.join(db.data_dir(), "tache_planifiee.log")


def log(message):
    """Journal de diagnostic de la tâche planifiée (partagé entre le logiciel et le processus administrateur)."""
    from datetime import datetime
    from . import __version__
    try:
        with open(log_path(), "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%d/%m/%Y %H:%M:%S}  v{__version__}  pid {os.getpid()}  "
                    f"{'admin' if is_admin() else 'standard'}  {message}\n")
    except OSError:
        pass


def log_tail(lines=8):
    try:
        with open(log_path(), encoding="utf-8") as f:
            return "".join(f.readlines()[-lines:]).strip()
    except OSError:
        return ""


def _save_state(state):
    import json
    from . import db
    db.save_settings({"task_state": json.dumps(state) if state else ""})


def _load_state():
    import json
    from . import db
    try:
        return json.loads(db.get_settings().get("task_state") or "null")
    except ValueError:
        return None


def apply_elevated(time_hhmm=None):
    """Exécuté en administrateur : crée (time_hhmm) ou supprime la tâche, la vérifie et note le résultat.
    Codes retour : 0 succès, 3 tâche introuvable après création, autre = code de schtasks."""
    try:
        if time_hhmm:
            log(f"création demandée à {time_hhmm} · commande : {command_line()}")
            code, out = install_direct(time_hhmm)
            log(f"schtasks /Create → code {code} : {out}")
            info = query() if code == 0 else None
            log(f"vérification → {info}")
            if code == 0 and not info:
                code, out = 3, "La tâche a été créée mais reste introuvable."
            _save_state({"time": time_hhmm, "ok": code == 0, "error": "" if code == 0 else out,
                         "next": (info or {}).get("next", "")})
            log(f"état enregistré dans la base · code final {code}")
            return code
        code, out = remove_direct()
        log(f"schtasks /Delete → code {code} : {out}")
        if code != 0 and query() is None:
            code = 0  # elle n'existait déjà plus
        if code == 0:
            _save_state(None)
        return code
    except Exception as e:
        log(f"ERREUR {type(e).__name__} : {e}")
        return 4


def install(time_hhmm):
    """Crée ou met à jour la tâche quotidienne. Renvoie (ok, message)."""
    if is_admin():
        code = apply_elevated(time_hhmm)
    else:
        log(f"relance en administrateur : {_self_command()} --install-task {time_hhmm}")
        code = _elevated(["--install-task", time_hhmm])
        log(f"retour du processus administrateur : code {code}")
    if code == -1:
        return False, "Les droits administrateur ont été refusés."
    state = _load_state() or {}
    if code == 0 and state.get("ok") and state.get("time") == time_hhmm:
        return True, ""  # créée et vérifiée par le processus administrateur
    detail = state.get("error") or f"La tâche n'a pas pu être créée (code {code})."
    return False, f"{detail}\n\nDiagnostic ({log_path()}) :\n{log_tail()}"


def remove():
    if not status():
        return True, ""
    code = apply_elevated(None) if is_admin() else _elevated(["--remove-task"])
    if code == -1:
        return False, "Les droits administrateur ont été refusés."
    return code == 0, "" if code == 0 else f"Suppression impossible (code {code})."


def _next_run(time_hhmm):
    from datetime import datetime, timedelta
    now = datetime.now()
    h, m = (int(x) for x in time_hhmm.split(":"))
    nxt = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return nxt.strftime("%d/%m/%Y %H:%M:%S")


def status():
    """None si aucune tâche, sinon {"time", "next", "last", "result"}.

    Sans droits administrateur, Windows masque la tâche SYSTÈME : on se fie alors à l'état noté par le
    processus administrateur qui l'a créée et vérifiée."""
    info = query()
    if info:
        return info
    state = _load_state()
    if state and state.get("ok") and state.get("time"):
        return {"time": state["time"], "next": _next_run(state["time"]), "last": "", "result": ""}
    return None


def query():
    """Interroge directement le planificateur. None si la tâche n'existe pas (ou n'est pas visible)."""
    code, out = _run(["schtasks", "/Query", "/TN", TASK_NAME, "/V", "/FO", "CSV", "/NH"])
    if code != 0 or not out:
        return None
    import csv
    import io
    row = next(csv.reader(io.StringIO(out.splitlines()[0])), [])
    # Colonnes (schtasks /V) : 0 hôte, 1 nom, 2 prochaine exécution, 3 statut, 4 mode, 5 dernière exécution,
    # 6 dernier résultat, ..., 19 heure de début
    info = {"next": row[2] if len(row) > 2 else "", "last": row[5] if len(row) > 5 else "",
            "result": row[6] if len(row) > 6 else "", "time": ""}
    start = row[19] if len(row) > 19 else ""
    if len(start) >= 5 and start[2] == ":":
        info["time"] = start[:5]
    elif ":" in info["next"]:
        info["time"] = info["next"].split(" ")[-1][:5]
    return info
