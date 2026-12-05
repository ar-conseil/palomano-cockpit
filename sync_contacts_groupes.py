#!/usr/bin/env python3
"""
Coordonnées des écoles et centres de loisirs (téléphone, e-mail, adresse), lues dans Qweekle et
rangées dans l'espace équipe (table Supabase contacts_groupes, une ligne par organisme du suivi
de facturation).

Rattachement d'un organisme à sa fiche client Qweekle, du plus sûr au moins sûr :
  1. « certain »    : une de ses factures du suivi se retrouve dans les ventes Qweekle (même n°) ;
                      la facture Qweekle donne la fiche client (client_id).
  2. « a_verifier » : sinon, nom très proche d'une fiche client de type groupe (école, centre/ALSH,
                      association, entreprise, CE), sans autre fiche aussi proche.
  Sinon l'organisme reste « à compléter » : on saisit les coordonnées à la main sur le site.
Une fiche corrigée à la main sur le site (manuel = true) n'est jamais écrasée.

Lecture longue : lancée chaque nuit par son propre workflow (contacts-groupes.yml), une fois par jour
au plus sauf avec --force. En semaine, seules les factures des 45 derniers jours sont cherchées dans
les ventes ; le dimanche (et avec --force), tout l'historique. --essai : lit tout, n'écrit rien, n'affiche que des nombres (journaux publics).

Qweekle (session du back-office, voir sync_commandes.py) :
  GET /api/clients?page=N               fiches clients (50 par page) : email, phone, address, zip, city…
  GET /api/clients/{id}                 une fiche ; ?filter[type]=… filtre par type de client
  GET /api/sellings/sales?sort=-created_at&page=N   ventes, les plus récentes d'abord ; « invoice » :
                                        number (…AAAAMMJJ-NNNNNN), client_id, buyer_* (adresse facturée)
Variables : QWEEKLE_EMAIL, QWEEKLE_PASSWORD, SUPABASE_URL, SUPABASE_SERVICE_KEY.
"""
import datetime as dt
import re
import sys
import unicodedata
import urllib.parse

import sync_commandes as sc

GROUPES = {"ecole-enseignement", "collectivite-alsh", "association", "entreprise", "comite-dentreprise"}
VIDES = {"de", "la", "le", "les", "du", "des", "d", "l", "et", "a", "au", "aux", "en", "sur", "pour"}
ESSAI, FORCE = "--essai" in sys.argv, "--force" in sys.argv
COMPLET = ESSAI or FORCE or dt.date.today().weekday() == 6
MAX_PAGES_VENTES = 1500


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def toks(s):
    return {t for t in norm(s).split() if t not in VIDES and len(t) > 1}


def digits(s):
    return re.sub(r"\D", "", str(s or ""))


def nom_client(c):
    return (c.get("society") or "").strip() or " ".join(x for x in (c.get("firstname"), c.get("lastname")) if x).strip()


def adresse(c, prefix=""):
    g = lambda k: (c.get(prefix + k) or "").strip() if isinstance(c.get(prefix + k), str) else str(c.get(prefix + k) or "").strip()
    rue = " ".join(x for x in (g("num"), g("address")) if x)
    lignes = [x for x in (rue, g("address2"), g("box"), " ".join(x for x in (g("zip"), g("city")) if x)) if x]
    return ", ".join(lignes)


def state(ok, msg):
    if not ESSAI:
        sb_state("contacts_groupes", ok, msg)
    print("Coordonnées écoles/centres : " + msg)


def sb_state(key, ok, msg):
    sc.sb("sync_state?on_conflict=key", [{"key": key, "ok": ok, "message": msg,
                                          "synced_at": dt.datetime.now(dt.timezone.utc).isoformat()}],
          "POST", "resolution=merge-duplicates,return=minimal")


def deja_fait_aujourdhui():
    r = sc.sb("sync_state?key=eq.contacts_groupes&select=ok,synced_at", prefer="") or []
    if not r or not r[0].get("ok"):
        return False
    last = dt.datetime.fromisoformat(r[0]["synced_at"].replace("Z", "+00:00"))
    return dt.datetime.now(dt.timezone.utc) - last < dt.timedelta(hours=20)


