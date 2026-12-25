"""Scénario complet contre les faux serveurs, pour Odoo 18 (JSON-RPC) puis Odoo 19/20 (JSON-2).

    python tests/test_sync.py
"""
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mock_servers as M  # noqa: E402


def check(cond, label):
    print(("  OK   " if cond else "  ÉCHEC ") + label)
    if not cond:
        raise SystemExit(1)


def scenario(version, protocol_label):
    tmp = tempfile.mkdtemp()
    os.environ["ZKODOO_DATA"] = tmp
    for mod in [m for m in sys.modules if m.startswith("zkodoo")]:
        del sys.modules[mod]
    from zkodoo import biotime, db, sync
    biotime.BioTimeClient.PAGE_SIZE = 4  # force la pagination
    db.init()
    db.save_settings({"odoo_url": "http://127.0.0.1:18069", "odoo_db": "test", "odoo_login": "admin@test.sn",
                      "odoo_key": M.API_KEY, "odoo_version": version, "bt_url": "http://127.0.0.1:18081",
                      "bt_user": "admin", "bt_password": "secret"})
    M.ATTENDANCES.clear()
    M.VERSION = version
    print(f"\n=== Odoo {version} ({protocol_label}) ===")

    check(db.get_settings()["odoo_key"] == M.API_KEY, "clé API chiffrée puis relue")
    raw = db.query("SELECT value FROM settings WHERE key='odoo_key'")[0]["value"]
    check(M.API_KEY not in raw, "clé API non stockée en clair")

    logs = []
    run = sync.run_sync("2026-12-14", "2026-12-15", callback=lambda l, m: logs.append((l, m)))
    r = db.query("SELECT * FROM runs WHERE id=?", (run,))[0]
    att = {(a["emp_code"], a["work_date"]): a for a in db.query("SELECT * FROM attendances")}
    check(r["fetched"] == 13, f"13 pointages lus en plusieurs pages ({r['fetched']})")
    check(r["created"] == 4, f"4 présences créées dans Odoo ({r['created']})")
    check(r["status"] == "succès" and r["failed"] == 0 and ("99", "2026-12-14") not in att,
          "employé 99 absent d'Odoo : écarté sans échec, synchro non bloquée")
    check("non reliés" in r["message"], f"synchro : employés non reliés signalés ({r['message']})")
    emps = {e["emp_code"]: e for e in db.query("SELECT * FROM employees")}
    check(emps["99"]["mapped"] == 0 and emps["1"]["mapped"] == 1 and emps["1"]["odoo_name"] == "Awa Ndiaye",
          "correspondance des employés gardée (99 non relié, 1 = Awa Ndiaye)")
    fatou = [a for a in M.ATTENDANCES.values() if a["employee_id"] == 3]
    check(att[("3", "2026-12-14")]["status"] == "validé" and len(fatou) == 1 and fatou[0]["check_out"] is None,
          "pointage seul à 09:00 (avant 13:00) : entrée seule, sortie vide")
    a2 = att[("2", "2026-12-15")]
    check(a2["status"] == "ignoré" and "15:00" in a2["error"] and r["ignored"] == 1,
          "pointage seul à 15:00 (après 13:00) : non envoyé, raison affichée")
    a1 = att[("1", "2026-12-14")]
    check((a1["check_in_local"], a1["check_out_local"]) == ("2026-12-14 08:00:00", "2026-12-14 17:05:00"),
          "premier/dernier pointage du jour")
    check(len(M.ATTENDANCES) == 4, "4 présences dans Odoo")

    run = sync.run_sync("2026-12-14", "2026-12-15")
    r = db.query("SELECT * FROM runs WHERE id=?", (run,))[0]
    check(r["created"] == 0 and r["skipped"] == 4 and len(M.ATTENDANCES) == 4,
          "2e synchro : aucun doublon, 4 présences inchangées")

    M.add_punch(2, "2026-12-14 18:30:00")
    run = sync.run_sync("2026-12-14", "2026-12-14")
    r = db.query("SELECT * FROM runs WHERE id=?", (run,))[0]
    moussa = [a for a in M.ATTENDANCES.values() if a["employee_id"] == 2][0]
    check(r["updated"] == 1 and moussa["check_out"] == "2026-12-14 18:30:00", "pointage tardif : sortie mise à jour")

    gone = [i for i, a in M.ATTENDANCES.items() if a["employee_id"] == 1 and a["check_in"].startswith("2026-12-15")][0]
    del M.ATTENDANCES[gone]
    sync.run_sync("2026-12-15", "2026-12-15")
    check(len(M.ATTENDANCES) == 4, "présence supprimée dans Odoo : recréée")

    M.EMPLOYEES[99] = "Nouvel employé"
    check(sync.check_employees() == (4, 0), "bouton « Vérifier dans Odoo » : 99 maintenant relié")
    run = sync.run_sync("2026-12-14", "2026-12-14", fetch=False)
    r = db.query("SELECT * FROM runs WHERE id=?", (run,))[0]
    check(r["created"] == 1 and r["failed"] == 0, "employé créé dans Odoo : ses présences partent à la synchro suivante")
    del M.EMPLOYEES[99]
    check(sync.check_employees() == (3, 1), "vérification : 99 de nouveau non relié")

    # Deuxième entrée seule alors que la première est encore ouverte dans Odoo
    M.add_punch(3, "2026-12-16 08:30:00")
    run = sync.run_sync("2026-12-16", "2026-12-16")
    r = db.query("SELECT * FROM runs WHERE id=?", (run,))[0]
    err = db.query("SELECT error FROM attendances WHERE emp_code='3' AND work_date='2026-12-16'")[0]["error"]
    check(r["failed"] == 1 and "sans sortie" in err and "2026-12-14 09:00" in err,
          "2e entrée seule refusée avec un message clair (présence ouverte du 14)")

    # La sortie du 14 arrive : la présence ouverte est complétée, puis la relance passe
    M.add_punch(3, "2026-12-14 17:00:00")
    run = sync.run_sync("2026-12-14", "2026-12-14")
    r = db.query("SELECT * FROM runs WHERE id=?", (run,))[0]
    f14 = [a for a in M.ATTENDANCES.values() if a["employee_id"] == 3 and a["check_in"].startswith("2026-12-14")][0]
    check(r["updated"] == 1 and f14["check_out"] == "2026-12-14 17:00:00", "sortie arrivée plus tard : entrée complétée")
    run = sync.run_sync(*sync.failed_range(), "relance", fetch=False, only_failed=True)
    r = db.query("SELECT * FROM runs WHERE id=?", (run,))[0]
    st16 = db.query("SELECT status FROM attendances WHERE emp_code='3' AND work_date='2026-12-16'")[0]["status"]
    check(r["created"] == 1 and st16 == "validé", "relance : l'entrée seule du 16 passe ensuite")

    # Option « entrée seule » aussi l'après-midi
    db.save_settings({"single_after": "checkin"})
    run = sync.run_sync("2026-12-15", "2026-12-15", fetch=False)
    r = db.query("SELECT * FROM runs WHERE id=?", (run,))[0]
    m15 = [a for a in M.ATTENDANCES.values() if a["employee_id"] == 2 and a["check_in"].startswith("2026-12-15")]
    check(r["created"] == 1 and m15 and m15[0]["check_out"] is None, "option après 13:00 = entrée seule")

    s = {"single_cutoff": "13:00", "single_before": "checkin", "single_after": "ignore"}
    check(sync.single_decision("2026-12-14 12:59:00", s)[0] == "checkin"
          and sync.single_decision("2026-12-14 13:00:00", s)[0] == "ignore", "limite : 12:59 entrée, 13:00 non envoyé")

    db.save_settings({"rule": "pairs"})
    M.ATTENDANCES.clear()
    db.execute("DELETE FROM attendances")
    sync.run_sync("2026-12-14", "2026-12-14", fetch=False)
    awa = sorted((a["check_in"], a["check_out"]) for a in M.ATTENDANCES.values() if a["employee_id"] == 1)
    check(awa == [("2026-12-14 08:00:00", "2026-12-14 12:30:00"), ("2026-12-14 13:30:00", "2026-12-14 17:05:00")],
          "règle « paires » : pause déduite (double badgeage de 08:01 écarté)")

    db.save_settings({"odoo_key": "mauvaise"})
    run = sync.run_sync("2026-12-14", "2026-12-14", fetch=False)
    r = db.query("SELECT * FROM runs WHERE id=?", (run,))[0]
    check(r["status"] in ("erreur", "succès") , f"clé API fausse : {r['status']} — {r['message'] or 'rien à envoyer'}")

    shutil.rmtree(tmp, ignore_errors=True)


