#!/usr/bin/env python3
"""
Primes de l'équipe : calcul automatique de chaque mois → table Supabase primes_calcul (schema_v46.sql),
affichée dans l'onglet « Primes » de l'espace équipe (direction seulement).

Les fiches et les règles vivent dans Supabase (primes_fiches, primes_regles, primes_mois ; schema_v45.sql) :
aucun nom ni taux dans ce dépôt. Le CA vient de data.json, produit par build_dashboard.py juste avant :
  - total, ecoles, ecoles_evol, event : saisie du jour (DATA.daily, HT) ;
  - motcle : ventes de caisse par produit (export caisse + ventes_jour), libellés contenant un mot-clé ;
  - privat : privatisations confirmées ou terminées du mois (montant TTC ramené en HT, TVA 20 %) ;
  - manuel : montant saisi chaque mois dans l'onglet (primes_mois.saisies).
Le journal n'affiche que des nombres de fiches et de mois, jamais de montant (journaux GitHub publics).

Variables : SUPABASE_URL, SUPABASE_SERVICE_KEY. Usage : python3 primes.py  (après build_dashboard.py)
"""
import datetime as dt
import json
import os
import re
import sys
import unicodedata
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
URL, KEY = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")


def sb(path, body=None, method="GET", prefer="return=minimal"):
    req = urllib.request.Request(URL.rstrip("/") + "/rest/v1/" + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"apikey": KEY, "Authorization": f"Bearer {KEY}",
                                          "Content-Type": "application/json", "Prefer": prefer})
    with urllib.request.urlopen(req, timeout=30) as r:
        t = r.read()
        return json.loads(t) if t else None


def get_all(path):
    out = []
    for i in range(0, 500000, 1000):
        part = sb(f"{path}{'&' if '?' in path else '?'}offset={i}&limit=1000") or []
        out += part
        if len(part) < 1000:
            return out
    return out


def norm(s):
    return "".join(c for c in unicodedata.normalize("NFD", str(s or "")) if unicodedata.category(c) != "Mn").lower()


def shift(k, n):
    y, m = int(k[:4]), int(k[5:7]) - 1 + n
    return f"{y + m // 12}-{m % 12 + 1:02d}"


def mois_l(k):
    return ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
            "novembre", "décembre"][int(k[5:7]) - 1] + " " + k[:4]


def eur(v):
    return f"{v:,.0f} €".replace(",", " ")


class Bases:
    def __init__(self, data, privs):
        self.daily = data["daily"]
        self.prov = set(data.get("aValider") or [])
        # ventes de caisse par mois : [(libellé, HT)] et jours couverts
        self.ventes, self.couverts = {}, set()
        v = data.get("ventes")
        if v and v.get("days"):
            for di, p, q, ht in v["pd"]:
                d = v["days"][di]
                pr = v["products"][p]
                self.ventes.setdefault(d[:7], []).append((f"{pr[1] or ''} {pr[2] or ''}", ht))
                self.couverts.add(d)
        for k, rows in (data.get("ventesProd") or {}).items():
            self.ventes.setdefault(k, []).extend((l, h) for l, h in rows)
        self.couverts |= set(data.get("ventesProdDays") or [])
        self.privs = privs

    def jours(self, k):
        return [r for r in self.daily if r[0].startswith(k)]

    def somme(self, k, ix):
        return sum(sum(float(r[i] or 0) for i in ix) for r in self.jours(k))

    def base(self, r, k, saisies):
        n = sum(1 for x in self.jours(k) if x[8] > 0)
        b = r["base"]
        if b == "total":
            return {"v": self.somme(k, [8]), "note": f"{n} jour{'s' if n > 1 else ''} saisi{'s' if n > 1 else ''}"}
        if b == "ecoles":
            return {"v": self.somme(k, [3, 4]), "note": "scolaires + centres et groupes"}
        if b == "event":
            return {"v": self.somme(k, [7]), "note": "rubrique Évènements"}
        if b == "ecoles_evol":
            k1 = shift(k, -12)
            a, c = self.somme(k, [3, 4]), self.somme(k1, [3, 4])
            if not any(x[8] > 0 for x in self.jours(k1)):
                return {"v": 0, "note": f"pas de données pour {mois_l(k1)} : rien à comparer", "warn": True}
            return {"v": max(0.0, a - c), "note": f"{eur(a)} contre {eur(c)} en {mois_l(k1)}"}
        if b == "motcle":
            mots = [m.strip() for m in re.split(r"[,;]+", norm(r.get("mots_cles"))) if m.strip()]
            if not mots:
                return {"v": 0, "note": "aucun mot-clé", "warn": True}
            hit = {}
            for lab, ht in self.ventes.get(k, []):
                l = norm(lab)
                if re.search(r"acompte|cadeau", l):
                    continue
                w = re.split(r"[^a-z0-9]+", l)
                if any((m in l) if len(m) >= 4 else (m in w) for m in mots):
                    hit[lab] = hit.get(lab, 0) + float(ht or 0)
            manque = sum(1 for x in self.jours(k) if x[8] > 0 and x[0] not in self.couverts)
            note = (f"{len(hit)} produit{'s' if len(hit) > 1 else ''} trouvé{'s' if len(hit) > 1 else ''}" if hit
                    else "aucune vente trouvée avec ces mots-clés")
            if manque:
                note += f" · {manque} jour{'s' if manque > 1 else ''} sans détail des ventes de caisse"
            det = sorted(hit.items(), key=lambda x: -x[1])[:15]
            return {"v": sum(hit.values()), "note": note, "warn": bool(manque or not hit),
                    "detail": [[l, round(v, 2)] for l, v in det]}
        if b == "privat":
            if self.privs is None:
                return {"v": 0, "note": "privatisations illisibles", "warn": True}
            l = [p for p in self.privs if (p["date"] or "").startswith(k) and p["statut"] in ("confirme", "termine")]
            sans = sum(1 for p in l if p["ttc"] is None)
            n = len(l)
            note = f"{n} privatisation{'s' if n > 1 else ''} confirmée{'s' if n > 1 else ''} ou terminée{'s' if n > 1 else ''} (TTC ramené en HT)"
            if sans:
                note += f" · {sans} sans montant"
            return {"v": sum((p["ttc"] or 0) / 1.2 for p in l), "note": note, "warn": bool(sans),
                    "detail": [[f"{p['date'][8:10]}/{p['date'][5:7]} {p['nom'] or ''}".strip(), round((p["ttc"] or 0) / 1.2, 2)] for p in l]}
        if b == "manuel":
            s = (saisies or {}).get(str(r["id"]))
            if s in (None, ""):
                return {"v": 0, "note": "montant à saisir", "warn": True, "manuel": True}
            return {"v": float(s), "note": "saisi à la main", "manuel": True}
        return {"v": 0, "note": "base inconnue", "warn": True}


