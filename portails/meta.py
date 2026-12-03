"""Factures Meta (publicités Facebook / Instagram) : Espace facturation de Meta Business.

Parcours relevé sur le site lors du premier essai :
  · la connexion passe par Facebook avec double authentification : elle est faite une fois par la direction dans le
    Chrome de Rodolph, qui la garde ensuite. Si Meta redemande la connexion, Rodolph s'arrête (pas de saisie automatique) ;
  · business.facebook.com/latest/billing_hub/payment_activity?business_id=…&payment_account_id=… ouvre le compte
    publicitaire de Palomano ; sans ces deux numéros, Meta ouvre le compte personnel. Ils ne sont pas dans le code
    (dépôt public) : ils sont lus dans l'adresse enregistrée sur la fiche « Meta » du coffre 1Password, avec une
    copie locale sur le Mac pour les passages automatiques ;
  · le bouton de période (texte « … – … ») ouvre un choix dont l'option input[value=lifetime] affiche toute la période ;
  · le tableau [role=row] / [role=gridcell] : ID de transaction, date « 29 oct 2026 », montant, moyen de paiement,
    statut, n° de facture (FBADS-…), « Télécharger le PDF » ; « Voir plus » charge les transactions plus anciennes.
Une ligne sans n° de facture ou non payée (paiement refusé puis repris) n'a pas de facture : elle est ignorée.
"""
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

Bloque = getattr(sys.modules.get("__main__"), "Bloque", None)
if Bloque is None:
    from collecte_portails import Bloque

NOM = "Meta"
FICHE = "Meta"

URL = "https://business.facebook.com/latest/billing_hub/payment_activity"
MOIS_FR = {"janv": 1, "févr": 2, "mars": 3, "avr": 4, "mai": 5, "juin": 6, "juil": 7, "août": 8,
           "sept": 9, "sep": 9, "oct": 10, "nov": 11, "déc": 12}
LIGNES = '[role=row]:has([role=gridcell])'


def _date(texte):
    m = re.match(r"(\d{1,2})\s+([^\s.]+)\.?\s+(\d{4})", texte.strip())
    if not m or m.group(2).lower() not in MOIS_FR:
        return None
    return dt.date(int(m.group(3)), MOIS_FR[m.group(2).lower()], int(m.group(1)))


CACHE = Path.home() / "Rodolph" / ".meta_adresse"   # copie locale (Mac mini, hors dépôt) de l'adresse du compte


def _adresse():
    """Adresse de l'Espace facturation du compte publicitaire de Palomano, à partir de la fiche 1Password.
    Lancé par le planificateur du Mac (launchd), « op » n'a pas accès à l'application 1Password : on reprend alors
    la copie locale enregistrée lors du dernier passage lancé à la main."""
    try:
        r = subprocess.run(["op", "item", "get", FICHE, "--vault", "Rodolph", "--format", "json"],
                           capture_output=True, text=True, timeout=120)
        urls = " ".join(u.get("href", "") for u in json.loads(r.stdout).get("urls", [])) if r.returncode == 0 else ""
    except (FileNotFoundError, ValueError):
        urls = ""
    urls = urls.replace("%3D", "=").replace("%26", "&").replace("%253D", "=").replace("%2526", "&")
    entreprise = re.search(r"business_id=(\d+)", urls)
    compte = re.search(r"act=(\d+)", urls)
    if entreprise and compte:
        adresse = f"{URL}?business_id={entreprise.group(1)}&payment_account_id={compte.group(1)}&asset_id={compte.group(1)}"
        CACHE.write_text(adresse)
        return adresse
    if CACHE.exists():
        return CACHE.read_text().strip()
    raise Bloque("Meta : numéros d'entreprise et de compte publicitaire introuvables (fiche 1Password « Meta » illisible "
                 "et pas de copie locale) : lancer une fois la collecte Meta à la main")


def _cellules(ligne):
    return [c.inner_text().replace("\xa0", " ").strip() for c in ligne.locator("[role=gridcell]").all()]


def collecter(page, ident, mois, dossier):
    a, m = map(int, mois.split("-"))
    debut = dt.date(a, m, 1)
    page.goto(_adresse(), wait_until="load", timeout=60000)
    page.wait_for_timeout(5000)
    if "loginpage" in page.url or "/login" in page.url:
        raise Bloque("Meta demande de se reconnecter : connexion Facebook à refaire par la direction dans le Chrome de Rodolph")
    periode = page.get_by_role("button").filter(has_text=re.compile(r"\d{4} – \d"))
    try:
        periode.first.wait_for(timeout=45000)
    except Exception:
        raise Bloque(f"Meta : page « Activité de paiement » non reconnue ({page.url[:70]})")
    # toute la période, puis « Voir plus » jusqu'à dépasser le début du mois demandé
    periode.first.click()
    page.locator('input[value="lifetime"]').check(force=True)
    page.wait_for_timeout(6000)
    for _ in range(30):
        dates = [_date(_cellules(l)[1]) for l in page.locator(LIGNES).all() if len(_cellules(l)) > 1]
        dates = [d for d in dates if d]
        voir_plus = page.get_by_role("button", name="Voir plus")
        if not dates or min(dates) < debut or not voir_plus.count():
            break
        voir_plus.first.click()
        page.wait_for_timeout(4000)
    trouvees = []
    for ligne in page.locator(LIGNES).all():
        c = _cellules(ligne)
        if len(c) < 7:
            raise Bloque("Meta : ligne de transaction au format inattendu")
        d = _date(c[1])
        if not d:
            raise Bloque(f"Meta : date illisible « {c[1]} »")
        if d.strftime("%Y-%m") != mois:
            continue
        numero = c[5]
        if not numero.startswith("FBADS") or "Payé" not in c[4]:
            continue
        with page.expect_download(timeout=60000) as tel:
            ligne.get_by_text("Télécharger le PDF").click()
        chemin = Path(dossier) / f"Meta_{d.isoformat()}_{numero}.pdf"
        tel.value.save_as(str(chemin))
        trouvees.append({"fichier": str(chemin), "numero": numero, "date": d.isoformat(), "type": "Facture",
                         "montant": c[2]})
    return trouvees
