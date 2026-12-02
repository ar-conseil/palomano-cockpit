#!/usr/bin/env python3
"""
Lit la commande Qweekle de chaque anniversaire (back-office palomano.qweekle.app, compte dédié)
et la recopie dans l'espace équipe :

  · anniversaires.commande          produits de la commande, quantité + nom, SANS montant
                                    (Animateur, sirops, bonbons, gâteau, goodies, chaussettes…) ;
                                    l'option « Animateur » coche option_animateur (jamais décochée)
  · anniversaires.paiement          payé / acompte versé / non payé, d'après les montants
  · anniversaires_paiement          total, encaissé (acompte), reste à payer, lignes avec montants :
                                    lisible par la direction et les responsables seulement (RLS)

L'export « Liste des réservations » (import_qweekle.py) n'a ni les options ni les montants : ils ne
sont que dans la commande. On lit donc la liste des réservations « Anniversaire » actives
(de J-14 à J+400) puis la commande de chacune. Les anniversaires existent déjà (créés en direct par
les webhooks Qweekle) ; rattachement par date + nom du client.

Depuis fin novembre 2026, Qweekle est sur une nouvelle plateforme (palomano.qweekle.app) : les
pages du back-office sont construites dans le navigateur à partir de données JSON (/api/...). On lit
directement ces données, avec la même session que le back-office :
  POST /api/auth/login                       {"username", "password"} → {"success": true}
  GET  /api/bookings?filter[...]             réservations (pages de 30)
  GET  /api/sellings/orders/{id}             commande : lignes, totaux (en centimes), paiements

Variables : QWEEKLE_EMAIL, QWEEKLE_PASSWORD (secrets GitHub, compte Qweekle dédié),
            SUPABASE_URL, SUPABASE_SERVICE_KEY. QWEEKLE_URL (défaut https://palomano.qweekle.app).
"""
import datetime as dt
import http.cookiejar
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

BASE = os.environ.get("QWEEKLE_URL", "https://palomano.qweekle.app").rstrip("/")
USER, PWD = os.environ.get("QWEEKLE_EMAIL", ""), os.environ.get("QWEEKLE_PASSWORD", "")
SB_URL, SB_KEY = os.environ.get("SUPABASE_URL", "").rstrip("/"), os.environ.get("SUPABASE_SERVICE_KEY", "")
PAST_DAYS, AHEAD_DAYS = 14, 400
PARIS = ZoneInfo("Europe/Paris")
FORMULE = re.compile(r"^(palo-?fiesta|anniversaire\b)", re.I)        # la formule elle-même, pas une option
ACOMPTE_TYPES = {"DEPOSIT", "PAID_DEPOSIT"}                          # acompte et sa déduction : pas des options


# ───────────── Supabase ─────────────
def sb(path, body=None, method="GET", prefer="return=minimal"):
    req = urllib.request.Request(f"{SB_URL}/rest/v1/{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"apikey": SB_KEY, "Authorization": f"Bearer {SB_KEY}",
                                          "Content-Type": "application/json", "Prefer": prefer})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def state(ok, msg):
    sb("sync_state?on_conflict=key", [{"key": "qweekle_commandes", "ok": ok, "message": msg,
                                        "synced_at": dt.datetime.now(dt.timezone.utc).isoformat()}],
       "POST", "resolution=merge-duplicates,return=minimal")
    print("Commandes Qweekle : " + msg)


