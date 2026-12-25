"""Moteur de synchronisation ZKBio Time → Odoo (hr.attendance).

Étapes d'une synchro :
1. Récupérer les pointages ZKBio Time de la période et les garder dans la base locale
   (doublons ignorés : un pointage = un code employé + une heure).
2. Regrouper les pointages par employé et par jour, puis construire les présences
   (premier/dernier pointage du jour, ou paires entrée/sortie).
3. Vérifier que chaque employé existe dans Odoo (emp_code = id de l'employé par défaut).
4. Pour chaque présence : si elle est déjà validée et inchangée, on la saute ; sinon on la
   cherche dans Odoo (employé + heure d'entrée) pour la mettre à jour, ou on la crée.
   Relancer une synchro ne crée donc jamais de doublon.
"""
import json
import threading
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import db
from .biotime import BioTimeClient
from .odoo import OdooClient

FMT = "%Y-%m-%d %H:%M:%S"

STATUS_OK = "validé"
STATUS_FAIL = "échec"
STATUS_IGNORED = "ignoré"
STATUS_PENDING = "en attente"

RULES = {"first_last": "Premier pointage = entrée, dernier = sortie",
         "pairs": "Paires entrée/sortie successives (pauses comptées)"}
# Jour avec un seul pointage (ou dernier pointage sans sortie avec la règle des paires).
# Odoo exige toujours une heure d'entrée (check_in obligatoire en 18, 19 et 20) : une sortie seule est impossible.
SINGLE_BEFORE = {"checkin": "Entrée seule (sortie laissée vide dans Odoo)",
                 "ignore": "Ne pas envoyer (à saisir dans Odoo)"}
SINGLE_AFTER = {"ignore": "Ne pas envoyer (à saisir dans Odoo)",
                "checkin": "Entrée seule (sortie laissée vide dans Odoo)"}
# Présences déjà pointées dans Odoo (à distance, télétravail…) le même jour que la pointeuse
MERGE_IN = {"earliest": "Garder celle d'Odoo, sauf si la pointeuse est plus tôt",
            "odoo": "Toujours garder celle d'Odoo",
            "device": "Toujours prendre la pointeuse"}
MERGE_OUT = {"device": "Prendre la pointeuse",
             "latest": "La plus tard des deux",
             "odoo": "Garder celle d'Odoo (compléter si elle manque)"}
MERGE_BEFORE = {"separate": "Créer une 2e présence",
                "extend": "Prolonger la présence Odoo jusqu'à la sortie pointeuse"}
LOCATION_FIELDS = {"auto": "Automatique selon la version d'Odoo",
                   "city": "in_city / out_city (Odoo 18)",
                   "location": "in_location / out_location (Odoo 19 et 20)",
                   "none": "Ne pas écrire le lieu"}
DEVICE_MODES = {"kiosk": "Kiosque", "none": "Ne pas changer"}
MATCH_FIELDS = {"id": "ID de l'employé (id)", "barcode": "Badge (barcode)",
                "identification_id": "N° d'identification (identification_id)", "pin": "Code PIN (pin)"}

_run_lock = threading.Lock()


class SyncBusy(Exception):
    pass


class Logger:
    def __init__(self, run_id, callback=None):
        self.run_id = run_id
        self.callback = callback

    def __call__(self, message, level="INFO"):
        db.execute("INSERT INTO logs (run_id, ts, level, message) VALUES (?, ?, ?, ?)",
                   (self.run_id, db.now(), level, message))
        if self.callback:
            try:
                self.callback(level, message)
            except Exception:
                pass


def to_utc(local_str, tz):
    dt = datetime.strptime(local_str, FMT).replace(tzinfo=tz)
    return dt.astimezone(timezone.utc).strftime(FMT)


def from_utc(utc_str, tz):
    dt = datetime.strptime(utc_str, FMT).replace(tzinfo=timezone.utc)
    return dt.astimezone(tz).strftime(FMT)


def norm_hhmm(value, default="13:00"):
    try:
        h, m = (int(p) for p in str(value).strip().split(":"))
        if 0 <= h <= 23 and 0 <= m <= 59:
            return f"{h:02d}:{m:02d}"
    except (ValueError, TypeError):
        pass
    return default


