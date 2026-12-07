#!/usr/bin/env python3
"""
Relances des factures impayées des écoles et centres de loisirs, par e-mail (Microsoft Graph).
Boîte d'envoi : celle du compte connecté (lille@palomano.com, choix de la direction le 05/12). Pour une
autre boîte : relances_reglages.expediteur. Le compte
Microsoft connecté au dashboard doit avoir le droit « Envoyer en tant que » sur cette boîte, et
l'application le droit Mail.Send.Shared. Vide : boîte du compte connecté.

  · Relance manuelle : le bouton « Relancer » de l'espace équipe (Facturation › Écoles & centres)
    ajoute une ligne « a_envoyer » dans relances_groupes ; elle part au passage suivant du robot.
  · Relance automatique (seulement si la direction l'a activée dans le site, relances_reglages.auto) :
    une facture non payée est relancée à J+15 après sa date, puis tous les 15 jours, tant qu'elle
    n'est pas « Payé » ou « Annulée ». Du lundi au vendredi, de 9 h à 18 h (heure de Paris).
    Pas de relance automatique si le paiement est « À vérifier » ou si un encaissement est noté.
    Pas non plus quand l'organisme a répondu à une relance (reponses_relances.py) : pendant 30 jours après
    sa réponse, ou jusqu'à 7 jours après la date de paiement qu'il a annoncée. Une réponse « autre »
    (absence, accusé de réception) ne suspend rien.
  · Signature : relances_reglages.signature_html (dans Supabase, jamais dans ce dépôt public).
  · Un seul e-mail par organisme : toutes ses factures à relancer y sont listées.
  · Après l'envoi : 1re relance (ou, à défaut, 2e relance = dernière relance) notée sur la facture,
    recopiée dans l'Excel de suivi à la synchronisation suivante.

--essai : calcule ce qui partirait, n'envoie rien, n'écrit rien, n'affiche que des nombres.
Variables : SUPABASE_URL, SUPABASE_SERVICE_KEY, connexion Microsoft (voir fetch_sharepoint.py).
"""
import datetime as dt
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

import fetch_sharepoint as ms
import sync_facturation as sf

PARIS = ZoneInfo("Europe/Paris")
ESSAI = "--essai" in sys.argv
MAX_AUTO_PAR_PASSAGE = 15            # garde-fou : jamais plus de 15 e-mails automatiques d'un coup
FINIES = {"Payé", "Annulée"}


def sb(path, body=None, method="GET", prefer="return=minimal"):
    return sf.sb(path, body, method, prefer)


def eur(v):
    return f"{float(v):,.2f} €".replace(",", " ").replace(".", ",") if v is not None else ""


def fdate(iso):
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso else ""


def message(organisme, factures, signature=""):
    """Objet et corps (HTML) de la relance. Aucune donnée n'est écrite ici : tout vient de Supabase."""
    plus = len(factures) > 1
    objet = (f"Palomano Lille – relance facture{'s' * plus} " + ", ".join(f"n° {f['numero']}" for f in factures))[:200]
    lignes = "".join(f"<li>Facture n° <b>{html.escape(f['numero'])}</b> du {fdate(f['date_facture'])}"
                     f"{' – ' + eur(f['montant_ttc']) + ' TTC' if f.get('montant_ttc') is not None else ''}</li>" for f in factures)
    corps = (
        "<div style='font-family:Arial,sans-serif;font-size:14px;color:#222;line-height:1.5'>"
        "<p>Bonjour,</p>"
        f"<p>Sauf erreur de notre part, {'les factures suivantes restent' if plus else 'la facture suivante reste'} "
        "à régler à ce jour, pour la venue de votre groupe au Palomano Lille :</p>"
        f"<ul>{lignes}</ul>"
        f"<p>Pourriez-vous nous indiquer où en est {'leur' if plus else 'son'} règlement ? Pour que nous retrouvions "
        "facilement votre paiement, merci d'indiquer le numéro de facture dans le libellé du virement.</p>"
        "<p>Si le règlement est déjà parti, merci de ne pas tenir compte de ce message. Nous pouvons aussi vous "
        f"renvoyer {'les factures' if plus else 'la facture'} si besoin : il suffit de répondre à cet e-mail.</p>"
        "<p>Bien cordialement,</p>"
        + (f"<br>{signature}" if signature else "<p>L'équipe Palomano Lille</p>") + "</div>")
    return objet, corps


