#!/usr/bin/env python3
"""Corrections ponctuelles de la compta en ligne (audit du 01/12/2026, accord d'Antonin). TEMPORAIRE : à retirer après usage.
Règles génériques, aucun montant dans ce fichier ; le journal n'affiche que des numéros d'écriture, comptes et mois.
  python correctifs_compta.py            → simulation (lecture seule)
  python correctifs_compta.py --apply    → sauvegarde complète dans Supabase Storage, puis corrections
1. Charge créée depuis un relevé CIC alors que le grand livre a déjà la charge du même fournisseur le même mois
   (total à 15 % près) : la ligne bancaire est rattachée à l'écriture du grand livre, la charge en double supprimée.
   Même chose avec la facture du mois précédent au centime près, si le mois a déjà sa propre charge au grand livre.
2. Urssaf : un mois qui a à la fois l'avis du grand livre et le prélèvement CIC garde le prélèvement.
3. Lignes du franchiseur saisies d'avance au grand livre pour le mois dernier et les suivants : statut provisoire.
4. Loyer : une ligne de loyer trimestrielle est répartie sur les trois mois ; un trimestre sans loyer reçoit
   le loyer et les charges du premier mois du trimestre suivant.
5. Provisions d'octobre à décembre recalculées."""
import datetime as dt, json, statistics, sys, urllib.parse
import rodolph as R
af = R.af
APPLY = "--apply" in sys.argv
E = R.ecritures("2026-01-01")
BQ = af.sb_all("compta_banque?select=cle,date,ecriture_id&date=gte.2026-01-01")
PROV = lambda e: (e.get("commentaire") or "").startswith(R.PROV_TAG)
ttc = lambda e: float(e["ht"]) + float(e["tva"] or 0)
m7 = lambda e: e["date"][:7]
n = {"doublons": 0, "urssaf": 0, "franchiseur": 0, "loyer_reparti": 0, "loyer_ajoute": 0}
actions = []