def single_decision(punch_local, settings):
    """Pour une présence sans sortie : ("checkin" | "ignore", raison lisible)."""
    cutoff = norm_hhmm(settings.get("single_cutoff"))
    hhmm = punch_local[11:16]
    if hhmm < cutoff:
        choice = settings.get("single_before") or "checkin"
        when = f"avant {cutoff}"
    else:
        choice = settings.get("single_after") or "ignore"
        when = f"à partir de {cutoff}"
    reason = (f"Pointage seul à {hhmm} ({when}) : non envoyé. Odoo exige une heure d'entrée, "
              f"à compléter à la main dans Odoo." if choice == "ignore" else "")
    return choice, reason


def build_sessions(times, rule, min_gap_minutes):
    """Liste de (entrée, sortie|None) à partir des heures (chaînes triables) d'un employé sur un jour."""
    times = sorted(set(times))
    cleaned = []
    gap = timedelta(minutes=max(0, min_gap_minutes))
    for t in times:
        if cleaned and datetime.strptime(t, FMT) - datetime.strptime(cleaned[-1], FMT) < gap:
            continue  # double badgeage rapproché
        cleaned.append(t)
    if not cleaned:
        return []
    if rule == "pairs":
        out = []
        for i in range(0, len(cleaned), 2):
            out.append((cleaned[i], cleaned[i + 1] if i + 1 < len(cleaned) else None))
        return out
    return [(cleaned[0], cleaned[-1] if len(cleaned) > 1 else None)]


def missing_settings(s):
    """Libellés des paramètres obligatoires encore vides (liste vide = prêt à synchroniser)."""
    from .odoo import resolve_protocol
    required = [("bt_url", "URL de ZKBio Time"), ("bt_user", "Utilisateur ZKBio Time"),
                ("bt_password", "Mot de passe ZKBio Time"), ("odoo_url", "URL d'Odoo"), ("odoo_key", "Clé API Odoo")]
    if resolve_protocol(s.get("odoo_version"), s.get("odoo_protocol")) == "jsonrpc":
        required += [("odoo_db", "Base de données Odoo"), ("odoo_login", "Identifiant Odoo")]
    return [label for key, label in required if not (s.get(key) or "").strip()]


def make_clients(s):
    verify = s.get("verify_ssl", "1") == "1"
    bt = BioTimeClient(s["bt_url"], s["bt_user"], s["bt_password"], verify_ssl=verify)
    od = OdooClient(s["odoo_url"], s["odoo_db"], s["odoo_login"], s["odoo_key"],
                    s["odoo_version"], s["odoo_protocol"], verify_ssl=verify)
    return bt, od


def default_range(settings):
    """Les N derniers jours, aujourd'hui inclus (la synchro quotidienne tourne en fin de journée, 23:59).

    Une synchro faite tôt le matin (avant midi) s'arrête à la veille, pour ne pas envoyer une journée commencée.
    """
    days = max(1, int(settings.get("catchup_days") or 3))
    end = date.today() if datetime.now().hour >= 12 else date.today() - timedelta(days=1)
    return end - timedelta(days=days - 1), end


def run_sync(date_from, date_to, trigger="manuel", fetch=True, callback=None, only_failed=False):
    """Lance une synchronisation ; renvoie l'id de la synchro. Une seule à la fois."""
    if not _run_lock.acquire(blocking=False):
        raise SyncBusy("Une synchronisation est déjà en cours.")
    try:
        running = db.query("SELECT id FROM runs WHERE status='en cours'")
        if running:
            raise SyncBusy(f"Une synchronisation est déjà en cours (n° {running[0]['id']}).")
        run_id = db.execute(
            "INSERT INTO runs (started_at, trigger, date_from, date_to) VALUES (?, ?, ?, ?)",
            (db.now(), trigger, str(date_from), str(date_to)))
        log = Logger(run_id, callback)
        stats = defaultdict(int)
        status, message = "succès", ""
        try:
            _sync(run_id, str(date_from), str(date_to), fetch, only_failed, log, stats)
            if stats["failed"]:
                status = "partiel"
                message = f"{stats['failed']} présence(s) en échec"
            if stats["unmapped"]:
                message = ", ".join(filter(None, [message, f"{stats['unmapped']} présence(s) d'employés non reliés écartée(s)"]))
        except Exception as e:  # erreur bloquante (connexion, configuration…)
            status, message = "erreur", str(e)
            log(f"Synchronisation arrêtée : {e}", "ERROR")
        db.execute(
            "UPDATE runs SET finished_at=?, status=?, fetched=?, created=?, updated=?, skipped=?, "
            "failed=?, ignored=?, message=? WHERE id=?",
            (db.now(), status, stats["fetched"], stats["created"], stats["updated"], stats["skipped"],
             stats["failed"], stats["ignored"], message, run_id))
        log(f"Terminé ({status}) : {stats['created']} créée(s), {stats['updated']} mise(s) à jour, "
            f"{stats['skipped']} déjà à jour, {stats['failed']} en échec, {stats['ignored']} ignorée(s), "
            f"{stats['unmapped']} présence(s) d'employés non reliés écartée(s).",
            "ERROR" if status == "erreur" else ("WARN" if status == "partiel" else "INFO"))
        return run_id
    finally:
        _run_lock.release()