# ───────────── Qweekle (session du back-office, données JSON) ─────────────
class Qweekle:
    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.op.addheaders = [("User-Agent", "Mozilla/5.0 (PalomanoDashboard)"), ("Accept-Language", "fr-FR,fr"),
                              ("Accept", "application/json")]

    def api(self, path, params=None, body=None):
        """Appel JSON au back-office. params : liste de couples (les filtres peuvent se répéter)."""
        url = path if path.startswith("http") else BASE + path
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
        try:
            with self.op.open(req, timeout=45) as r:
                raw = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (401, 419):
                raise PermissionError("session Qweekle perdue")
            raise RuntimeError(f"Qweekle {e.code} sur {urllib.parse.urlsplit(url).path}")
        try:
            return json.loads(raw)
        except ValueError:
            raise RuntimeError(f"réponse non JSON sur {urllib.parse.urlsplit(url).path} (format Qweekle modifié ?)")

    def login(self):
        r = self.api("/api/auth/login", body={"username": USER, "password": PWD})
        if not (isinstance(r, dict) and r.get("success")):
            why = (r or {}).get("message", "") if isinstance(r, dict) else ""
            raise PermissionError("connexion refusée (identifiant ou mot de passe Qweekle du compte dédié ?)"
                                  + (f" [{why}]" if why else ""))

    def bookings(self, d0, d1, activity="Anniversaire"):
        """Réservations actives (non annulées) de l'activité, dont le créneau est entre d0 et d1."""
        out = []
        for page in range(1, 200):
            r = self.api("/api/bookings", [("page", page), ("filter[activated]", "true"),
                                           ("filter[with_cancelled]", "false"),
                                           ("filter[agenda.starts_between]", f"{d0:%Y-%m-%d}T00:00:00"),
                                           ("filter[agenda.starts_between]", f"{d1:%Y-%m-%d}T23:59:59"),
                                           ("filter[activities.label]", activity), ("sort", "start_at")])
            rows = r.get("data") if isinstance(r, dict) else None
            if not isinstance(rows, list):
                raise RuntimeError("liste des réservations illisible (format Qweekle modifié ?)")
            out += rows
            if len(rows) < int((r.get("metadata") or {}).get("perPage") or 30):
                break
        return out

    def order(self, order_id):
        r = self.api(f"/api/sellings/orders/{urllib.parse.quote(order_id)}")
        return r.get("order") if isinstance(r, dict) else None


def local(iso):
    """« 2026-11-15T14:00:00+01:00 » → datetime heure de Paris, sans fuseau."""
    if not iso:
        return None
    d = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return (d.astimezone(PARIS) if d.tzinfo else d).replace(tzinfo=None)


def cents(v):
    return round(v / 100, 2) if isinstance(v, (int, float)) else None


def parse_order(o, booking=None):
    """Commande JSON → client, date de la fête, n° de commande, produits, montants (en euros)."""
    out = {"client": "", "start": None, "commande": o.get("number") or "", "lignes": [], "total": None,
           "encaisse": None, "reste": None, "annule": bool(re.search(r"cancel|annul", str(o.get("status")), re.I))}
    c = o.get("client") or (booking or {}).get("client") or {}
    out["client"] = " ".join(x for x in (c.get("firstname"), c.get("lastname")) if x) or (c.get("society") or "")
    for it in o.get("items") or []:
        if it.get("type") in ACOMPTE_TYPES:
            continue
        label = (it.get("label") or "").strip()
        starts = [local(b.get("agenda_activity_start_at") or b.get("start_at")) for b in it.get("bookings") or []]
        starts = [s for s in starts if s]
        formule = bool(FORMULE.match(label)) or bool(starts)   # produit qui porte les créneaux réservés = la formule
        out["lignes"].append({"q": int(it.get("qty") or 0), "p": label, "m": cents(it.get("amount")), "formule": formule})
        for s in starts:
            if out["start"] is None or s < out["start"]:
                out["start"] = s
    if out["start"] is None and booking:
        out["start"] = local(booking.get("agenda_activity_start_at"))
    t = o.get("totals") or {}
    if isinstance(t.get("order"), (int, float)):
        out["total"] = cents(t["order"])
        paid = sum(x.get("amount") or 0 for x in o.get("transactions") or []
                   if not x.get("refunded_at") and not x.get("is_psp_refunded"))
        out["encaisse"] = cents(paid)
        out["reste"] = round(max(out["total"] - out["encaisse"], 0), 2)
    return out


def tokens(*names):
    t = unicodedata.normalize("NFKD", " ".join(str(n or "") for n in names)).encode("ascii", "ignore").decode().lower()
    return frozenset(w for w in re.split(r"[^a-z]+", t) if len(w) > 1)


def paiement(o):
    if o["total"] is None:
        return None
    if o["total"] > 0 and (o["reste"] or 0) <= 0.009:
        return "paye"
    return "acompte" if (o["encaisse"] or 0) > 0 else "non_paye"


def essai():
    """--essai : connexion et lecture seules, rien n'est écrit. N'affiche que des nombres sans montant
    (les journaux GitHub Actions d'un dépôt public sont visibles par tous)."""
    today = dt.date.today()
    q = Qweekle()
    q.login()
    print("Essai Qweekle : connexion OK")
    books = q.bookings(today - dt.timedelta(days=PAST_DAYS), today + dt.timedelta(days=AHEAD_DAYS))
    ids = list(dict.fromkeys(b["order_id"] for b in books if b.get("order_id")))
    print(f"Essai Qweekle : {len(books)} réservations anniversaire, {len(ids)} commandes")
    ok = opt = paid = 0
    for oid in ids[:15]:
        raw = q.order(oid)
        time.sleep(0.15)
        o = parse_order(raw or {}, None)
        ok += bool(o["start"] and o["total"] is not None)
        opt += any(not l["formule"] for l in o["lignes"])
        paid += paiement(o) in ("paye", "acompte")
    print(f"Essai Qweekle : {ok}/{min(len(ids), 15)} commandes lisibles (date + total), "
          f"{opt} avec options, {paid} avec un paiement")
    if ids and not ok:
        sys.exit(1)


