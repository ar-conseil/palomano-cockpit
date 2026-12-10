"""Factures Amazon (compte Amazon Business, amazon.fr).

Parcours relevé sur le site lors du premier essai :
  · connexion : champ #ap_email_login puis bouton « continuer », champ #ap_password puis #signInSubmit ;
    Amazon peut ensuite demander un code de vérification (page /ap/cvf/) : Rodolph s'arrête, la direction le saisit ;
  · « Vos commandes » se filtre par année (#timeFilterDropdown, valeurs « 2026 », « 2025 »…), 10 commandes par page,
    page suivante par ul.a-pagination li.a-last a ;
  · chaque commande a un menu « Facture » chargé depuis /your-orders/invoice/popover?orderId=… : un lien
    /documents/download/…/invoice.pdf par facture (une commande peut en avoir plusieurs, une par vendeur ou envoi).
Le numéro, la date et le montant de chaque facture sont lus dans le PDF lui-même (« Numéro de la facture »,
« Date de la facture », « Total à payer ») : une facture compte pour le mois de sa date, pas de celle de la commande.
Les factures de vendeurs tiers au format libre ne sont pas lues : elles sont gardées avec la date de commande et
signalées « à vérifier ».
"""
import datetime as dt
import re
import subprocess
import sys
from pathlib import Path

Bloque = getattr(sys.modules.get("__main__"), "Bloque", None)
if Bloque is None:
    from collecte_portails import Bloque

NOM = "Amazon"
FICHE = "Amazon"

SITE = "https://www.amazon.fr"
URL_COMMANDES = SITE + "/your-orders/orders"
MOIS_FR = {m: i + 1 for i, m in enumerate(["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
                                           "septembre", "octobre", "novembre", "décembre"])}
JS_COMMANDES = """() => [...document.querySelectorAll('a[href*="order-details?orderID="]')].map(a => {
    let e = a; while (e && !(e.innerText || '').includes('Commande effectuée le')) e = e.parentElement;
    return [a.href.match(/orderID=([^&]+)/)[1], e ? e.innerText.replace(/\\s+/g, ' ') : ''];
})"""


def _date_fr(texte):
    m = re.search(r"(\d{1,2})\s+(" + "|".join(MOIS_FR) + r")\s+(\d{4})", texte or "", re.I)
    return dt.date(int(m.group(3)), MOIS_FR[m.group(2).lower()], int(m.group(1))) if m else None


def _connexion(page, ident):
    if page.locator("#ap_email_login").count():
        page.fill("#ap_email_login", ident.email)
        page.locator("input[type=submit]").first.click()
        page.wait_for_load_state("load")
    if page.locator("#ap_password").count():
        page.fill("#ap_password", ident.mot_de_passe)
        page.click("#signInSubmit")
        page.wait_for_load_state("load")
        page.wait_for_timeout(3000)
    if "/ap/cvf/" in page.url or "/ap/mfa" in page.url:
        raise Bloque("Amazon demande un code de vérification : à saisir par la direction dans le Chrome de Rodolph")
    if "/ap/" in page.url:
        raise Bloque("Amazon : la connexion n'a pas abouti (page de connexion toujours affichée)")


def _ouvrir_commandes(page, ident):
    page.goto(URL_COMMANDES, wait_until="load", timeout=60000)
    if "/ap/" in page.url:
        _connexion(page, ident)
        page.goto(URL_COMMANDES, wait_until="load", timeout=60000)
    try:
        page.wait_for_selector("#timeFilterDropdown", timeout=45000)
    except Exception:
        raise Bloque(f"Amazon : page « Vos commandes » non reconnue ({page.url[:80]})")


def _attendre_liste(page):
    try:  # la liste des commandes s'affiche après le chargement de la page
        page.wait_for_selector('a[href*="order-details?orderID="]', timeout=30000)
    except Exception:
        pass
    page.wait_for_timeout(1500)