def _sync(run_id, d_from, d_to, fetch, only_failed, log, stats):
    s = db.get_settings()
    tz = ZoneInfo(s["timezone"] or "Africa/Dakar")
    rule = s["rule"]
    gap = int(s.get("min_gap_minutes") or 0)
    match = s.get("odoo_match_field") or "id"
    bt, od = make_clients(s)
    log(f"Période du {d_from} au {d_to} · règle : {RULES.get(rule, rule)} · Odoo {s['odoo_version']} "
        f"en {od.protocol.upper()}")
    cutoff = norm_hhmm(s.get("single_cutoff"))
    log(f"Pointage seul : avant {cutoff} → {SINGLE_BEFORE.get(s.get('single_before'), '?')} ; "
        f"à partir de {cutoff} → {SINGLE_AFTER.get(s.get('single_after'), '?')}")
    merge = s.get("merge_enabled", "1") == "1"
    if merge:
        log(f"Présences déjà pointées dans Odoo : entrée → {MERGE_IN.get(s.get('merge_in'), '?')} ; "
            f"sortie → {MERGE_OUT.get(s.get('merge_out'), '?')} ; présence Odoo terminée avant l'arrivée → "
            f"{MERGE_BEFORE.get(s.get('merge_closed_before'), '?')}")
    else:
        log("Fusion avec les présences faites dans Odoo désactivée.", "WARN")

    # 1. Pointages ZKBio Time
    if fetch:
        log(f"Lecture des pointages ZKBio Time ({bt.url})…")
        rows = bt.transactions(f"{d_from} 00:00:00", f"{d_to} 23:59:59")
        new = 0
        for r in rows:
            if not r["emp_code"] or len(r["punch_time"]) != 19:
                continue
            new += db.execute_count(
                "INSERT OR IGNORE INTO punches (biotime_id, emp_code, emp_name, punch_time, punch_state, "
                "terminal_sn, terminal_alias, fetched_at, run_id) VALUES (?,?,?,?,?,?,?,?,?)",
                (r["biotime_id"], r["emp_code"], r["emp_name"], r["punch_time"], r["punch_state"],
                 r["terminal_sn"], r["terminal_alias"], db.now(), run_id))
        stats["fetched"] = len(rows)
        log(f"{len(rows)} pointage(s) reçu(s) de ZKBio Time, {new} nouveau(x).")
    register_devices()

    punches = db.query(
        "SELECT emp_code, emp_name, punch_time, terminal_sn FROM punches WHERE punch_time >= ? AND punch_time <= ? "
        "ORDER BY punch_time", (f"{d_from} 00:00:00", f"{d_to} 23:59:59"))
    if not punches:
        log("Aucun pointage sur la période.", "WARN")
        return

    # 2. Pointages regroupés par employé et par jour
    groups, names, sn_of = defaultdict(list), {}, {}
    for p in punches:
        key = (p["emp_code"], p["punch_time"][:10])
        groups[key].append(p["punch_time"])
        sn_of[(p["emp_code"], p["punch_time"])] = p["terminal_sn"]
        if p["emp_name"]:
            names[p["emp_code"]] = p["emp_name"]
    if only_failed:
        failed_days = {(r["emp_code"], r["work_date"]) for r in db.query(
            "SELECT emp_code, work_date FROM attendances WHERE status=?", (STATUS_FAIL,))}
        groups = {k: v for k, v in groups.items() if k in failed_days}
    log(f"{len(groups)} journée(s) à traiter pour {len({k[0] for k in groups})} employé(s).")
    if not groups:
        return

    # 3. Employés Odoo
    od.authenticate()
    employees = _employees(od, match, {k[0] for k in groups}, log, names)
    ctx = Ctx(s, od, tz, run_id, log, stats, sn_of)
    ctx.load_odoo(sorted({e["id"] for e in employees.values()}), min(k[1] for k in groups), max(k[1] for k in groups))

    # 4. Rapprochement jour par jour
    unmapped = defaultdict(int)
    for (code, day), times in sorted(groups.items()):
        emp = employees.get(code)
        if not emp:
            # Employé qui pointe sur ZKBio Time mais n'existe pas dans Odoo : simplement écarté, sans échec.
            # Il sera pris en compte dès qu'il sera relié (aucune présence non validée n'est gardée pour lui).
            unmapped[code] += 1
            db.execute("DELETE FROM attendances WHERE emp_code=? AND work_date=? AND status!=?",
                       (code, day, STATUS_OK))
            continue
        db.execute("DELETE FROM attendances WHERE emp_code=? AND work_date=? AND status!=?", (code, day, STATUS_OK))
        sessions = [{"in": a, "out": b} for a, b in build_sessions(times, rule, gap)]
        ctx.reconcile(code, emp, day, sessions, merge)

    if unmapped:
        stats["unmapped"] = sum(unmapped.values())
        codes = sorted(unmapped)
        log(f"{stats['unmapped']} journée(s) de {len(codes)} employé(s) non relié(s) à Odoo écartée(s), sans "
            f"bloquer la synchro : {', '.join(codes[:30])}{'…' if len(codes) > 30 else ''} (voir l'onglet Employés).")


