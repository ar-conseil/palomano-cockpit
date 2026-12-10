#!/usr/bin/env python3
"""
Collecte des factures Metro, en ligne (GitHub Actions, une fois par jour) — plus besoin du Mac.

Rodolph se connecte à l'espace « Mes factures » de Metro (docs.metro.fr) avec les secrets GitHub METRO_IDENTIFIANT
et METRO_MOT_DE_PASSE, télécharge les factures du mois en cours et du mois précédent, et dépose chaque nouvelle
facture dans le stockage (factures/rodolph/pieces/libre/). agent_factures.py la lit au passage suivant, comme une
facture reçue par e-mail : rangement, rattachement au relevé bancaire, puis envoi à l'expert-comptable.

Une facture n'est déposée qu'une fois : le carnet factures/rodolph/collecte_metro.json garde les numéros déjà déposés.
Si Metro demande un code de sécurité, refuse la connexion ou change sa page, rien n'est deviné : l'échec est noté
dans l'état « collecte_metro » (visible par la direction) et dans le journal.

Le dépôt est public, et ce journal aussi : aucun montant, numéro de facture ni identifiant n'y est écrit, seulement
des nombres de factures.

Usage : python3 collecte_metro.py [--mois AAAA-MM]
"""
import argparse
import datetime as dt
import json
import os
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class Bloque(Exception):
    """Metro demande quelque chose que Rodolph ne doit pas deviner (code, captcha, page inconnue)."""


sys.modules.setdefault("collecte_portails", sys.modules[__name__])
from portails import metro  # noqa: E402  (lit Bloque ci-dessus)

SB_URL, SB_KEY = os.environ.get("SUPABASE_URL", "").rstrip("/"), os.environ.get("SUPABASE_SERVICE_KEY", "")
CARNET = "rodolph/collecte_metro.json"


class Ident:
    email = os.environ.get("METRO_IDENTIFIANT", "").strip()
    mot_de_passe = os.environ.get("METRO_MOT_DE_PASSE", "")


def stockage(method, path, data=None, ctype="application/json"):
    req = urllib.request.Request(f"{SB_URL}/storage/v1/object/factures/{urllib.parse.quote(path)}", method=method, data=data,
                                 headers={"apikey": SB_KEY, "Authorization": f"Bearer {SB_KEY}", "Content-Type": ctype,
                                          **({"x-upsert": "true"} if method == "POST" else {})})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def lire_carnet():
    try:
        return json.loads(stockage("GET", CARNET))
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):
            return {"deposees": {}}
        raise


def etat(ok, msg):
    req = urllib.request.Request(f"{SB_URL}/rest/v1/sync_state?on_conflict=key", method="POST",
                                 data=json.dumps([{"key": "collecte_metro", "ok": ok, "message": msg[:1500],
                                                   "synced_at": dt.datetime.now(dt.timezone.utc).isoformat()}]).encode(),
                                 headers={"apikey": SB_KEY, "Authorization": f"Bearer {SB_KEY}", "Content-Type": "application/json",
                                          "Prefer": "resolution=merge-duplicates,return=minimal"})
    urllib.request.urlopen(req, timeout=60).read()


def diagnostic(page):
    """Adresse, titre et messages visibles de la page où Rodolph s'est arrêté, sans adresse e-mail ni chiffre (journal public)."""
    import re
    try:
        bouts = [page.url.split("?")[0], page.title()]
        bouts.append(page.locator("body").inner_text()[:900].replace("\n", " / "))
        bouts.append("boutons : " + ", ".join(t.strip() for t in page.locator("button").all_inner_texts() if t.strip())[:300])
        txt = " | ".join(bouts)
        txt = re.sub(r"\S+@\S+", "[adresse]", txt)
        return re.sub(r"\d", "#", txt)[:1500]
    except Exception as e:
        return f"illisible ({e.__class__.__name__})"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mois")
    a = ap.parse_args()
    if not SB_URL or not SB_KEY:
        return print("Collecte Metro : secrets Supabase absents, ignorée")
    if not Ident.email or not Ident.mot_de_passe:
        etat(False, "Collecte Metro : identifiants absents (secrets GitHub METRO_IDENTIFIANT et METRO_MOT_DE_PASSE)")
        return print("Collecte Metro : identifiants absents")
    today = dt.date.today()
    mois_liste = [a.mois] if a.mois else [(today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m"), today.strftime("%Y-%m")]
    carnet = lire_carnet()
    from playwright.sync_api import sync_playwright
    deposees, deja, total = 0, 0, 0
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        nav = pw.chromium.launch()
        ctx = nav.new_context(locale="fr-FR", accept_downloads=True)
        page = ctx.new_page()
        try:
            for mois in mois_liste:
                for f in metro.collecter(page, Ident, mois, tmp):
                    total += 1
                    if f["numero"] in carnet["deposees"]:
                        deja += 1
                        continue
                    data = Path(f["fichier"]).read_bytes()
                    if not data.startswith(b"%PDF") or len(data) < 1000:
                        raise Bloque("Metro : un fichier téléchargé n'est pas un PDF valide")
                    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d%H%M%S")
                    stockage("POST", f"rodolph/pieces/libre/{stamp}-{Path(f['fichier']).name}", data, "application/pdf")
                    carnet["deposees"][f["numero"]] = {"mois": mois, "le": stamp}
                    stockage("POST", CARNET, json.dumps(carnet, ensure_ascii=False, indent=1).encode())
                    deposees += 1
        except Bloque as e:
            print("Page affichée :", diagnostic(page))
            etat(False, f"{e} — {deposees} facture(s) déposée(s) avant l'arrêt")
            print(f"Collecte Metro : arrêtée — {e}")
            return 1
        finally:
            nav.close()
    msg = (f"Collecte Metro ({', '.join(mois_liste)}) : {total} facture(s) sur le site, {deposees} nouvelle(s) déposée(s) "
           f"pour Rodolph, {deja} déjà déposée(s)")
    etat(True, msg)
    print(msg)


if __name__ == "__main__":
    sys.exit(main())
