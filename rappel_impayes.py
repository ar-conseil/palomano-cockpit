#!/usr/bin/env python3
"""
Rappel hebdomadaire des factures fournisseurs non payées — chaque lundi, envoie à la direction (lille@palomano.com)
la liste des factures reçues depuis le 1er juillet 2026 qui n'ont pas encore de paiement :
  · factures déposées par l'équipe (espace équipe › Facturation) encore « à payer » ;
  · charges de la comptabilité qu'aucune ligne du relevé CIC ne règle encore.
Une charge « provisoire » (facture attendue, pas encore reçue) n'est pas listée : le rappel mensuel des factures
manquantes s'en occupe. Les salaires, cotisations, impôts, frais bancaires et intérêts ne sont pas listés.
Attention : une facture réglée autrement qu'au CIC, ou gelée par la sauvegarde, apparaît aussi ; c'est un rappel, pas un relevé
de dettes.
L'e-mail part une seule fois par semaine (le lundi) ; le résumé reste visible dans le dashboard (état « impayes_fournisseurs »).
Variables : SUPABASE_URL, SUPABASE_SERVICE_KEY, connexion Microsoft (voir agent_factures.py).
Usage : python3 rappel_impayes.py [--envoyer]   (--envoyer : envoie tout de suite, même hors lundi ou déjà fait)
"""
import datetime as dt
import html
import sys
import urllib.error

import agent_factures as af
from rappel_factures import envoyer, eur

DEPUIS = "2026-07-01"
SANS_FACTURE = ("63", "641", "644", "645", "6278", "66", "68")   # impôts, paie, charges sociales, banque, intérêts, amortissements


def liste():
    ff = af.sb_all(f"factures_fournisseurs?select=id,fournisseur,numero,date_facture,montant_ttc,statut&statut=eq.a_payer"
                   f"&date_facture=gte.{DEPUIS}")
    ecr = af.sb_all(f"compta_ecritures?select=id,date,compte,fournisseur,libelle,ht,tva,sens,statut,facture_id&date=gte.{DEPUIS}&sens=eq.D")
    regles = {b["ecriture_id"] for b in af.sb_all("compta_banque?select=ecriture_id&ecriture_id=not.is.null")}
    deja_ff = {f["id"] for f in ff}
    ch = [e for e in ecr if e["id"] not in regles and e.get("statut") != "provisoire" and e.get("facture_id") not in deja_ff
          and not str(e["compte"]).startswith(SANS_FACTURE) and not str(e["compte"]).startswith("7")]
    lignes = [{"f": f["fournisseur"], "d": f["date_facture"], "l": ("n° " + f["numero"].strip()) if f.get("numero") else "facture déposée par l'équipe",
               "m": float(f["montant_ttc"] or 0)} for f in ff]
    lignes += [{"f": e["fournisseur"], "d": e["date"], "l": e["libelle"] or "", "m": float(e["ht"]) + float(e["tva"] or 0)} for e in ch]
    return [x for x in lignes if x["m"] >= 1]


def message(lignes):
    par = {}
    for x in lignes:
        par.setdefault(x["f"] or "Sans fournisseur", []).append(x)
    groupes = sorted(par.items(), key=lambda kv: -sum(x["m"] for x in kv[1]))
    tot, n = sum(x["m"] for x in lignes), len(lignes)
    blocs = "".join(
        f"<h3 style='margin:16px 0 4px'>{html.escape(f)} — {eur(sum(x['m'] for x in xs))} ({len(xs)})</h3><ul style='margin:0'>" + "".join(
            f"<li style='margin:2px 0'>{x['d'][8:10]}/{x['d'][5:7]}/{x['d'][:4]} · {html.escape(x['l'][:90])} · {eur(x['m'])} TTC</li>"
            for x in sorted(xs, key=lambda x: x["d"])) + "</ul>" for f, xs in groupes)
    corps = (f"<div style='font-family:Arial,sans-serif;font-size:14px;color:#222;line-height:1.5'>"
             f"<p>Bonjour Antonin,</p><p>Voici les factures fournisseurs reçues depuis le 1er juillet 2026 qui n'ont pas encore de paiement : "
             f"<b>{n} facture{'s' * (n > 1)}</b>, <b>{eur(tot)} TTC</b>, classées par fournisseur.</p>" + blocs +
             "<p style='margin-top:18px'>Une facture déjà réglée autrement qu'au CIC (espèces, autre compte, compensation) ou gelée par la sauvegarde "
             "apparaît aussi : signalez-la dans Comptabilité › Rapprochement bancaire ou dans l'espace équipe › Facturation (« Payée le… »).</p>"
             "<p style='color:#777;font-size:12px'>Rodolph, agent financier de Palomano Lille · message automatique, chaque lundi. "
             "Les salaires, cotisations, impôts et frais bancaires ne sont pas listés.</p></div>")
    return f"Palomano — {n} facture{'s' * (n > 1)} fournisseur{'s' * (n > 1)} à payer ({eur(tot)})", corps, n, tot


def main():
    if not af.SB_URL or not af.SB_KEY:
        return print("Rappel impayés : secrets Supabase absents, ignoré")
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=1))).date()
    semaine = "%d-S%02d" % today.isocalendar()[:2]
    try:
        lignes = liste()
    except urllib.error.HTTPError as e:
        return print(f"Rappel impayés : comptabilité illisible ({e.code}), ignoré")
    sujet, corps, n, tot = message(lignes)
    deja = (af.sb("sync_state?key=eq.impayes_envoi&select=message", prefer="") or [{}])[0].get("message", "")
    statut = ""
    if n and ((today.weekday() == 0 and deja != semaine) or "--envoyer" in sys.argv):
        statut = envoyer(sujet, corps)
        if statut.startswith("e-mail envoyé"):
            af.sb("sync_state?on_conflict=key", [{"key": "impayes_envoi", "ok": True, "message": semaine,
                                                   "synced_at": dt.datetime.now(dt.timezone.utc).isoformat()}],
                  "POST", "resolution=merge-duplicates,return=minimal")
    resume = f"{n} facture(s) fournisseur(s) sans paiement depuis le 01/07/2026, {eur(tot)} TTC" + (f" · {statut}" if statut else "")
    af.sb("sync_state?on_conflict=key", [{"key": "impayes_fournisseurs", "ok": not statut.startswith("e-mail non"), "message": resume[:1500],
                                           "synced_at": dt.datetime.now(dt.timezone.utc).isoformat()}], "POST", "resolution=merge-duplicates,return=minimal")
    print("Rappel impayés :", resume)


if __name__ == "__main__":
    main()
