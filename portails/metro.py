"""Factures Metro (espace « Mes factures » sur docs.metro.fr).

Parcours relevé sur le site lors du premier essai :
  · docs.metro.fr renvoie vers idam.metro.fr si la session est fermée : champs #user_id, #password, bouton #submit ;
  · la liste des factures (#invoice-table) se filtre par dates (champs JJ.MM.AAAA) et par carte (toutes par défaut) ;
  · chaque ligne : date « JJ/MM/AAAA, HH:MM », n° de facture, type, total HT, total TTC, bouton #downloadPdfButton.
"""
import calendar
import re
import sys
from pathlib import Path

# collecte_portails tourne comme script (__main__) : on lève sa propre classe Bloque pour qu'il la reconnaisse.
Bloque = getattr(sys.modules.get("__main__"), "Bloque", None)
if Bloque is None:
    from collecte_portails import Bloque

NOM = "Metro"
FICHE = "Metro"

URL_FACTURES = "https://docs.metro.fr?lang=fr_FR"
CHAMP_DE = 'input[data-testid="DateInputFieldInputDe"]'
CHAMP_A = 'input[data-testid="DateInputFieldInputÀ"]'
LIGNES = 'tbody[data-testid="invoice-list"] tr[data-testid="tableRow"]'


def _connexion(page, ident):
    page.fill("#user_id", ident.email)
    page.fill("#password", ident.mot_de_passe)
    page.click("#submit")
    try:
        page.wait_for_url(lambda u: "idam.metro.fr" not in u, timeout=45000)
    except Exception:
        raise Bloque("Metro : la connexion n'a pas abouti (identifiants refusés ou étape de sécurité demandée)")


def _ouvrir_factures(page, ident):
    page.goto(URL_FACTURES, wait_until="load", timeout=60000)
    try:  # la redirection vers la page de connexion se fait après le chargement
        page.wait_for_selector("#invoice-table, #user_id", timeout=45000)
    except Exception:
        pass
    if "idam.metro.fr" in page.url and page.locator("#user_id").count():
        _connexion(page, ident)
        page.goto(URL_FACTURES, wait_until="load", timeout=60000)
    if page.title().strip().lower() == "access denied":
        raise Bloque("Metro : accès refusé par le site (protection anti-robot)")
    try:
        page.wait_for_selector("#invoice-table", timeout=30000)
    except Exception:
        raise Bloque(f"Metro : page des factures non reconnue ({page.url[:80]})")


def _filtrer(page, mois):
    a, m = map(int, mois.split("-"))
    debut = f"01.{m:02d}.{a}"
    fin = f"{calendar.monthrange(a, m)[1]:02d}.{m:02d}.{a}"
    page.select_option("#invoiceLimit", "100")
    page.wait_for_timeout(1500)
    for champ, val in ((CHAMP_DE, debut), (CHAMP_A, fin)):
        f = page.locator(champ)
        f.click()
        f.fill(val)
        f.press("Enter")
    page.click("#search-btn")
    page.wait_for_timeout(4000)
    if page.locator(CHAMP_DE).input_value() != debut or page.locator(CHAMP_A).input_value() != fin:
        raise Bloque("Metro : le filtre de dates n'a pas été pris en compte")


def collecter(page, ident, mois, dossier):
    _ouvrir_factures(page, ident)
    _filtrer(page, mois)
    trouvees = []
    for ligne in page.locator(LIGNES).all():
        cellules = [c.inner_text().strip() for c in ligne.locator('td[data-testid="tableCell"]').all()]
        if len(cellules) < 5:
            raise Bloque("Metro : ligne de facture au format inattendu")
        jour = re.match(r"(\d{2})/(\d{2})/(\d{4})", cellules[0])
        if not jour:
            raise Bloque(f"Metro : date illisible « {cellules[0]} »")
        date = f"{jour.group(3)}-{jour.group(2)}-{jour.group(1)}"
        if date[:7] != mois:
            continue
        numero, type_doc = cellules[1], cellules[2]
        with page.expect_download(timeout=60000) as tel:
            ligne.locator("#downloadPdfButton").click()
        nom = f"Metro_{date}_{re.sub(r'[^0-9A-Za-z]+', '-', numero).strip('-')}.pdf"
        chemin = Path(dossier) / nom
        tel.value.save_as(str(chemin))
        trouvees.append({"fichier": str(chemin), "numero": numero, "date": date, "type": type_doc,
                         "montant": cellules[4].replace("\xa0", " "), "montant_ht": cellules[3].replace("\xa0", " ")})
    return trouvees
