#!/usr/bin/env python3
"""
Dépôt des factures d'achat dans i-Dépôt (logiciel du cabinet) depuis le Mac mini.

Le serveur i-Suite du cabinet ne répond pas aux serveurs de GitHub : le Mac mini, lui, y accède. Une fois par jour,
ce script lance envoi_expert.py avec la clé API i-Suite : les factures rangées par Rodolph et pas encore transmises
(mois précédent et retards) sont déposées dans la panière « Fact. Achat », une seule fois chacune (carnet partagé).

Les clés restent dans le trousseau du Mac (jamais dans le code ni dans un fichier) :
  security add-generic-password -a palomano -s palomano-isuite-api -w
  security add-generic-password -a palomano -s palomano-supabase-service -w
L'adresse du projet Supabase et celle du serveur i-Suite sont lues dans .env (SUPABASE_URL, ISUITE_URL).

Usage : python3 depot_isuite_mac.py [--test] [--demande] [autres options d'envoi_expert.py]
        --demande : à lancer toutes les 5 minutes ; dépose seulement si le bouton du dashboard a été utilisé
        --test : vérifie la clé i-Suite sans rien déposer
"""
import os
import subprocess
import sys
from pathlib import Path

ICI = Path(__file__).resolve().parent


def trousseau(service):
    r = subprocess.run(["security", "find-generic-password", "-a", "palomano", "-s", service, "-w"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def main():
    env = dict(os.environ)
    if (ICI / ".env").exists():
        for l in (ICI / ".env").read_text().splitlines():
            if "=" in l and not l.lstrip().startswith("#"):
                k, v = l.split("=", 1)
                if v.strip():
                    env.setdefault(k.strip(), v.strip().strip("\"'"))
    env.setdefault("ISUITE_URL", "")
    env["ISUITE_API_KEY"] = trousseau("palomano-isuite-api")
    env["SUPABASE_SERVICE_KEY"] = env.get("SUPABASE_SERVICE_KEY") or trousseau("palomano-supabase-service")
    env["EXPERT_ENVOI"] = "oui"
    manque = [n for n in ("ISUITE_URL", "ISUITE_API_KEY", "SUPABASE_URL", "SUPABASE_SERVICE_KEY") if not env.get(n)]
    if manque:
        sys.exit("Dépôt i-Suite : il manque " + ", ".join(manque))
    args = sys.argv[1:]
    args = ["--test-isuite"] if args[:1] == ["--test"] else (args or ["--forcer"])
    sys.exit(subprocess.run([sys.executable, str(ICI / "envoi_expert.py"), *args], cwd=ICI, env=env).returncode)


if __name__ == "__main__":
    main()
