#!/usr/bin/env python3
"""
Rodolph — rapprochement des paiements des écoles et centres (Facturation › Écoles & centres de l'espace équipe).

Rodolph compare les entrées d'argent des relevés CIC déposés dans Comptabilité (table compta_banque) avec les
factures écoles / centres pas encore payées (table factures_groupes, miroir de l'Excel « Suivi facturation »).

  Certain      montant identique au centime + n° de facture ou nom de l'organisme lu dans le libellé du relevé,
               et aucune autre facture ni aucune autre ligne ne peut convenir
               → statut « Payé », date d'encaissement, mode, libellé CIC, fiabilité « Certain »
  À vérifier   tout le reste qui ressemble à un paiement (même montant sans le nom, plusieurs factures payées
               en un seul virement, plusieurs possibilités…) → fiabilité « À vérifier » et la proposition dans
               « Libellé sur le relevé CIC » ; le statut n'est pas touché, la direction décide

Rodolph ne touche jamais une facture déjà payée, annulée, en cours de modification sur le site, ou dont le
pointage bancaire (fiabilité, libellé CIC) a déjà été commencé. Une ligne du relevé n'est utilisée qu'une fois :
elle reçoit une note « Rodolph : facture école/centre n° … » et n'est plus proposée ensuite, même si la direction
refuse la proposition. Les modifications partent dans l'Excel à la synchronisation suivante (comme une saisie du site).

Variables : SUPABASE_URL, SUPABASE_SERVICE_KEY.
Usage : python3 rodolph_groupes.py            (rapproche et enregistre)
        python3 rodolph_groupes.py --essai    (affiche seulement ce qui serait fait, n'écrit rien)
"""
import datetime as dt
import itertools
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

SB_URL, SB_KEY = os.environ.get("SUPABASE_URL", "").rstrip("/"), os.environ.get("SUPABASE_SERVICE_KEY", "")
TAG = "Rodolph : facture école/centre"          # note posée sur la ligne du relevé utilisée
PROPOSE = "Rodolph, à vérifier :"               # début du libellé CIC d'une proposition
AVANT, APRES = 7, 400                           # le paiement arrive entre 7 j avant et 400 j après la facture
# entrées d'argent qui ne sont jamais un paiement d'école ou de centre
PAS_GROUPE = re.compile(r"QWEEKLE|YAVIN|^VRST|VERSEMENT ESP|ESPECES|ANCV|\bPRET\b|EMPRUNT|TVA|REMISE CB|REM CB|^CB ", re.I)
VIREMENT_OU_CHEQUE = re.compile(r"^VIR|VIREMENT|CHQ|CHEQUE|^REM |^FACT", re.I)
# mots trop courants pour reconnaître un organisme
GENERIQUES = set("""ECOLE ECOLES GROUPE GROUPES SCOLAIRE SCOLAIRES PRIMAIRE MATERNELLE ELEMENTAIRE COLLEGE LYCEE INSTITUT
CENTRE CENTRES SOCIAL SOCIALE SOCIAUX SOCIOCULTUREL LOISIR LOISIRS ACCUEIL ACCUEILS ALSH ASSOCIATION ASSO AMICALE
MAIRIE VILLE COMMUNE COMMUNAUTE METROPOLE LILLE EUROPEENNE NORD FRANCE SAINT SAINTE SAINTS TRESOR PUBLIC PUBLIQUE
DIRECTION DEPARTEMENT DEPARTEMENTAL REGION REGIONAL SERVICE SERVICES GESTION COMPTABLE COMPTA FINANCES DRFIP DGFIP
VIREMENT RECU EMIS FACTURE FACTURES REGLEMENT PAIEMENT CHEQUE CHEQUES REMISE SEPA INST INSTANTANE MAISON QUARTIER
CLUB SECTION ENFANCE JEUNESSE PERISCOLAIRE EXTRASCOLAIRE MERCREDI MERCREDIS VACANCES SEJOUR SORTIE PALOMANO
PRIVEE PRIVE ENTREE ENTREES PARC JEUX PAYS AGGLOMERATION ACM NOTRE DAME SACRE COEUR JEAN JEANNE PIERRE PAUL MARIE LOUIS JACQUES""".split())


def plat(s):
    """Majuscules sans accents, ponctuation remplacée par des espaces."""
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    return " " + re.sub(r"[^A-Z0-9]+", " ", s).strip() + " "


