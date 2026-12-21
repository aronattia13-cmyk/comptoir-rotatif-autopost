"""Crée les bibliothèques séparées et l'archive à partir de l'état réel d'AutoPost.

- lit data/history.json et tous les plannings passés (historique git) ; ne les modifie pas ;
- archive tous les posts déjà envoyés, avec légende, liens et empreinte de l'image ;
- liste les posts et stories standard déjà validés. Les ❤️ du Studio s'y ajoutent d'eux-mêmes ;
- relançable sans risque : l'archive n'est jamais réduite.
À relancer juste avant la mise en service, pour partir de l'état du jour.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from comptoir import bibliotheque as b, build, studio  # noqa: E402
from comptoir.history import History  # noqa: E402

# Décisions de David (21/12/2026)
PAUSE = [{"family": "product", "reference": "pour-kavo-piece-a-main-a-fiber-optique-multiflex-460-coupleu",
          "raison": "prix affiché périmé (99,99 € au lieu de 119,99 €)"}]


def plannings() -> list[dict]:
    """Dernière version connue de chaque créneau, dans tout l'historique du dépôt."""
    git = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout
    vus = {}
    for c in reversed(git("log", "--format=%H", "--", "data/queue.json").split()):
        for q in json.loads(git("show", f"{c}:data/queue.json")):
            vus[q["uid"]] = q
    return list(vus.values())


def main():
    h = History.load()
    file = plannings()
    for q in file:                                   # premiers posts : empreinte jamais enregistrée
        img = (q.get("payload") or {}).get("image")
        if img and not q["payload"].get("image_sha256") and (ROOT / img).exists():
            q["payload"]["image_sha256"] = build.file_sha256(ROOT / img)
    b.archiver(h, file)
    archives = {p["cle"] for p in b.lire_archive()}
    bib = {"post": {}, "story": {}}
    for e in h.entries:
        if e.status not in ("planned", "published") or studio.is_studio(e.layout) or e.family not in ("product", "service"):
            continue
        k = b.cle_de(e)
        if e.surface == "post" and k in archives:
            continue
        bib[e.surface].setdefault(k, {"family": e.family, "reference": e.reference, "layout": e.layout, "subject": e.subject})
    notes = {"post": "Posts standard validés et jamais publiés au 21/12/2026. Une fois publiés, ils passent dans "
                     "data/archives/posts.json. Les 14 variantes jamais créées sont abandonnées.",
             "story": "Stories standard validées au 21/12/2026, réutilisables. Les stories ❤️ du Studio s'y ajoutent."}
    for s, path in (("post", b.POSTS), ("story", b.STORIES)):
        path.parent.mkdir(parents=True, exist_ok=True)
        d = {"note": notes[s], "pieces": list(bib[s].values())}
        if s == "story":
            d["en_pause"] = PAUSE
        path.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n")
    print(f"archive : {len(archives)} créations, {len(b.lire_archive())} posts ; "
          f"posts standard : {len(bib['post'])} ; stories standard : {len(bib['story'])}")


if __name__ == "__main__":
    main()
