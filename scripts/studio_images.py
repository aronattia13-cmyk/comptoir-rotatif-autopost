"""Copie dans data/studio/pool/ les images des créations ❤️ (et seulement elles).

Entrée : un ou plusieurs fichiers « pack » du Studio ({numéro: image JPEG en base64}), quel que soit leur nom.
Chaque image est comparée à l'empreinte enregistrée dans pool.json : une image différente de celle que
David a validée est refusée. Code de sortie : 0 = rien à copier, 10 = images copiées, 1 = image refusée.
"""
import base64
import hashlib
import io
import json
import sys

from PIL import Image

from studio_sync import CHOICES, POOL, ROOT


def main(argv=None) -> int:
    fichiers = argv if argv is not None else sys.argv[1:]
    aimees = {k for k, v in json.loads(CHOICES.read_text())["choices"].items() if v == "like"}
    pool = {str(c["id"]): c for c in json.loads(POOL.read_text())["creations"]}
    copiees, refus = [], []
    for f in fichiers:
        for num, b64 in json.loads(open(f, encoding="utf-8").read()).items():
            c = pool.get(num)
            if num not in aimees or not c or c.get("retire") or (ROOT / c["image"]).exists():
                continue
            data = base64.b64decode(b64)
            with Image.open(io.BytesIO(data)) as im:
                bonne = im.format == "JPEG" and im.size == ((1080, 1920) if c["surface"] == "story" else (1080, 1350))
            if hashlib.sha256(data).hexdigest() != c.get("sha256") or not bonne:
                refus.append(num)
                continue
            (ROOT / c["image"]).write_bytes(data)
            copiees.append(num)
    print(f"images copiées : {', '.join(copiees) or 'aucune'}" + (f" ; REFUSÉES : {', '.join(refus)}" if refus else ""))
    return 1 if refus else 10 if copiees else 0


if __name__ == "__main__":
    sys.exit(main())
