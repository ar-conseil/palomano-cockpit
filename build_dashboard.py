#!/usr/bin/env python3
"""
PALOMANO LILLE — générateur du dashboard de pilotage.

Lit les 3 fichiers du dossier SUIVI PARC (synchronisés en local par OneDrive),
extrait les données et produit un fichier HTML autonome : Palomano_Dashboard.html

Usage :  python3 build_dashboard.py
"""
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

import openpyxl

from read_ventes import read_ventes

HERE = Path(__file__).resolve().parent
SRC = Path(os.environ.get(
    "PALOMANO_SUIVI_DIR",
    Path.home() / "Library/CloudStorage/OneDrive-Palomano/PALOMANO LA MAILLERIE - SUIVI PARC",
))
F_SUIVI = SRC / "Objectifs Palomano Lille.xlsx"
F_YANNIKA = SRC / "PALOMANO_Objectifs_Yannika.xlsx"
F_COLOR = SRC / "Colorhisto_PALOMANO_Lille.xlsx"
# Export caisse (facultatif) : le plus récent « palomano-la-maillerie__*.xlsx » du dossier SUIVI PARC,
# ou le fichier désigné par PALOMANO_VENTES
VENTES_GLOB = "palomano-la-maillerie__*.xlsx"
GEO = HERE / "cp_geo.json"  # code postal → [commune, lat, lon] (geo.api.gouv.fr + Belgique frontalière)
TEMPLATE = HERE / "template.html"
OUT = HERE / "Palomano_Dashboard.html"
OUT_ARTIFACT = HERE / "palomano-cockpit.html"
DATA_JSON = HERE / "data.json"

MONTHS_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
             "août", "septembre", "octobre", "novembre", "décembre"]
MONTH_LABELS = ["Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet",
                "Aout", "Septembre", "Octobre", "Novembre", "Décembre"]


def num(v):
    return float(v) if isinstance(v, (int, float)) else 0.0


def iso(d):
    return d.strftime("%Y-%m-%d")


def r2(x):
    return round(x, 2)


# ───────────────────────── Suivi quotidien ─────────────────────────
def caisse_days():
    """Ventes de caisse Qweekle par jour (table Supabase ventes_jour, voir sync_ventes.py). Elles ne servent ici
    qu'à repérer les journées avec des ventes mais pas encore validées dans la saisie du jour : le dashboard
    n'affiche que des chiffres validés. Jamais le jour même. {} si Supabase n'est pas joignable."""
    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not key:
        return {}
    try:
        from zoneinfo import ZoneInfo
        from publish_kpis import caisse_rows
        today = dt.datetime.now(ZoneInfo("Europe/Paris")).date().isoformat()
        return {d: r for d, r in caisse_rows(url, key).items() if d < today}
    except Exception as e:
        print(f"::warning::Ventes de caisse non lues pour le dashboard : {e}")
        return {}


