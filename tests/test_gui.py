"""Test automatique de l'interface : synchro lancée depuis la fenêtre, puis contrôle de chaque onglet."""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["ZKODOO_DATA"] = tempfile.mkdtemp()

import mock_servers as M  # noqa: E402
from zkodoo import db  # noqa: E402

M.seed()
M.VERSION = "20"
M.start()
db.init()

from datetime import date  # noqa: E402
from zkodoo import winTask  # noqa: E402
from zkodoo.gui import App  # noqa: E402

# Tâche Windows simulée : le test ne touche pas au planificateur de la machine
FAKE_TASK = {}
winTask.status = lambda: dict(FAKE_TASK) or None
winTask.install = lambda t: (FAKE_TASK.update(time=t, next=f"23/12/2026 {t}:00", last="N/A", result="0"), (True, ""))[1]
winTask.remove = lambda: (FAKE_TASK.clear(), (True, ""))[1]

# Démarrage avec Windows et notifications simulés (pas d'écriture dans le registre)
from zkodoo import background  # noqa: E402
FAKE_STARTUP = {"on": False}
background.startup_enabled = lambda: FAKE_STARTUP["on"]
background.set_startup = lambda on: (FAKE_STARTUP.update(on=on), True)[1]
NOTES = []
background.Tray.notify = lambda self, msg, title=None: NOTES.append(msg)

app = App()
errors = []
def _report(exc, val, tb):
    import traceback
    traceback.print_exception(exc, val, tb)
    errors.append(val)
    app.after(100, lambda: app.winfo_exists() and app.destroy())


app.report_callback_exception = _report
result = {}


def fill_settings():
    st = app.tab_settings
    check(str(app.nb.select()) == str(st), "1er lancement : ouverture sur les Paramètres")
    check(app.tab_dash.banner.winfo_manager() == "pack", "bandeau « configuration incomplète » affiché")
    import tkinter.messagebox as mb
    shown = []
    mb.showwarning = lambda title, msg: shown.append(msg)
    app.nb.select(app.tab_dash)
    app.start_sync(date(2026, 12, 14), date(2026, 12, 14))
    check(not app.busy and shown and "Clé API Odoo" in shown[0] and str(app.nb.select()) == str(st),
          "synchro non configurée : refusée, champs manquants listés, renvoi vers Paramètres")
    check(not db.query("SELECT id FROM runs"), "aucune synchro en erreur enregistrée")
    for k, v in {"odoo_url": "http://127.0.0.1:18069", "odoo_db": "test", "odoo_login": "admin@test.sn",
                 "odoo_key": M.API_KEY, "bt_url": "http://127.0.0.1:18081", "bt_user": "admin",
                 "bt_password": "secret", "odoo_version": "20"}.items():
        st.vars[k].set(v)
    check(st.hour.get() == "23" and st.minute.get() == "59", "heure de synchro par défaut : 23:59")
    check((st.vars["merge_enabled"].get(), st.vars["merge_in"].get(), st.vars["merge_out"].get(),
           st.vars["merge_closed_before"].get()) == ("1", "earliest", "device", "separate"),
          "fusion avec Odoo : réglages par défaut")
    check(st.vars["location_template"].get() == "Pointeuse {appareil}" and st.vars["location_field"].get() == "auto",
          "lieu de pointage : modèle et champs automatiques par défaut")
    check(st.save(quiet=True), "paramètres enregistrés depuis le formulaire")
    app.update()
    import time
    for _ in range(20):
        app.update()
        time.sleep(0.05)
    check(FAKE_TASK.get("time") == "23:59", "tâche Windows créée à 23:59 à l'enregistrement")
    check("23:59" in st.task_lbl.cget("text") and "23:59" in app.header_status.cget("text"),
          "statut de la tâche affiché (Paramètres et bandeau du haut)")
    st.hour.set("22")
    st.minute.set("30")
    st.save(quiet=True)
    for _ in range(20):
        app.update()
        time.sleep(0.05)
    check(FAKE_TASK.get("time") == "22:30" and db.get_settings()["auto_time"] == "22:30",
          "changement d'heure : tâche mise à jour à 22:30")
    st.vars["auto_enabled"].set("0")
    st.save(quiet=True)
    for _ in range(20):
        app.update()
        time.sleep(0.05)
    check(not FAKE_TASK, "synchro auto décochée : tâche supprimée")
    st.vars["auto_enabled"].set("1")
    st.hour.set("23")
    st.minute.set("59")
    st.save(quiet=True)
    for _ in range(20):
        app.update()
        time.sleep(0.05)
    st.update_idletasks()
    check(float(st.canvas.bbox("all")[3]) > 0 and st.canvas.cget("yscrollcommand"),
          "Paramètres dans une zone défilante")
    check("JSON-2" in st.proto_hint.cget("text"), "Odoo 20 → protocole JSON-2 affiché")
    st.vars["catchup_days"].set("0")
    import tkinter.messagebox as mb
    mb.showerror = lambda *a, **k: result.setdefault("refused", True)
    check(not st.save(quiet=True) and result.get("refused"), "valeur invalide refusée")
    st.vars["catchup_days"].set("3")
    st.save(quiet=True)
    for tab in (app.tab_att, app.tab_punch):
        tab.f_from.delete(0, "end")
        tab.f_from.insert(0, "01/12/2026")
    app.start_sync(date(2026, 12, 14), date(2026, 12, 15))
    wait()


