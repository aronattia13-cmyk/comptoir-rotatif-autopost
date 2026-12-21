"""Bibliothèque Studio pub : les créations ❤️ sont des visuels supplémentaires dans la rotation
AutoPost habituelle (mêmes créneaux, mêmes produits, même règle anti-répétition)."""
import copy
import json
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image

from comptoir import blog, build, checks, planner, publisher, run, studio
from comptoir.catalog import Product
from comptoir.history import Entry, History

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = json.loads((ROOT / "config" / "settings.json").read_text())
SETTINGS.pop("bibliotheques", None)      # ancien fonctionnement (retour arrière) ; le nouveau : test_bibliotheques.py
OFF = {**SETTINGS, "studio": {"enabled": False}}
START = date(2026, 12, 14)
LIKES = {2: "like", 3: "like", 4: "like", 13: "like", 14: "like", 15: "like", 17: "like", 18: "like"}


def live_products():
    """Catalogue réel enregistré (prix identiques à ceux affichés sur les créations)."""
    out = []
    for d in json.loads((ROOT / "tests" / "fixtures" / "etat_2026-12-21" / "catalog.json").read_text())["products"]:
        d = dict(d)
        d["price"] = Decimal(d["price"])
        d["compare_at_price"] = Decimal(d["compare_at_price"]) if d.get("compare_at_price") else None
        out.append(Product(**d))
    return out


@pytest.fixture
def products():
    return live_products()


@pytest.fixture
def articles():
    arts = blog.from_dicts(json.loads((ROOT / "tests" / "fixtures" / "etat_2026-12-21" / "articles.json").read_text()))
    for a in arts:
        a.url_ok = True
    return arts


@pytest.fixture(autouse=True)
def _build_in_tmp(tmp_path, monkeypatch):
    """Les rendus des tests vont dans un dossier temporaire, jamais dans site/."""
    monkeypatch.setattr(build, "ROOT", tmp_path)


def with_choices(monkeypatch, choices):
    monkeypatch.setattr(studio, "load_choices", lambda path=None: dict(choices))


def year(products, articles, settings=SETTINGS, weeks=52):
    return planner.simulate(products, articles, History([]), START, weeks, settings=settings)


def studio_items(items):
    return [i for i in items if studio.is_studio(i.layout)]


# ------------------------------------------------------------ bibliothèque
def test_les_favoris_entrent_dans_la_rotation_et_sont_recycles(monkeypatch, products, articles):
    with_choices(monkeypatch, LIKES)
    used = Counter(studio.studio_id(i.layout) for i in studio_items(year(products, articles)))
    assert set(used) == set(LIKES), used                  # chaque ❤️ est utilisé…
    assert all(n >= 2 for n in used.values()), used       # … et republié au fil de l'année


def test_refus_neutres_et_non_juges_jamais_utilises(monkeypatch, products, articles):
    choices = dict(LIKES)
    choices.update({1: "dislike", 5: "neutral", 21: "dislike", 22: "neutral"})
    with_choices(monkeypatch, choices)
    used = {studio.studio_id(i.layout) for i in studio_items(year(products, articles))}
    assert used <= set(LIKES)
    with_choices(monkeypatch, {1: "dislike", 2: "neutral", 3: "dislike"})
    assert not studio_items(year(products, articles, weeks=12))


def test_rotation_horaires_et_frequence_inchanges(monkeypatch, products, articles):
    """Mêmes créneaux, mêmes horaires, même nombre de publications et même répartition des contenus :
    la bibliothèque s'agrandit, l'algorithme de rotation reste celui d'AutoPost."""
    with_choices(monkeypatch, LIKES)
    a = year(products, articles, weeks=26)
    b = year(products, articles, settings=OFF, weeks=26)
    assert [(i.uid, i.time, i.surface, i.facebook) for i in a] == [(i.uid, i.time, i.surface, i.facebook) for i in b]
    for x, y in zip(a, b):                  # contenu identique sauf là où l'un des deux n'avait rien d'inédit
        if x.status == y.status == "planned":
            assert x.family == y.family, x.uid
    # une bibliothèque plus riche ne crée jamais de créneau vide supplémentaire
    assert sum(i.status == "planned" for i in a) >= sum(i.status == "planned" for i in b)
    assert studio_items(a) and not studio_items(b)


def test_regle_anti_repetition_identique(monkeypatch, products, articles):
    with_choices(monkeypatch, LIKES)
    gap = SETTINGS["cooldown_days"]["same_visual"]
    last = {}
    for i in year(products, articles):
        if studio.is_studio(i.layout):
            k = (i.reference, i.surface, i.layout)
            if k in last:
                assert (date.fromisoformat(i.date) - last[k]).days >= gap, i.uid
            last[k] = date.fromisoformat(i.date)


def test_le_favori_correspond_au_produit_et_au_format(monkeypatch, products, articles):
    with_choices(monkeypatch, LIKES)
    pool = studio.load_pool()
    for i in studio_items(year(products, articles, weeks=12)):
        c = pool[studio.studio_id(i.layout)]
        assert c.main == i.reference and c.surface == i.surface
        assert i.photo_url == c.image and i.photo_source == "studio"


def test_nouveaux_favoris_enrichissent_la_bibliotheque(monkeypatch, products):
    with_choices(monkeypatch, LIKES)
    before = sum(len(v) for v in studio.library(SETTINGS, products).values())
    with_choices(monkeypatch, {**LIKES, 22: "like", 28: "like", 31: "like"})
    after = studio.library(SETTINGS, products)
    assert sum(len(v) for v in after.values()) == before + 3
    assert "studio-22" in after[("turbine", "post")]


