# polyrest.py — signed REST calls to Polyester Testnet with an Ed25519 API key.
# Signing/canonical logic adapted from zannyzette/polyester-testnet-kit (MIT).
# The private key never leaves this machine; only signatures are sent.

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.testnet.polyester.com"


class PolyError(RuntimeError):
    def __init__(self, status, code, detail, body=None):
        self.status, self.code, self.detail, self.body = status, code, detail, body
        super().__init__(f"HTTP {status} {code}: {detail}")


def _load_dotenv():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    if not os.path.exists(p):
        return
    try:
        for line in open(p):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except Exception:
        pass


_load_dotenv()


def canonical_query(raw_query):
    if not raw_query:
        return ""
    pairs = []
    for part in raw_query.split("&"):
        if not part:
            continue
        k, v = (part.split("=", 1) if "=" in part else (part, ""))
        pairs.append((urllib.parse.unquote_plus(k), urllib.parse.unquote_plus(v)))
    pairs.sort(key=lambda kv: (kv[0], kv[1]))
    return "&".join(
        urllib.parse.quote(k, safe="") + "=" + urllib.parse.quote(v, safe="")
        for k, v in pairs
    )


def build_canonical(timestamp_ms, method, path, raw_query="", body=b"", recv_window=None):
    lines = [str(timestamp_ms)]
    if recv_window is not None:
        lines.append(str(recv_window))
    lines.append(method.upper())
    lines.append(urllib.parse.unquote(path))
    lines.append(canonical_query(raw_query))
    lines.append(hashlib.sha256(body).hexdigest())
    return "\n".join(lines)


def load_keys():
    kid = (os.environ.get("POLYESTER_API_KEY_ID") or "").strip()
    priv = (os.environ.get("POLYESTER_API_PRIVATE_KEY") or "").strip()
    if not (kid and priv):
        for p in (os.environ.get("POLY_KEY_FILE"), "~/.polyester/api-key.json"):
            p = os.path.expanduser(p) if p else p
            if p and os.path.exists(p):
                try:
                    d = json.load(open(p))
                except Exception:
                    continue
                kid = kid or d.get("key_id", "")
                priv = priv or d.get("private_key", "")
                if kid and priv:
                    break
    if not kid or not priv:
        raise SystemExit(
            "Credentials not found. Set POLYESTER_API_KEY_ID / POLYESTER_API_PRIVATE_KEY "
            '(env or .env) or create ~/.polyester/api-key.json: '
            '{"key_id": "ak_...", "private_key": "<64 hex, no 0x>"}'
        )
    priv = priv[2:] if priv.lower().startswith("0x") else priv
    if len(priv) != 64:
        raise SystemExit(f"private_key must be 64 hex chars, got {len(priv)}")
    return kid, bytes.fromhex(priv)


def sign(priv_bytes, canonical):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    return Ed25519PrivateKey.from_private_bytes(priv_bytes).sign(
        canonical.encode("utf-8")
    ).hex()


def request(method, path, query=None, body=None, timeout=30, auth=True):
    raw_query = urllib.parse.urlencode(query, doseq=True) if query else ""
    data = json.dumps(body, separators=(",", ":")).encode() if body is not None else None
    url = API + path + ("?" + raw_query if raw_query else "")
    headers = {"accept": "application/json", "user-agent": "polyester-testnet-bot/1.0"}
    if data is not None:
        headers["content-type"] = "application/json"
    if auth:
        kid, priv = load_keys()
        ts = str(int(time.time() * 1000))
        headers.update({
            "X-API-KEY-ID": kid,
            "X-API-TIMESTAMP": ts,
            "X-API-SIGNATURE": sign(priv, build_canonical(ts, method, path, raw_query, data or b"")),
        })
    req = urllib.request.Request(url, data=data, method=method.upper(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            d = json.loads(raw)
        except Exception:
            d = {"raw": raw[:300]}
        raise PolyError(e.code, d.get("code") or "", d.get("detail") or d.get("title") or raw[:200], d)
    except urllib.error.URLError as e:
        raise PolyError(0, "NETWORK", str(e.reason))


def daily_claim_status():
    return request("GET", "/v1/trading/daily-claim")[1]


def daily_claim_claim():
    return request("POST", "/v1/trading/daily-claim/claim", body={})[1]