class Ctx:
    """Rapprochement des pointages de la pointeuse avec les présences d'Odoo, pour une synchro."""

    def __init__(self, s, od, tz, run_id, log, stats, sn_of):
        self.s, self.od, self.tz, self.run_id, self.log, self.stats, self.sn_of = s, od, tz, run_id, log, stats, sn_of
        self.loc_fields = location_fields(s)
        self.mode = s.get("device_mode") or "kiosk"
        self.labels = device_labels()
        self.template = s.get("location_template") or "Pointeuse {appareil}"
        # Présences créées par le logiciel : les autres présences d'Odoo ont été faites dans Odoo (à distance…)
        self.ours = {r["odoo_id"] for r in db.query(
            "SELECT odoo_id FROM attendances WHERE odoo_id IS NOT NULL AND COALESCE(origin, 'pointeuse')='pointeuse'")}
        self.by_emp = defaultdict(dict)   # employee_id → {odoo_id: présence (heures UTC)}
        self.open_att = {}                # employee_id → (odoo_id, check_in UTC) de la présence sans sortie

    # --- Lecture d'Odoo ---------------------------------------------------
    def fields(self):
        f = ["id", "employee_id", "check_in", "check_out", "in_mode", "out_mode"]
        return f + list(self.loc_fields or [])

    def load_odoo(self, emp_ids, day_from, day_to):
        if not emp_ids:
            return
        lo = to_utc(f"{day_from} 00:00:00", self.tz)
        hi = to_utc(f"{day_to} 23:59:59", self.tz)
        recs = self.od.search_read("hr.attendance", [["employee_id", "in", emp_ids], ["check_in", ">=", lo],
                                                     ["check_in", "<=", hi]], self.fields())
        recs += self.od.search_read("hr.attendance", [["employee_id", "in", emp_ids], ["check_out", "=", False]],
                                    self.fields())
        for r in recs:
            eid = r["employee_id"][0] if isinstance(r["employee_id"], (list, tuple)) else r["employee_id"]
            att = {k: (v if v is not False else None) for k, v in r.items()}
            att["check_in"], att["check_out"] = _norm(att["check_in"]), _norm(att["check_out"])
            self.by_emp[eid][att["id"]] = att
            if not att["check_out"]:
                self.open_att[eid] = (att["id"], att["check_in"])

    def day_atts(self, eid, day):
        """Présences Odoo de l'employé dont l'entrée tombe ce jour-là (heure locale), triées."""
        out = [a for a in self.by_emp[eid].values() if self.local(a["check_in"])[:10] == day]
        return sorted(out, key=lambda a: a["check_in"])

    # --- Conversions ------------------------------------------------------
    def utc(self, local):
        return to_utc(local, self.tz) if local else None

    def local(self, utc):
        return from_utc(utc, self.tz) if utc else None

    def place(self, code, local_time):
        sn = self.sn_of.get((code, local_time))
        label = self.labels.get(sn) or sn or "?"
        try:
            return self.template.format(appareil=label, sn=sn or "")
        except (KeyError, IndexError, ValueError):
            return f"Pointeuse {label}"

    def device_name(self, code, local_time):
        sn = self.sn_of.get((code, local_time))
        return self.labels.get(sn) or sn

    def side_vals(self, side, code, local_time):
        """Lieu et mode écrits pour l'entrée (« in ») ou la sortie (« out ») prise sur la pointeuse."""
        v = {}
        if self.loc_fields:
            v[self.loc_fields[0 if side == "in" else 1]] = self.place(code, local_time)
        if self.mode != "none":
            v[f"{side}_mode"] = self.mode
        return v

    # --- Rapprochement d'une journée ---------------------------------------
    def reconcile(self, code, emp, day, sessions, merge):
        eid = emp["id"]
        atts = self.day_atts(eid, day)
        app = [a for a in atts if a["id"] not in self.ours] if merge else []
        ours = [a for a in atts if a["id"] in self.ours]
        cutoff = norm_hhmm(self.s.get("single_cutoff"))

        # a) Pointages rattachés à une présence faite dans Odoo (chevauchement)
        groups = defaultdict(list)
        free = []
        for x in sessions:
            a = next((a for a in app if self.overlaps(x, a)), None)
            if a:
                groups[a["id"]].append(x)
            else:
                free.append(x)
        # Présence Odoo terminée avant l'arrivée sur place : 2e présence (défaut) ou prolongation
        if merge and self.s.get("merge_closed_before") == "extend":
            rest = []
            for x in free:
                before = [a for a in app if self.real_out(a) and self.local(self.real_out(a)) < x["in"]]
                if before:
                    groups[before[-1]["id"]].append(dict(x, extend=True))
                else:
                    rest.append(x)
            free = rest
        for a in app:
            if a["id"] in groups:
                self.merge(code, emp, day, a, groups[a["id"]], cutoff)

        # b) Présences déjà créées par le logiciel, puis nouvelles présences
        for x in free:
            o = next((o for o in ours if self.overlaps(x, o)), None)
            if o:
                self.update_ours(code, emp, day, x, o)
            else:
                self.create(code, emp, day, x)

    @staticmethod
    def real_out(a):
        """Sortie d'Odoo, sauf si c'est le départ automatique (heure calculée, pas un vrai pointage)."""
        return None if a.get("out_mode") == "auto_check_out" else a["check_out"]

    def overlaps(self, x, a):
        a_in = self.local(a["check_in"])
        a_out = self.local(self.real_out(a)) or "9999"
        return x["in"] <= a_out and (x["out"] or x["in"]) >= a_in

    def merge(self, code, emp, day, a, xs, cutoff):
        """Fusion avec une présence faite dans Odoo : on garde ce qui vient d'Odoo selon les réglages."""
        name = emp["name"]
        a_in, a_out = self.local(a["check_in"]), self.local(a["check_out"])
        o_out = self.local(self.real_out(a)) if not any(x.get("extend") for x in xs) else None
        dev_in = min(x["in"] for x in xs)
        outs = [x["out"] for x in xs if x["out"]]
        dev_out = max(outs) if outs else None
        if not outs and len(xs) == 1 and dev_in > a_in:
            # Un seul pointage sur l'appareil après l'entrée Odoo : arrivée sur place ou sortie (heure limite)
            if dev_in[11:16] >= cutoff:
                dev_in, dev_out = None, dev_in
        rule_in, rule_out = self.s.get("merge_in") or "earliest", self.s.get("merge_out") or "device"

        new_in = a_in
        if dev_in and (rule_in == "device" or (rule_in == "earliest" and dev_in < a_in)):
            new_in = dev_in
        if rule_out == "device":
            new_out = dev_out or a_out
        elif rule_out == "latest":
            new_out = max(filter(None, [dev_out, o_out])) if (dev_out or o_out) else a_out
        else:  # garder Odoo, compléter seulement si Odoo n'a pas de vraie sortie
            new_out = o_out or dev_out or a_out
        if new_out and new_out <= new_in:
            new_out = a_out if a_out and a_out > new_in else None

        vals, changes = {}, []
        if new_in != a_in:
            vals.update({"check_in": self.utc(new_in)}, **self.side_vals("in", code, new_in))
            changes.append(f"entrée {hm(a_in)} → {hm(new_in)} ({self.place(code, new_in)})")
        if new_out != a_out and new_out:
            vals.update({"check_out": self.utc(new_out)}, **self.side_vals("out", code, new_out))
            auto = " (départ auto)" if a.get("out_mode") == "auto_check_out" else ""
            changes.append(f"sortie {hm(a_out) or '—'}{auto} → {hm(new_out)} ({self.place(code, new_out)})")
        before = {k: a.get(k) for k in self.fields() if k not in ("id", "employee_id")}
        base = self.base(code, emp, day, new_in, new_out, origin="fusion",
                         in_dev=self.device_name(code, new_in) if new_in != a_in else None,
                         out_dev=self.device_name(code, new_out) if new_out != a_out else None)
        if not vals:
            self.stats["skipped"] += 1
            note = f"Présence faite dans Odoo conservée telle quelle (pointeuse : {', '.join(hm(x['in']) for x in xs)})"
            _save(base, STATUS_OK, self.run_id, odoo_id=a["id"], note=note, before=before)
            return
        try:
            self.od.write("hr.attendance", a["id"], vals)
        except Exception as e:
            self.stats["failed"] += 1
            _save(base, STATUS_FAIL, self.run_id, odoo_id=a["id"], error=str(e), before=before)
            self.log(f"Échec de la fusion : {name} ({code}) présence Odoo #{a['id']} : {e}", "ERROR")
            return
        a["check_in"], a["check_out"] = self.utc(new_in), self.utc(new_out)
        a["out_mode"] = vals.get("out_mode", a.get("out_mode"))
        if new_out and self.open_att.get(emp["id"], (None,))[0] == a["id"]:
            del self.open_att[emp["id"]]
        self.stats["updated"] += 1
        note = f"Fusion avec la présence Odoo #{a['id']} : " + " ; ".join(changes)
        _save(base, STATUS_OK, self.run_id, odoo_id=a["id"], note=note, before=before)
        self.log(f"Fusionnée : {name} ({code}) {day} · " + " ; ".join(changes) + f" [Odoo #{a['id']}]")

    def update_ours(self, code, emp, day, x, o):
        """Présence créée par le logiciel lors d'une synchro précédente : mise à jour si besoin."""
        o_in, o_out = self.local(o["check_in"]), self.local(o["check_out"])
        new_out = x["out"] or o_out
        vals = {}
        if x["in"] != o_in:
            vals.update({"check_in": self.utc(x["in"])}, **self.side_vals("in", code, x["in"]))
        if new_out != o_out and x["out"]:
            vals.update({"check_out": self.utc(new_out)}, **self.side_vals("out", code, new_out))
        base = self.base(code, emp, day, x["in"], new_out, origin="pointeuse",
                         in_dev=self.device_name(code, x["in"]),
                         out_dev=self.device_name(code, new_out) if new_out else None)
        if not vals:
            self.stats["skipped"] += 1
            _save(base, STATUS_OK, self.run_id, odoo_id=o["id"])
            return
        try:
            self.od.write("hr.attendance", o["id"], vals)
        except Exception as e:
            self.stats["failed"] += 1
            _save(base, STATUS_FAIL, self.run_id, odoo_id=o["id"], error=str(e))
            self.log(f"Échec : {emp['name']} ({code}) {x['in']} : {e}", "ERROR")
            return
        o["check_in"], o["check_out"] = self.utc(x["in"]), self.utc(new_out)
        if new_out and self.open_att.get(emp["id"], (None,))[0] == o["id"]:
            del self.open_att[emp["id"]]
        self.stats["updated"] += 1
        _save(base, STATUS_OK, self.run_id, odoo_id=o["id"])
        self.log(f"Mise à jour : {emp['name']} ({code}) {x['in']} → {new_out or '—'} [Odoo #{o['id']}]")

    def create(self, code, emp, day, x):
        name = emp["name"]
        base = self.base(code, emp, day, x["in"], x["out"], origin="pointeuse",
                         in_dev=self.device_name(code, x["in"]),
                         out_dev=self.device_name(code, x["out"]) if x["out"] else None)
        if not x["out"]:
            choice, reason = single_decision(x["in"], self.s)
            if choice == "ignore":
                _save(base, STATUS_IGNORED, self.run_id, error=reason)
                self.stats["ignored"] += 1
                self.log(f"Non envoyée : {name} ({code}) {reason}", "WARN")
                return
            other = self.open_att.get(emp["id"])
            if other:
                err = (f"{name} a déjà une présence sans sortie dans Odoo depuis le "
                       f"{self.local(other[1])[:16]} : Odoo n'en accepte qu'une par employé. Ajoutez sa sortie "
                       f"dans Odoo (ou activez le départ automatique), puis relancez les échecs.")
                _save(base, STATUS_FAIL, self.run_id, error=err)
                self.stats["failed"] += 1
                self.log(f"Échec : {err}", "ERROR")
                return
        vals = dict({"employee_id": emp["id"], "check_in": self.utc(x["in"])}, **self.side_vals("in", code, x["in"]))
        if x["out"]:
            vals.update({"check_out": self.utc(x["out"])}, **self.side_vals("out", code, x["out"]))
        try:
            odoo_id = self.od.create("hr.attendance", vals)
        except Exception as e:
            self.stats["failed"] += 1
            _save(base, STATUS_FAIL, self.run_id, error=str(e))
            self.log(f"Échec : {name} ({code}) {x['in']} : {e}", "ERROR")
            return
        att = {"id": odoo_id, "check_in": self.utc(x["in"]), "check_out": self.utc(x["out"]),
               "out_mode": vals.get("out_mode")}
        self.by_emp[emp["id"]][odoo_id] = att
        self.ours.add(odoo_id)
        if not x["out"]:
            self.open_att[emp["id"]] = (odoo_id, att["check_in"])
        self.stats["created"] += 1
        _save(base, STATUS_OK, self.run_id, odoo_id=odoo_id)
        self.log(f"Créée : {name} ({code}) {x['in']} → {x['out'] or '—'} [Odoo #{odoo_id}]")

    def base(self, code, emp, day, cin, cout, origin, in_dev=None, out_dev=None):
        return {"emp_code": code, "employee_id": emp["id"], "employee_name": emp["name"], "work_date": day,
                "check_in_local": cin, "check_out_local": cout, "check_in_utc": self.utc(cin),
                "check_out_utc": self.utc(cout), "origin": origin, "in_device": in_dev, "out_device": out_dev}