def read_suivi(caisse=None):
    wb = openpyxl.load_workbook(F_SUIVI, data_only=True, read_only=True)

    # Journal quotidien (_DATA)
    rows = list(wb["_DATA"].iter_rows(values_only=True))
    daily = []
    swapped = []
    for r in rows[1:]:
        d = r[0]
        if not isinstance(d, dt.datetime):
            continue
        # Garde-fou : dans l'onglet du mois, « nb entrées » (K) et « nb anniv » (L) des anniversaires sont parfois
        # saisis à l'envers. Un anniversaire compte toujours plusieurs enfants : si le nombre d'anniversaires
        # dépasse le nombre d'entrées anniversaire, les deux valeurs sont inversées et on les remet dans l'ordre.
        nb_anniv, nb_enf = int(num(r[29])), int(num(r[11]))
        if nb_enf > 0 and nb_anniv > nb_enf:
            nb_anniv = nb_enf
            swapped.append(f"{d:%d/%m/%Y}")
        daily.append([
            iso(d),
            r2(num(r[6])),   # 1 parc HT
            r2(num(r[9])),   # 2 anniv HT
            r2(num(r[12])),  # 3 scolaire HT
            r2(num(r[15])),  # 4 groupe/centre HT
            r2(num(r[18])),  # 5 snack HT
            r2(num(r[20])),  # 6 boutique HT
            r2(num(r[22])),  # 7 évènement HT
            r2(num(r[24])),  # 8 total HT
            int(num(r[26])),  # 9 entrées parc (tous publics)
            int(num(r[27])),  # 10 capacité
            nb_anniv,  # 11 nb anniversaires (corrigé si inversé avec les entrées)
            int(num(r[8])),  # 12 entrées parc payantes (hors anniv/groupes)
            int(num(r[14]) + num(r[17])),  # 13 enfants scolaires + centres/groupes
        ])
    if swapped:
        print("::warning::Objectifs Palomano Lille : nb anniversaires et nb entrées anniversaire inversés le "
              + ", ".join(swapped) + " (corrigé dans le dashboard, à corriger dans l'onglet du mois)")
    # journées où la caisse a vendu mais que personne n'a encore validées dans la saisie du jour
    # → affichées en « provisoire » avec les chiffres de la caisse, jusqu'à leur validation
    filled = []
    for x in daily:
        c = (caisse or {}).get(x[0])
        if c and x[8] <= 0 and c[8] > 0:
            x[1:9] = [r2(v) for v in c[1:9]]
            x[9] = x[12] = int(c[9])
            filled.append(x[0])
    last = max((x[0] for x in daily if x[8] > 0), default=None)
    daily = [x for x in daily if x[0] <= (last or "")]

    # Objectif journalier pondéré (onglets mensuels, colonne « OBJECTIF JOUR »)
    day_obj, day_coef = {}, {}
    for name in wb.sheetnames:
        if not re.match(r"^[A-ZÉa-zéû]+ \d\d$", name):
            continue
        ws = wb[name]
        for r in ws.iter_rows(min_row=9, max_row=40, values_only=True):
            d = r[3] if len(r) > 3 else None
            if isinstance(d, dt.datetime):
                day_obj[iso(d)] = num(r[36])
                day_coef[iso(d)] = num(r[35])

    # Objectifs mensuels calendaires (OBJECTIF ANNUEL : 2025 = 700 k€, 2026 = 650 k€)
    ws = wb["OBJECTIF ANNUEL"]
    obj_cal = {"2025": [0] * 12, "2026": [0] * 12}
    annual = {}
    seen = 0
    for r in ws.iter_rows(values_only=True):
        vals = list(r)
        if "Objectif HT 2025" in vals:
            i = vals.index("Objectif HT 2025")
            annual["2025"] = num(vals[i + 1])
            j = vals.index("Objectif HT 2026")
            annual["2026"] = num(vals[j + 1])
        cells = [v for v in vals if v is not None]
        if cells and cells[0] in MONTH_LABELS and seen < 12 and len(cells) >= 8 \
                and all(isinstance(c, (int, float)) for c in cells[1:4]):
            m = MONTH_LABELS.index(cells[0])
            obj_cal["2025"][m] = num(cells[2])
            obj_cal["2026"][m] = num(cells[6])
            seen += 1

    # Objectifs mensuels par segment (table de l'onglet DASHBOARD, alimentée par Yannika)
    ws = wb["DASHBOARD"]
    obj_seg = {}
    for r in ws.iter_rows(min_row=2, max_row=13, min_col=29, max_col=43, values_only=True):
        if isinstance(r[0], dt.datetime):
            k = r[0].strftime("%Y-%m")
            obj_seg[k] = {"vis": num(r[3]), "anniv": num(r[6]), "b2b": num(r[8]), "ca": num(r[14])}
    wb.close()
    return daily, day_obj, day_coef, obj_cal, annual, obj_seg, last, filled


