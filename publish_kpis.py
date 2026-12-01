#!/usr/bin/env python3
"""
Publie les indicateurs du jour, de la semaine et du mois en cours vers l'espace équipe (table Supabase kpi_feed),
pour les objectifs suivis automatiquement (clés « …@jour » et « …@semaine » à côté de la clé du mois).
Le réalisé vient du journal « Objectifs Palomano Lille » ; les jours pas encore saisis sont complétés
par l'export caisse Qweekle. Cibles du jour et de la semaine : objectif du mois × poids du jour (OBJECTIF JOUR).
- Indicateurs d'équipe : volumes et pourcentages uniquement, sans montant de CA.
- Objectifs mensuels de la directrice (fichier « Objectifs Yannika ») : montants en € HT,
  marqués « restricted » donc lisibles seulement par la direction et les responsables.

Variables d'environnement : SUPABASE_URL, SUPABASE_SERVICE_KEY (secrets GitHub).
Sans elles, le script ne fait rien.
Usage :  python3 publish_kpis.py   (après build_dashboard.py)
"""
import datetime as dt
import json
import os
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BPM = ["2026-05", "2026-06", "2026-07", "2026-08", "2026-09", "2026-10",
       "2026-11", "2026-12", "2027-01", "2027-02", "2027-03", "2027-04"]


def month_target(d, k):
    y, m = k[:4], int(k[5:7]) - 1
    if y in d["objCal"]:
        return d["objCal"][y][m] or None
    return d["bp"]["rows"]["ca"][BPM.index(k)] if k in BPM else None


def month_visitors(d, k):
    if k in BPM:
        return d["bp"]["rows"]["vis"][BPM.index(k)]
    return (d["objSeg"].get(k) or {}).get("vis")


# ───────────── Réalisé jour par jour : journal « Objectifs Palomano Lille » + export caisse Qweekle ─────────────
SEG = ("ca", "parc", "anniv_ht", "groupes", "snack", "ent", "paying", "anniv_n")


def from_journal(r):
    return {"ca": r[8], "parc": r[1], "anniv_ht": r[2], "groupes": r[3] + r[4], "snack": r[5] + r[6],
            "ent": r[9], "paying": r[12], "anniv_n": r[11], "snack_only": r[5]}


def from_ventes(v):
    """Agrégats journaliers de l'export caisse (montants HT, par date de vente)."""
    out = {}
    for di, p, q, ht in v["pd"]:
        fam, _, name, _ = v["products"][p]
        d = out.setdefault(v["days"][di], dict.fromkeys(SEG + ("snack_only",), 0.0))
        if fam != "autre":                      # acomptes, bons cadeaux, avoirs : pas du CA du jour
            d["ca"] += ht
        if fam == "entrees":
            d["parc"] += ht
            d["paying"] += q
        elif fam == "anniv":
            d["anniv_ht"] += ht
        elif fam == "b2b":
            d["groupes"] += ht
        elif fam in ("snack", "boutique"):
            d["snack"] += ht
            if fam == "snack":
                d["snack_only"] += ht
        if fam in ("entrees", "b2b"):
            d["ent"] += q   # entrées comme dans le journal : parc + écoles/centres, sans les enfants des anniversaires
    for day, t in v.get("tk", {}).items():
        if day in out:
            out[day]["anniv_n"] = t.get("anniv", 0)
    return out


def reconcile(journal, ventes):
    """Écart caisse / journal sur les jours communs du dernier mois saisi (en %, sans montant)."""
    common = sorted(set(journal) & set(ventes))[-31:]
    if not common:
        return
    def pct(k):
        a, b = sum(journal[x][k] for x in common), sum(ventes[x][k] for x in common)
        return f"{k} {b / a * 100:.0f} %" if a else f"{k} —"
    print(f"Contrôle caisse / journal ({common[0]} → {common[-1]}) : " + " · ".join(pct(k) for k in SEG))


