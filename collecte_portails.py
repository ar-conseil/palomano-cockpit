#!/usr/bin/env python3
"""
Collecte des factures sur les sites des fournisseurs — tourne sur le Mac mini de la direction, jamais sur GitHub.

Rodolph ouvre un Chrome qui lui est réservé (profil séparé, les connexions y restent mémorisées), se connecte à
chaque site avec les identifiants du coffre 1Password « Rodolph », télécharge les factures du mois et les range
dans ~/Rodolph/factures/AAAA-MM/<site>/.

  · mode test (par défaut) : rien ne sort du Mac ; un compte rendu liste ce qui a été trouvé et ce qui a échoué ;
  · --envoyer : chaque nouvelle facture est envoyée en pièce jointe à la boîte de la direction ; le circuit
    habituel (agent_factures.py puis rodolph.py) la lit, écarte les doublons et la rapproche du relevé bancaire.
    Ce script ne touche jamais la comptabilité lui-même.

Contrôles avant d'accepter un fichier : c'est bien un PDF lisible, il n'a jamais été téléchargé (empreinte),
il est daté du mois demandé, et le nombre de factures trouvées est comparé au mois précédent.
Un site en échec (connexion refusée, code de sécurité demandé, page changée) est écrit noir sur blanc dans le
compte rendu avec une capture d'écran ; rien n'est deviné.

Identifiants : uniquement dans 1Password (outil « op »), jamais dans le code, les fichiers ou GitHub.
  op://Rodolph/<fiche>/username, password, et one-time password si le site en utilise un.

Usage : python3 collecte_portails.py [--mois AAAA-MM] [--site meta,amazon] [--envoyer] [--si-present]
        --si-present : ne fait rien si personne n'a touché le Mac depuis 30 minutes (lancement automatique).
"""
import argparse
import datetime as dt
import hashlib
import importlib
import json
import os
import subprocess
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
RACINE = Path(os.environ.get("RODOLPH_DOSSIER", Path.home() / "Rodolph"))
PROFIL = RACINE / "chrome"                       # profil Chrome réservé à Rodolph
JOURNAL = RACINE / "journal_portails.json"       # empreintes déjà vues et factures déjà envoyées
COFFRE = "Rodolph"
# google_ads n'est pas lancé par défaut : Google refuse la connexion d'un Chrome piloté et la session de Rodolph
# n'est pas reconnue ; la direction télécharge la facture mensuelle à la main (choix du 2026-12-04).
SITES = ["meta", "amazon", "metro"]
DIRECTION = "lille@palomano.com"


# ───────────── Identifiants (1Password) ─────────────
def secret(fiche, champ):
    """Lit un champ du coffre Rodolph. Lève une erreur claire si l'outil ou la fiche manque."""
    try:
        r = subprocess.run(["op", "read", f"op://{COFFRE}/{fiche}/{champ}"], capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        raise RuntimeError("outil 1Password « op » absent du Mac (brew install 1password-cli)")
    if r.returncode:
        raise RuntimeError(f"1Password : champ « {champ} » de la fiche « {fiche} » illisible ({r.stderr.strip()[:120]})")
    return r.stdout.strip()


def code_otp(fiche):
    try:
        r = subprocess.run(["op", "item", "get", fiche, "--vault", COFFRE, "--otp"], capture_output=True, text=True, timeout=60)
        return r.stdout.strip() if r.returncode == 0 else None
    except FileNotFoundError:
        return None


class Identifiants:
    def __init__(self, fiche):
        self.fiche = fiche

    @property
    def email(self):
        return secret(self.fiche, "username")

    @property
    def mot_de_passe(self):
        return secret(self.fiche, "password")

    def otp(self):
        return code_otp(self.fiche)


# ───────────── Contrôles ─────────────
class Bloque(Exception):
    """Le site demande quelque chose que Rodolph ne doit pas deviner (code SMS, captcha, page inconnue)."""


def controler(chemin, mois, date_facture, journal):
    data = Path(chemin).read_bytes()
    if not data.startswith(b"%PDF") or len(data) < 1000:
        return None, "le fichier téléchargé n'est pas un PDF valide"
    emp = hashlib.sha256(data).hexdigest()
    if journal["empreintes"].get(emp, {}).get("envoyee"):
        return emp, "déjà envoyée à Rodolph"
    if date_facture and date_facture[:7] != mois:
        return emp, f"datée du {date_facture}, hors du mois {mois}"
    return emp, None


def present(minutes=30):
    """Vrai si le clavier ou la souris du Mac a servi dans les N dernières minutes."""
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True, timeout=10).stdout
        idle = next(int(l.split("=")[-1]) for l in out.splitlines() if "HIDIdleTime" in l)
        return idle / 1e9 < minutes * 60
    except Exception:
        return False


