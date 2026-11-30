#!/usr/bin/env python3
"""
Ventes de caisse du jour par catégorie, sous-catégorie et produit → table Supabase ventes_jour (schema_v28.sql).

Source : back-office Qweekle (palomano.qweekle.app), page Ventes > Statistiques (compte dédié, comme
sync_commandes.py). Depuis la nouvelle plateforme (fin novembre 2026), la page est construite à partir de
données JSON qu'on lit directement :
  GET /api/reports/{categories|subcategories|products}?date_start=AAAA-MM-JJ&date_end=…&without_deposit_products=false
  → data : [{category_label | subcategory_label | product_label, qty, visitor_count, sale_count, amount}]
  (montants HT en euros). Les acomptes y sont une catégorie à part (montant négatif) : on la garde,
  l'espace équipe l'écarte, comme avant.

Sert à : pré-remplir la saisie du jour, répartir snacking / boutique dans « En direct », et compléter
« Mes chiffres » pour les jours pas encore saisis. On relit aujourd'hui et les 2 jours précédents à chaque
passage ; au premier passage, les 20 derniers jours.

Variables : QWEEKLE_EMAIL, QWEEKLE_PASSWORD, SUPABASE_URL, SUPABASE_SERVICE_KEY.
"""
import datetime as dt
import re
import sys
from zoneinfo import ZoneInfo

from sync_commandes import Qweekle, SB_KEY, SB_URL, USER, sb

LEVELS = (("cat", "categories"), ("sub", "subcategories"), ("prod", "products"))
DAYS, BACKFILL = 3, 20


def state(ok, msg):
    sb("sync_state?on_conflict=key", [{"key": "qweekle_ventes", "ok": ok, "message": msg,
                                        "synced_at": dt.datetime.now(dt.timezone.utc).isoformat()}],
       "POST", "resolution=merge-duplicates,return=minimal")
    print("Ventes Qweekle : " + msg)


LABEL = {"categories": "category_label", "subcategories": "subcategory_label", "products": "product_label"}


def report_rows(payload, level):
    """Réponse JSON d'un rapport → [{label, nbr, visiteurs, ventes, ht}] (None si format inattendu)."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return None
    out = []
    for r in data:
        label = str(r.get(LABEL[level]) or "").strip()
        if not label:
            continue
        num = lambda k: float(r[k]) if isinstance(r.get(k), (int, float)) else None
        out.append({"label": label[:200], "nbr": num("qty"), "visiteurs": num("visitor_count"),
                    "ventes": num("sale_count"), "ht": num("amount")})
    return out


def essai():
    """--essai : connexion et lecture seules, rien n'est écrit, aucun montant affiché (journaux publics)."""
    q = Qweekle()
    q.login()
    today = dt.datetime.now(ZoneInfo("Europe/Paris")).date()
    for i in range(3):
        day = today - dt.timedelta(days=i)
        n = {}
        for niveau, level in LEVELS:
            r = report_rows(q.api(f"/api/reports/{level}", [("date_start", f"{day:%Y-%m-%d}"), ("date_end", f"{day:%Y-%m-%d}"),
                                                    ("without_deposit_products", "false")]), level)
            if r is None:
                raise SystemExit(f"Essai ventes : rapport {level} illisible")
            n[niveau] = len(r)
        print(f"Essai ventes {day} : {n['cat']} catégories, {n['sub']} sous-catégories, {n['prod']} produits")


def main():
    if "--essai" in sys.argv:
        return essai()
    if not SB_URL or not SB_KEY or not USER:
        print("Ventes Qweekle : secrets absents, ignoré")
        return
    if sb("sync_state?key=eq.qweekle_pause&select=message", prefer=""):
        print("Ventes Qweekle : lecture en pause")
        return
    q = Qweekle()
    try:
        q.login()

        def read(day, level):
            d = f"{day:%Y-%m-%d}"
            r = q.api(f"/api/reports/{level}", [("date_start", d), ("date_end", d), ("without_deposit_products", "false")])
            return report_rows(r, level), [LABEL[level], "qty", "visitor_count", "sale_count", "amount"]

        today = dt.datetime.now(ZoneInfo("Europe/Paris")).date()
        have = {r["date"] for r in sb("ventes_jour?niveau=eq.cat&select=date", prefer="") or []}
        n = BACKFILL if len(have) < 5 else DAYS
        sig = lambda rows: sorted((r["label"], r["ht"]) for r in rows or [])
        ref, _ = read(today, "categories")
        if ref is None:
            return state(False, "rapport des ventes illisible (format Qweekle modifié ?)")
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        done, same = 0, 0
        for i in range(n):
            day = today - dt.timedelta(days=i)
            cats = ref if i == 0 else read(day, "categories")[0]
            if i and ref and sig(cats) == sig(ref):
                same += 1                      # même tableau qu'aujourd'hui : la date n'a pas été prise en compte
                continue
            rows = [dict(r, date=day.isoformat(), niveau="cat", synced_at=now) for r in cats or []]
            for niveau, level in LEVELS[1:]:
                sub, _ = read(day, level)
                rows += [dict(r, date=day.isoformat(), niveau=niveau, synced_at=now) for r in sub or []]
            seen, uniq = set(), []
            for r in rows:
                k = (r["niveau"], r["label"])
                if k not in seen:
                    seen.add(k)
                    uniq.append(r)
            sb(f"ventes_jour?date=eq.{day.isoformat()}", method="DELETE")
            for j in range(0, len(uniq), 500):
                sb("ventes_jour?on_conflict=date,niveau,label", uniq[j:j + 500], "POST", "resolution=merge-duplicates,return=minimal")
            sb("live_ping?on_conflict=key", [{"key": "ventes_jour", "at": now}], "POST", "resolution=merge-duplicates,return=minimal")
            done += 1
        ca = sum(r["ht"] or 0 for r in ref if not re.search(r"acompte|cadeau", r["label"], re.I))
        state(True, f"aujourd'hui {len(ref)} catégories · {ca:.2f} € HT hors acomptes et bons cadeaux · {done} jour(s) lus"
                    + (f" · {same} jour(s) passé(s) ignoré(s) (date non prise en compte par Qweekle)" if same else ""))
    except PermissionError as e:
        state(False, f"lecture Qweekle impossible : {e}")
    except Exception as e:
        state(False, f"lecture des ventes Qweekle en échec : {e}")


if __name__ == "__main__":
    main()