def score(a, b):
    ta, tb = toks(a), toks(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def main():
    if not (sc.SB_URL and sc.SB_KEY and sc.USER and sc.PWD):
        return print("Coordonnées écoles/centres : secrets absents, ignoré")
    if not (FORCE or ESSAI) and deja_fait_aujourdhui():
        return print("Coordonnées écoles/centres : déjà lues aujourd'hui")
    factures = sc.sb("factures_groupes?select=numero,organisme,date_facture", prefer="") or []
    try:
        contacts = {c["organisme"]: c for c in (sc.sb("contacts_groupes?select=*", prefer="") or [])}
    except Exception:
        if not ESSAI:
            raise RuntimeError("table contacts_groupes absente (exécuter equipe/schema_v47.sql dans Supabase)")
        contacts = {}
    orgs = {}
    for f in factures:
        if (f.get("organisme") or "").strip():
            orgs.setdefault(f["organisme"], []).append(f)

    q = sc.Qweekle()
    q.login()

    # 1. Fiches clients de type groupe (filtre par type ; la pagination de Qweekle ne s'arrête pas
    #    d'elle-même : on s'arrête quand une page n'apporte plus de fiche nouvelle)
    clients = {}
    for typ in sorted(GROUPES):
        for page in range(1, 80):
            d = q.api("/api/clients", [("filter[type]", typ), ("page", page)]).get("data") or []
            neuves = [c for c in d if c.get("id") and c["id"] not in clients]
            for c in neuves:
                clients[c["id"]] = c
            if len(d) < 50 or not neuves:
                break

    # 2. Factures du suivi retrouvées dans les ventes Qweekle (n° identique) → fiche client certaine
    cherche = {}
    for o, fs in orgs.items():
        if contacts.get(o, {}).get("fiabilite") == "certain" and contacts[o].get("qweekle_id"):
            continue
        for f in fs:
            if not COMPLET and (f.get("date_facture") or "") < (dt.date.today() - dt.timedelta(days=45)).isoformat():
                continue                       # recherche dans tout l'historique : le dimanche seulement
            n = digits(f["numero"])
            if len(n) >= 12:
                cherche[n] = (o, f.get("date_facture"))
    plus_vieille = min((d for _, d in cherche.values() if d), default=None)
    lien, adr_facture, pages = {}, {}, 0
    for page in range(1, MAX_PAGES_VENTES + 1):
        if not cherche:
            break
        d = q.api("/api/sellings/sales", [("sort", "-created_at"), ("page", page)]).get("data") or []
        pages = page
        for s in d:
            inv = s.get("invoice")
            if not isinstance(inv, dict):
                continue
            n = digits(inv.get("number"))[-14:]
            if n in cherche and inv.get("client_id"):
                o = cherche[n][0]
                lien.setdefault(o, inv["client_id"])
                adr_facture.setdefault(o, adresse(inv, "buyer_"))
        if len(d) < 30:
            break
        dates = [s.get("created_at") for s in d if s.get("created_at")]
        if plus_vieille and dates and min(dates)[:10] < (dt.date.fromisoformat(plus_vieille) - dt.timedelta(days=7)).isoformat():
            break

    # 3. Sinon, nom très proche d'une fiche client de type groupe
    groupes = [c for c in clients.values() if c.get("type") in GROUPES and not c.get("anonymized_at")]
    proches = {}
    for o in orgs:
        if o in lien:
            continue
        sc_ = sorted(((max(score(o, nom_client(c)), score(o, c.get("lastname") or "")), c) for c in groupes),
                     key=lambda x: -x[0])[:2]
        if sc_ and sc_[0][0] >= 0.6 and (len(sc_) < 2 or sc_[0][0] - sc_[1][0] >= 0.15):
            proches[o] = sc_[0][1]["id"]

    # 4. Écriture
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    out, n_cert, n_ver, n_man, n_vide = [], 0, 0, 0, 0
    for o in orgs:
        cur = contacts.get(o)
        if cur and cur.get("manuel"):
            n_man += 1
            continue
        cid, fiab = (lien[o], "certain") if o in lien else (proches[o], "a_verifier") if o in proches else (None, "")
        if not cid and cur and cur.get("qweekle_id"):                   # rattachement d'un passage précédent
            cid, fiab = cur["qweekle_id"], cur.get("fiabilite") or "a_verifier"
        c = clients.get(cid) if cid else None
        if not c and cid:
            try:
                c = q.api(f"/api/clients/{urllib.parse.quote(cid)}") or {}
                c = c if c.get("id") else (c.get("client") or c.get("data") or None)
            except Exception:
                c = None
        if not c:
            n_vide += 1
            row = {"organisme": o, "qweekle_id": None, "qweekle_nom": "", "fiabilite": "",
                   "telephone": "", "email": "", "adresse": "", "synced_at": now}
        else:
            n_cert += fiab == "certain"
            n_ver += fiab == "a_verifier"
            tel = " / ".join(x for x in ((c.get("phone") or "").strip(), (c.get("phone2") or "").strip()) if x)
            row = {"organisme": o, "qweekle_id": c.get("id"), "qweekle_nom": nom_client(c), "fiabilite": fiab,
                   "telephone": tel, "email": (c.get("email") or "").strip(),
                   "adresse": adresse(c) or adr_facture.get(o, ""), "synced_at": now}
        out.append(row)
    msg = (f"{len(orgs)} organismes · {n_cert} rattachés par n° de facture · {n_ver} par le nom (à vérifier) · "
           f"{n_man} corrigés à la main · {n_vide} à compléter · avec e-mail {sum(1 for r in out if r['email'])}, "
           f"téléphone {sum(1 for r in out if r['telephone'])}, adresse {sum(1 for r in out if r['adresse'])} · "
           f"{len(clients)} fiches Qweekle, {pages} pages de ventes lues")
    if ESSAI:
        return print("ESSAI (rien écrit) : " + msg)
    for i in range(0, len(out), 200):
        sc.sb("contacts_groupes?on_conflict=organisme", out[i:i + 200], "POST", "resolution=merge-duplicates,return=minimal")
    state(True, msg)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        try:
            state(False, f"échec : {type(e).__name__} {str(e)[:150]}")
        except Exception:
            pass
        raise
