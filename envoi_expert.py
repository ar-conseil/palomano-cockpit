#!/usr/bin/env python3
"""
Envoi mensuel des factures d'achat au logiciel de l'expert-comptable — à partir du 10 de chaque mois, Rodolph
envoie les factures d'achat du mois précédent (et celles des mois passés arrivées en retard) à l'adresse de dépôt
du cabinet, une facture par e-mail, en pièce jointe.

Pièces envoyées :
  · celles qu'agent_factures.py a lues et rangées (compta_pieces : reçues par e-mail ou déposées sur le dashboard),
    reconnues comme facture, avoir ou reçu, au statut « traitée », avec leur fichier ;
  · celles déposées par l'équipe dans l'espace équipe (factures_fournisseurs), sauf les factures refusées.
    Une facture d'équipe déjà présente parmi les pièces de Rodolph (même fichier, ou même fournisseur et même
    numéro) n'est pas envoyée une deuxième fois.
Jamais : paie, cotisations, relevés, doublons, pièces ignorées ou en erreur. Les pièces « à vérifier » sont
retenues et listées dans le compte rendu.
Une pièce n'est jamais envoyée deux fois : le carnet des envois est rangé dans le stockage
(factures/rodolph/envoi_expert.json), par empreinte du fichier (et « equipe:<id> » pour les dépôts de l'équipe).

Sécurité (le dépôt est public) : l'adresse de dépôt n'est jamais dans le code. Elle vient du secret GitHub
EXPERT_DEPOT_EMAIL. Tant que la variable GitHub EXPERT_ENVOI ne vaut pas « oui », rien ne part chez le cabinet :
Rodolph envoie seulement à la direction un aperçu de ce qui partirait.

Bouton « Transmettre au cabinet » du dashboard : chaque clic dépose un petit fichier dans factures/rodolph/transmission/.
Le Mac mini regarde toutes les 5 minutes (depot_isuite_mac.py --demande) et dépose alors tout ce qui est prêt et n'a jamais
été transmis, jusqu'au mois en cours. Le nombre affiché sur le bouton est recalculé par --compter (sync_state envoi_expert_attente).

Usage : python3 envoi_expert.py [--mois AAAA-MM] [--apercu] [--forcer] [--compter] [--demande]
        --apercu : envoie l'aperçu à la direction même si l'envoi au cabinet est activé
        --forcer : ne tient pas compte du jour du mois ni de l'envoi déjà fait ce mois-ci
"""
import argparse
import base64
import hashlib
import datetime as dt
import html
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import agent_factures as af
import fetch_sharepoint as ms

DIRECTION = "lille@palomano.com"
DEPOT = os.environ.get("EXPERT_DEPOT_EMAIL", "").strip()
# Dépôt direct dans i-Dépôt (panière « Fact. Achat ») par l'API i-Suite du cabinet : prioritaire sur l'e-mail quand la clé existe.
ISUITE_URL = os.environ.get("ISUITE_URL", "").strip().rstrip("/")         # ex. https://<serveur i-Suite>/<CNX> (variable GitHub)
ISUITE_CLE = os.environ.get("ISUITE_API_KEY", "").strip()                 # clé API du dossier (secret GitHub)
ACTIF = os.environ.get("EXPERT_ENVOI", "").strip().lower() == "oui"
DEPUIS = os.environ.get("EXPERT_DEPUIS", "2026-11")          # premier mois concerné (octobre déjà traité par le cabinet pour la TVA)
JOUR = 10
CARNET = "factures/rodolph/envoi_expert.json"
DEMANDES = "rodolph/transmission"                             # demandes du bouton « Transmettre au cabinet » du dashboard (dans le stockage « factures »)
TYPES = ("facture", "avoir", "recu")
MAX_PJ = 3 * 1024 * 1024                                      # limite d'une pièce jointe envoyée en une fois
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def paris_today():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=1))).date()