def wait():
    if app.busy:
        app.after(200, wait)
    else:
        app.after(300, verify)


def check(cond, label):
    print(("  OK   " if cond else "  ÉCHEC ") + label)
    if not cond:
        errors.append(label)


def verify():
    d = app.tab_dash
    check(d.c_ok.value.cget("text") == "4", f"carte « validées » = 4 ({d.c_ok.value.cget('text')})")
    check(d.c_fail.value.cget("text") == "0", "carte « échecs » = 0 (employé non relié écarté)")
    check(d.c_last.value.cget("text") == "Succès", "dernière synchro : Succès")
    check(d.c_emp.value.cget("text") == "3 / 4" and "1 non relié" in d.c_emp.sub.cget("text"),
          f"carte « employés reliés » = 3 / 4 ({d.c_emp.value.cget('text')} · {d.c_emp.sub.cget('text')})")
    check(not d.banner.winfo_manager(), "bandeau masqué une fois configuré")
    console = d.console.get("1.0", "end")
    check("Créée : Awa Ndiaye" in console, "déroulement affiché en direct")

    app.nb.select(app.tab_att)
    app.update()
    rows = app.tab_att.tree.get_children()
    check(len(rows) == 5, f"onglet Présences : 5 lignes ({len(rows)})")
    app.tab_att.f_status.set("ignoré")
    app.tab_att.refresh()
    ign = [app.tab_att.tree.item(i)["values"] for i in app.tab_att.tree.get_children()]
    check(len(ign) == 1 and "15:00" in ign[0][-1], "filtre « ignoré » + raison affichée")
    app.tab_att.f_status.set("Tous")

    app.nb.select(app.tab_emp)
    app.update()
    e = app.tab_emp
    rows = {i: e.tree.item(i)["values"] for i in e.tree.get_children()}
    check(len(rows) == 4, f"onglet Employés : 4 employés vus dans ZKBio Time ({len(rows)})")
    check(rows["1"][2] == "Relié" and rows["1"][4] == "Awa Ndiaye" and rows["1"][6] == 2,
          f"Awa Ndiaye reliée, 2 présences validées ({rows.get('1')})")
    check(rows["99"][2] == "Non relié", "employé 99 : non relié")
    e.f_state.set("Non reliés")
    e.refresh()
    check(list(e.tree.get_children()) == ["99"], "filtre « Non reliés »")
    e.f_state.set("Tous")
    e.refresh()
    e.tree.selection_set("1")
    e.open_attendances(None)
    app.update()
    check(app.nb.select() == str(app.tab_att) and app.tab_att.f_q.get() == "1",
          "double-clic : présences de l'employé")
    app.tab_att.f_q.delete(0, "end")
    app.tab_att.f_status.set("validé")
    app.tab_att.refresh()
    vals = [app.tab_att.tree.item(i)["values"] for i in app.tab_att.tree.get_children()]
    check(vals and all(v[7] == "Pointeuse" for v in vals) and any(v[8] == "Site A" for v in vals),
          "Présences : origine « Pointeuse » et nom de la pointeuse affichés")
    app.tab_att.f_status.set("Tous")

    app.nb.select(app.tab_dev)
    app.update()
    dv = app.tab_dev
    devs = {i: dv.tree.item(i)["values"] for i in dv.tree.get_children()}
    check(set(devs) == {"MB20-A", "MB20-B"} and devs["MB20-A"][3] == "Pointeuse Site A",
          f"onglet Appareils : 2 pointeuses, lieu « Pointeuse Site A » ({devs.get('MB20-A')})")
    import tkinter.simpledialog as sd
    sd.askstring = lambda *a, **k: "Mariste"
    dv.tree.selection_set("MB20-A")
    dv.rename()
    check(dv.tree.item("MB20-A")["values"][3] == "Pointeuse Mariste", "renommer : lieu « Pointeuse Mariste »")
    dv.reset()
    check(dv.tree.item("MB20-A")["values"][2] == "Site A", "reprendre le nom de ZKBio Time")
    M_att = [a for a in M.ATTENDANCES.values() if a.get("in_location")]
    check(M_att and M_att[0]["in_location"].startswith("Pointeuse ") and M_att[0]["in_mode"] == "kiosk",
          "Odoo 20 : lieu écrit dans in_location, mode Kiosque")

    app.nb.select(app.tab_punch)
    app.update()
    check(len(app.tab_punch.tree.get_children()) == 13, "onglet Pointages : 13 pointages bruts")

    app.nb.select(app.tab_logs)
    app.update()
    check(len(app.tab_logs.runs.get_children()) == 1, "onglet Journaux : 1 synchro")
    check(len(app.tab_logs.logs.get_children()) > 5, "journal détaillé de la synchro")

    app.nb.select(app.tab_settings)
    app.update()
    check(app.has_tray(), "icône près de l'horloge créée")
    check(FAKE_STARTUP["on"], "démarrage avec Windows activé à l'enregistrement (par défaut)")
    app.on_close()
    app.update()
    check(app.is_hidden() and app.winfo_exists(), "fermer la fenêtre : logiciel toujours actif, caché")
    check(any("arrière-plan" in n for n in NOTES), "notification « continue en arrière-plan »")
    NOTES.clear()
    app.events.put(("tray", "sync"))
    app.after(300, wait_bg)


def wait_bg():
    if app.busy or not NOTES:
        app.after(200, wait_bg)
        return
    check(any("Synchronisation terminée" in n for n in NOTES),
          f"synchro lancée depuis l'icône, cachée : notification ({NOTES[-1]})")
    app.events.put(("tray", "show"))
    app.after(500, after_show)


def after_show():
    check(not app.is_hidden(), "clic sur l'icône : fenêtre réaffichée")
    app.tab_settings.vars["start_with_windows"].set("0")
    app.tab_settings.save(quiet=True)
    check(not FAKE_STARTUP["on"], "démarrage avec Windows désactivable")
    app.events.put(("tray", "quit"))
    app.after(800, lambda: app.winfo_exists() and app.destroy())


app.after(500, fill_settings)
app.mainloop()
if errors:
    print("ERREURS :", errors)
    sys.exit(1)
print("Interface OK.")
