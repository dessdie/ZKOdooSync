"""Faux serveurs ZKBio Time et Odoo (JSON-RPC + JSON-2) pour tester sans le matériel du client.

    python tests/mock_servers.py      lance BioTime sur :18081 et Odoo sur :18069
"""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

TOKEN = "jeton-test"
API_KEY = "cle-odoo-test"

PUNCHES = []  # dicts BioTime
EMPLOYEES = {1: "Awa Ndiaye", 2: "Moussa Fall", 3: "Fatou Sarr"}
ATTENDANCES = {}  # id -> {employee_id, check_in, check_out, in_mode, out_mode, lieux…}
CALLS = []
VERSION = "18"  # les champs de lieu changent : in_city/out_city (18) → in_location/out_location (19, 20)


def att_fields():
    base = {"id", "employee_id", "check_in", "check_out", "in_mode", "out_mode"}
    return base | ({"in_city", "out_city"} if VERSION == "18" else {"in_location", "out_location"})


def _check_fields(names):
    bad = sorted(set(names) - att_fields())
    if bad:
        raise OdooError(f"Invalid field {bad[0]!r} on model 'hr.attendance'")


def add_app_attendance(emp, check_in, check_out=None, mode="systray", out_mode=None, place="Dakar, Sénégal · Télétravail"):
    """Présence faite depuis Odoo (application, à distance), comme le ferait un employé."""
    in_f, out_f = ("in_city", "out_city") if VERSION == "18" else ("in_location", "out_location")
    new_id = max(ATTENDANCES, default=0) + 1
    ATTENDANCES[new_id] = {"employee_id": emp, "check_in": check_in, "check_out": check_out, "in_mode": mode,
                           "out_mode": (out_mode or mode) if check_out else "manual", in_f: place,
                           out_f: place if check_out else None}
    return new_id


def add_punch(code, when, sn="MB20-A"):
    PUNCHES.append({"id": len(PUNCHES) + 1, "emp_code": str(code), "first_name": EMPLOYEES.get(code, "Inconnu"),
                    "last_name": "", "punch_time": when, "punch_state": "0", "terminal_sn": sn,
                    "terminal_alias": "Site A" if sn.endswith("A") else "Site B"})


