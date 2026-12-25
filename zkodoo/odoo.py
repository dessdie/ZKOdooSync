"""Client de l'API externe d'Odoo.

- Odoo 18 : JSON-RPC (/jsonrpc), identifiant + clé API (ou mot de passe).
- Odoo 19 et 20 : JSON-2 (/json/2/<modèle>/<méthode>), clé API en jeton « bearer ».
  JSON-RPC reste utilisable jusqu'à sa suppression (Odoo 22) en forçant le protocole.
"""
from . import http


class OdooError(Exception):
    pass


PROTOCOLS = {"auto": "Automatique selon la version", "jsonrpc": "JSON-RPC (/jsonrpc)", "json2": "JSON-2 (/json/2)"}


def resolve_protocol(version, protocol):
    if protocol in ("jsonrpc", "json2"):
        return protocol
    try:
        return "json2" if int(str(version).split(".")[0]) >= 19 else "jsonrpc"
    except ValueError:
        return "jsonrpc"


class OdooClient:
    def __init__(self, url, db, login, api_key, version="18", protocol="auto", verify_ssl=True, timeout=120):
        if not url:
            raise OdooError("L'URL d'Odoo n'est pas renseignée.")
        if not api_key:
            raise OdooError("La clé API Odoo n'est pas renseignée.")
        self.url = url.rstrip("/")
        self.db = db
        self.login = login
        self.key = api_key
        self.protocol = resolve_protocol(version, protocol)
        self.verify_ssl = verify_ssl
        self.timeout = timeout
        self.uid = None
        if self.protocol == "jsonrpc" and not (db and login):
            raise OdooError("En JSON-RPC, la base de données et l'identifiant Odoo sont requis.")

    # --- JSON-RPC -------------------------------------------------------
    def _rpc(self, service, method, args):
        payload = {"jsonrpc": "2.0", "method": "call", "id": 1,
                   "params": {"service": service, "method": method, "args": args}}
        try:
            res = http.request("POST", http.join(self.url, "/jsonrpc"), payload,
                               timeout=self.timeout, verify_ssl=self.verify_ssl)
        except http.HttpError as e:
            raise OdooError(f"Odoo injoignable : {e}")
        if res.get("error"):
            err = res["error"]
            data = err.get("data") or {}
            raise OdooError(data.get("message") or err.get("message") or str(err))
        return res.get("result")

    def authenticate(self):
        if self.protocol == "json2":
            return None
        uid = self._rpc("common", "authenticate", [self.db, self.login, self.key, {}])
        if not uid:
            raise OdooError("Authentification Odoo refusée : vérifiez base, identifiant et clé API.")
        self.uid = uid
        return uid

    def _execute_kw(self, model, method, args, kwargs=None):
        if self.uid is None:
            self.authenticate()
        return self._rpc("object", "execute_kw", [self.db, self.uid, self.key, model, method, args, kwargs or {}])

    # --- JSON-2 ---------------------------------------------------------
    def _json2(self, model, method, body):
        headers = {"Authorization": f"bearer {self.key}"}
        if self.db:
            headers["X-Odoo-Database"] = self.db
        try:
            return http.request("POST", http.join(self.url, f"/json/2/{model}/{method}"), body,
                                headers=headers, timeout=self.timeout, verify_ssl=self.verify_ssl)
        except http.HttpError as e:
            if e.status == 401:
                raise OdooError("Clé API Odoo refusée (HTTP 401).")
            if e.status == 404:
                raise OdooError("Point d'accès JSON-2 introuvable (HTTP 404) : Odoo est-il bien en version 19 ou plus ?")
            raise OdooError(str(e))

    # --- Méthodes communes ---------------------------------------------
    def server_version(self):
        if self.protocol == "jsonrpc":
            info = self._rpc("common", "version", [])
            return (info or {}).get("server_version")
        try:
            info = http.request("POST", http.join(self.url, "/web/webclient/version_info"),
                                {"jsonrpc": "2.0", "method": "call", "params": {}},
                                timeout=self.timeout, verify_ssl=self.verify_ssl)
            return (info.get("result") or {}).get("server_version")
        except http.HttpError:
            return None

    def search_read(self, model, domain, fields, limit=None, context=None):
        if self.protocol == "jsonrpc":
            kw = {"fields": fields, "context": context or {}}
            if limit:
                kw["limit"] = limit
            return self._execute_kw(model, "search_read", [domain], kw)
        body = {"domain": domain, "fields": fields, "context": context or {}}
        if limit:
            body["limit"] = limit
        return self._json2(model, "search_read", body)

    def search_count(self, model, domain):
        if self.protocol == "jsonrpc":
            return self._execute_kw(model, "search_count", [domain])
        return self._json2(model, "search_count", {"domain": domain})

    def create(self, model, vals):
        if self.protocol == "jsonrpc":
            res = self._execute_kw(model, "create", [vals])
        else:
            res = self._json2(model, "create", {"vals_list": [vals]})
        return res[0] if isinstance(res, list) else res

    def write(self, model, record_id, vals):
        if self.protocol == "jsonrpc":
            return self._execute_kw(model, "write", [[record_id], vals])
        return self._json2(model, "write", {"ids": [record_id], "vals": vals})

    def test(self):
        self.authenticate()
        version = self.server_version()
        count = self.search_count("hr.employee", [])
        self.search_count("hr.attendance", [])
        return version, count