def mois_prec(d):
    return (d.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")


def nom_mois(m):
    return f"{MOIS[int(m[5:]) - 1]} {m[:4]}"


# ───────────── Stockage ─────────────
def stockage(method, path, data=None, ctype="application/json"):
    req = urllib.request.Request(f"{af.SB_URL}/storage/v1/object/{urllib.parse.quote(path)}", method=method, data=data,
                                 headers={"apikey": af.SB_KEY, "Authorization": f"Bearer {af.SB_KEY}", "Content-Type": ctype,
                                          **({"x-upsert": "true"} if method == "POST" else {})})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def demandes():
    """Demandes en attente déposées par le bouton du dashboard (un petit fichier par clic)."""
    r = json.loads(stockage("POST", "list/factures", json.dumps({"prefix": DEMANDES, "limit": 100}).encode()))
    return [f"{DEMANDES}/{x['name']}" for x in r if x.get("id")]


def effacer_demandes(chemins):
    if chemins:
        stockage("DELETE", "factures", json.dumps({"prefixes": chemins}).encode())


def compter(carnet):
    """Nombre de factures prêtes et jamais transmises (affiché sur le bouton du dashboard). Rien n'est écrit dans les journaux."""
    a_envoyer, retenues = selection(paris_today().strftime("%Y-%m"), carnet)
    attente = {"n": len(a_envoyer), "ttc": round(sum(float(p.get("total_ttc") or 0) for p in a_envoyer), 2),
               "retenues": len(retenues), "demande": bool(demandes())}
    af.sb("sync_state?on_conflict=key", [{"key": "envoi_expert_attente", "ok": True, "message": json.dumps(attente),
                                          "synced_at": dt.datetime.now(dt.timezone.utc).isoformat()}],
          "POST", "resolution=merge-duplicates,return=minimal")


def lire_carnet():
    try:
        return json.loads(stockage("GET", CARNET))
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):
            return {"envoyees": {}, "mois_faits": []}
        raise


def ecrire_carnet(c):
    stockage("POST", CARNET, json.dumps(c, ensure_ascii=False, indent=1).encode())


# ───────────── Sélection ─────────────
def mois_piece(p):
    d = p.get("date_piece") or (p.get("recu_le") or "")[:10]
    return d[:7] if d else ""


def selection(jusqu_a, carnet):
    pieces = af.sb_all("compta_pieces?select=id,empreinte,fournisseur,numero,date_piece,recu_le,total_ttc,fichier_path,"
                       "statut,est_facture,extrait,nom_fichier&est_facture=is.true&order=date_piece")
    a_envoyer, retenues = [], []
    for p in pieces:
        m = mois_piece(p)
        if not m or m < DEPUIS or m > jusqu_a or p["empreinte"] in carnet["envoyees"]:
            continue
        type_piece = ((p.get("extrait") or {}).get("type_piece") or "")
        if type_piece not in TYPES or p["statut"] in ("doublon", "ignoree", "erreur"):
            continue
        p["mois"], p["en_retard"] = m, m < jusqu_a
        if p["statut"] != "traitee":
            retenues.append({**p, "raison": "pièce à vérifier dans Comptabilité"})
        elif not p.get("fichier_path"):
            retenues.append({**p, "raison": "pas de fichier joint"})
        else:
            a_envoyer.append(p)
    equipe(jusqu_a, carnet, pieces, a_envoyer)
    return a_envoyer, retenues


