import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest


FIXTURE = Path(__file__).parent / "fixtures" / "etat_2026-12-21"


@pytest.fixture(scope="session")
def images_studio(tmp_path_factory):
    """Images factices des créations du Studio : les vraies quittent le dépôt une fois publiées ou refusées."""
    import json
    from PIL import Image
    d = tmp_path_factory.mktemp("studio")
    for c in json.loads((FIXTURE / "studio" / "pool.json").read_text())["creations"]:
        i = int(c["id"])
        im = Image.new("RGB", (1080, 1920 if c["surface"] == "story" else 1080), (i * 5 % 256, i * 11 % 256, i * 23 % 256))
        im.save(d / f"{i:02d}.jpg")
    return d


@pytest.fixture(autouse=True)
def _isolate_state(tmp_path, monkeypatch, images_studio):
    """Tests must never read or write the real repository state: data/ files
    and config/LIVE_ENABLED are replaced by temporary ones. By default the
    LIVE flag is ABSENT; tests that need it create it in tmp_path."""
    import json
    import os
    import shutil
    from comptoir import bibliotheque, history, planner, run, studio, whatsapp
    pool = tmp_path / "depot" / "data" / "studio"
    (pool / "pool").mkdir(parents=True)
    for f in images_studio.iterdir():
        os.link(f, pool / "pool" / f.name)
    shutil.copy(FIXTURE / "studio" / "pool.json", pool / "pool.json")
    monkeypatch.setattr(studio, "ROOT", tmp_path / "depot")
    monkeypatch.setattr(studio, "POOL", pool / "pool.json")
    for nom in ("POSTS", "STORIES"):
        shutil.copy(FIXTURE / "bibliotheque" / f"{nom.lower()}.json", tmp_path / f"{nom.lower()}.json")
        monkeypatch.setattr(bibliotheque, nom, tmp_path / f"{nom.lower()}.json")
    # Par défaut : ancien fonctionnement. test_bibliotheques.py active le nouveau explicitement.
    settings = json.loads(planner.SETTINGS.read_text())
    settings.pop("bibliotheques", None)
    (tmp_path / "settings.json").write_text(json.dumps(settings))
    monkeypatch.setattr(planner, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(bibliotheque, "ARCHIVE", tmp_path / "archives" / "posts.json")
    monkeypatch.delenv("AUTOPOST_PERSIST", raising=False)
    monkeypatch.delenv("WHATSAPP_NUMBER", raising=False)
    monkeypatch.setattr(whatsapp, "SETTINGS", tmp_path / "sans_numero.json")
    monkeypatch.setattr(run, "LIVE_FLAG", tmp_path / "LIVE_ENABLED")
    monkeypatch.setattr(run, "LOG", tmp_path / "log.jsonl")
    monkeypatch.setattr(run, "QUEUE", tmp_path / "queue.json")
    monkeypatch.setattr(history, "HISTORY_FILE", tmp_path / "history.json")
