"""Client de l'API REST de ZKBio Time (versions 8 et 9)."""
import urllib.parse

from . import http


class BioTimeError(Exception):
    pass


class BioTimeClient:
    PAGE_SIZE = 500

    def __init__(self, url, username, password, verify_ssl=True, timeout=60):
        if not url:
            raise BioTimeError("L'URL de ZKBio Time n'est pas renseignée.")
        if not username or not password:
            raise BioTimeError("L'identifiant et le mot de passe ZKBio Time sont requis (compte superutilisateur).")
        self.url = url.rstrip("/")
        self.username = username
        self.password = password
        self.verify_ssl = verify_ssl
        self.timeout = timeout
        self.token = None

    def login(self):
        try:
            res = http.request("POST", http.join(self.url, "/api-token-auth/"),
                               {"username": self.username, "password": self.password},
                               timeout=self.timeout, verify_ssl=self.verify_ssl)
        except http.HttpError as e:
            if e.status in (400, 401):
                raise BioTimeError("Connexion ZKBio Time refusée : identifiant ou mot de passe incorrect.")
            raise BioTimeError(f"Connexion ZKBio Time impossible : {e}")
        token = res.get("token") if isinstance(res, dict) else None
        if not token:
            raise BioTimeError(f"ZKBio Time n'a pas renvoyé de jeton : {res}")
        self.token = token
        return token

    def _get(self, url):
        if not self.token:
            self.login()
        try:
            res = http.request("GET", url, headers={"Authorization": f"Token {self.token}"},
                               timeout=self.timeout, verify_ssl=self.verify_ssl)
        except http.HttpError as e:
            if e.status in (401, 403):
                raise BioTimeError(
                    f"Accès refusé par ZKBio Time ({e}). Le compte doit être superutilisateur.")
            raise BioTimeError(str(e))
        if isinstance(res, dict) and res.get("code") not in (None, 0) and not _rows(res):
            raise BioTimeError(f"ZKBio Time a répondu une erreur : {res.get('msg') or res}")
        return res

    def _absolute(self, next_url):
        """BioTime renvoie parfois `next` avec l'hôte qu'il voit lui-même : on garde le chemin."""
        parts = urllib.parse.urlsplit(next_url)
        return self.url + parts.path + (("?" + parts.query) if parts.query else "")

    def test(self):
        self.login()
        res = self._get(http.with_query(http.join(self.url, "/iclock/api/transactions/"),
                                        {"page_size": 1, "limit": 1}))
        return res.get("count") if isinstance(res, dict) else None

    def transactions(self, start, end, progress=None):
        """Tous les pointages entre `start` et `end` (chaînes « AAAA-MM-JJ HH:MM:SS », heure locale)."""
        url = http.with_query(http.join(self.url, "/iclock/api/transactions/"), {
            "start_time": start, "end_time": end,
            "page_size": self.PAGE_SIZE, "limit": self.PAGE_SIZE,
        })
        seen_urls = set()
        out = []
        while url and url not in seen_urls and len(seen_urls) < 5000:
            seen_urls.add(url)
            res = self._get(url)
            rows = _rows(res)
            out.extend(rows)
            if progress:
                total = res.get("count") if isinstance(res, dict) else None
                progress(len(out), total)
            nxt = res.get("next") if isinstance(res, dict) else None
            url = self._absolute(nxt) if nxt and rows else None
        return [normalize(r) for r in out]


def _rows(res):
    if isinstance(res, list):
        return res
    if isinstance(res, dict):
        for key in ("data", "results"):
            if isinstance(res.get(key), list):
                return res[key]
    return []


def normalize(r):
    name = " ".join(x for x in (r.get("first_name"), r.get("last_name")) if x) or r.get("emp_name") or ""
    punch = str(r.get("punch_time") or "").replace("T", " ")[:19]
    return {
        "biotime_id": r.get("id"),
        "emp_code": str(r.get("emp_code") or r.get("emp") or "").strip(),
        "emp_name": name.strip(),
        "punch_time": punch,
        "punch_state": str(r.get("punch_state_display") or r.get("punch_state") or ""),
        "terminal_sn": r.get("terminal_sn") or "",
        "terminal_alias": r.get("terminal_alias") or r.get("area_alias") or "",
    }