def norm(x):
    x = unicodedata.normalize("NFKD", x or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", x.lower())


def equipe(jusqu_a, carnet, pieces, a_envoyer):
    """Ajoute les factures déposées par l'équipe dans l'espace équipe, sans doublon avec les pièces de Rodolph."""
    emps = {p["empreinte"] for p in pieces} | set(carnet["envoyees"])
    connus = {(norm(p.get("fournisseur"))[:4], norm(p.get("numero"))) for p in pieces if norm(p.get("numero"))}
    deja = {v.get("equipe") for v in carnet["envoyees"].values() if v.get("equipe")}
    for f in af.sb_all("factures_fournisseurs?select=id,fournisseur,numero,date_facture,periode,montant_ttc,fichier_path,statut"
                       "&statut=neq.refusee&fichier_path=not.is.null&order=date_facture"):
        m = (f.get("date_facture") or "")[:7] or (f.get("periode") or "")[:7]
        if not m or m < DEPUIS or m > jusqu_a or f["id"] in deja:
            continue
        if norm(f.get("numero")) and (norm(f["fournisseur"])[:4], norm(f["numero"])) in connus:
            continue
        try:
            data = stockage("GET", "factures/" + f["fichier_path"])
        except Exception:
            continue
        emp = hashlib.sha256(data).hexdigest()
        if emp in emps:
            continue
        emps.add(emp)
        a_envoyer.append({"id": f["id"], "equipe": f["id"], "empreinte": emp, "fournisseur": f["fournisseur"], "numero": f.get("numero") or "",
                          "date_piece": f.get("date_facture") or (m + "-01"), "total_ttc": f.get("montant_ttc"),
                          "fichier_path": f["fichier_path"], "nom_fichier": f["fichier_path"].rsplit("/", 1)[-1],
                          "mois": m, "en_retard": m < jusqu_a, "_data": data})


# ───────────── Dépôt par l'API i-Suite (i-Dépôt) ─────────────
def isuite(method, path, data=None, ctype=None):
    req = urllib.request.Request(f"{ISUITE_URL}/api/{path}", method=method, data=data,
                                 headers={"X-API-KEY": ISUITE_CLE, "Accept": "application/json", **({"Content-Type": ctype} if ctype else {})})
    with urllib.request.urlopen(req, timeout=120) as r:
        b = r.read()
    return json.loads(b) if b[:1] in (b"{", b"[") else b


def isuite_type_achat():
    """Identifiant de la panière des factures d'achat (« Fact. Achat »), lu dans i-Suite."""
    for t in isuite("GET", "v1/panieres/types"):
        if "achat" in unicodedata.normalize("NFKD", t.get("Libelle") or "").lower():
            return t["Id"]
    raise RuntimeError("panière des factures d'achat introuvable dans i-Suite")


def isuite_deposer(type_id, nom, data, ctype, commentaire):
    limite = "----rodolph" + hashlib.sha1(data[:4096] + nom.encode()).hexdigest()[:16]
    corps = (f"--{limite}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{nom}\"\r\nContent-Type: {ctype}\r\n\r\n").encode() \
        + data + f"\r\n--{limite}--\r\n".encode()
    q = urllib.parse.urlencode({"type": type_id, "commentaire": commentaire[:200]})
    return isuite("POST", f"v1/panieres/documents?{q}", corps, f"multipart/form-data; boundary={limite}")


def isuite_test():
    """Vérifie la clé sans rien déposer : types de panière et nombre de documents (rien de comptable n'est affiché)."""
    if not (ISUITE_URL and ISUITE_CLE):
        return print("::warning::i-Suite : ISUITE_URL ou ISUITE_API_KEY absent")
    try:
        types = isuite("GET", "v1/panieres/types")
    except urllib.error.HTTPError as e:
        return print(f"::warning::i-Suite : refus HTTP {e.code} sur v1/panieres/types : {e.read()[:300].decode('utf-8', 'replace')}")
    except Exception as e:
        return print(f"::warning::i-Suite : {type(e).__name__} {str(e)[:200]}")
    print("::notice::i-Suite : clé acceptée. Panières :", ", ".join(f"{t.get('Id')}={t.get('Libelle')}" for t in types))
    print("::notice::i-Suite : panière des factures d'achat =", isuite_type_achat())


# ───────────── Envoi ─────────────
def jeton():
    ms.SCOPE = "https://graph.microsoft.com/Mail.Send offline_access"
    err = None
    for rt in (ms.load_cached(), os.environ.get("MS_REFRESH_TOKEN")):
        if rt:
            t, err = ms.redeem(rt)
            if t:
                if t.get("refresh_token"):
                    ms.save_cached(t["refresh_token"])
                return t["access_token"]
    raise RuntimeError(f"connexion Microsoft indisponible ({err})")


def send(tok, dest, sujet, corps, pj=None):
    msg = {"subject": sujet, "body": {"contentType": "HTML", "content": corps},
           "toRecipients": [{"emailAddress": {"address": dest}}]}
    if pj:
        msg["attachments"] = [{"@odata.type": "#microsoft.graph.fileAttachment", "name": pj[0],
                               "contentType": pj[2], "contentBytes": base64.b64encode(pj[1]).decode()}]
    req = urllib.request.Request("https://graph.microsoft.com/v1.0/me/sendMail", method="POST",
                                 data=json.dumps({"message": msg, "saveToSentItems": True}).encode(),
                                 headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=120).read()


def ctype_de(path):
    ext = path.rsplit(".", 1)[-1].lower()
    return {"pdf": "application/pdf", "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}.get(ext, "application/pdf")


def ligne(p):
    ttc = f"{float(p['total_ttc'] or 0):,.2f} €".replace(",", " ").replace(".", ",")
    d = p.get("date_piece") or ""
    return (f"{d[8:10]}/{d[5:7]}/{d[:4]} · <b>{html.escape(p['fournisseur'] or '?')}</b> · n° {html.escape(p['numero'] or '—')} · {ttc}"
            + (" · <i>déposée par l'équipe</i>" if p.get("equipe") else "")
            + (" · <i>arrivée en retard</i>" if p.get("en_retard") else ""))


def apercu(tok, mois, a_envoyer, retenues, actif):
    li = lambda t: f"<li style='margin:3px 0'>{t}</li>"
    corps = (f"<div style='font-family:Arial,sans-serif;font-size:14px;color:#222;line-height:1.5'><p>Bonjour Antonin,</p>"
             + (f"<p>Voici les <b>{len(a_envoyer)} facture(s) d'achat</b> que j'ai envoyées au logiciel de l'expert-comptable pour <b>{nom_mois(mois)}</b>.</p>"
                if actif else
                f"<p><b>Aperçu, rien n'a été envoyé au cabinet.</b> Voici les <b>{len(a_envoyer)} facture(s) d'achat</b> qui partiraient "
                f"pour <b>{nom_mois(mois)}</b>, une par e-mail, vers l'adresse de dépôt du cabinet.</p>")
             + "<ul>" + "".join(li(ligne(p)) for p in a_envoyer) + "</ul>"
             + (("<h3 style='margin:18px 0 6px'>Retenues (non envoyées)</h3><ul>"
                 + "".join(li(ligne(p) + f" — {html.escape(p['raison'])}") for p in retenues) + "</ul>") if retenues else "")
             + "<p style='color:#777;font-size:12px'>Rodolph, agent financier de Palomano Lille. Ne sont jamais envoyés : paie, "
               "cotisations, relevés, doublons. Une facture n'est envoyée qu'une seule fois.</p></div>")
    sujet = (f"Palomano — {len(a_envoyer)} facture(s) envoyée(s) à l'expert-comptable pour {nom_mois(mois)}" if actif
             else f"Palomano — APERÇU : {len(a_envoyer)} facture(s) à envoyer à l'expert-comptable pour {nom_mois(mois)}")
    send(tok, DIRECTION, sujet, corps)


def etat(ok, msg):
    af.sb("sync_state?on_conflict=key", [{"key": "envoi_expert", "ok": ok, "message": msg[:1500],
                                          "synced_at": dt.datetime.now(dt.timezone.utc).isoformat()}],
          "POST", "resolution=merge-duplicates,return=minimal")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mois")
    ap.add_argument("--apercu", action="store_true")
    ap.add_argument("--forcer", action="store_true")
    ap.add_argument("--test-isuite", action="store_true", help="vérifie la clé API i-Suite sans rien déposer")
    ap.add_argument("--compter", action="store_true", help="met à jour le nombre de factures en attente (bouton du dashboard), sans rien envoyer")
    ap.add_argument("--demande", action="store_true", help="Mac mini : dépose tout ce qui n'a jamais été transmis si le bouton du dashboard a été utilisé")
    ap.add_argument("--annuler-envois-du", metavar="AAAA-MM-JJ", help="oublie les envois de ce jour (envoi refusé) pour les refaire")
    a = ap.parse_args()
    if a.test_isuite:
        return isuite_test()
    if not af.SB_URL or not af.SB_KEY:
        return print("Envoi expert-comptable : secrets Supabase absents, ignoré")
    today = paris_today()
    mois = a.mois or mois_prec(today)
    carnet = lire_carnet()
    if a.compter:
        return compter(carnet)
    if a.demande:
        chemins = demandes()
        if not chemins:
            return print("Envoi expert-comptable : aucune demande du dashboard")
        effacer_demandes(chemins)                # un clic = un dépôt, même si le bouton a été pressé plusieurs fois
        etat(True, "Transmission demandée depuis le dashboard : dépôt en cours")
        a.forcer, mois = True, today.strftime("%Y-%m")     # tout ce qui est prêt, jusqu'au mois en cours
    if a.annuler_envois_du:
        avant = len(carnet["envoyees"])
        carnet["envoyees"] = {k: v for k, v in carnet["envoyees"].items() if not v.get("le", "").startswith(a.annuler_envois_du)}
        carnet["mois_faits"] = [m for m in carnet["mois_faits"] if m != mois]
        ecrire_carnet(carnet)
        print(f"::notice::Envoi expert-comptable : {avant - len(carnet['envoyees'])} envoi(s) du {a.annuler_envois_du} oublié(s), {mois} à refaire")
    actif = ACTIF and not a.apercu
    # un aperçu déjà envoyé n'empêche pas le vrai envoi une fois activé
    deja = mois in (carnet["mois_faits"] if actif else carnet.get("apercus", []))
    if not a.forcer and (today.day < JOUR or deja):
        return print(f"Envoi expert-comptable : rien à faire ({'déjà fait pour ' + mois if deja else 'avant le ' + str(JOUR)})")
    par_api = bool(ISUITE_URL and ISUITE_CLE)
    if os.environ.get("GITHUB_ACTIONS") == "true" and not a.apercu:
        # l'adresse e-mail de dépôt du cabinet est refusée et le serveur i-Suite ne répond pas aux serveurs de GitHub :
        # c'est le Mac mini qui dépose (depot_isuite_mac.py). Les serveurs de GitHub ne transmettent plus rien au cabinet.
        return print("Envoi expert-comptable : dépôt dans i-Dépôt assuré par le Mac mini")
    if actif and not par_api and "@" not in DEPOT:
        etat(False, "Envoi à l'expert-comptable activé mais adresse de dépôt absente (secret EXPERT_DEPOT_EMAIL)")
        return print("Envoi expert-comptable : adresse de dépôt absente, rien envoyé")
    a_envoyer, retenues = selection(mois, carnet)
    try:
        tok = jeton()
    except RuntimeError:
        if not par_api:
            raise
        tok = None                     # Mac mini sans session Microsoft : dépôt i-Suite quand même, sans e-mail de compte rendu
    envoyees, echecs = [], []
    type_achat = isuite_type_achat() if actif and par_api else None
    if actif:
        for p in a_envoyer:
            try:
                data = p.pop("_data", None) or stockage("GET", "factures/" + p["fichier_path"])
                if not par_api and len(data) > MAX_PJ:
                    raise RuntimeError("fichier trop lourd pour un e-mail")
                nom = p.get("nom_fichier") or p["fichier_path"].rsplit("/", 1)[-1]
                sujet = f"Facture {p['fournisseur']} {p['numero'] or ''} {p.get('date_piece') or ''}".strip()
                if par_api:
                    isuite_deposer(type_achat, nom, data, ctype_de(p["fichier_path"]), sujet)
                else:
                    send(tok, DEPOT, sujet, f"<p>{html.escape(sujet)}</p>", (nom, data, ctype_de(p["fichier_path"])))
                carnet["envoyees"][p["empreinte"]] = {"id": p["id"], "mois": p["mois"], "le": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                                                      **({"equipe": p["equipe"]} if p.get("equipe") else {})}
                ecrire_carnet(carnet)          # après chaque envoi : jamais deux fois la même pièce, même si la suite échoue
                envoyees.append(p)
            except Exception as e:
                echecs.append({**p, "raison": f"envoi impossible : {e}"[:150]})
        if not echecs:
            carnet["mois_faits"].append(mois)
    else:
        carnet.setdefault("apercus", []).append(mois)
    ecrire_carnet(carnet)
    if tok and (a_envoyer or retenues or echecs):
        apercu(tok, mois, envoyees if actif else a_envoyer, retenues + echecs, actif)
    resume = ((f"{len(envoyees)} facture(s) transmise(s) au cabinet" if envoyees else "Aucune nouvelle facture à transmettre") if a.demande
              else f"{nom_mois(mois)} : {len(envoyees)} facture(s) envoyée(s) au cabinet" if actif
              else f"{nom_mois(mois)} : aperçu de {len(a_envoyer)} facture(s) envoyé à la direction (envoi au cabinet pas encore activé)") \
        + (f", {len(retenues)} retenue(s)" if retenues else "") + (f", {len(echecs)} en échec" if echecs else "")
    etat(not echecs, resume)
    print("Envoi expert-comptable :", resume)
    try:
        compter(lire_carnet())
    except Exception:
        pass


if __name__ == "__main__":
    main()