class BioTime(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api-token-auth/":
            if data == {"username": "admin", "password": "secret"}:
                return self._send(200, {"token": TOKEN})
            return self._send(400, {"non_field_errors": ["Unable to log in with provided credentials."]})
        self._send(404, {"detail": "Not found"})

    def do_GET(self):
        u = urlsplit(self.path)
        if u.path != "/iclock/api/transactions/":
            return self._send(404, {"detail": "Not found"})
        if self.headers.get("Authorization") != f"Token {TOKEN}":
            return self._send(401, {"detail": "Authentication credentials were not provided."})
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        rows = [p for p in PUNCHES if q.get("start_time", "") <= p["punch_time"] <= q.get("end_time", "9999")]
        size = int(q.get("page_size", 10))
        page = int(q.get("page", 1))
        chunk = rows[(page - 1) * size: page * size]
        # « next » avec un autre hôte, comme le fait parfois BioTime derrière un proxy
        nxt = f"http://127.0.0.1:9/iclock/api/transactions/?{u.query.split('&page=')[0]}&page={page + 1}" \
            if page * size < len(rows) else None
        self._send(200, {"count": len(rows), "next": nxt, "previous": None, "msg": "", "code": 0, "data": chunk})


class OdooError(Exception):
    pass


def _domain_match(rec, domain):
    for field, op, val in domain:
        v = rec.get(field)
        if op == "=" and val is False and v:
            return False
        if op == "=" and val is not False and v != val:
            return False
        if op == "in" and v not in val:
            return False
        if op == ">=" and not (v is not None and v >= val):
            return False
        if op == "<=" and not (v is not None and v <= val):
            return False
    return True


def _check(att_id, vals):
    """Mêmes contraintes que hr.attendance._check_validity d'Odoo 18/19."""
    if not vals.get("check_in"):
        raise OdooError("Le champ « Check In » est obligatoire.")
    if vals.get("check_out") and vals["check_out"] < vals["check_in"]:
        raise OdooError('"Check Out" time cannot be earlier than "Check In" time.')
    emp = vals["employee_id"]
    name = EMPLOYEES[emp]
    others = sorted(((oid, o) for oid, o in ATTENDANCES.items() if oid != att_id and o["employee_id"] == emp),
                    key=lambda t: t[1]["check_in"], reverse=True)
    before_in = next((t for t in others if t[1]["check_in"] <= vals["check_in"]), None)
    if before_in and before_in[1]["check_out"] and before_in[1]["check_out"] > vals["check_in"]:
        raise OdooError(f"Cannot create new attendance record for {name}, "
                        f"the employee was already checked in on {vals['check_in']}")
    if not vals.get("check_out"):
        open_ = next((t for t in others if not t[1]["check_out"]), None)
        if open_:
            raise OdooError(f"Cannot create new attendance record for {name}, "
                            f"the employee hasn't checked out since {open_[1]['check_in']}")
    else:
        before_out = next((t for t in others if t[1]["check_in"] < vals["check_out"]), None)
        if before_out and before_out != before_in:
            raise OdooError(f"Cannot create new attendance record for {name}, "
                            f"the employee was already checked in on {before_out[1]['check_in']}")


def odoo_call(model, method, args, kw):
    CALLS.append((model, method))
    if model == "hr.employee":
        recs = [{"id": i, "name": n, "active": True, "barcode": f"B{i}"} for i, n in EMPLOYEES.items()]
    elif model == "hr.attendance":
        recs = [dict(id=i, **{**a, "employee_id": [a["employee_id"], EMPLOYEES.get(a["employee_id"], "?")]})
                for i, a in ATTENDANCES.items()]
    else:
        raise OdooError(f"Modèle inconnu {model}")
    if method == "search_count":
        return len([r for r in recs if _domain_match(r, args.get("domain", []))])
    if method == "search_read":
        dom = args.get("domain", [])
        out = []
        for r in recs:
            flat = dict(r, employee_id=r["employee_id"][0] if isinstance(r.get("employee_id"), list)
                        else r.get("employee_id"))
            if _domain_match(flat, dom):
                fields = args.get("fields") or r.keys()
                if model == "hr.attendance":
                    _check_fields(fields)
                # Comme Odoo : un champ vide est renvoyé à False
                out.append({f: (r.get(f) if r.get(f) is not None else False) for f in fields})
        return out
    if model == "hr.attendance" and method == "create":
        ids = []
        for vals in args["vals_list"]:
            _check_fields(vals)
            _check(None, vals)
            new_id = max(ATTENDANCES, default=0) + 1
            ATTENDANCES[new_id] = dict({"check_out": None, "in_mode": "manual", "out_mode": "manual"}, **vals)
            ids.append(new_id)
        return ids
    if model == "hr.attendance" and method == "write":
        _check_fields(args["vals"])
        for i in args["ids"]:
            if i not in ATTENDANCES:
                raise OdooError("Record does not exist or has been deleted.")
            merged = dict(ATTENDANCES[i], **args["vals"])
            _check(i, merged)
            ATTENDANCES[i] = merged
        return True
    raise OdooError(f"Méthode non gérée {method}")


class Odoo(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        m = re.match(r"^/json/2/([\w.]+)/(\w+)$", self.path)
        if m:
            if self.headers.get("Authorization") != f"bearer {API_KEY}":
                return self._send(401, {"name": "werkzeug.exceptions.Unauthorized", "message": "Invalid apikey"})
            try:
                return self._send(200, odoo_call(m.group(1), m.group(2), data, {}))
            except OdooError as e:
                return self._send(422, {"name": "odoo.exceptions.ValidationError", "message": str(e)})
        if self.path == "/web/webclient/version_info":
            return self._send(200, {"jsonrpc": "2.0", "id": None, "result": {"server_version": "19.0"}})
        if self.path == "/jsonrpc":
            p = data["params"]
            try:
                if p["service"] == "common" and p["method"] == "version":
                    res = {"server_version": "18.0"}
                elif p["service"] == "common" and p["method"] == "authenticate":
                    res = 2 if p["args"][1:3] == ["admin@test.sn", API_KEY] else False
                else:
                    db, uid, key, model, method, a, kw = p["args"]
                    if key != API_KEY:
                        raise OdooError("Access Denied")
                    if method == "search_read":
                        args = {"domain": a[0], **kw}
                    elif method == "search_count":
                        args = {"domain": a[0]}
                    elif method == "create":
                        args = {"vals_list": [a[0]]}
                    elif method == "write":
                        args = {"ids": a[0], "vals": a[1]}
                    res = odoo_call(model, method, args, kw)
                    if method == "create":
                        res = res[0]
                return self._send(200, {"jsonrpc": "2.0", "id": 1, "result": res})
            except OdooError as e:
                return self._send(200, {"jsonrpc": "2.0", "id": 1, "error": {
                    "code": 200, "message": "Odoo Server Error", "data": {"message": str(e)}}})
        self._send(404, {"message": "not found"})


def start(bt_port=18081, odoo_port=18069):
    servers = [ThreadingHTTPServer(("127.0.0.1", bt_port), BioTime),
               ThreadingHTTPServer(("127.0.0.1", odoo_port), Odoo)]
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    return servers


def seed():
    for p in [(1, "2026-12-14 08:00:00"), (1, "2026-12-14 08:01:00"), (1, "2026-12-14 12:30:00"),
              (1, "2026-12-14 13:30:00"), (1, "2026-12-14 17:05:00"),
              (2, "2026-12-14 07:55:00"), (2, "2026-12-14 17:00:00"),
              (99, "2026-12-14 08:00:00"), (99, "2026-12-14 17:00:00"),
              (3, "2026-12-14 09:00:00"),  # pointage seul le matin : entrée seule
              (2, "2026-12-15 15:00:00"),  # pointage seul l'après-midi : non envoyé
              (1, "2026-12-15 08:10:00"), (1, "2026-12-15 17:20:00")]:
        add_punch(*p, sn="MB20-B" if p[0] == 2 else "MB20-A")


if __name__ == "__main__":
    seed()
    start()
    print("ZKBio Time factice : http://127.0.0.1:18081  (admin / secret)")
    print("Odoo factice       : http://127.0.0.1:18069  (base test, admin@test.sn, clé cle-odoo-test)")
    threading.Event().wait()