def test_prix_modifie_favori_ecarte(monkeypatch, products, articles):
    with_choices(monkeypatch, LIKES)
    next(x for x in products if x.handle == "turbine").price = Decimal("599.99")
    pool = studio.load_pool()
    for i in studio_items(year(products, articles, weeks=12)):
        assert "turbine" not in {sp["handle"] for sp in pool[studio.studio_id(i.layout)].products}


def test_studio_desactive(monkeypatch, products):
    with_choices(monkeypatch, LIKES)
    assert studio.library(OFF, products) == {}


# ------------------------------------------------------------ contrôle avant publication
def test_controle_avant_publication(products):
    q = {"layout": "studio-18", "surface": "story", "reference": "turbine"}
    assert studio.check_item_errors(q, products, choices=LIKES) == []
    assert studio.check_item_errors(q, products, choices={18: "dislike"})
    assert studio.check_item_errors(q, products, choices={18: "neutral"})
    assert studio.check_item_errors(q, products, choices={})
    bad = copy.deepcopy(products)
    next(x for x in bad if x.handle == "turbine").price = Decimal("1.00")
    errs = studio.check_item_errors(q, bad, choices=LIKES)
    assert errs and not checks.needs_regeneration(errs)            # bloqué, jamais redessiné
    assert studio.check_item_errors({**q, "surface": "post"}, products, choices=LIKES)


def _item(products, articles, tmp_path, cid, surface, day="2026-12-17"):
    c = studio.load_pool()[cid]
    p = next(x for x in products if x.handle == c.main)
    slot = "thu-post" if surface == "post" else "thu-story"
    it = planner.PlanItem(uid=f"{day}-{slot}", date=day, time="09:30" if surface == "post" else "16:30",
                          slot=slot, family="product", surface=surface, facebook=surface == "post")
    planner.Planner(products, articles, History([]), settings=SETTINGS)._fill_product(it, p, c.layout)
    build.build_item(it, products, articles, out_dir=tmp_path)
    return it


def test_rendu_post_studio(tmp_path, products, articles):
    it = _item(products, articles, tmp_path, 2, "post")
    assert Image.open(tmp_path / f"{it.uid}.jpg").size == (1080, 1080)
    assert it.payload["format"] == "square" and it.payload["design"] == "studio"
    ig, fb = it.payload["caption_instagram"], it.payload["caption_facebook"]
    assert "779,99" in ig and "soit 156 € l'unité" in ig and "#contreangle" in ig
    assert "https://lecomptoirdurotatif.com/products/" in fb and "#" not in fb
    assert publisher._fmt(it.payload, False) == "square"
    assert publisher._fmt({"format": "portrait"}, False) == "portrait"
    assert publisher._fmt({}, True) == "story"
    assert checks.check_item(it, products, verify_urls=False) == []


def test_rendu_story_studio(monkeypatch, tmp_path, products, articles):
    with_choices(monkeypatch, LIKES)
    it = _item(products, articles, tmp_path, 18, "story")
    assert Image.open(tmp_path / f"{it.uid}.jpg").size == (1080, 1920)
    assert it.payload["caption_instagram"] == "" and it.payload["caption_facebook"] == ""


def test_legende_multi_produits(products):
    ig = studio.caption(studio.load_pool()[4], products, "instagram", "x")
    assert ig.startswith("Le plateau rotatif, au complet.")
    assert all(p in ig for p in ("549,99", "779,99", "529,99"))


# ------------------------------------------------------------ changement d'avis avant publication
def test_favori_retire_le_creneau_reprend_un_visuel_standard(monkeypatch, tmp_path, products, articles):
    with_choices(monkeypatch, LIKES)
    it = _item(products, articles, tmp_path, 3, "post")
    q = it.to_dict()
    e = Entry(uid=it.uid, date=it.date, slot=it.slot, family="product", surface="post",
              subject=it.subject, reference=it.reference, layout=it.layout)
    p = next(x for x in products if x.handle == it.reference)
    orig = build.build_item
    monkeypatch.setattr(build, "build_item", lambda x, *a, **k: orig(x, *a, **{**k, "out_dir": tmp_path}))
    assert not run.studio_fallback(q, e, p, products, articles, History([e]))      # toujours ❤️
    with_choices(monkeypatch, {3: "dislike"})
    assert run.studio_fallback(q, e, p, products, articles, History([e]))
    assert q["layout"] in planner.PRODUCT_LAYOUTS and e.layout == q["layout"]
    assert q["uid"] == it.uid and q["reference"] == it.reference and q["time"] == it.time
    assert q["payload"]["design"] == "A"


def test_prix_change_le_creneau_reprend_un_visuel_standard(monkeypatch, tmp_path, products, articles):
    with_choices(monkeypatch, LIKES)
    it = _item(products, articles, tmp_path, 18, "story")
    q = it.to_dict()
    changed = copy.deepcopy(products)
    p = next(x for x in changed if x.handle == "turbine")
    p.price = Decimal("600.00")
    orig = build.build_item
    monkeypatch.setattr(build, "build_item", lambda x, *a, **k: orig(x, *a, **{**k, "out_dir": tmp_path}))
    assert run.studio_fallback(q, None, p, changed, articles, History([]))
    assert q["layout"] in planner.PRODUCT_LAYOUTS and q["price"] == "600.00"
