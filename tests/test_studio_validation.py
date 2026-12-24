"""Du ❤️ dans le Studio à AutoPost : seules les créations validées arrivent dans le dépôt et la rotation."""
import base64
import hashlib
import io
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import studio_images  # noqa: E402
import studio_sync  # noqa: E402
from comptoir import publisher, studio  # noqa: E402

POOL = json.loads((ROOT / "data/studio/pool.json").read_text())["creations"]


def jpeg(taille, couleur):
    b = io.BytesIO()
    Image.new("RGB", taille, couleur).save(b, "JPEG")
    return b.getvalue()


@pytest.fixture
def depot(tmp_path, monkeypatch):
    im = {"90": jpeg((1080, 1350), "red"), "91": jpeg((1080, 1920), "blue"), "92": jpeg((1080, 1350), "green")}
    pool = [{"id": int(k), "surface": "story" if k == "91" else "post", "image": f"pool/{k}.jpg", "pack": "pack/01.json",
             "products": [{"handle": "turbine", "price": "549.99", "lot": 5}], "sha256": hashlib.sha256(v).hexdigest()}
            for k, v in im.items()]
    (tmp_path / "pool").mkdir()
    (tmp_path / "pool.json").write_text(json.dumps({"creations": pool}))
    (tmp_path / "pack.json").write_text(json.dumps({k: base64.b64encode(v).decode() for k, v in im.items()}))
    for m in (studio_sync, studio_images):
        monkeypatch.setattr(m, "ROOT", tmp_path)
        monkeypatch.setattr(m, "POOL", tmp_path / "pool.json")
        monkeypatch.setattr(m, "CHOICES", tmp_path / "choices.json")
    monkeypatch.setattr(studio_sync, "ARCHIVE", tmp_path / "archive.json")
    return tmp_path


def choisir(d, **k):
    (d / "choix.jsonl").write_text("\n".join(json.dumps({"data": {"id": int(i[1:]), "v": v}}) for i, v in k.items()))
    return studio_sync.main([str(d / "choix.jsonl")])


def test_seules_les_creations_aimees_sont_copiees(depot, capsys):
    assert choisir(depot, c90="like", c91="dislike", c92="") == 10
    assert "IMAGE_A_COPIER pack/01.json : 90" in capsys.readouterr().out
    assert studio_images.main([str(depot / "pack.json")]) == 10
    assert [p.name for p in (depot / "pool").iterdir()] == ["90.jpg"]
    assert studio_images.main([str(depot / "pack.json")]) == 0          # relance sans effet


def test_image_differente_de_celle_validee_refusee(depot):
    choisir(depot, c90="like")
    faux = {"90": base64.b64encode(jpeg((1080, 1350), "yellow")).decode()}
    (depot / "pack.json").write_text(json.dumps(faux))
    assert studio_images.main([str(depot / "pack.json")]) == 1 and not list((depot / "pool").iterdir())


def test_changement_d_avis_retire_la_creation(depot):
    choisir(depot, c90="like")
    assert choisir(depot, c90="dislike") == 10
    assert json.loads((depot / "choices.json").read_text())["choices"] == {"90": "dislike"}


def test_serie_5_complete_et_prix_exacts():
    s5 = [c for c in POOL if 45 <= c["id"] <= 244]
    assert len([c for c in s5 if c["surface"] == "post"]) == len([c for c in s5 if c["surface"] == "story"]) == 100
    assert len({c["sha256"] for c in s5}) == 200 and all(len(c["products"]) == 1 and c["pack"] for c in s5)


def test_aucune_creation_non_validee_dans_le_depot():
    choix = json.loads((ROOT / "data/studio/choices.json").read_text())["choices"]
    for c in POOL:
        if c["id"] >= 45 and (ROOT / c["image"]).exists():
            assert choix.get(str(c["id"])) in ("like", "dislike"), c["id"]    # refusée après coup : reste inutilisée


def test_post_studio_portrait(tmp_path, monkeypatch):
    from comptoir import build, planner
    from test_studio import live_products
    prods = live_products()
    c = {k: v for k, v in next(c for c in POOL if c["id"] == 45).items() if k != "retire"}
    (tmp_path / "pool45.json").write_text(json.dumps({"creations": [c]}))
    monkeypatch.setattr(studio, "POOL", tmp_path / "pool45.json")
    (tmp_path / "data/studio/pool").mkdir(parents=True)
    (tmp_path / c["image"]).write_bytes(jpeg((1080, 1350), "white"))
    monkeypatch.setattr(studio, "ROOT", tmp_path)
    monkeypatch.setattr(build, "ROOT", tmp_path)
    p = next(x for x in prods if x.handle == c["products"][0]["handle"])
    it = planner.PlanItem(uid="2027-01-04-mon-post", date="2027-01-04", time="09:30", slot="mon-post", family="product",
                          surface="post", facebook=True, reference=p.handle, layout="studio-45", price=str(p.price),
                          lot_size=p.lot_size, title=p.display_name, url=p.url)
    build.build_item(it, prods, [], out_dir=tmp_path)
    assert it.payload["format"] == "portrait" and publisher._fmt(it.payload, False) == "portrait"
    assert f"Lot de {p.lot_size}" in it.payload["caption_instagram"] and "l'unité" in it.payload["caption_instagram"]
    assert studio.check_item_errors({"layout": "studio-45", "surface": "post", "reference": p.handle}, prods, choices={45: "like"}) == []
    assert studio.check_item_errors({"layout": "studio-45", "surface": "post", "reference": p.handle}, prods, choices={})


