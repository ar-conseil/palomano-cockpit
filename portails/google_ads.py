"""Factures Google Ads (compte publicitaire Palomano Lille).

NON LANCÉ PAR DÉFAUT (absent de SITES) : Google refuse la connexion depuis un Chrome piloté et ne reconnaît pas une
session ouverte à la main dans Chrome normal (trousseau différent). La facture mensuelle est téléchargée à la main par
la direction. Parcours gardé ici pour un essai manuel : collecte_portails.py --site google_ads.

Parcours relevé sur le site lors du premier essai :
  · ads.google.com/aw/billing/documents ouvre « Facturation > Documents » du compte ; si la session est fermée, Google
    passe par accounts.google.com (champ #identifierId puis « Suivant », puis mot de passe). Google refuse souvent la
    connexion depuis un Chrome piloté (page « signin/rejected ») et peut demander une clé d'accès ou un code sur le
    téléphone : dans ces cas Rodolph s'arrête et la direction se reconnecte dans son Chrome ;
  · la liste des factures est dans un cadre payments.google.com (« documentcenter ») : lignes
    tr.b3-widget-table-data-row[role=row], cellules [role=gridcell] = date d'émission « 30 novembre 2026 »,
    type « Facturation », n° de document, montant, lien « Téléchargement » (a.b3-button-link) ;
  · une facture par mois, émise le dernier jour du mois et disponible vers le 5e jour ouvré du mois suivant.
"""
import datetime as dt
import re
import sys
from pathlib import Path

Bloque = getattr(sys.modules.get("__main__"), "Bloque", None)
if Bloque is None:
    from collecte_portails import Bloque

NOM = "Google Ads"
FICHE = "Google Ads"

URL = "https://ads.google.com/aw/billing/documents"
MOIS_FR = {m: i + 1 for i, m in enumerate(["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
                                           "septembre", "octobre", "novembre", "décembre"])}
LIGNES = "tr.b3-widget-table-data-row[role=row]"


def _date(texte):
    m = re.match(r"(\d{1,2})\s+(\S+)\s+(\d{4})", texte.strip())
    if not m or m.group(2).lower() not in MOIS_FR:
        return None
    return dt.date(int(m.group(3)), MOIS_FR[m.group(2).lower()], int(m.group(1)))


def _connexion(page, ident):
    if page.locator("#identifierId").count():
        page.fill("#identifierId", ident.email)
        page.get_by_role("button", name="Suivant").click()
        page.wait_for_timeout(5000)
    champ = page.locator('input[type="password"]:visible')
    if "/challenge/pwd" in page.url and champ.count():
        champ.first.fill(ident.mot_de_passe)
        page.get_by_role("button", name="Suivant").click()
        page.wait_for_timeout(6000)
    if "accounts.google.com" in page.url:
        if "/rejected" in page.url:
            raise Bloque("Google a refusé la connexion automatique : connexion à refaire par la direction dans le Chrome de Rodolph")
        raise Bloque("Google demande une vérification (clé d'accès, code ou téléphone) : connexion à refaire par la "
                     "direction dans le Chrome de Rodolph")


def _cadre(page):
    for _ in range(45):
        for f in page.frames:
            if "documentcenter" in f.url and f.locator(LIGNES).count():
                return f
        page.wait_for_timeout(1000)
    raise Bloque(f"Google Ads : liste des documents de facturation non trouvée ({page.url[:70]})")


def collecter(page, ident, mois, dossier):
    page.goto(URL, wait_until="load", timeout=60000)
    page.wait_for_timeout(4000)
    if "accounts.google.com" in page.url:
        _connexion(page, ident)
        page.goto(URL, wait_until="load", timeout=60000)
        page.wait_for_timeout(4000)
    if "/aw/billing/documents" not in page.url:
        raise Bloque(f"Google Ads : page « Documents » non atteinte ({page.url[:70]}) — choix du compte à vérifier")
    cadre = _cadre(page)
    trouvees = []
    for ligne in cadre.locator(LIGNES).all():
        c = [x.inner_text().replace("\xa0", " ").strip() for x in ligne.locator("[role=gridcell]").all()]
        if len(c) < 5:
            continue  # ligne de pagination
        d = _date(c[0])
        if not d:
            raise Bloque(f"Google Ads : date illisible « {c[0]} »")
        if d.strftime("%Y-%m") != mois:
            continue
        numero = re.sub(r"\D", "", c[2])
        with page.expect_download(timeout=60000) as tel:
            ligne.locator("a.b3-button-link", has_text="Téléchargement").click()
        chemin = Path(dossier) / f"GoogleAds_{d.isoformat()}_{numero}.pdf"
        tel.value.save_as(str(chemin))
        trouvees.append({"fichier": str(chemin), "numero": numero, "date": d.isoformat(), "type": c[1], "montant": c[3]})
    return trouvees
