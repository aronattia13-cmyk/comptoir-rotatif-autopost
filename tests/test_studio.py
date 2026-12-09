"""Studio pub → AutoPost : seules les créations ❤️ sont programmées, en remplacement d'un créneau
produit (jamais en plus), avec les prix Shopify vérifiés, sans doublon ni répétition de famille."""
import copy
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from comptoir import blog, build, catalog, checks, planner, publisher, run, studio
from comptoir.catalog import Product
from comptoir.history import Entry, History

ROOT = Path(__file__).resolve().parents[1]
TZ = ZoneInfo("Europe/Paris")
SETTINGS = json.loads((ROOT / "config" / "settings.json").read_text())
START = date(2026, 12, 11)


def live_products():
    """Catalogue réel enregistré (mêmes prix que ceux affichés sur les créations du Studio)."""
    out = []
    for d in json.loads((ROOT / "data" / "catalog.json").read_text())["products"]:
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
    arts = blog.from_dicts(json.loads((ROOT / "data" / "articles.json").read_text()))
    for a in arts:
        a.url_ok = True
    return arts


@pytest.fixture(autouse=True)
def _build_in_tmp(tmp_path, monkeypatch):
    """Les rendus des tests vont dans un dossier temporaire, jamais dans site/."""
    monkeypatch.setattr(build, "ROOT", tmp_path)


def with_choices(monkeypatch, choices: dict[int, str]):
    monkeypatch.setattr(studio, "load_choices", lambda path=None: dict(choices))


def year(products, articles, settings=SETTINGS, weeks=52):
    return planner.simulate(products, articles, History([]), START, weeks, settings=settings)


LIKES = {2: "like", 3: "like", 4: "like", 13: "like", 14: "like", 15: "like", 17: "like", 18: "like"}


# ------------------------------------------------------------------ éligibilité
def test_seules_les_creations_aimees_sont_programmees(monkeypatch, products, articles):
    choices = dict(LIKES)
    choices.update({1: "dislike", 5: "neutral", 21: "dislike"})          # 6..12 etc. : non jugées
    with_choices(monkeypatch, choices)
    items = year(products, articles)
    used = {studio.studio_id(i.layout) for i in items if studio.is_studio(i.layout)}
    assert used, "aucune création ❤️ programmée"
    assert used <= {k for k, v in choices.items() if v == "like"}


def test_aucune_creation_sans_like(monkeypatch, products, articles):
    with_choices(monkeypatch, {1: "dislike", 2: "neutral", 3: "dislike"})
    items = year(products, articles, weeks=8)
    assert not any(studio.is_studio(i.layout) for i in items)


def test_meme_nombre_de_publications_par_jour(monkeypatch, products, articles):
    """Le Studio remplace des créneaux : jamais plus de publications que de créneaux configurés."""
    with_choices(monkeypatch, LIKES)
    items = year(products, articles, weeks=12)
    per_day = {}
    for i in items:
        per_day.setdefault(i.date, []).append(i)
    slots_per_day = {}
    for s in SETTINGS["weekly_slots"]:
        slots_per_day[s["weekday"]] = slots_per_day.get(s["weekday"], 0) + 1
    for d, its in per_day.items():
        assert len(its) == slots_per_day[date.fromisoformat(d).weekday()]
        assert len({i.uid for i in its}) == len(its)                      # aucun doublon de créneau
    sansstudio = year(products, articles, settings={**SETTINGS, "studio": {"enabled": False}}, weeks=12)
    assert len(items) == len(sansstudio)


def test_pas_de_doublon_rapproche(monkeypatch, products, articles):
    with_choices(monkeypatch, LIKES)
    items = year(products, articles)
    gap = studio.settings(SETTINGS)["cooldown_days"]
    last = {}
    for i in sorted(items, key=lambda x: x.date):
        if studio.is_studio(i.layout):
            if i.layout in last:
                assert (date.fromisoformat(i.date) - last[i.layout]).days >= gap, i.uid
            last[i.layout] = date.fromisoformat(i.date)


def test_jamais_la_meme_famille_deux_jours_de_suite_avec_studio(monkeypatch, products, articles):
    with_choices(monkeypatch, LIKES)
    items = [i for i in year(products, articles, weeks=26) if i.family == "product"]
    fams = SETTINGS["product_families"]

    def fam(i):
        if studio.is_studio(i.layout):
            c = studio.load_pool()[studio.studio_id(i.layout)]
            f = studio.families_of(c, products, fams, planner.product_family)
            return f if len(f) == 1 else set()                            # multi-produits : vitrine
        p = next(x for x in products if x.handle == i.reference)
        return {planner.product_family(p, fams)}
    by_day = {}
    for i in items:
        by_day.setdefault(date.fromisoformat(i.date), set()).update(fam(i))
    for d, f in by_day.items():
        assert not (f & by_day.get(d - timedelta(days=1), set())), d