def hm(local):
    return local[11:16] if local else None


def location_fields(s):
    """Champs Odoo du lieu de pointage : (entrée, sortie) ou None pour ne rien écrire."""
    v = s.get("location_field") or "auto"
    if v == "auto":
        try:
            v = "location" if int(str(s.get("odoo_version") or "18").split(".")[0]) >= 19 else "city"
        except ValueError:
            v = "city"
    if v == "none":
        return None
    return ("in_city", "out_city") if v == "city" else ("in_location", "out_location")


def register_devices():
    """Ajoute les pointeuses vues dans les pointages ; le nom affiché reste celui choisi par l'utilisateur."""
    now = db.now()
    for r in db.query("SELECT terminal_sn sn, MAX(terminal_alias) alias, MIN(punch_time) a, MAX(punch_time) b "
                      "FROM punches WHERE terminal_sn IS NOT NULL AND terminal_sn != '' GROUP BY terminal_sn"):
        db.execute("INSERT INTO devices (sn, alias, label, first_seen, last_seen) VALUES (?,?,?,?,?) "
                   "ON CONFLICT(sn) DO UPDATE SET alias=COALESCE(excluded.alias, devices.alias), "
                   "last_seen=excluded.last_seen", (r["sn"], r["alias"], r["alias"] or r["sn"], r["a"] or now, r["b"]))