if APPLY:
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    data = json.dumps({"compta_ecritures": af.sb_all("compta_ecritures?select=*"), "compta_banque": af.sb_all("compta_banque?select=*")},
                      ensure_ascii=False, default=str).encode()
    import urllib.request
    req = urllib.request.Request(f"{R.SB_URL}/storage/v1/object/factures/rodolph/sauvegardes/compta_avant_correctifs_{stamp}.json",
                                 data=data, method="POST", headers={"apikey": R.SB_KEY, "Authorization": f"Bearer {R.SB_KEY}",
                                                                    "Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=120).read()
    print(f"Sauvegarde : factures/rodolph/sauvegardes/compta_avant_correctifs_{stamp}.json")

# 1. doublons relevé + grand livre
groupes = {}
for e in E:
    c = str(e["compte"])
    if PROV(e) or e["sens"] != "D" or not c.startswith("6") or c.startswith(("64", "66", "67", "68", "69")):
        continue
    groupes.setdefault((c, R.nom1(e["fournisseur"]), m7(e)), []).append(e)
for (c, nom, mois), v in sorted(groupes.items()):
    bq = [e for e in v if e["source"] == "banque"]
    gl = [e for e in v if e["source"] == "grand_livre"]
    if not bq or not gl or len(nom) < 3:
        continue
    cible = None
    if abs(sum(map(ttc, bq)) - sum(map(ttc, gl))) <= .15 * max(sum(map(ttc, gl)), 1) or \
       abs(sum(float(e["ht"]) for e in bq) - sum(float(e["ht"]) for e in gl)) <= .15 * max(sum(float(e["ht"]) for e in gl), 1):
        cible, quoi = gl[0], "même mois"
    else:
        prec = [e for e in groupes.get((c, nom, R.mois_moins(mois, 1)), []) if e["source"] == "grand_livre"]
        for b in bq:
            p = [e for e in prec if abs(float(e["ht"]) - float(b["ht"])) <= .02]
            if p and len(bq) == 1:
                cible, quoi = p[0], "facture du mois précédent"
    if not cible:
        print(f"  à vérifier (non touché) : compte {c}, {nom}, {mois}")
        continue
    for b in bq:
        n["doublons"] += 1
        print(f"  doublon {c} {nom} {mois} : charge bancaire #{b['id']} supprimée, paiement rattaché à #{cible['id']} ({quoi})")
        actions.append(("relier", b["id"], cible["id"]))

# 2. Urssaf
for mois in sorted({m7(e) for e in E if str(e["compte"]) == "645100"}):
    v = [e for e in E if str(e["compte"]) == "645100" and m7(e) == mois and not PROV(e) and R.nom1(e["fournisseur"]) == "urssaf"]
    if any(e["source"] == "banque" for e in v) and any(e["source"] == "grand_livre" for e in v):
        for e in v:
            if e["source"] == "grand_livre":
                n["urssaf"] += 1
                print(f"  Urssaf {mois} : avis du grand livre #{e['id']} supprimé (le prélèvement CIC reste)")
                actions.append(("supprimer", e["id"]))

# 3. franchiseur saisi d'avance
debut = R.mois_moins(R.today().isoformat()[:7], 1)
for e in E:
    if str(e["compte"]) in R.FRANCHISEUR and e["source"] == "grand_livre" and m7(e) >= debut and e.get("statut") != "provisoire" and not e.get("piece_id"):
        n["franchiseur"] += 1
        print(f"  franchiseur {m7(e)} compte {e['compte']} : #{e['id']} passé en provisoire")
        actions.append(("patch", e["id"], {"statut": "provisoire"}))

for e in E:
    if m7(e) >= debut and "cor" in (e["libelle"] or "").lower() and not PROV(e):
        print(f"  diag décors : #{e['id']} {m7(e)} compte {e['compte']} source {e['source']} statut {e.get('statut')} pièce {bool(e.get('piece_id'))}")

# 4. loyer
loy = [e for e in E if R.nom1(e["fournisseur"]) == "nhood" and str(e["compte"]).startswith("613") and not PROV(e) and e["sens"] == "D"]
if loy:
    compte = statistics.mode(str(e["compte"]) for e in loy)
    principaux = [e for e in loy if str(e["compte"]) == compte]
    med = statistics.median(float(e["ht"]) for e in principaux)
    trim = lambda mois: (int(mois[5:7]) - 1) // 3
    mois_du_trim = lambda q: [f"2026-{3 * q + i:02d}" for i in (1, 2, 3)]
    for e in principaux:
        if float(e["ht"]) > 2.5 * med:
            ms = mois_du_trim(trim(m7(e)))
            ht, tva = round(float(e["ht"]) / 3, 2), round(float(e["tva"] or 0) / 3, 2)
            parts = [(ms[0], ht, tva), (ms[1], ht, tva), (ms[2], round(float(e["ht"]) - 2 * ht, 2), round(float(e["tva"] or 0) - 2 * tva, 2))]
            n["loyer_reparti"] += 1
            print(f"  loyer : #{e['id']} ({m7(e)}) réparti sur {', '.join(ms)}")
            actions.append(("repartir", e, parts))
    cur_q = trim(R.today().isoformat()[:7])
    for q in range(0, cur_q):
        if any(trim(m7(e)) == q for e in principaux):
            continue
        suivant = mois_du_trim(q + 1)[0]
        modele = [e for e in E if R.nom1(e["fournisseur"]) == "nhood" and m7(e) == suivant and str(e["compte"]).startswith("61") and not PROV(e)]
        if not modele:
            print(f"  loyer : trimestre {q + 1} vide, pas de modèle en {suivant} (non touché)")
            continue
        rows = []
        for mois in mois_du_trim(q):
            for x in modele:
                rows.append({k: x[k] for k in ("compte", "fournisseur", "libelle", "taux", "sens", "ht", "tva")}
                            | {"date": R.fin_mois(mois), "statut": "ok", "source": "manuel",
                               "commentaire": f"Loyer du trimestre {q + 1} absent, recopié sur {suivant} (audit du 01/12/2026)"})
        n["loyer_ajoute"] += len(rows)
        print(f"  loyer : trimestre {q + 1} vide, {len(rows)} ligne(s) ajoutée(s) sur le modèle de {suivant}")
        actions.append(("inserer", rows))

print("Résumé :", n)
if not APPLY:
    print("SIMULATION : rien n'a été écrit.")
    sys.exit(0)

lien = {}
for b in BQ:
    if b.get("ecriture_id"):
        lien.setdefault(b["ecriture_id"], []).append(b["cle"])
for a in actions:
    if a[0] == "relier":
        for cle in lien.get(a[1], []):
            af.sb(f"compta_banque?cle=eq.{urllib.parse.quote(cle, safe='')}", {"ecriture_id": a[2], "note": "Audit 01/12/2026 : rattachée au grand livre"}, "PATCH")
        R.delete_ids([a[1]])
    elif a[0] == "supprimer":
        for cle in lien.get(a[1], []):
            af.sb(f"compta_banque?cle=eq.{urllib.parse.quote(cle, safe='')}", {"note": "Audit 01/12/2026 : avis du grand livre en double supprimé"}, "PATCH")
        R.delete_ids([a[1]])
    elif a[0] == "patch":
        af.sb(f"compta_ecritures?id=eq.{a[1]}", a[2], "PATCH")
    elif a[0] == "repartir":
        e, parts = a[1], a[2]
        af.sb(f"compta_ecritures?id=eq.{e['id']}", {"date": R.fin_mois(parts[0][0]), "ht": parts[0][1], "tva": parts[0][2],
              "commentaire": "Loyer trimestriel réparti par mois (audit du 01/12/2026)"}, "PATCH")
        R.insert([{k: e[k] for k in ("compte", "fournisseur", "libelle", "taux", "sens", "statut", "source")}
                  | {"date": R.fin_mois(m), "ht": h, "tva": t, "commentaire": "Loyer trimestriel réparti par mois (audit du 01/12/2026)"}
                  for m, h, t in parts[1:]])
    elif a[0] == "inserer":
        R.insert(a[1])
R.provisions(["2026-10", "2026-11", "2026-12"])
print("APPLIQUÉ.")