def jeton(partagee=False):
    ms.SCOPE = "https://graph.microsoft.com/Mail.Send" + (" https://graph.microsoft.com/Mail.Send.Shared" if partagee else "") + " offline_access"
    err = None
    for rt in (ms.load_cached(), __import__("os").environ.get("MS_REFRESH_TOKEN")):
        if not rt:
            continue
        t, err = ms.redeem(rt)
        if t:
            if t.get("refresh_token"):
                ms.save_cached(t["refresh_token"])
            return t["access_token"], None
    return None, f"connexion Microsoft impossible ({err})"


def envoyer(tok, a, objet, corps, copie="", expediteur=""):
    # Images de la signature (data:…) envoyées en pièces jointes intégrées (cid:), que les
    # messageries affichent, contrairement aux images data: dans le texte.
    pj = []

    def cid(m):
        n = f"sig{len(pj) + 1}"
        pj.append({"@odata.type": "#microsoft.graph.fileAttachment", "name": f"{n}.{m.group(1)}",
                   "contentType": f"image/{m.group(1)}", "contentBytes": m.group(2), "isInline": True, "contentId": n})
        return f"cid:{n}"
    corps = re.sub(r"data:image/([a-z]+);base64,([A-Za-z0-9+/=]+)", cid, corps)
    body = {"message": {"subject": objet, "body": {"contentType": "HTML", "content": corps},
                        "toRecipients": [{"emailAddress": {"address": x.strip()}} for x in a.replace(";", ",").split(",") if x.strip()]},
            "saveToSentItems": True}
    if pj:
        body["message"]["attachments"] = pj
    if copie:
        body["message"]["bccRecipients"] = [{"emailAddress": {"address": copie}}]
    qui = f"users/{urllib.parse.quote(expediteur)}" if expediteur else "me"
    req = urllib.request.Request(f"https://graph.microsoft.com/v1.0/{qui}/sendMail", data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=60).read()
        return None
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}"