def device_labels():
    return {r["sn"]: r["label"] or r["alias"] or r["sn"] for r in db.query("SELECT * FROM devices")}


def _employees(od, match, codes, log, names=None):
    """{emp_code: {"id", "name"}} pour les employés trouvés dans Odoo ; la correspondance est gardée en base."""
    ctx = {"active_test": False}
    if match == "id":
        ids = sorted({int(c) for c in codes if c.isdigit()})
        bad = sorted(c for c in codes if not c.isdigit())
        if bad:
            log(f"Codes non numériques, impossibles à relier à un id Odoo : {', '.join(bad)}", "WARN")
        recs = od.search_read("hr.employee", [["id", "in", ids]], ["id", "name", "active"], context=ctx) if ids else []
        found = {str(r["id"]): r for r in recs}
    else:
        recs = od.search_read("hr.employee", [[match, "in", sorted(codes)]], ["id", "name", "active", match],
                              context=ctx)
        found = {str(r[match]): r for r in recs if r.get(match)}
    archived = [r["name"] for r in found.values() if r.get("active") is False]
    if archived:
        log(f"Employé(s) archivé(s) dans Odoo : {', '.join(archived)}", "WARN")
    log(f"{len(found)} employé(s) reconnu(s) dans Odoo, {len(codes) - len(found)} non relié(s).")
    now = db.now()
    names = names or {}
    for c in codes:
        r = found.get(c)
        db.execute(
            "INSERT INTO employees (emp_code, bt_name, mapped, odoo_id, odoo_name, odoo_active, checked_at) "
            "VALUES (?,?,?,?,?,?,?) ON CONFLICT(emp_code) DO UPDATE SET "
            "bt_name=COALESCE(excluded.bt_name, employees.bt_name), mapped=excluded.mapped, odoo_id=excluded.odoo_id, "
            "odoo_name=excluded.odoo_name, odoo_active=excluded.odoo_active, checked_at=excluded.checked_at",
            (c, names.get(c), 1 if r else 0, r["id"] if r else None, r["name"] if r else None,
             (0 if r.get("active") is False else 1) if r else None, now))
    return found