def mots(organisme):
    return {w for w in plat(organisme).split() if len(w) >= 4 and not w.isdigit() and w not in GENERIQUES}


def chiffres_colles(lib):
    """Libellé en majuscules où les groupes de chiffres séparés par - : / . ou un espace sont recollés
    (« 20261022-000289 », « 20260804 000211 », « N FACT:20261007000268 » → mêmes chiffres)."""
    return re.sub(r"(?<=\d)[\s\-:/.]+(?=\d)", "", str(lib or "").upper())


def numero_lu(numero, lib_brut):
    """N° de facture écrit dans le libellé du relevé.
    N° long (10 chiffres ou plus, ex. 20261022-000289) : ses chiffres doivent se suivre dans le libellé.
    N° court (4 à 9 caractères, pas une simple année) : il doit y être isolé. Moins de 4 caractères : pas une preuve."""
    d = re.sub(r"\D", "", str(numero or ""))
    if len(d) >= 10:
        return d in chiffres_colles(lib_brut)
    n = plat(numero).replace(" ", "")
    if len(n) < 4 or re.fullmatch(r"(19|20)\d\d", n):
        return False
    lib = plat(lib_brut)
    if n.isdigit():
        return re.search(r"(?<![0-9])0*" + n + r"(?![0-9])", lib) is not None
    return re.search(r"(?<![A-Z0-9])" + re.escape(n) + r"(?![0-9])", lib.replace(" ", "")) is not None


def sans_payeur_public(lib):
    """« VIR SGC VILLENEUVE D ASCQ 1605… » : la ville du service de gestion comptable n'est pas le client
    (elle paie pour plusieurs communes) ; elle est retirée avant de chercher le nom de l'organisme."""
    return re.sub(r"^\s*VIR\s+(SGC|DRFIP|DGFIP|TRESORERIE|TRESOR PUBLIC)\b[^0-9]*", "VIR ", str(lib or ""), flags=re.I)


def preuve(f, b):
    """'numero', 'nom' ou None : ce qui, dans le libellé du relevé, désigne cette facture."""
    if numero_lu(f["numero"], b["libelle"]):
        return "numero"
    lib = plat(sans_payeur_public(b["libelle"]))
    if any(f" {w} " in lib for w in mots(f["organisme"])):
        return "nom"
    return None


def cents(v):
    return round(float(v) * 100)


def jour(s):
    return dt.date.fromisoformat(str(s)[:10])


def dans_fenetre(f, b):
    d = (jour(b["date"]) - jour(f["date_facture"])).days
    return -AVANT <= d <= APRES


def mode(lib):
    u = plat(lib)
    if re.search(r" (CHQ|CHEQUE|CHEQUES) |^ REM ", u):
        return "Chèque"
    if re.search(r"^ VIR| VIREMENT ", u):
        return "Virement"
    return ""


def fr(d):
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}"


