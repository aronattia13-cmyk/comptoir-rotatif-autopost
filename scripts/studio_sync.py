"""Synchronisation Studio pub → data/studio/choices.json.

Entrée : les documents de la collection « choix » du Studio (une ligne JSON par document,
format renvoyé par db_list : {"id": "c02", "data": {"id": 2, "v": "like", ...}, ...}),
sur l'entrée standard ou dans un fichier passé en argument.

- seules les valeurs like / dislike / neutral sont retenues (toute autre = non jugée) ;
- un identifiant absent de data/studio/pool.json est ignoré (et signalé) ;
- le fichier n'est réécrit que si les choix ont changé (pas de commit inutile).
Code de sortie : 0 = rien à faire, 10 = choices.json modifié, 1 = entrée invalide.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
POOL = ROOT / "data" / "studio" / "pool.json"
CHOICES = ROOT / "data" / "studio" / "choices.json"
VALID = {"like", "dislike", "neutral"}


def parse(lines) -> dict[str, str]:
    known = {str(c["id"]) for c in json.loads(POOL.read_text())["creations"]}
    out: dict[str, str] = {}
    for raw in lines:
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        doc = json.loads(raw)
        d = doc.get("data", doc)
        cid, v = str(d.get("id", "")), d.get("v", "")
        if cid not in known:
            print(f"ignoré : création {cid!r} inconnue du pool", file=sys.stderr)
            continue
        if v in VALID:
            out[cid] = v
    return dict(sorted(out.items(), key=lambda kv: int(kv[0])))


def manquantes(choices: dict[str, str]) -> dict[str, list[str]]:
    """{fichier pack du Studio: [numéros]} pour les ❤️ dont l'image n'est pas encore dans le dépôt."""
    out: dict[str, list[str]] = {}
    for c in json.loads(POOL.read_text())["creations"]:
        if choices.get(str(c["id"])) == "like" and c.get("pack") and not (ROOT / c["image"]).exists():
            out.setdefault(c["pack"], []).append(str(c["id"]))
    return out


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    src = open(argv[0], encoding="utf-8") if argv else sys.stdin
    try:
        choices = parse(src)
    except (ValueError, KeyError) as exc:
        print(f"entrée invalide : {exc}", file=sys.stderr)
        return 1
    for pack, ids in sorted(manquantes(choices).items()):
        print(f"IMAGE_A_COPIER {pack} : {', '.join(ids)}")
    old = json.loads(CHOICES.read_text()).get("choices", {}) if CHOICES.exists() else {}
    if old == choices:
        print("choix du Studio inchangés")
        return 0
    CHOICES.write_text(json.dumps({
        "updated": datetime.now(ZoneInfo("Europe/Paris")).isoformat(timespec="seconds"),
        "source": "Studio pub (base « choix »), synchronisé par la tâche planifiée de Claude",
        "choices": choices}, ensure_ascii=False, indent=1) + "\n")
    likes = [k for k, v in choices.items() if v == "like"]
    print(f"choices.json mis à jour : {len(likes)} ❤️ ({', '.join(likes)})")
    return 10


if __name__ == "__main__":
    sys.exit(main())