def prime(r, base):
    t = float(r.get("taux") or 0) / 100
    if r.get("seuil") is None or r.get("taux_au_dela") is None:
        return base * t
    s, t2 = float(r["seuil"]), float(r["taux_au_dela"]) / 100
    if r.get("mode_palier") == "total":
        return base * (t2 if base > s else t)
    return min(base, s) * t + max(0.0, base - s) * t2


def active(r, k):
    return (not r.get("debut") or r["debut"][:7] <= k) and (not r.get("fin") or r["fin"][:7] >= k)


def main():
    if not URL or not KEY:
        print("Primes : Supabase non configuré, rien à faire")
        return
    try:
        fiches = get_all("primes_fiches?select=*&order=ordre,id")
        regles = get_all("primes_regles?select=*&order=ordre,id")
        mois_rows = get_all("primes_mois?select=fiche_id,mois,saisies")
    except Exception as e:
        print(f"::warning::Primes : tables illisibles ({e}) — schema_v45.sql exécuté ?")
        return
    try:
        pay = {p["privatisation_id"]: p for p in get_all("privatisations_paiement?select=privatisation_id,devis,total")}
        privs = []
        for p in get_all("privatisations?select=id,date,statut,client,societe"):
            y = pay.get(p["id"]) or {}
            t = y.get("total") if y.get("total") is not None else y.get("devis")
            privs.append({"date": p["date"], "statut": p["statut"], "nom": p.get("societe") or p.get("client"),
                          "ttc": None if t is None else float(t)})
    except Exception as e:
        print(f"::warning::Primes : privatisations illisibles ({e})")
        privs = None
    data = json.loads((HERE / "data.json").read_text(encoding="utf-8"))
    B = Bases(data, privs)
    saisies = {(m["fiche_id"], m["mois"]): m.get("saisies") or {} for m in mois_rows}
    now = dt.datetime.now(ZoneInfo("Europe/Paris"))
    today, cur = now.date().isoformat(), now.strftime("%Y-%m")
    first = next((r[0][:7] for r in data["daily"] if r[8] > 0), cur)
    months = []
    k = first
    while k <= cur:
        months.append(k)
        k = shift(k, 1)
    rows = []
    for f in fiches:
        for k in months:
            lignes = []
            for r in regles:
                if r["fiche_id"] != f["id"] or not active(r, k):
                    continue
                b = B.base(r, k, saisies.get((f["id"], k)))
                lignes.append({"regle_id": r["id"], "base": round(b["v"], 2), "note": b["note"],
                               "warn": bool(b.get("warn")), "manuel": bool(b.get("manuel")),
                               "detail": b.get("detail") or [], "prime": round(prime(r, b["v"]), 2)})
            fin = shift(k, 1) + "-01"
            statut = ("cours" if fin > today else
                      "prov" if any(x[0] in B.prov for x in B.jours(k)) else "fini")
            rows.append({"fiche_id": f["id"], "mois": k, "total": round(sum(x["prime"] for x in lignes), 2),
                         "lignes": lignes, "statut": statut, "calcule_at": now.isoformat()})
    for i in range(0, len(rows), 500):
        sb("primes_calcul?on_conflict=fiche_id,mois", rows[i:i + 500], "POST", "resolution=merge-duplicates,return=minimal")
    print(f"Primes : {len(fiches)} fiche(s), {len(regles)} règle(s), {len(months)} mois calculés")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"::warning::Primes : calcul en échec ({type(e).__name__})")
        sys.exit(0)