def rapprocher(factures, lignes):
    """Décisions de rapprochement, sans rien écrire.
    factures : lignes de factures_groupes ; lignes : lignes de compta_banque.
    Renvoie une liste de dicts {type: 'certain'|'verifier', factures: [...], ligne: {...}, raison: str}."""
    vivantes = [f for f in factures if (f.get("statut") or "") != "Annulée" and f.get("montant_ttc") not in (None, "")
                and float(f["montant_ttc"]) > 0 and f.get("date_facture")]
    ouvertes = [f for f in vivantes if (f.get("statut") or "") in ("", "À relancer") and not f.get("dirty")
                and not (f.get("fiabilite") or "").strip() and not (f.get("libelle_releve") or "").strip()]
    entrees = [b for b in lignes if b.get("compte", "cic") == "cic" and not b.get("ignore") and float(b["montant"]) > 0
               and not PAS_GROUPE.search(b["libelle"])]

    # lignes déjà prises : notées (par Rodolph ou à la main), ou correspondant à une facture déjà pointée payée
    libres = [b for b in entrees if not (b.get("note") or "").strip()]
    for f in vivantes:
        if (f.get("statut") or "") != "Payé" or not f.get("date_encaissement"):
            continue
        c = [b for b in libres if cents(b["montant"]) == cents(f["montant_ttc"])
             and abs((jour(b["date"]) - jour(f["date_encaissement"])).days) <= 5]
        if c:
            libres.remove(min(c, key=lambda b: abs((jour(b["date"]) - jour(f["date_encaissement"])).days)))

    decisions, prises, traitees = [], set(), set()

    # 1. Un virement = une facture, montant identique
    for f in sorted(ouvertes, key=lambda f: f["date_facture"]):
        cand = [b for b in libres if b["cle"] not in prises and cents(b["montant"]) == cents(f["montant_ttc"]) and dans_fenetre(f, b)]
        if not cand:
            continue
        avec_preuve = [b for b in cand if preuve(f, b)]
        avec_numero = [b for b in avec_preuve if preuve(f, b) == "numero"]
        if len(avec_numero) == 1:
            avec_preuve = avec_numero       # le n° de facture l'emporte sur le simple nom de l'organisme
        if len(avec_preuve) == 1:
            b = avec_preuve[0]
            rang = 2 if preuve(f, b) == "numero" else 1
            # une autre facture (même payée sans date) du même montant que ce libellé désigne aussi bien : doute
            rivales = [g for g in vivantes if g is not f and cents(g["montant_ttc"]) == cents(b["montant"]) and dans_fenetre(g, b)
                       and ((2 if preuve(g, b) == "numero" else 1 if preuve(g, b) else 0) >= rang
                            or (rang == 1 and g in ouvertes))]      # nom seul : aucune autre facture ouverte du même montant
            if not rivales:
                decisions.append({"type": "certain", "factures": [f], "ligne": b,
                                  "raison": "n° de facture lu sur le relevé" if rang == 2 else "nom de l'organisme lu sur le relevé"})
            else:
                decisions.append({"type": "verifier", "factures": [f], "ligne": b,
                                  "raison": "une autre facture a le même montant (n° " + ", ".join(g["numero"] for g in rivales[:3]) + ")"})
            prises.add(b["cle"])
            traitees.add(f["numero"])
            continue
        if len(avec_preuve) > 1:
            # plusieurs paiements possibles du même organisme : on propose le plus ancien, la direction vérifie
            b = min(avec_preuve, key=lambda b: (b["date"], b["cle"]))
            decisions.append({"type": "verifier", "factures": [f], "ligne": b,
                              "raison": f"{len(avec_preuve)} paiements possibles du même organisme, le plus ancien est proposé"})
            prises.add(b["cle"])
            traitees.add(f["numero"])
            continue
        # aucun nom : seulement si une seule ligne et une seule facture peuvent aller ensemble
        if len(cand) == 1 and VIREMENT_OU_CHEQUE.search(cand[0]["libelle"]):
            b = cand[0]
            autres = [g for g in ouvertes if g is not f and cents(g["montant_ttc"]) == cents(b["montant"]) and dans_fenetre(g, b)]
            if not autres:
                decisions.append({"type": "verifier", "factures": [f], "ligne": b,
                                  "raison": "même montant, mais le nom de l'organisme n'apparaît pas sur le relevé"})
                prises.add(b["cle"])
                traitees.add(f["numero"])
    # le même virement ne sert qu'une fois
    vus = {}
    for d in decisions:
        vus.setdefault(d["ligne"]["cle"], []).append(d)
    for cle, ds in vus.items():
        if len(ds) > 1:
            for d in ds:
                d["type"], d["raison"] = "annule", "plusieurs factures pour le même paiement"

    # 2. Un virement pour plusieurs factures du même organisme (2 ou 3), nom lu sur le relevé : toujours à vérifier
    restantes = [f for f in ouvertes if f["numero"] not in traitees]
    for b in libres:
        if b["cle"] in prises:
            continue
        nommees = [f for f in restantes if f["numero"] not in traitees and preuve(f, b) and dans_fenetre(f, b)]
        trouve = []
        for n in (2, 3):
            for combo in itertools.combinations(nommees, n):
                if sum(cents(f["montant_ttc"]) for f in combo) == cents(b["montant"]):
                    trouve.append(combo)
            if trouve:
                break
        if len(trouve) == 1:
            decisions.append({"type": "verifier", "factures": list(trouve[0]), "ligne": b,
                              "raison": f"un seul paiement pour {len(trouve[0])} factures (n° "
                                        + ", ".join(f["numero"] for f in trouve[0]) + ")"})
            prises.add(b["cle"])
            traitees.update(f["numero"] for f in trouve[0])
    return [d for d in decisions if d["type"] != "annule"]