def check_employees():
    """Vérifie dans Odoo tous les codes employés vus dans ZKBio Time. Renvoie (reliés, non reliés)."""
    s = db.get_settings()
    missing = missing_settings(s)
    if missing:
        raise ValueError("Paramètres incomplets : " + ", ".join(missing))
    _bt, od = make_clients(s)
    od.authenticate()
    rows = db.query("SELECT emp_code, MAX(emp_name) n FROM punches GROUP BY emp_code")
    codes = {r["emp_code"] for r in rows}
    if not codes:
        return 0, 0
    found = _employees(od, s.get("odoo_match_field") or "id", codes, lambda *a: None,
                       {r["emp_code"]: r["n"] for r in rows if r["n"]})
    return len(found), len(codes) - len(found)


def _norm(value):
    return str(value).replace("T", " ")[:19] if value else None


def _save(base, status, run_id, odoo_id=None, error=None, note=None, before=None):
    now = db.now()
    row = dict({"origin": "pointeuse", "in_device": None, "out_device": None}, **base)
    prev_before = None
    if odoo_id:
        # Une présence Odoo = une seule ligne locale, même si son heure d'entrée a changé
        old = db.query("SELECT odoo_before FROM attendances WHERE odoo_id=? AND odoo_before IS NOT NULL", (odoo_id,))
        prev_before = old[0]["odoo_before"] if old else None
        db.execute("DELETE FROM attendances WHERE odoo_id=? AND NOT (emp_code=? AND check_in_utc=?)",
                   (odoo_id, row["emp_code"], row["check_in_utc"]))
    db.execute(
        "INSERT INTO attendances (emp_code, employee_id, employee_name, work_date, check_in_local, check_out_local, "
        "check_in_utc, check_out_utc, status, odoo_id, error, attempts, last_run_id, synced_at, updated_at, "
        "origin, note, odoo_before, in_device, out_device) "
        "VALUES (:emp_code, :employee_id, :employee_name, :work_date, :check_in_local, :check_out_local, "
        ":check_in_utc, :check_out_utc, :status, :odoo_id, :error, 1, :run_id, :synced_at, :now, "
        ":origin, :note, :before, :in_device, :out_device) "
        "ON CONFLICT(emp_code, check_in_utc) DO UPDATE SET employee_id=excluded.employee_id, "
        "employee_name=excluded.employee_name, check_out_local=excluded.check_out_local, "
        "check_out_utc=excluded.check_out_utc, status=excluded.status, "
        "odoo_id=COALESCE(excluded.odoo_id, attendances.odoo_id), error=excluded.error, "
        "attempts=attendances.attempts + 1, last_run_id=excluded.last_run_id, "
        "synced_at=COALESCE(excluded.synced_at, attendances.synced_at), updated_at=excluded.updated_at, "
        "origin=excluded.origin, note=COALESCE(excluded.note, attendances.note), "
        "odoo_before=COALESCE(attendances.odoo_before, excluded.odoo_before), "
        "in_device=excluded.in_device, out_device=excluded.out_device",
        dict(row, status=status, odoo_id=odoo_id, error=error, run_id=run_id, note=note,
             before=prev_before or (json.dumps(before, ensure_ascii=False) if before else None),
             synced_at=now if status == STATUS_OK else None, now=now))


def failed_range():
    r = db.query("SELECT MIN(work_date) a, MAX(work_date) b FROM attendances WHERE status=?", (STATUS_FAIL,))
    return (r[0]["a"], r[0]["b"]) if r and r[0]["a"] else (None, None)