def _commandes(page, annee, depuis):
    """Commandes de l'année passées depuis la date donnée : [(n° de commande, date, total affiché)]."""
    if str(annee) not in page.locator("#timeFilterDropdown option").evaluate_all("o => o.map(x => x.value)"):
        return []
    page.select_option("#timeFilterDropdown", str(annee))
    page.wait_for_load_state("load")
    _attendre_liste(page)
    vues, liste = set(), []
    for _ in range(50):
        plus_ancienne = None
        for num, texte in page.evaluate(JS_COMMANDES):
            d = _date_fr(texte.split("Commande effectuée le", 1)[-1])
            if not d:
                raise Bloque(f"Amazon : date illisible pour la commande {num}")
            plus_ancienne = d if not plus_ancienne or d < plus_ancienne else plus_ancienne
            if num not in vues and d >= depuis:
                vues.add(num)
                total = re.search(r"Total\s+([\d\s.,]+\s?€)", texte)
                liste.append((num, d, total.group(1).strip() if total else None))
        suivant = page.locator("ul.a-pagination li.a-last a")
        if plus_ancienne is None or plus_ancienne < depuis or not suivant.count():
            break
        premiere = page.evaluate(JS_COMMANDES)[0][0]
        suivant.click()
        page.wait_for_function("n => !document.querySelector('a[href*=\"orderID=' + n + '\"]')", arg=premiere, timeout=30000)
        _attendre_liste(page)
    return liste


def _lire_pdf(chemin):
    try:
        texte = subprocess.run(["pdftotext", "-layout", str(chemin), "-"], capture_output=True, text=True, timeout=60).stdout
    except FileNotFoundError:
        raise RuntimeError("outil « pdftotext » absent du Mac (brew install poppler)")
    numero = re.search(r"Numéro de la facture\s+(\S+)", texte)
    date = _date_fr(texte.split("Date de la facture", 1)[1][:80]) if "Date de la facture" in texte else None
    total = re.search(r"Total à payer\s+(-?[\d\s.,]+\s?€)", texte)
    avoir = bool(re.search(r"\bAvoir\b", texte[:400]))
    return (numero.group(1) if numero else None, date, total.group(1).strip() if total else None, avoir)


def collecter(page, ident, mois, dossier):
    a, m = map(int, mois.split("-"))
    debut = dt.date(a, m, 1)
    # une facture peut être émise plusieurs jours après la commande : on regarde aussi les commandes du mois d'avant
    depuis = (debut - dt.timedelta(days=1)).replace(day=1)
    _ouvrir_commandes(page, ident)
    commandes = []
    for annee in sorted({depuis.year, a}, reverse=True):
        commandes += _commandes(page, annee, depuis)
    trouvees, docs_vus = [], set()
    for num, date_cde, total_cde in commandes:
        r = page.request.get(f"{SITE}/your-orders/invoice/popover?orderId={num}", timeout=60000)
        liens = re.findall(r'href="(/documents/download/([^/"]+)/invoice\.pdf)"', r.text())
        for chemin_url, doc in liens:
            if doc in docs_vus:
                continue
            docs_vus.add(doc)
            rep = page.request.get(SITE + chemin_url, timeout=60000)
            if rep.status != 200 or not rep.body().startswith(b"%PDF"):
                raise Bloque(f"Amazon : facture de la commande {num} non téléchargeable")
            provisoire = Path(dossier) / f"Amazon_{doc}.pdf"
            provisoire.write_bytes(rep.body())
            numero, date_fac, total, avoir = _lire_pdf(provisoire)
            lue = date_fac is not None
            if not lue:
                # facture d'un vendeur tiers au format libre (parfois une simple image) : rien n'est deviné, on garde
                # la date de commande et le total affichés par Amazon, et la facture est signalée « à vérifier »
                date_fac = date_cde
                total = total_cde if len(liens) == 1 else None
            if date_fac.strftime("%Y-%m") != mois:
                provisoire.unlink()
                continue
            nom = f"Amazon_{date_fac.isoformat()}_{re.sub(r'[^0-9A-Za-z]+', '-', numero or doc)}.pdf"
            chemin = Path(dossier) / nom
            provisoire.replace(chemin)
            trouvees.append({"fichier": str(chemin), "numero": numero, "date": date_fac.isoformat(),
                             "type": ("Avoir" if avoir else "Facture") if lue else "Facture vendeur (non lue, à vérifier)",
                             "montant": total,
                             "commande": num, "date_commande": date_cde.isoformat(), "total_commande": total_cde})
    return trouvees