# ───────────── Lecture / écriture Supabase ─────────────
def sb(path, body=None, method="GET", prefer="return=minimal", headers=None):
    h = {"apikey": SB_KEY, "Authorization": f"Bearer {SB_KEY}", "Content-Type": "application/json", "Prefer": prefer}
    h.update(headers or {})
    req = urllib.request.Request(f"{SB_URL}/rest/v1/{path}", method=method, headers=h,
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def sb_all(path):
    out, i = [], 0
    while True:
        part = sb(path, prefer="", headers={"Range-Unit": "items", "Range": f"{i}-{i + 999}"})
        out += part
        if len(part) < 1000:
            return out
        i += 1000


def q(v):
    return urllib.parse.quote(str(v), safe="")


def enregistrer(d, now):
    """Écrit une décision. Renvoie False si la facture a changé entre-temps (rien n'est alors écrit)."""
    b = d["ligne"]
    if d["type"] == "certain":
        f = d["factures"][0]
        maj = {"statut": "Payé", "date_encaissement": b["date"][:10], "mode": mode(b["libelle"]),
               "libelle_releve": b["libelle"][:200], "fiabilite": "Certain"}
    else:
        maj = {"fiabilite": "À vérifier", "libelle_releve": f"{PROPOSE} {b['libelle'][:120]} du {fr(b['date'])} "
                                                            f"({d['raison']})"[:300]}
    faites = []
    for f in d["factures"]:
        ok = sb(f"factures_groupes?numero=eq.{q(f['numero'])}&dirty=is.false&updated_at=eq.{q(f['updated_at'])}", {**maj, "dirty": True, "updated_at": now}, "PATCH", "return=representation")
        if ok:
            faites.append(f["numero"])
    if not faites:
        return False
    sb(f"compta_banque?cle=eq.{q(b['cle'])}", {"note": f"{TAG} n° {', '.join(faites)}"
                                                       + (" (payée)" if d["type"] == "certain" else " (à vérifier)")}, "PATCH")
    return True


def main():
    essai = "--essai" in sys.argv
    if not SB_URL or not SB_KEY:
        print("Rodolph (écoles et centres) : secrets Supabase absents, ignoré")
        return
    try:
        factures = sb_all("factures_groupes?select=*")
        lignes = sb_all("compta_banque?select=cle,compte,date,libelle,montant,ignore,note&montant=gt.0&order=date")
    except urllib.error.HTTPError as e:
        print(f"Rodolph (écoles et centres) : lecture impossible ({e.code}), ignoré")
        return
    decisions = rapprocher(factures, lignes)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    n_ok = n_ver = 0
    for d in decisions:
        txt = (f"{'PAYÉ' if d['type'] == 'certain' else 'À VÉRIFIER'} · n° {', '.join(f['numero'] for f in d['factures'])}"
               f" · ligne du {fr(d['ligne']['date'])} · {d['raison']}")
        if essai:
            print("Essai :", txt)
            continue
        if enregistrer(d, now):
            print("Rodolph :", txt)
            n_ok += d["type"] == "certain"
            n_ver += d["type"] != "certain"
    if essai:
        print(f"Essai : {len(decisions)} décision(s), rien n'a été écrit")
        return
    # à vérifier en attente (anciennes et nouvelles), pour le bandeau de la page Facturation
    attente = [f for f in sb_all("factures_groupes?select=numero,fiabilite,libelle_releve,statut")
               if (f.get("libelle_releve") or "").startswith(PROPOSE) and f.get("fiabilite") == "À vérifier" and f.get("statut") != "Payé"]
    msg = (f"Rodolph : {n_ok} paiement(s) rapproché(s) automatiquement" if n_ok else "Rodolph : aucun nouveau paiement certain") \
        + (f", {len(attente)} facture(s) à vérifier (fiabilité « À vérifier »)" if attente else "")
    print(msg)
    try:
        cur = sb("sync_state?select=ok,message&key=eq.facturation", prefer="")
        if cur:
            base = cur[0]["message"].split(" · Rodolph :")[0]
            sb("sync_state?key=eq.facturation", {"message": f"{base} · {msg}"[:1500]}, "PATCH")
    except urllib.error.HTTPError:
        pass


if __name__ == "__main__":
    main()