def daily_real(d):
    journal = {r[0]: from_journal(r) for r in d["daily"]}
    days, source = dict(journal), {}
    if d.get("ventes"):
        ventes = from_ventes(d["ventes"])
        reconcile(journal, ventes)
        for day, v in ventes.items():
            if day > (d["lastDate"] or ""):     # le journal fait foi ; la caisse complète les jours non saisis
                days[day], source[day] = v, "caisse"
    return days, source


def weights(d):
    raw = {}
    for day, v in d["dayObj"].items():
        raw[day[:7]] = raw.get(day[:7], 0) + v
    def w(day):
        k = day[:7]
        n = (dt.date(int(k[:4]) + int(k[5:]) // 12, int(k[5:]) % 12 + 1, 1) - dt.timedelta(days=1)).day
        return d["dayObj"].get(day, 0) / raw[k] if raw.get(k) else 1 / n
    return w


def span(a, b):
    a, b = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
    return [(a + dt.timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]


def kpis(d):
    days, source = daily_real(d)
    last = max(x for x, v in days.items() if v["ca"] > 0)
    w = weights(d)
    ref = dt.date.fromisoformat(last)
    mon = ref - dt.timedelta(days=ref.weekday())
    periods = {   # (jours réalisés, jours de la cible, libellé)
        "jour": ([last], [last], ref.strftime("%d/%m")),
        "semaine": (span(mon.isoformat(), last), span(mon.isoformat(), (mon + dt.timedelta(days=6)).isoformat()),
                    "semaine du " + mon.strftime("%d/%m")),
        "mois": (span(last[:8] + "01", last), None, ref.strftime("%m/%Y")),
    }
    dist = d["avis"].get("dist") or []
    nb = sum(x["n"] for x in dist)
    note = sum(x["etoiles"] * x["n"] for x in dist) / nb if nb else None
    out = [{"key": "note_google", "label": "Note Google", "value": round(note, 2) if note else None,
            "target": 4.8, "unit": "note", "period": d["avis"].get("releve", "")}]
    for per, (real_days, tgt_days, label) in periods.items():
        sfx = "" if per == "mois" else "@" + per
        if any(source.get(x) for x in real_days):
            label += " · caisse Qweekle"
        tot = lambda k: sum(days[x][k] for x in real_days if x in days)
        k = last[:7]
        if per == "mois":
            ca_t, vis_t = month_target(d, k), month_visitors(d, k)
        else:
            ca_t = sum(month_target(d, x[:7]) * w(x) for x in tgt_days if month_target(d, x[:7]))
            vis_t = sum((month_visitors(d, x[:7]) or 0) * w(x) for x in tgt_days) or None
        n1 = [(dt.date.fromisoformat(x) - dt.timedelta(days=364)).isoformat() for x in real_days]
        anniv1 = sum(days[x]["anniv_n"] for x in n1 if x in days)
        lab = {"jour": " du jour", "semaine": " de la semaine", "mois": " du mois"}[per]
        out += [
            {"key": "entrees_mois" + sfx, "label": f"Entrées{lab} vs objectif", "value": round(tot("ent")),
             "target": round(vis_t) if vis_t else None, "unit": "nb", "period": label},
            {"key": "ca_mois" + sfx, "label": f"Atteinte de l'objectif{lab}",
             "value": round(tot("ca") / ca_t * 100, 1) if ca_t else None, "target": 100, "unit": "%", "period": label},
            {"key": "snack_visiteur" + sfx, "label": f"Snack par visiteur{lab}",
             "value": round(tot("snack_only") / tot("paying"), 2) if tot("paying") else None,
             "target": 1.05, "unit": "€", "period": label},
            {"key": "anniv_mois" + sfx, "label": f"Anniversaires{lab} (vs même période N-1)", "value": round(tot("anniv_n")),
             "target": anniv1 or None, "unit": "nb", "period": label},
        ] + yannika(d, k, tot, label, sfx, None if per == "mois" else tgt_days, w)
    return out


def yannika(d, k, tot, label, sfx, tgt_days, w):
    """Réalisé face aux objectifs du BP de la directrice (€ HT, sauf visiteurs) ; jour et semaine au prorata."""
    R = d["bp"]["rows"]
    def tgt(*keys):
        def month(m):
            return sum((R.get(x) or [0] * 12)[BPM.index(m)] or 0 for x in keys) if m in BPM else 0
        v = month(k) if tgt_days is None else sum(month(x[:7]) * w(x) for x in tgt_days)
        return round(v) or None
    if k not in BPM:
        return []
    out = [  # (clé, libellé, réalisé, cible, unité)
        ("yan_ca", "CA HT", tot("ca"), tgt("ca"), "€"),
        ("yan_visiteurs", "Visiteurs", tot("ent"), tgt("vis"), "nb"),
        ("yan_parc", "CA HT billetterie parc", tot("parc"), tgt("enfants", "adultes"), "€"),
        ("yan_anniv", "CA HT anniversaires", tot("anniv_ht"), tgt("anniv"), "€"),
        ("yan_groupes", "CA HT écoles & centres", tot("groupes"), tgt("ecole", "adl"), "€"),
        ("yan_snack", "CA HT snack & boutique", tot("snack"), tgt("snackbout"), "€"),
    ]
    lab = {"": " du mois", "@jour": " du jour", "@semaine": " de la semaine"}[sfx]
    return [{"key": a + sfx, "label": f"{b}{lab} (objectif Yannika)", "value": round(v), "target": t, "unit": u,
             "period": label, "restricted": True} for a, b, v, t, u in out]


def caisse_rows(url, key):
    """Ventes de caisse par catégorie (table ventes_jour, lue dans Qweekle) → lignes au format du journal,
    pour compléter les jours pas encore saisis. {date: [date, parc, anniv, scol, grp, snack, bout, event, total, entrées]}"""
    from read_ventes import famille
    req = urllib.request.Request(url.rstrip("/") + "/rest/v1/ventes_jour?niveau=eq.cat&select=date,label,nbr,visiteurs,ht&limit=5000",
                                 headers={"apikey": key, "Authorization": f"Bearer {key}"})
    out = {}
    with urllib.request.urlopen(req, timeout=30) as r:
        for x in json.load(r):
            fam, lab = famille(x["label"]), x["label"].lower()
            i = {"entrees": 1, "anniv": 2, "snack": 5, "boutique": 6, "event": 7}.get(fam)
            if fam == "b2b":
                i = 3 if "scol" in lab else 4
            if i is None or "acompte" in lab or "cadeau" in lab:
                continue
            row = out.setdefault(x["date"], [x["date"], 0, 0, 0, 0, 0, 0, 0, 0, 0])
            row[i] += x["ht"] or 0
            row[8] += x["ht"] or 0
            if i == 1:
                row[9] += x["visiteurs"] if x.get("visiteurs") is not None else (x["nbr"] or 0)   # visiteurs, pas billets vendus
    return out


def chiffres(d, caisse=None):
    """Chiffres du mois et de l'année pour l'onglet « Mes chiffres » de l'espace équipe (table chiffres_feed,
    lisible par la direction et les responsables) : CA HT par activité, comparé aux mêmes jours un an avant (J-364)."""
    by = {r[0]: r for r in d["daily"]}
    last = d["lastDate"]
    if not last:
        return []
    filled = set(d.get("aValider") or [])          # déjà complétées (provisoire) par build_dashboard.py
    for day, row in (caisse or {}).items():      # jours pas encore saisis dans le journal : chiffres de la caisse
        if row[8] > 0 and (day not in by or not (by[day][8] or 0)):
            by[day] = row
            filled.add(day)
    last = max([last] + sorted(filled)[-1:])
    L = dt.date.fromisoformat(last)
    CATS = (("parc", (1,)), ("anniv", (2,)), ("b2b", (3, 4)), ("snack", (5,)), ("bout", (6,)), ("event", (7,)))
    def tot(days, idx, shift=0):
        out, seen = 0.0, False
        for x in days:
            r = by.get((x - dt.timedelta(days=shift)).isoformat())
            if r:
                seen = True
                out += sum(r[i] or 0 for i in idx)
        return round(out, 2) if seen else None
    def block(a, label, series):
        days = [a + dt.timedelta(days=i) for i in range((L - a).days + 1)]
        cmp_days = [x for x in days if (x - dt.timedelta(days=364)).isoformat() in by]   # jours qui ont un N-1
        def pair(idx, dd=days):
            c = [x for x in dd if x in set(cmp_days)]
            out = {"cur": tot(dd, idx) or 0, "prev": tot(c, idx, 364) if c else None}
            if len(c) != len(dd):
                out["curc"] = tot(c, idx) or 0       # réalisé sur les seuls jours comparables
            return out
        return {"label": label, "from": a.isoformat(), "to": last,
                "cmp_from": cmp_days[0].isoformat() if cmp_days else None,
                "caisse_jours": sum(1 for x in days if x.isoformat() in filled),
                "cats": [dict(pair(idx), k=k) for k, idx in CATS],
                "total": pair((8,)), "entrees": pair((9,)),
                "series": [dict(pair((8,), dd), label=lab) for lab, dd in series(days) if dd]}
    MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    def weeks(days):
        out = {}
        for x in days:
            out.setdefault(x - dt.timedelta(days=x.weekday()), []).append(x)
        return [(f"sem. du {max(k, days[0]).day}", v) for k, v in sorted(out.items())]
    def months(days):
        out = {}
        for x in days:
            out.setdefault(x.month, []).append(x)
        court = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
        return [(court[k - 1], v) for k, v in sorted(out.items())]
    return [{"key": "mois", "data": block(L.replace(day=1), f"{MOIS[L.month - 1].capitalize()} {L.year}", weeks)},
            {"key": "annee", "data": block(L.replace(month=1, day=1), f"Année {L.year}", months)}]


# ───────────── Colorhisto : notes calculées (barème de la feuille « Légende & méthode ») ─────────────
COLOR_START = dt.date(2026, 5, 4)       # première semaine du Colorhisto
COLOR_CUTS = {                          # seuils des notes 2 → 6 (au-delà du dernier seuil : 6)
    "ca": (70, 80, 90, 100, 110),          # % de l'objectif hebdo
    "entrees": (60, 75, 85, 100, 115),     # % de l'objectif visiteurs
    "occupation": (15, 22, 30, 38, 50),    # entrées ÷ capacité, en %
    "snack": (0.90, 0.95, 1.00, 1.05, 1.10),  # snack HT par visiteur payant du parc
    "pass": (1, 2, 3, 4, 4),               # Palo-Pass vendus : 0 → 1 … 4 → 5, plus de 4 → 6
    "anniv": (30, 45, 60, 75, 90),         # anniversaires ÷ créneaux (6 par mercredi, samedi, dimanche), en %
}


def fr(x, n=0):
    return f"{x:.{n}f}".replace(".", ",")


def color_grade(k, v):
    c = COLOR_CUTS[k]
    return 1 + sum(v >= x for x in c[:-1]) + (v > c[-1])


def colorhisto_auto(d):
    """Notes automatiques des semaines complètes (lundi → dimanche) depuis le début du Colorhisto.
    Les notes saisies à la main ou reprises de l'Excel ne sont jamais remplacées (déclencheur côté Supabase)."""
    days, _ = daily_real(d)
    journal = {r[0]: r for r in d["daily"]}
    w = weights(d)
    last = dt.date.fromisoformat(max(x for x, v in days.items() if v["ca"] > 0))
    end = last - dt.timedelta(days=(last.weekday() + 1) % 7)   # dernier dimanche complet
    v = d.get("ventes") or {}
    pass_days, vmin, vmax = {}, min(v.get("days") or ["9999"]), max(v.get("days") or [""])
    for di, p, q, _ in v.get("pd") or []:
        if str(v["products"][p][2]).strip().lower().startswith("palo-pass"):
            day = v["days"][di]
            pass_days[day] = pass_days.get(day, 0) + q
    out, mon = [], COLOR_START
    while mon + dt.timedelta(days=6) <= end:
        wk = span(mon.isoformat(), (mon + dt.timedelta(days=6)).isoformat())
        tot = lambda k: sum(days[x][k] for x in wk if x in days)
        notes = {}
        if tot("ca") > 0:
            ca_t = sum(month_target(d, x[:7]) * w(x) for x in wk if month_target(d, x[:7]))
            if ca_t:
                r = tot("ca") / ca_t * 100
                notes["ca"] = (r, f"{fr(r)} % de l'objectif de la semaine")
            vis_t = sum((month_visitors(d, x[:7]) or 0) * w(x) for x in wk)
            if vis_t:
                r = tot("ent") / vis_t * 100
                notes["entrees"] = (r, f"{round(tot('ent'))} entrées · {fr(r)} % de l'objectif")
            cap = sum(journal[x][10] for x in wk if x in journal)
            if cap:
                ent = sum(journal[x][9] for x in wk if x in journal)
                r = ent / cap * 100
                notes["occupation"] = (r, f"{fr(r)} % de la capacité")
            if tot("paying"):
                r = tot("snack_only") / tot("paying")
                notes["snack"] = (r, f"{fr(r, 2)} € HT de snack par visiteur payant")
            slots = 6 * sum(1 for x in wk if dt.date.fromisoformat(x).weekday() in (2, 5, 6))
            if slots:
                r = tot("anniv_n") / slots * 100
                notes["anniv"] = (r, f"{round(tot('anniv_n'))} anniversaires pour {slots} créneaux · {fr(r)} %")
            if vmin <= wk[0] and wk[-1] <= vmax:
                n = sum(pass_days.get(x, 0) for x in wk)
                notes["pass"] = (n, f"{fr(n)} Palo-Pass vendu{'s' if n > 1 else ''}")
        for k, (val, txt) in notes.items():
            out.append({"semaine": mon.isoformat(), "kpi": k, "note": color_grade(k, val), "valeur": round(val, 2),
                        "detail": txt, "source": "auto"})
        mon += dt.timedelta(days=7)
    return out


def main():
    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not key:
        print("Espace équipe : secrets Supabase absents, indicateurs non publiés")
        return
    d = json.loads((HERE / "data.json").read_text(encoding="utf-8"))
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    rows = [dict({"restricted": False}, **r, updated_at=now) for r in kpis(d)]
    req = urllib.request.Request(
        url.rstrip("/") + "/rest/v1/kpi_feed?on_conflict=key", data=json.dumps(rows).encode(), method="POST",
        headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "Prefer": "resolution=merge-duplicates,return=minimal"})
    try:
        urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as e:
        sys.exit(f"Espace équipe : échec de publication des indicateurs (HTTP {e.code}) {e.read()[:200]!r}")
    # Produits de caisse → famille (snack, boutique…) : sert à ranger en direct les lignes des factures Qweekle
    v = d.get("ventes") or {}
    try:
        tva = json.loads((HERE / "tva.json").read_text(encoding="utf-8"))
    except Exception:
        tva = {}
    fams = {}
    for fam, grp, name, _ in v.get("products") or []:
        nom = str(name).strip().lower()
        if nom:
            fams[nom] = {"nom": nom, "famille": fam, "groupe": grp or "", "updated_at": now}
            if tva:
                fams[nom]["coef"] = (tva.get("prod") or {}).get(nom)
    cats = [{"cat": k, "coef": c, "updated_at": now} for k, c in (tva.get("cat") or {}).items() if k and 1 <= c <= 1.25]
    if cats:
        req = urllib.request.Request(
            url.rstrip("/") + "/rest/v1/tva_categorie?on_conflict=cat", data=json.dumps(cats).encode(), method="POST",
            headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json",
                     "Prefer": "resolution=merge-duplicates,return=minimal"})
        try:
            urllib.request.urlopen(req, timeout=30)
            print(f"Espace équipe : TVA constatée publiée pour {len(cats)} catégories de caisse")
        except urllib.error.HTTPError as e:
            print(f"::warning::TVA par catégorie non publiée (HTTP {e.code} — schema_v29.sql pas encore exécuté ?)")
            for f in fams.values():
                f.pop("coef", None)
    if fams:
        req = urllib.request.Request(
            url.rstrip("/") + "/rest/v1/produit_famille?on_conflict=nom", data=json.dumps(list(fams.values())).encode(),
            method="POST", headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                    "Prefer": "resolution=merge-duplicates,return=minimal"})
        try:
            urllib.request.urlopen(req, timeout=30)
            print(f"Espace équipe : {len(fams)} produits de caisse rangés par famille")
        except urllib.error.HTTPError as e:
            print(f"::warning::Familles de produits non publiées (HTTP {e.code} — schema_v20.sql pas encore exécuté ?)")
    # Chiffres du mois et de l'année pour l'onglet « Mes chiffres » (direction et responsables)
    try:
        try:
            caisse = caisse_rows(url, key)
        except Exception as e:
            print(f"::warning::Ventes de caisse non lues pour Mes chiffres (schema_v28.sql pas encore exécuté ?) : {e}")
            caisse = None
        ch = [dict(r, updated_at=now) for r in chiffres(d, caisse)]
        if ch:
            req = urllib.request.Request(
                url.rstrip("/") + "/rest/v1/chiffres_feed?on_conflict=key", data=json.dumps(ch).encode(), method="POST",
                headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json",
                         "Prefer": "resolution=merge-duplicates,return=minimal"})
            urllib.request.urlopen(req, timeout=30)
            print("Espace équipe : chiffres du mois et de l'année publiés (onglet Mes chiffres)")
    except urllib.error.HTTPError as e:
        print(f"::warning::Chiffres non publiés (HTTP {e.code} — schema_v25.sql pas encore exécuté ?)")
    except Exception as e:
        print(f"::warning::Chiffres non publiés : {e}")
    # Colorhisto : notes automatiques des semaines terminées (une note saisie à la main n'est jamais remplacée)
    try:
        cn = [dict(r, updated_at=now) for r in colorhisto_auto(d)]
        if cn:
            req = urllib.request.Request(
                url.rstrip("/") + "/rest/v1/colorhisto_notes?on_conflict=semaine,kpi", data=json.dumps(cn).encode(),
                method="POST", headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                        "Prefer": "resolution=merge-duplicates,return=minimal"})
            urllib.request.urlopen(req, timeout=30)
            print(f"Espace équipe : Colorhisto, {len(cn)} notes automatiques ({cn[0]['semaine']} → {cn[-1]['semaine']})")
    except urllib.error.HTTPError as e:
        print(f"::warning::Colorhisto non publié (HTTP {e.code} — schema_v39.sql pas encore exécuté ?)")
    except Exception as e:
        print(f"::warning::Colorhisto non publié : {e}")
    # journal public (dépôt public) : pas de montants, seulement les pourcentages d'atteinte
    print("Espace équipe : " + " · ".join(
        f"{r['key']}={round(r['value'] / r['target'] * 100) if r['value'] is not None and r['target'] else '—'} %"
        for r in rows if r["key"] != "note_google"))


if __name__ == "__main__":
    main()