def main():
    if not sf.SB_URL or not sf.SB_KEY:
        return print("Relances écoles/centres : secrets Supabase absents, ignoré")
    try:
        reg = (sb("relances_reglages?id=eq.1&select=*", prefer="") or [{}])[0]
    except urllib.error.HTTPError:
        return print("Relances écoles/centres : tables absentes (schema_v48.sql pas encore exécuté), ignoré")
    now = dt.datetime.now(PARIS)
    today = now.date()
    factures = {f["numero"]: f for f in sb("factures_groupes?select=numero,organisme,date_facture,montant_ttc,statut,"
                                           "date_encaissement,fiabilite,relance1,relance2", prefer="") or []}
    contacts = {c["organisme"]: c for c in sb("contacts_groupes?select=organisme,email", prefer="") or []}
    journal = sb("relances_groupes?select=id,numero,type,statut,demande_le,envoye_le&order=demande_le.desc", prefer="") or []

    # Réponses des organismes : relances automatiques suspendues (table absente avant schema_v50 : rien de suspendu)
    try:
        reponses = sb("reponses_relances?select=numero,etat,recu_le,date_prevue&etat=neq.autre", prefer="") or []
    except urllib.error.HTTPError:
        reponses = []
    suspendue = {}
    for r in reponses:
        fin = (dt.date.fromisoformat(r["recu_le"][:10]) + dt.timedelta(days=30)).isoformat()
        if r["etat"] == "paiement_prevu" and r.get("date_prevue"):
            fin = max(fin, (dt.date.fromisoformat(r["date_prevue"]) + dt.timedelta(days=7)).isoformat())
        suspendue[r["numero"]] = max(suspendue.get(r["numero"], ""), fin)

    # Relances manuelles demandées depuis le site
    a_faire = [j for j in journal if j["statut"] == "a_envoyer"]

    # Relances automatiques
    n_auto = 0
    heures_ouvrees = now.weekday() < 5 and 9 <= now.hour < 18
    if reg.get("auto") and (heures_ouvrees or ESSAI):
        premier, pas = int(reg.get("premier_delai") or 15), int(reg.get("intervalle") or 15)
        derniere = {}
        for j in journal:
            if j["statut"] in ("envoyee", "a_envoyer", "erreur"):   # une erreur attend aussi 15 jours
                d = (j.get("envoye_le") or j["demande_le"])[:10]
                derniere[j["numero"]] = max(derniere.get(j["numero"], ""), d)
        for f in factures.values():
            dl = [d for d in (derniere.get(f["numero"]), f.get("relance1"), f.get("relance2")) if d]
            if (f.get("statut") in FINIES or f.get("date_encaissement") or not f.get("date_facture")
                    or (f.get("fiabilite") or "") == "À vérifier"
                    or suspendue.get(f["numero"], "") >= today.isoformat()):
                continue
            age = (today - dt.date.fromisoformat(f["date_facture"])).days
            if age < premier or (dl and (today - dt.date.fromisoformat(max(dl))).days < pas):
                continue
            if n_auto >= MAX_AUTO_PAR_PASSAGE:
                break
            n_auto += 1
            a_faire.append({"id": None, "numero": f["numero"], "type": "auto"})

    # Regroupement par organisme
    lots = {}
    for j in a_faire:
        f = factures.get(j["numero"])
        if not f:
            continue
        lots.setdefault(f["organisme"], []).append((j, f))
    if ESSAI:
        sans_mail = sum(1 for o in lots if not (contacts.get(o) or {}).get("email"))
        return print(f"ESSAI (rien envoyé) : {len(a_faire)} relance(s) dont {n_auto} automatique(s), "
                     f"{len(lots)} e-mail(s), {sans_mail} organisme(s) sans e-mail · automatique "
                     f"{'activé' if reg.get('auto') else 'désactivé'}")
    if not lots:
        return print(f"Relances écoles/centres : rien à envoyer (automatique {'activé' if reg.get('auto') else 'désactivé'})")

    expediteur = (reg.get("expediteur") or "").strip()
    tok, err = jeton(bool(expediteur))
    envoyes, erreurs = 0, 0
    for o, items in lots.items():
        dest = (contacts.get(o) or {}).get("email") or ""
        fs = {f["numero"]: f for _, f in items}
        fs = [fs[n] for n in sorted(fs, key=lambda n: fs[n]["date_facture"] or "")]
        # une facture déjà payée entre la demande et l'envoi n'est plus relancée
        fs_imp = [f for f in fs if f.get("statut") not in FINIES]
        res = None
        if not fs_imp:
            res = "déjà payée ou annulée : rien envoyé"
        elif not dest:
            res = "pas d'adresse e-mail pour cet organisme"
        elif not tok:
            res = err
        else:
            objet, corps = message(o, fs_imp, reg.get("signature_html") or "")
            res = envoyer(tok, dest, objet, corps, (reg.get("copie") or "").strip(), expediteur)
        ok = res is None
        stamp = dt.datetime.now(dt.timezone.utc).isoformat()
        for j, f in items:
            row = {"statut": "envoyee" if ok else ("annulee" if not fs_imp else "erreur"), "destinataire": dest,
                   "message": "envoyée" if ok else res, "envoye_le": stamp if ok else None}
            if j.get("id"):
                sb(f"relances_groupes?id=eq.{j['id']}", row, "PATCH")
            else:
                sb("relances_groupes", [dict(row, numero=f["numero"], type="auto", demande_par=None)], "POST")
        if ok:
            envoyes += 1
            for f in fs_imp:
                champ = "relance1" if not f.get("relance1") else "relance2"
                sb(f"factures_groupes?numero=eq.{urllib.parse.quote(f['numero'])}",
                   {champ: today.isoformat(), "dirty": True}, "PATCH")
        else:
            erreurs += 1
    msg = f"{envoyes} e-mail(s) de relance envoyé(s), {erreurs} non envoyé(s)"
    sb("sync_state?on_conflict=key", [{"key": "relances_groupes", "ok": not erreurs, "message": msg,
                                       "synced_at": dt.datetime.now(dt.timezone.utc).isoformat()}],
       "POST", "resolution=merge-duplicates,return=minimal")
    print("Relances écoles/centres : " + msg)


if __name__ == "__main__":
    main()