def main():
    if "--essai" in sys.argv:
        return essai()
    if not SB_URL or not SB_KEY:
        print("Commandes Qweekle : secrets Supabase absents, ignoré")
        return
    # Interrupteur : si la caisse utilise le même compte Qweekle, chaque connexion la déconnecterait
    pause = sb("sync_state?key=eq.qweekle_pause&select=message", prefer="")
    if pause:
        print("Commandes Qweekle : " + (pause[0].get("message") or "en pause"))
        return
    if not USER or not PWD:
        state(False, "compte Qweekle dédié non configuré (secrets QWEEKLE_EMAIL et QWEEKLE_PASSWORD) : "
                     "options et montants des anniversaires non lus")
        return
    today = dt.date.today()
    d0, d1 = today - dt.timedelta(days=PAST_DAYS), today + dt.timedelta(days=AHEAD_DAYS)
    q = Qweekle()
    try:
        q.login()
        books = q.bookings(d0, d1)
        ids = list(dict.fromkeys(b["order_id"] for b in books if b.get("order_id")))
        first = {}
        for b in books:
            first.setdefault(b.get("order_id"), b)
        orders, seen = [], set()
        for oid in ids:
            raw = q.order(oid)
            time.sleep(0.15)
            if not raw:
                continue
            o = parse_order(raw, first.get(oid))
            if not o["start"] or o["annule"] or (o["commande"] and o["commande"] in seen):
                continue
            seen.add(o["commande"])
            orders.append(o)
    except Exception as e:
        state(False, f"lecture Qweekle impossible : {e}")
        return
    if ids and not orders:
        state(False, f"{len(ids)} commandes lues mais aucune reconnue (format Qweekle modifié ?)")
        return

    db = sb(f"anniversaires?date=gte.{d0}&date=lte.{d1}&statut=neq.annule"
            "&select=id,date,heure,parent_nom,option_animateur,commande,paiement", prefer="")
    by_day = {}
    for a in db:
        by_day.setdefault(a["date"], []).append(a)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    linked, anim, changed, pays = 0, 0, 0, []
    for o in orders:
        cands = by_day.get(o["start"].date().isoformat(), [])
        tk = tokens(o["client"])
        match = [a for a in cands if tokens(a["parent_nom"]) == tk] or \
                [a for a in cands if tk and (tokens(a["parent_nom"]) <= tk or tk <= tokens(a["parent_nom"]))]
        if not match:
            continue
        hhmm = o["start"].strftime("%H:%M")
        a = min(match, key=lambda x: abs(int(x["heure"][:2]) * 60 + int(x["heure"][3:5]) - int(hhmm[:2]) * 60 - int(hhmm[3:])))
        linked += 1
        opts = [{"q": l["q"], "p": l["p"]} for l in o["lignes"] if not l["formule"]]
        has_anim = any(re.search(r"animat", l["p"], re.I) for l in opts)
        anim += has_anim
        patch = {}
        if a.get("commande") != opts:
            patch["commande"] = opts
        if has_anim and not a.get("option_animateur"):
            patch["option_animateur"] = True          # jamais décochée : l'équipe peut aussi la cocher
        p = paiement(o)
        if p and a.get("paiement") != p:
            patch["paiement"] = p
        if patch:
            sb(f"anniversaires?id=eq.{a['id']}", {**patch, "commande_sync_at": now, "updated_at": now}, "PATCH")
            changed += 1
        pays.append({"anniversaire_id": a["id"], "commande": o["commande"], "total": o["total"],
                     "encaisse": o["encaisse"], "reste": o["reste"],
                     "lignes": [{"q": l["q"], "p": l["p"], "m": l["m"]} for l in o["lignes"]], "synced_at": now})
    if pays:
        sb("anniversaires_paiement?on_conflict=anniversaire_id", pays, "POST", "resolution=merge-duplicates,return=minimal")
    lost = len(orders) - linked
    state(True, f"{len(orders)} commandes anniversaire lues, {linked} rattachées"
                + (f" ({lost} sans anniversaire correspondant, export réservations à refaire ?)" if lost else "")
                + f", {anim} avec animateur, {changed} mises à jour")


if __name__ == "__main__":
    main()