def merge_scenario(version, protocol_label):
    """Présences faites dans Odoo (à distance) + pointages sur l'appareil le même jour."""
    tmp = tempfile.mkdtemp()
    os.environ["ZKODOO_DATA"] = tmp
    for mod in [m for m in sys.modules if m.startswith("zkodoo")]:
        del sys.modules[mod]
    from zkodoo import db, sync
    db.init()
    db.save_settings({"odoo_url": "http://127.0.0.1:18069", "odoo_db": "test", "odoo_login": "admin@test.sn",
                      "odoo_key": M.API_KEY, "odoo_version": version, "bt_url": "http://127.0.0.1:18081",
                      "bt_user": "admin", "bt_password": "secret"})
    db.execute("INSERT INTO devices (sn, alias, label) VALUES ('MB20-A', 'Site A', 'Mariste')")
    M.VERSION = version
    M.ATTENDANCES.clear()
    M.PUNCHES.clear()
    in_f, out_f = ("in_city", "out_city") if version == "18" else ("in_location", "out_location")
    tele = "Dakar, Sénégal · Télétravail"
    print(f"\n=== Fusion avec les présences Odoo · Odoo {version} ({protocol_label}) ===")

    def day_atts(emp, day):
        return sorted((a for a in M.ATTENDANCES.values() if a["employee_id"] == emp and a["check_in"].startswith(day)),
                      key=lambda a: a["check_in"])

    # Employé 1
    a20 = M.add_app_attendance(1, "2026-12-20 09:00:00")                          # entrée à distance, sans sortie
    M.add_punch(1, "2026-12-20 11:00:00"); M.add_punch(1, "2026-12-20 17:00:00")
    a21 = M.add_app_attendance(1, "2026-12-21 09:00:00", "2026-12-21 17:30:00")   # sortie faite dans Odoo
    M.add_punch(1, "2026-12-21 11:00:00"); M.add_punch(1, "2026-12-21 17:05:00")
    a22 = M.add_app_attendance(1, "2026-12-22 09:00:00", "2026-12-22 17:30:00", out_mode="auto_check_out")
    M.add_punch(1, "2026-12-22 17:05:00")
    # Employé 2
    b20 = M.add_app_attendance(2, "2026-12-20 09:00:00")                          # arrivée sur place à 11:00
    M.add_punch(2, "2026-12-20 11:00:00")
    b21 = M.add_app_attendance(2, "2026-12-21 09:00:00", "2026-12-21 17:00:00")   # pointeuse plus tôt
    M.add_punch(2, "2026-12-21 08:00:00"); M.add_punch(2, "2026-12-21 17:10:00")
    # Employé 3
    M.add_app_attendance(3, "2026-12-20 09:00:00", "2026-12-20 10:30:00")         # terrain puis trajet
    M.add_punch(3, "2026-12-20 11:00:00"); M.add_punch(3, "2026-12-20 17:00:00")
    c21 = M.add_app_attendance(3, "2026-12-21 14:00:00")                          # à distance l'après-midi
    M.add_punch(3, "2026-12-21 08:00:00"); M.add_punch(3, "2026-12-21 12:00:00")

    run = sync.run_sync("2026-12-20", "2026-12-22")
    r = db.query("SELECT * FROM runs WHERE id=?", (run,))[0]
    check(r["failed"] == 0 and r["status"] == "succès", f"aucune erreur ({r['status']} · {r['message'] or 'ok'})")

    a = M.ATTENDANCES[a20]
    check(len(day_atts(1, "2026-12-20")) == 1 and a["check_in"] == "2026-12-20 09:00:00"
          and a["check_out"] == "2026-12-20 17:00:00",
          "entrée Odoo 09:00 sans sortie + pointeuse 11:00/17:00 → même présence, sortie 17:00")
    check(a[in_f] == tele and a[out_f] == "Pointeuse Mariste" and a["out_mode"] == "kiosk" and a["in_mode"] == "systray",
          f"lieu : entrée « Télétravail » gardée, sortie « Pointeuse Mariste » ({in_f}/{out_f})")
    check(M.ATTENDANCES[a21]["check_out"] == "2026-12-21 17:05:00" and M.ATTENDANCES[a21]["check_in"] == "2026-12-21 09:00:00",
          "sortie faite dans Odoo 17:30 → remplacée par la pointeuse 17:05")
    check(M.ATTENDANCES[a22]["check_out"] == "2026-12-22 17:05:00",
          "départ automatique d'Odoo 17:30 → remplacé par la pointeuse 17:05")
    check(M.ATTENDANCES[b20]["check_out"] is None and len(day_atts(2, "2026-12-20")) == 1,
          "entrée Odoo + un seul pointage à 11:00 (arrivée sur place) → présence laissée ouverte")
    b = M.ATTENDANCES[b21]
    check((b["check_in"], b["check_out"]) == ("2026-12-21 08:00:00", "2026-12-21 17:10:00")
          and b[in_f] == "Pointeuse Mariste", "pointeuse 08:00 avant l'entrée Odoo 09:00 → entrée 08:00 (lieu pointeuse)")
    c20 = day_atts(3, "2026-12-20")
    check([(x["check_in"][11:16], x["check_out"][11:16]) for x in c20] == [("09:00", "10:30"), ("11:00", "17:00")],
          "Odoo 09:00–10:30 puis pointeuse 11:00–17:00 → 2e présence créée")
    c = day_atts(3, "2026-12-21")
    check([(x["check_in"][11:16], (x["check_out"] or "—")[11:16] or "—") for x in c] == [("08:00", "12:00"), ("14:00", "—")]
          and M.ATTENDANCES[c21]["check_out"] is None, "pointeuse 08:00–12:00 puis Odoo 14:00 → présences séparées")

    local = {(x["emp_code"], x["work_date"]): x for x in db.query("SELECT * FROM attendances")}
    f = local[("1", "2026-12-21")]
    check(f["origin"] == "fusion" and "17:30" in f["note"] and "17:05" in f["note"] and "Télétravail" in f["odoo_before"],
          f"traçabilité : origine, note et valeurs Odoo d'avant ({f['note']})")
    check(local[("2", "2026-12-20")]["status"] == "validé" and "conservée" in local[("2", "2026-12-20")]["note"],
          "présence Odoo conservée : notée comme telle")

    snapshot = {k: dict(v) for k, v in M.ATTENDANCES.items()}
    run = sync.run_sync("2026-12-20", "2026-12-22", fetch=False)
    r = db.query("SELECT * FROM runs WHERE id=?", (run,))[0]
    check(r["created"] == 0 and r["updated"] == 0 and r["failed"] == 0 and M.ATTENDANCES == snapshot,
          "2e synchro : rien ne change (aucun doublon, aucune réécriture)")
    f2 = db.query("SELECT odoo_before FROM attendances WHERE odoo_id=?", (a21,))[0]["odoo_before"]
    check("17:30" in f2, "valeurs d'origine gardées après une 2e synchro")

    # Réglage : prolonger la présence Odoo terminée avant l'arrivée
    db.save_settings({"merge_closed_before": "extend"})
    d23 = M.add_app_attendance(1, "2026-12-23 09:00:00", "2026-12-23 10:30:00")
    M.add_punch(1, "2026-12-23 11:00:00"); M.add_punch(1, "2026-12-23 17:00:00")
    sync.run_sync("2026-12-23", "2026-12-23")
    check(len(day_atts(1, "2026-12-23")) == 1 and M.ATTENDANCES[d23]["check_out"] == "2026-12-23 17:00:00",
          "réglage « prolonger » : présence Odoo 09:00 prolongée jusqu'à 17:00")

    # Réglage : toujours prendre l'entrée de la pointeuse
    db.save_settings({"merge_in": "device"})
    d24 = M.add_app_attendance(1, "2026-12-24 09:00:00")
    M.add_punch(1, "2026-12-24 11:00:00"); M.add_punch(1, "2026-12-24 17:00:00")
    sync.run_sync("2026-12-24", "2026-12-24")
    d = M.ATTENDANCES[d24]
    check((d["check_in"], d["check_out"]) == ("2026-12-24 11:00:00", "2026-12-24 17:00:00") and d[in_f] == "Pointeuse Mariste",
          "réglage « toujours la pointeuse » : entrée et sortie remplacées")

    # Fusion désactivée : ancien comportement, Odoo refuse le chevauchement
    db.save_settings({"merge_enabled": "0", "merge_in": "earliest"})
    M.add_app_attendance(3, "2026-12-23 09:00:00", "2026-12-23 17:30:00")
    M.add_punch(3, "2026-12-23 08:00:00"); M.add_punch(3, "2026-12-23 17:05:00")
    run = sync.run_sync("2026-12-23", "2026-12-23")
    r = db.query("SELECT * FROM runs WHERE id=?", (run,))[0]
    st = db.query("SELECT status FROM attendances WHERE emp_code='3' AND work_date='2026-12-23'")[0]["status"]
    check(r["failed"] >= 1 and st == "échec", "fusion désactivée : chevauchement refusé par Odoo (le cas d'origine)")
    db.save_settings({"merge_enabled": "1"})
    run = sync.run_sync(*sync.failed_range(), "relance", fetch=False, only_failed=True)
    r = db.query("SELECT * FROM runs WHERE id=?", (run,))[0]
    f23 = day_atts(3, "2026-12-23")
    check(r["failed"] == 0 and len(f23) == 1 and (f23[0]["check_in"][11:16], f23[0]["check_out"][11:16]) == ("08:00", "17:05"),
          "fusion réactivée : la relance des échecs passe (08:00–17:05, une seule présence)")

    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    M.seed()
    M.start()
    snapshot = list(M.PUNCHES)
    scenario("18", "JSON-RPC")
    M.PUNCHES[:] = snapshot
    scenario("19", "JSON-2")
    M.PUNCHES[:] = snapshot
    scenario("20", "JSON-2")
    for v, label in (("18", "JSON-RPC"), ("19", "JSON-2"), ("20", "JSON-2")):
        merge_scenario(v, label)
    print("\nTous les tests sont passés.")