# ───────────────────────── Objectifs Yannika (BP mai-26 → avr-27) ─────────────────────────
def read_yannika():
    wb = openpyxl.load_workbook(F_YANNIKA, data_only=True)
    ws = wb["Objectifs Yannika"]
    months = []
    for c in range(3, 15):
        h = ws.cell(4, c).value
        months.append(str(h))
    keys = {}
    for r in range(5, 45):
        lab = ws.cell(r, 2).value
        if not isinstance(lab, str):
            continue
        l = lab.strip().lower()
        row = [num(ws.cell(r, c).value) for c in range(3, 15)]
        for k, pat in [("enfants", "entrées enfants"), ("adultes", "entrées adultes"),
                       ("anniv", "ca anniversaires"), ("ecole", "école scolaire"),
                       ("adl", "adl + groupes"), ("palopass", "palo-pass"),
                       ("snackbout", "snacking & boutique"), ("ca", "total ca ht"),
                       ("cap", "capacité max"), ("vis", "visiteurs cibles"),
                       ("ms", "masse salariale totale"), ("staff", "staffme"),
                       ("anim", "animateurs"), ("salaires", "salaires cdi"),
                       ("achats", "sous-total achats"), ("autres", "sous-total autres"),
                       ("charges", "total charges pilotables")]:
            if pat in l and k not in keys:
                keys[k] = row
    annual_target = num(ws["D3"].value)

    # Saisie réelle des charges (onglet Suivi Charges, récap mensuel K13:O24)
    sc = wb["Suivi Charges"]
    charges_real = []
    for r in range(13, 25):
        m = sc.cell(r, 11).value
        charges_real.append({
            "mois": m.strftime("%Y-%m") if isinstance(m, dt.datetime) else str(m),
            "ms": num(sc.cell(r, 12).value), "achats": num(sc.cell(r, 13).value),
            "autres": num(sc.cell(r, 14).value), "total": num(sc.cell(r, 15).value),
        })
    entries = sum(1 for r in range(5, 105) if sc.cell(r, 5).value not in (None, ""))

    # Contrats
    ct = wb["Contrats salariés"]
    contrats = []
    for r in range(6, 13):
        n = ct.cell(r, 2).value
        if n:
            contrats.append({"nom": n, "brut": num(ct.cell(r, 4).value), "coef": num(ct.cell(r, 5).value),
                             "charge": num(ct.cell(r, 6).value),
                             "planning": [num(ct.cell(r + 9, c).value) for c in range(3, 15)]})
    wb.close()
    return {"months": months, "rows": keys, "annual": annual_target,
            "chargesReal": charges_real, "chargesEntries": entries, "contrats": contrats}


# ───────────────────────── Colorhisto / OKR / Avis Google ─────────────────────────
def read_colorhisto():
    wb = openpyxl.load_workbook(F_COLOR, data_only=True)

    ws = wb["Colorhisto hebdo"]
    weeks, wcols = [], []
    for c in range(4, ws.max_column + 1):
        h = ws.cell(4, c).value
        if h:
            weeks.append(str(h).replace("\n", " "))
            wcols.append(c)
    kpis, theme = [], None
    synth = []
    for r in range(5, ws.max_row + 1):
        a, b = ws.cell(r, 1).value, ws.cell(r, 2).value
        if a and not b:
            if str(a).strip().lower().startswith("synth"):
                synth = [ws.cell(r, c).value for c in wcols]
                synth = [round(v, 2) if isinstance(v, (int, float)) else None for v in synth]
            else:
                theme = str(a).strip()
            continue
        if b:
            vals = [ws.cell(r, c).value for c in wcols]
            kpis.append({"theme": theme, "kpi": str(b).strip(), "unit": ws.cell(r, 3).value,
                         "scores": [v if isinstance(v, (int, float)) else None for v in vals]})

    ws = wb["OKR trimestre"]
    okr, cur = [], None
    for r in ws.iter_rows(min_row=1, max_row=ws.max_row, values_only=True):
        a = r[0]
        if isinstance(a, str) and re.match(r"^T\d \d{4}", a):
            cur = {"titre": a.strip(), "rows": []}
            okr.append(cur)
        elif cur is not None and a == "Période":
            cur["debut"] = iso(r[1]) if isinstance(r[1], dt.datetime) else None
            cur["fin"] = iso(r[3]) if isinstance(r[3], dt.datetime) else None
            cur["temps"] = num(r[4])
        elif cur is not None and isinstance(a, str) and isinstance(r[1], (int, float)) and not a.startswith("🎯"):
            cur["rows"].append({"obj": a, "cible": num(r[1]), "reel": num(r[2]),
                                "pct": num(r[3]), "ecart": num(r[4]), "statut": r[5]})
        elif isinstance(a, str) and a.startswith("📖"):
            cur = None

    ws = wb["Avis Google"]
    mois, dist, semaines, releve = [], [], [], None
    mode = None
    for r in ws.iter_rows(values_only=True):
        a = r[0]
        if isinstance(a, str):
            if a.startswith("Relevé du"):
                m = re.search(r"(\d\d/\d\d/\d{4})", a)
                releve = m.group(1) if m else None
            if "PAR MOIS" in a:
                mode = "mois"; continue
            if "DÉTAIL BRUT" in a or "NOTE GLOBALE" in a:
                mode = "dist" if "NOTE GLOBALE" in a else None; continue
            if "PAR SEMAINE" in a:
                mode = "sem"; continue
        if mode == "mois" and isinstance(a, str) and re.match(r"^\d\d/\d{4}", a):
            mois.append({"mois": a, "n": num(r[3]), "note": num(r[4])})
        elif mode == "dist" and isinstance(a, str) and "★" in a:
            dist.append({"etoiles": int(a[0]), "n": num(r[1])})
        elif mode == "sem" and isinstance(r[1], dt.datetime):
            semaines.append({"lib": a, "debut": iso(r[1]), "fin": iso(r[2]), "n": num(r[3]), "note": num(r[4])})
    wb.close()
    return {"weeks": weeks, "kpis": kpis, "synth": synth}, okr, \
        {"releve": releve, "mois": mois, "dist": dist, "semaines": semaines}


