#!/usr/bin/env python3
"""
Audit des chiffres (temporaire, branche de travail, accord de la direction du 01/12/2026).
Rassemble les sources du dashboard en LECTURE SEULE et les chiffre avec une clé publique
pour analyse hors de GitHub. Rien n'est écrit dans Supabase, SharePoint, Qweekle ou Yavin.
Les journaux n'affichent que des comptes de lignes.
"""
import datetime as dt
import io
import json
import os
import re
import tarfile
import time
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PUB = b"""-----BEGIN PUBLIC KEY-----
MIIBojANBgkqhkiG9w0BAQEFAAOCAY8AMIIBigKCAYEAshrSS91VT4L85cXwNn/b
LirsFu/sNCQ13bVQKz/6Yq38VsvrNsKh1H8BRPEjTLU2m9hBZrlsiW5BkcOm6w8Y
eF2pnAmwVyrarFxaedC90zRTIGyTen++RrMYHtbuYyq/w+iT881VlV3SkhGWI8WE
CUVF8aYBxhIGOPPvz7o6uk2KVbgNnyIc/hm0IjSXZymfPMVLyYiJqdlT9bk2oKAk
uMw7xsaWsXKMwOzpZmu+CtLeOmF9dm2fGMDiG2dE/ATCxt8M8Fc69JPwtTtSybY6
eWdoAK/7wSd/lXJKlgXfsV2SDhis/2ym9PyAyMrAB0pMfwMoPVGqQd7wBdMxLHOC
57syKCXyBUH8dsawNOZp8ALoy/mTy8CWYF7TR95a6tvJMdlj9O0POhea9UB7U0Fi
x80rkqQpiBpb0ExCsLFtVowuJeRQKZ4HHM5d7o71+8VSNJyN8FIYF6zRztlFhykQ
Xz44xyTW/0wbGDO62jM/WSNj++N+1LCzeFIROs1hrZd9AgMBAAE=
-----END PUBLIC KEY-----"""

SB_URL, SB_KEY = os.environ.get("SUPABASE_URL", "").rstrip("/"), os.environ.get("SUPABASE_SERVICE_KEY", "")
SRC = Path(os.environ.get("PALOMANO_SUIVI_DIR", "sources"))
OPENING = dt.date(2025, 6, 1)
TABLES = ["saisie_jour", "ventes_jour", "yavin_jour", "anniversaires", "anniversaires_paiement", "groupes",
          "factures_groupes", "privatisations", "privatisations_paiement", "compta_banque", "compta_bp",
          "compta_ecritures", "compta_pieces", "compta_plan", "compta_previsionnels", "factures_fournisseurs",
          "objectives", "sync_state", "kpi_feed", "chiffres_feed"]
PERSO = re.compile(r"(e?mail|phone|tel|firstname|lastname|first_name|last_name|address|adresse|contact|iban|password|token)", re.I)


def scrub(x):
    if isinstance(x, dict):
        return {k: ("…" if PERSO.search(k) and isinstance(v, str) else scrub(v)) for k, v in x.items()}
    if isinstance(x, list):
        return [scrub(v) for v in x]
    return x


def sb_all(table):
    out = []
    while True:
        req = urllib.request.Request(f"{SB_URL}/rest/v1/{table}?select=*",
                                     headers={"apikey": SB_KEY, "Authorization": f"Bearer {SB_KEY}",
                                              "Range-Unit": "items", "Range": f"{len(out)}-{len(out) + 999}"})
        with urllib.request.urlopen(req, timeout=60) as r:
            rows = json.loads(r.read() or b"[]")
        out += rows
        if len(rows) < 1000:
            return out


