"""Petit client HTTP JSON basé sur la bibliothèque standard (aucune dépendance)."""
import json
import ssl
import urllib.error
import urllib.parse
import urllib.request


class HttpError(Exception):
    def __init__(self, message, status=None, body=None):
        super().__init__(message)
        self.status = status
        self.body = body


def request(method, url, data=None, headers=None, timeout=60, verify_ssl=True):
    hdrs = {"Accept": "application/json", "User-Agent": "ZK-Odoo-Sync/1.0"}
    hdrs.update(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    ctx = None
    if url.lower().startswith("https") and not verify_ssl:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode("utf-8", "replace")
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        parsed = _parse(raw)
        raise HttpError(_error_text(parsed, raw, e.code), e.code, parsed if parsed is not None else raw)
    except urllib.error.URLError as e:
        raise HttpError(f"Serveur injoignable ({url}) : {e.reason}")
    except TimeoutError:
        raise HttpError(f"Délai dépassé en contactant {url}")
    parsed = _parse(raw)
    if parsed is None:
        raise HttpError(f"Réponse non JSON reçue de {url} (HTTP {status}) : {raw[:200]}", status, raw)
    return parsed


def _parse(raw):
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _error_text(parsed, raw, code):
    if isinstance(parsed, dict):
        for key in ("message", "detail", "msg", "error"):
            val = parsed.get(key)
            if isinstance(val, str) and val:
                return f"HTTP {code} : {val}"
            if isinstance(val, dict) and val.get("message"):
                return f"HTTP {code} : {val['message']}"
        if parsed.get("non_field_errors"):
            return f"HTTP {code} : {parsed['non_field_errors'][0]}"
    return f"HTTP {code} : {raw[:300].strip()}"


def join(base, path):
    return base.rstrip("/") + "/" + path.lstrip("/")


def with_query(url, params):
    return url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