def colorhisto_supabase():
    """Colorhisto saisi dans l'espace équipe (schema_v39.sql) : remplace la feuille « Colorhisto hebdo ».
    Renvoie None (repli sur l'Excel) si Supabase n'est pas configuré ou pas encore prêt."""
    import urllib.request
    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not key:
        return None
    def get(path):
        req = urllib.request.Request(url.rstrip("/") + "/rest/v1/" + path,
                                     headers={"apikey": key, "Authorization": f"Bearer {key}"})
        return json.loads(urllib.request.urlopen(req, timeout=30).read())
    try:
        kpis = get("colorhisto_kpi?active=eq.true&select=key,theme,label,unite&order=position")
        notes = get("colorhisto_notes?select=semaine,kpi,note&note=not.is.null&limit=10000")
    except Exception as e:
        print(f"Colorhisto : lecture Supabase impossible ({e}), repli sur l'Excel")
        return None
    if not kpis or not notes:
        return None
    by = {(n["semaine"], n["kpi"]): n["note"] for n in notes}
    weeks = sorted({n["semaine"] for n in notes})
    label = lambda w: f"S{dt.date.fromisoformat(w).isocalendar()[1]} {w[8:10]}/{w[5:7]}"
    rows = [{"theme": k["theme"], "kpi": k["label"], "unit": k["unite"],
             "scores": [by.get((w, k["key"])) for w in weeks]} for k in kpis]
    synth = []
    for w in weeks:
        v = [by[(w, k["key"])] for k in kpis if (w, k["key"]) in by]
        synth.append(round(sum(v) / len(v), 2) if v else None)
    print(f"Colorhisto : {len(weeks)} semaines lues dans l'espace équipe")
    return {"weeks": [label(w) for w in weeks], "kpis": rows, "synth": synth}


def locate_cp(ventes):
    """Normalise les codes postaux (7700 → Mouscron, 2100 → 02100) et joint leurs coordonnées."""
    geo = json.loads(GEO.read_text(encoding="utf-8"))
    merged = {}
    for m, code, n, ht in ventes["cp"]:
        if len(code) == 4:
            code = "BE" + code if "BE" + code in geo else code.zfill(5)
        k = (m, code)
        e = merged.setdefault(k, [m, code, 0, 0.0])
        e[2] += n
        e[3] = round(e[3] + ht, 2)
    ventes["cp"] = sorted(merged.values())
    ventes["geo"] = {c: geo[c] for c in {r[1] for r in ventes["cp"]} if c in geo}


def find_ventes():
    env = os.environ.get("PALOMANO_VENTES")
    if env:
        return Path(env) if Path(env).exists() else None
    found = sorted(SRC.glob(VENTES_GLOB), key=lambda f: f.stat().st_mtime)
    return found[-1] if found else None


def ventes_prod(deja):
    """Ventes de caisse par produit (table ventes_jour, niveau « prod ») regroupées par mois, pour les jours que
    l'export caisse ne couvre pas (`deja`). Sert à l'onglet Primes (bases « mots-clés » : nocturnes, CSE…).
    Renvoie ({mois: [[libellé, HT], …]}, [jours couverts]) ; ({}, []) si Supabase n'est pas joignable."""
    import urllib.request
    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not key:
        return {}, []
    rows = []
    try:
        for i in range(0, 200000, 1000):
            req = urllib.request.Request(
                url.rstrip("/") + f"/rest/v1/ventes_jour?niveau=eq.prod&select=date,label,ht&order=date,label&offset={i}&limit=1000",
                headers={"apikey": key, "Authorization": f"Bearer {key}"})
            part = json.loads(urllib.request.urlopen(req, timeout=30).read())
            rows += part
            if len(part) < 1000:
                break
    except Exception as e:
        print(f"::warning::Ventes par produit non lues pour l'onglet Primes : {e}")
        return {}, []
    mois, jours = {}, set()
    for x in rows:
        d, lab = x.get("date") or "", str(x.get("label") or "")
        if not d or d in deja or re.search(r"acompte|cadeau", lab, re.I):
            continue
        jours.add(d)
        m = mois.setdefault(d[:7], {})
        m[lab] = r2(m.get(lab, 0) + (x.get("ht") or 0))
    return {k: sorted([l, v] for l, v in m.items() if v) for k, m in sorted(mois.items())}, sorted(jours)