def qweekle(bundle):
    from sync_commandes import Qweekle
    from sync_ventes import report_rows
    q = Qweekle()
    q.login()
    today = dt.date.today()
    days, months = {}, {}
    d, t0 = OPENING, time.time()
    while d <= today and time.time() - t0 < 1500:
        s = d.isoformat()
        try:
            days[s] = report_rows(q.api("/api/reports/categories", [("date_start", s), ("date_end", s),
                                                                    ("without_deposit_products", "false")]), "categories")
        except Exception as e:
            days[s] = {"erreur": str(e)[:100]}
        d += dt.timedelta(days=1)
    m = OPENING.replace(day=1)
    while m <= today:
        nxt = (m.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        for level in ("categories", "subcategories"):
            try:
                months[f"{m:%Y-%m}|{level}"] = report_rows(q.api(f"/api/reports/{level}", [
                    ("date_start", m.isoformat()), ("date_end", (nxt - dt.timedelta(days=1)).isoformat()),
                    ("without_deposit_products", "false")]), level)
            except Exception as e:
                months[f"{m:%Y-%m}|{level}"] = {"erreur": str(e)[:100]}
        m = nxt
    bundle["qweekle_ventes_jour.json"] = days
    bundle["qweekle_ventes_mois.json"] = months
    print(f"Qweekle ventes : {len(days)} jours, {len(months)} mois")
    out = []
    for page in range(1, 2000):
        r = q.api("/api/bookings", [("page", page), ("filter[activated]", "true"), ("filter[with_cancelled]", "false"),
                                    ("filter[agenda.starts_between]", f"{OPENING:%Y-%m-%d}T00:00:00"),
                                    ("filter[agenda.starts_between]", f"{today + dt.timedelta(days=120):%Y-%m-%d}T23:59:59"),
                                    ("sort", "start_at")])
        rows = r.get("data") if isinstance(r, dict) else None
        if not isinstance(rows, list):
            break
        out += rows
        if len(rows) < int((r.get("metadata") or {}).get("perPage") or 30):
            break
    bundle["qweekle_bookings.json"] = scrub(out)
    print(f"Qweekle réservations : {len(out)}")


def yavin(bundle):
    import sync_yavin
    if not sync_yavin.KEY:
        return
    days = {}
    d, today, t0 = OPENING, dt.date.today(), time.time()
    while d <= today and time.time() - t0 < 1500:
        try:
            tx = sync_yavin.fetch_day(d)
            days[d.isoformat()] = [{k: t.get(k) for k in ("amount", "giftAmount", "status", "type", "createdAt")} for t in tx]
        except Exception as e:
            days[d.isoformat()] = {"erreur": str(e)[:100]}
        d += dt.timedelta(days=1)
    bundle["yavin_transactions.json"] = days
    print(f"Yavin : {len(days)} jours")


def main():
    bundle = {}
    for t in TABLES:
        try:
            bundle[f"sb_{t}.json"] = scrub(sb_all(t))
            print(f"Supabase {t} : {len(bundle[f'sb_{t}.json'])} lignes")
        except Exception as e:
            print(f"Supabase {t} : illisible ({str(e)[:80]})")
    for step in (qweekle, yavin):
        try:
            step(bundle)
        except Exception as e:
            print(f"{step.__name__} en échec : {str(e)[:120]}")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, obj in bundle.items():
            raw = json.dumps(obj, ensure_ascii=False, default=str).encode()
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
        for f in list(SRC.glob("*.xlsx")) + [Path("data.json")]:
            if f.exists():
                tar.add(f, arcname=f"fichiers/{f.name}")
    key = AESGCM.generate_key(bit_length=256)
    iv = os.urandom(12)
    ct = AESGCM(key).encrypt(iv, buf.getvalue(), None)
    ek = serialization.load_pem_public_key(PUB).encrypt(
        key, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    Path("audit").mkdir(exist_ok=True)
    Path("audit/bundle.enc").write_bytes(len(ek).to_bytes(2, "big") + ek + iv + ct)
    print(f"Paquet chiffré : {len(bundle)} jeux de données")


if __name__ == "__main__":
    main()