# ───────────── Envoi à la boîte de la direction ─────────────
def envoyer(fichiers, site, mois):
    import base64
    import urllib.request
    sys.path.insert(0, str(HERE))
    import fetch_sharepoint as ms
    ms.SCOPE = "https://graph.microsoft.com/Mail.Send offline_access"
    tok = None
    for rt in (ms.load_cached(), os.environ.get("MS_REFRESH_TOKEN")):
        if rt:
            t, err = ms.redeem(rt)
            if t:
                if t.get("refresh_token"):
                    ms.save_cached(t["refresh_token"])
                tok = t["access_token"]
                break
    if not tok:
        raise RuntimeError("connexion Microsoft indisponible sur le Mac (relancer connect_microsoft.py)")
    for f in fichiers:
        p = Path(f["fichier"])
        body = {"message": {
            "subject": f"Facture {f['site_nom']} {f.get('numero') or ''} {f.get('date') or mois} (collecte Rodolph)".replace("  ", " "),
            "body": {"contentType": "Text", "content": f"Facture téléchargée sur le site {f['site_nom']} par Rodolph.\n"
                                                        f"Numéro : {f.get('numero') or '?'} · date : {f.get('date') or '?'} · "
                                                        f"montant affiché sur le site : {f.get('montant') or '?'}"},
            "toRecipients": [{"emailAddress": {"address": DIRECTION}}],
            "attachments": [{"@odata.type": "#microsoft.graph.fileAttachment", "name": p.name,
                             "contentType": "application/pdf", "contentBytes": base64.b64encode(p.read_bytes()).decode()}]},
            "saveToSentItems": False}
        req = urllib.request.Request("https://graph.microsoft.com/v1.0/me/sendMail", data=json.dumps(body).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=60).read()


# ───────────── Programme ─────────────
def mois_precedent():
    d = dt.date.today().replace(day=1) - dt.timedelta(days=1)
    return d.strftime("%Y-%m")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mois", default=mois_precedent())
    ap.add_argument("--site", default=",".join(SITES))
    ap.add_argument("--envoyer", action="store_true")
    ap.add_argument("--si-present", action="store_true")
    a = ap.parse_args()
    if a.si_present and not present():
        return print("Rodolph : personne au Mac depuis 30 minutes, collecte reportée")
    RACINE.mkdir(parents=True, exist_ok=True)
    verrou = RACINE / ".collecte_en_cours"
    if verrou.exists() and (dt.datetime.now().timestamp() - verrou.stat().st_mtime) < 3600:
        return print("Rodolph : une collecte tourne déjà")
    verrou.touch()
    journal = json.loads(JOURNAL.read_text()) if JOURNAL.exists() else {"empreintes": {}, "comptes": {}}
    rapport = {"mois": a.mois, "mode": "envoi" if a.envoyer else "test", "lancé_le": dt.datetime.now().isoformat(timespec="minutes"), "sites": {}}
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            ctx = pw.chromium.launch_persistent_context(str(PROFIL), channel="chrome", headless=False, accept_downloads=True)
            for nom in [s.strip() for s in a.site.split(",") if s.strip()]:
                r = rapport["sites"][nom] = {"factures": [], "ecartees": [], "erreur": None}
                dossier = RACINE / "factures" / a.mois / nom
                dossier.mkdir(parents=True, exist_ok=True)
                page = ctx.new_page()
                try:
                    mod = importlib.import_module(f"portails.{nom}")
                    r["site_nom"] = mod.NOM
                    trouvees = mod.collecter(page, Identifiants(mod.FICHE), a.mois, dossier)
                    vues = set()
                    for f in trouvees:
                        emp, pb = controler(f["fichier"], a.mois, f.get("date"), journal)
                        if not pb and emp in vues:
                            pb = "même fichier téléchargé deux fois pendant ce passage"
                        if pb:
                            r["ecartees"].append({**f, "raison": pb})
                            continue
                        vues.add(emp)
                        # en mode test rien n'est noté comme vu : un vrai lancement repart de zéro
                        if a.envoyer:
                            journal["empreintes"][emp] = {"site": nom, "fichier": f["fichier"], "vu_le": rapport["lancé_le"], "envoyee": False}
                        r["factures"].append({**f, "empreinte": emp, "site_nom": mod.NOM})
                    avant = journal["comptes"].get(nom, {}).get(mois_avant(a.mois))
                    if avant and len(trouvees) < avant / 2:
                        r["alerte"] = f"{len(trouvees)} facture(s) trouvée(s) contre {avant} le mois précédent : à vérifier"
                    if a.envoyer:
                        journal["comptes"].setdefault(nom, {})[a.mois] = len(trouvees)
                    if a.envoyer and r["factures"]:
                        envoyer(r["factures"], nom, a.mois)
                        for f in r["factures"]:
                            journal["empreintes"][f["empreinte"]]["envoyee"] = True
                except Exception as e:
                    r["erreur"] = f"{type(e).__name__} : {e}" if isinstance(e, (Bloque, RuntimeError, NotImplementedError)) else traceback.format_exc()[-600:]
                    try:
                        page.screenshot(path=str(dossier / "echec.png"))
                        r["capture"] = str(dossier / "echec.png")
                    except Exception:
                        pass
                finally:
                    page.close()
            ctx.close()
    finally:
        JOURNAL.write_text(json.dumps(journal, ensure_ascii=False, indent=1))
        (RACINE / f"rapport_{a.mois}.json").write_text(json.dumps(rapport, ensure_ascii=False, indent=1))
        verrou.unlink(missing_ok=True)
    for nom, r in rapport["sites"].items():
        etat = f"ÉCHEC — {r['erreur'].splitlines()[-1]}" if r["erreur"] else f"{len(r['factures'])} nouvelle(s), {len(r['ecartees'])} écartée(s)"
        print(f"{nom:12} {etat}" + (f" · {r['alerte']}" if r.get("alerte") else ""))


def mois_avant(m):
    d = dt.date.fromisoformat(m + "-01") - dt.timedelta(days=1)
    return d.strftime("%Y-%m")


if __name__ == "__main__":
    main()