def test_le_bon_format_sur_le_bon_creneau(monkeypatch, products, articles):
    with_choices(monkeypatch, LIKES)
    pool = studio.load_pool()
    for i in year(products, articles, weeks=12):
        if studio.is_studio(i.layout):
            assert pool[studio.studio_id(i.layout)].surface == i.surface


def test_calendrier_valide_par_david(monkeypatch, products, articles):
    with_choices(monkeypatch, LIKES)
    items = planner.simulate(products, articles, History([]), date(2026, 12, 14), 2, settings=SETTINGS)
    got = {i.uid: i.layout for i in items if studio.is_studio(i.layout)}
    for uid, cid in SETTINGS["studio"]["pins"].items():
        assert got.get(uid) == f"studio-{cid:02d}", uid


# ------------------------------------------------------------------ prix Shopify
def test_prix_modifie_creation_ineligible(monkeypatch, products, articles):
    with_choices(monkeypatch, LIKES)
    p = next(x for x in products if x.handle == "turbine")
    p.price = Decimal("599.99")
    items = year(products, articles, weeks=8)
    pool = studio.load_pool()
    for i in items:
        if studio.is_studio(i.layout):
            assert "turbine" not in {sp["handle"] for sp in pool[studio.studio_id(i.layout)].products}


def test_controle_avant_publication(products):
    q = {"layout": "studio-18", "surface": "story"}
    assert studio.check_item_errors(q, products, choices=LIKES) == []
    assert studio.check_item_errors(q, products, choices={18: "dislike"})
    assert studio.check_item_errors(q, products, choices={})
    bad = copy.deepcopy(products)
    next(x for x in bad if x.handle == "turbine").price = Decimal("1.00")
    errs = studio.check_item_errors(q, bad, choices=LIKES)
    assert errs and not checks.needs_regeneration(errs)            # bloqué, jamais régénéré
    assert studio.check_item_errors({"layout": "studio-18", "surface": "post"}, products, choices=LIKES)


# ------------------------------------------------------------------ rendu
def test_rendu_studio(tmp_path, products, articles):
    it = planner.PlanItem(uid="2026-12-17-thu-post", date="2026-12-17", time="09:30", slot="thu-post",
                          family="product", surface="post", facebook=True)
    studio.fill(it, studio.load_pool()[2], products)
    build.build_item(it, products, articles, out_dir=tmp_path)
    path = tmp_path / f"{it.uid}.jpg"
    im = Image.open(path)
    assert im.size == (1080, 1080) and im.format == "JPEG"
    assert it.payload["format"] == "square" and it.payload["design"] == "studio"
    ig, fb = it.payload["caption_instagram"], it.payload["caption_facebook"]
    assert "779,99" in ig and "soit 156\u00a0€ l'unité" in ig and "#contreangle" in ig and "lien en bio" in ig
    assert "https://lecomptoirdurotatif.com/products/" in fb and "#" not in fb
    assert publisher._fmt(it.payload, False) == "square"
    assert publisher._fmt({"format": "portrait"}, False) == "portrait"
    assert publisher._fmt({}, True) == "story"


def test_story_studio_sans_legende(tmp_path, products, articles):
    it = planner.PlanItem(uid="2026-12-15-tue-story", date="2026-12-15", time="16:30", slot="tue-story",
                          family="product", surface="story", facebook=False)
    studio.fill(it, studio.load_pool()[18], products)
    build.build_item(it, products, articles, out_dir=tmp_path)
    assert Image.open(tmp_path / f"{it.uid}.jpg").size == (1080, 1920)
    assert it.payload["caption_instagram"] == "" and it.payload["caption_facebook"] == ""


def test_legende_multi_produits(products):
    c = studio.load_pool()[4]
    ig = studio.caption(c, products, "instagram", "x")
    for price in ("549,99", "779,99", "529,99"):
        assert price in ig
    assert ig.startswith("Le plateau rotatif, au complet.")


# ------------------------------------------------------------------ réconciliation
def _queue_item(products, articles, uid, day, time, surface, cid, tmp_path):
    it = planner.PlanItem(uid=uid, date=day, time=time, slot=uid[11:], family="product",
                          surface=surface, facebook=surface == "post")
    studio.fill(it, studio.load_pool()[cid], products)
    build.build_item(it, products, articles, out_dir=tmp_path)
    return it