def main():
    for f in (F_SUIVI, F_YANNIKA, F_COLOR):
        if not f.exists():
            sys.exit(f"Fichier introuvable : {f}")
    daily, day_obj, day_coef, obj_cal, annual, obj_seg, last, a_valider = read_suivi(caisse_days())
    if a_valider:
        print(f"Dashboard : {len(a_valider)} journée(s) provisoire(s) (caisse Qweekle), à valider dans la saisie du jour ({', '.join(a_valider)})")
    yannika = read_yannika()
    color, okr, avis = read_colorhisto()
    color = colorhisto_supabase() or color   # le Colorhisto vit dans l'espace équipe ; l'Excel garde OKR et avis Google
    f_ventes = find_ventes()
    ventes = None
    if f_ventes:
        ventes = read_ventes(f_ventes)
        ventes["file"] = f_ventes.name
        tva = ventes.pop("tva", None)              # pour publish_kpis.py seulement : pas dans la page
        if tva:
            (HERE / "tva.json").write_text(json.dumps(tva, ensure_ascii=False), encoding="utf-8")
        locate_cp(ventes)

    data = {
        "generatedAt": dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "lastDate": last,
        "aValider": a_valider,
        "sources": {f.name: dt.datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%dT%H:%M")
                    for f in (F_SUIVI, F_YANNIKA, F_COLOR)},
        "daily": daily,
        "dayObj": {k: r2(v) for k, v in day_obj.items() if v},
        "dayCoef": day_coef,
        "objCal": obj_cal,
        "annual": annual,
        "objSeg": obj_seg,
        "bp": yannika,
        "color": color,
        "okr": okr,
        "avis": avis,
        "ventes": ventes,
    }
    # Onglet Primes : ventes par produit des jours que l'export caisse ne couvre pas
    data["ventesProd"], data["ventesProdDays"] = ventes_prod(set(ventes["days"]) if ventes else set())
    # Rentabilité : comptabilité tenue par Rodolph (Supabase), sinon l'ancienne vue sur les objectifs BP
    import rentabilite
    data["renta"] = rentabilite.depuis_supabase(data)
    # Prévisionnel choisi dans Comptabilité › Prévisionnels : il remplace l'objectif de CA de l'année
    data["prev"] = rentabilite.previsionnels()
    data["objFichier"] = {"objCal": json.loads(json.dumps(data["objCal"])), "annual": dict(data["annual"])}
    # Les mois déjà commencés gardent l'objectif du fichier (pour comparer le réalisé à l'objectif d'origine) ;
    # le scénario ne change que les mois à venir et le total annuel.
    from zoneinfo import ZoneInfo
    mois_cours = dt.datetime.now(ZoneInfo("Europe/Paris")).strftime("%Y-%m")
    for y, p in data["prev"].items():
        f = data["objFichier"]["objCal"].get(y) or []
        data["objCal"][y] = [f[i] if f"{y}-{i + 1:02d}" <= mois_cours and i < len(f) and f[i] is not None else v
                             for i, v in enumerate(p["mois"])]
        data["annual"][y] = p["ca"]
    html = TEMPLATE.read_text(encoding="utf-8").replace(
        "/*__DATA__*/null", json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    OUT.write_text(html, encoding="utf-8")
    DATA_JSON.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")  # pour publish_kpis.py

    # Version « Artifact » (claude.ai ajoute lui-même doctype/html/head/body)
    head = re.search(r"<head>(.*?)</head>", html, re.S).group(1)
    body = re.search(r"<body>(.*)</body>", html, re.S).group(1)
    head = re.sub(r'<meta (charset|name="viewport")[^>]*>\s*', "", head)
    OUT_ARTIFACT.write_text(head.strip() + "\n" + body.strip() + "\n", encoding="utf-8")
    print(f"OK → {OUT}  ({len(daily)} jours, dernière saisie {last})")


if __name__ == "__main__":
    main()