def test_publiee_masquee_et_refusee_supprimee(depot, monkeypatch, capsys):
    monkeypatch.setattr(studio_sync, "ARCHIVE", depot / "archive.json")
    (depot / "archive.json").write_text(json.dumps({"posts": [{"cle": "studio-90", "uid": "x", "statut": "published"}]}))
    (depot / "pool" / "92.jpg").write_bytes(b"x")
    choisir(depot, c90="like", c92="dislike")
    out = capsys.readouterr().out
    assert "PUBLIE_A_MASQUER c90" in out and "PUBLIE_A_MASQUER c92" not in out
    assert not (depot / "pool" / "92.jpg").exists()


# ------------------------------------------------------------ créations sans produit ni prix (gravure, article, conseil)
@pytest.fixture
def themes(tmp_path, monkeypatch):
    from comptoir import whatsapp
    monkeypatch.delenv("WHATSAPP_NUMBER", raising=False)
    monkeypatch.setattr(whatsapp, "SETTINGS", tmp_path / "vide.json")
    base = {"surface": "post", "products": []}
    pool = [{**base, "id": 90, "theme": "gravure", "image": "90.jpg", "caption": {"title": "À moi.", "texte": "Gravez."}},
            {**base, "id": 91, "theme": "article", "image": "91.jpg", "caption": {"title": "Flux", "texte": "Lisez.", "url": "https://x/a"}},
            {**base, "id": 92, "theme": "conseil", "image": "92.jpg", "caption": {"title": "Purge", "texte": "Purgez."}},
            {**base, "id": 93, "theme": "conseil", "image": "93.jpg", "caption": {"title": "Non", "texte": "Non jugé."}},
            {**base, "id": 94, "theme": "inconnu", "image": "94.jpg", "caption": {}}]
    for c in pool:
        (tmp_path / c["image"]).write_bytes(jpeg((1080, 1350), (c["id"], 9, 9)))
    (tmp_path / "p.json").write_text(json.dumps({"creations": pool}))
    monkeypatch.setattr(studio, "ROOT", tmp_path)
    monkeypatch.setattr(studio, "POOL", tmp_path / "p.json")
    monkeypatch.setattr(studio, "load_choices", lambda *a: {90: "like", 91: "like", 92: "like", 94: "like"})
    return tmp_path


def test_creations_sans_produit_planifiees_une_seule_fois(themes, monkeypatch):
    from datetime import date
    from comptoir import bibliotheque, build, checks, planner
    from comptoir.history import History
    from test_studio import live_products
    monkeypatch.setattr(build, "ROOT", themes)
    bibliotheque.POSTS.write_text('{"pieces": []}')
    reglages = json.loads((ROOT / "config" / "settings.json").read_text())
    prods = live_products()

    def dix_jours():
        pl = planner.Planner(prods, [], History([]), settings=reglages)
        return [i for i in pl.plan(date(2027, 1, 4), 10) if i.surface == "post" and i.status == "planned"]

    assert sorted(i.layout for i in dix_jours()) == ["studio-91", "studio-92"]      # gravure : attend le numéro WhatsApp
    monkeypatch.setenv("WHATSAPP_NUMBER", "33612345678")
    posts = dix_jours()
    assert sorted(i.layout for i in posts) == ["studio-90", "studio-91", "studio-92"]
    for i in posts:
        build.build_item(i, prods, [], out_dir=themes / "m")
        assert checks.check_item(i, prods, verify_urls=False) == []
        textes = i.payload["caption_instagram"] + i.payload["caption_facebook"]
        assert "€" not in textes and i.payload["format"] == "portrait"
        if i.layout == "studio-90":
            assert "wa.me/33612345678" in i.payload["caption_facebook"] and "WhatsApp" in i.payload["caption_instagram"]
        if i.layout == "studio-91":
            assert "https://x/a" in i.payload["caption_facebook"]


def test_serie_6_sans_prix_ni_produit():
    s6 = [c for c in POOL if 245 <= c["id"] <= 268]
    assert len(s6) == 24 and all(c["theme"] in studio.THEMES and not c["products"] for c in s6)
    assert not any("€" in json.dumps(c, ensure_ascii=False) for c in s6)