def test_unlike_remplace_le_creneau(monkeypatch, tmp_path, products, articles):
    day = (datetime.now(TZ) + timedelta(days=3)).date().isoformat()
    it = _queue_item(products, articles, f"{day}-xxx-post", day, "09:30", "post", 2, tmp_path)
    q = [it.to_dict()]
    h = History([Entry(uid=it.uid, date=day, slot="xxx-post", family="product", surface="post",
                       subject=it.subject, reference=it.reference, layout=it.layout)])
    with_choices(monkeypatch, {2: "dislike"})
    monkeypatch.setattr(build, "build_item", lambda item, *a, **k: item)
    assert run.studio_reconcile(q, h, products, articles)
    assert not studio.is_studio(q[0]["layout"]) and q[0]["uid"] == it.uid
    assert not studio.is_studio(h.get(it.uid).layout)
    assert len(q) == 1                                                   # remplacé, pas ajouté


def test_prix_change_remplace_le_creneau(monkeypatch, tmp_path, products, articles):
    day = (datetime.now(TZ) + timedelta(days=2)).date().isoformat()
    it = _queue_item(products, articles, f"{day}-xxx-story", day, "16:30", "story", 18, tmp_path)
    q = [it.to_dict()]
    h = History([Entry(uid=it.uid, date=day, slot="xxx-story", family="product", surface="story",
                       subject=it.subject, reference=it.reference, layout=it.layout)])
    with_choices(monkeypatch, LIKES)
    monkeypatch.setattr(build, "build_item", lambda item, *a, **k: item)
    changed = copy.deepcopy(products)
    next(x for x in changed if x.handle == "turbine").price = Decimal("600.00")
    assert run.studio_reconcile(q, h, changed, articles)
    assert q[0]["layout"] != "studio-18"


def test_creneau_publie_jamais_modifie(monkeypatch, tmp_path, products, articles):
    day = (datetime.now(TZ) + timedelta(days=2)).date().isoformat()
    it = _queue_item(products, articles, f"{day}-xxx-post", day, "09:30", "post", 3, tmp_path)
    q = [it.to_dict()]
    e = Entry(uid=it.uid, date=day, slot="xxx-post", family="product", surface="post",
              subject=it.subject, reference=it.reference, layout=it.layout,
              platforms={"instagram": {"status": "published", "id": "1"}})
    with_choices(monkeypatch, {3: "dislike"})
    assert not run.studio_reconcile(q, History([e]), products, articles)
    assert q[0]["layout"] == "studio-03"


def test_creneau_imminent_jamais_modifie(monkeypatch, tmp_path, products, articles):
    now = datetime.now(TZ)
    soon = now + timedelta(minutes=5)
    it = _queue_item(products, articles, f"{soon.date().isoformat()}-xxx-post", soon.date().isoformat(),
                     soon.strftime("%H:%M"), "post", 3, tmp_path)
    q = [it.to_dict()]
    with_choices(monkeypatch, {3: "dislike"})
    assert not run.studio_reconcile(q, History([]), products, articles, now=now)
    # … mais le contrôle avant publication le bloque : jamais publié.
    errs = checks.check_item(planner.PlanItem(**q[0]), products, verify_urls=False)
    assert errs and not checks.needs_regeneration(errs)


def test_pin_applique_a_un_creneau_deja_planifie(monkeypatch, tmp_path, products, articles):
    orig = build.build_item
    monkeypatch.setattr(build, "build_item", lambda it, *a, **k: orig(it, *a, **{**k, "out_dir": tmp_path}))
    day = (datetime.now(TZ) + timedelta(days=4)).date()
    uid = f"{day.isoformat()}-{['mon','tue','wed','thu','fri','sat','sun'][day.weekday()]}-post"
    p = next(x for x in products if x.handle == "connection-satelec-dte")
    it = planner.PlanItem(uid=uid, date=day.isoformat(), time="09:30", slot=uid[11:], family="product",
                          surface="post", facebook=True, subject=planner.model_key(p), reference=p.handle,
                          category=p.category, layout="a-blanc", price=str(p.price), lot_size=p.lot_size)
    q = [it.to_dict()]
    h = History([Entry(uid=uid, date=it.date, slot=it.slot, family="product", surface="post",
                       subject=it.subject, reference=p.handle, layout="a-blanc")])
    s = copy.deepcopy(SETTINGS)
    s["studio"]["pins"] = {uid: 2}
    monkeypatch.setattr(run, "_settings", lambda: s)
    monkeypatch.setattr(planner, "load_json", lambda path: s if path == planner.SETTINGS else {})
    with_choices(monkeypatch, LIKES)
    assert run.studio_reconcile(q, h, products, articles)
    assert q[0]["layout"] == "studio-02" and h.get(uid).layout == "studio-02"
    assert q[0]["payload"]["format"] == "square"
