"""Studio pub → AutoPost.

Le Studio (page de sélection) enregistre les choix de David : like / dislike / neutral.
Une tâche planifiée de Claude recopie ces choix dans data/studio/choices.json ; les
créations elles-mêmes (image + produits affichés) sont dans data/studio/pool.json.

Règles (non négociables) :
- seule une création « like » peut être programmée ; dislike, neutral ou non jugée : jamais ;
- une création Studio REMPLACE un créneau produit, elle ne s'ajoute jamais (même nombre de publications) ;
- elle n'est utilisée que si TOUS les produits qu'elle affiche existent, sont disponibles et ont
  exactement le prix affiché sur le visuel (sinon : visuel standard A à la place, jamais de régénération) ;
- une même création au plus une fois par `studio.cooldown_days` jours ;
- alternance : pas la même famille de produits que la veille / le jour même (règle AutoPost).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POOL = ROOT / "data" / "studio" / "pool.json"
CHOICES = ROOT / "data" / "studio" / "choices.json"
PREFIX = "studio-"
VALID = {"like", "dislike", "neutral"}


@dataclass
class Creation:
    id: int
    surface: str
    image: str
    products: list[dict]
    direction: str = ""
    concept: str = ""
    caption: dict = field(default_factory=dict)

    @property
    def layout(self) -> str:
        return f"{PREFIX}{self.id:02d}"

    @property
    def main(self) -> str:
        return self.products[0]["handle"]


def is_studio(layout: str | None) -> bool:
    return bool(layout) and layout.startswith(PREFIX)


def studio_id(layout: str) -> int:
    return int(layout[len(PREFIX):])


def load_pool(path: Path = POOL) -> dict[int, Creation]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text())
    out = {}
    for c in raw.get("creations", []):
        if c.get("surface") not in ("post", "story") or not c.get("products"):
            continue
        out[int(c["id"])] = Creation(id=int(c["id"]), surface=c["surface"], image=c["image"],
                                     products=c["products"], direction=c.get("direction", ""),
                                     concept=c.get("concept", ""), caption=c.get("caption") or {})
    return out


def load_choices(path: Path = CHOICES) -> dict[int, str]:
    """{id: like|dislike|neutral}. Toute valeur inconnue est ignorée (= non jugée)."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text()).get("choices", {})
    return {int(k): v for k, v in raw.items() if v in VALID}


def liked(cid: int, choices: dict[int, str]) -> bool:
    return choices.get(cid) == "like"


def price_errors(c: Creation, catalog) -> list[str]:
    """Écarts entre le visuel et Shopify (produit absent / indisponible / prix ou lot différent)."""
    errs = []
    for sp in c.products:
        p = next((x for x in catalog if x.handle == sp["handle"]), None)
        if p is None:
            errs.append(f"{sp['handle']} absent du catalogue Shopify")
        elif not p.available:
            errs.append(f"{p.display_name} indisponible")
        elif p.price != Decimal(str(sp["price"])) or p.lot_size != int(sp["lot"]):
            errs.append(f"{p.display_name} : prix Shopify {p.price} € au lieu de {sp['price']} € affiché")
    return errs


def eligible(c: Creation, choices, catalog) -> bool:
    return liked(c.id, choices) and not price_errors(c, catalog) and (ROOT / c.image).exists()


def settings(s: dict) -> dict:
    st = s.get("studio") or {}
    # Jamais plus court que la règle AutoPost « même visuel » (cooldown_days.same_visual).
    cd = max(st.get("cooldown_days", 30), (s.get("cooldown_days") or {}).get("same_visual", 0))
    return {"enabled": st.get("enabled", False), "cooldown_days": cd,
            "pins": st.get("pins") or {}}


def families_of(c: Creation, catalog, families: dict, product_family) -> set[str]:
    out = set()
    for sp in c.products:
        p = next((x for x in catalog if x.handle == sp["handle"]), None)
        f = product_family(p, families) if p else None
        if f:
            out.add(f)
    return out


def used_recently(history, cid: int, today: date, days: int, exclude_uid: str | None = None) -> bool:
    lay = f"{PREFIX}{cid:02d}"
    for e in history.entries:
        if e.layout != lay or e.status in ("missed", "skipped") or e.uid == exclude_uid:
            continue
        if abs((today - date.fromisoformat(e.date)).days) < days:
            return True
    return False


def family_days_blocked(planner, day: date, exclude_uid: str | None = None) -> set[str]:
    """Familles déjà présentes la veille ou le jour même (hors créneau `exclude_uid`)."""
    from .planner import product_family
    out = set()
    for e in planner.h.entries:
        if e.family != "product" or e.status in ("missed", "skipped") or e.uid == exclude_uid:
            continue
        if e.date not in (day.isoformat(), (day - timedelta(days=1)).isoformat()):
            continue
        p = next((x for x in planner.all_products if x.handle == e.reference), None)
        f = product_family(p, planner.families) if p else None
        if f:
            out.add(f)
    return out


def pinned_families(planner, day: date) -> set[str]:
    """Familles réservées par des créneaux Studio validés le jour même ou le lendemain :
    la rotation standard les évite pour que le calendrier validé reste tenable."""
    st = settings(planner.s)
    if not st["enabled"] or not st["pins"]:
        return set()
    from .planner import product_family
    pool = load_pool()
    days = {day.isoformat(), (day + timedelta(days=1)).isoformat()}
    out = set()
    for uid, cid in st["pins"].items():
        c = pool.get(int(cid))
        if c and uid[:10] in days:
            fams = families_of(c, planner.all_products, planner.families, product_family)
            if len(fams) == 1:
                out |= fams
    return out


def entry_families(e, planner) -> set[str]:
    """Familles montrées par une entrée d'historique (toutes celles d'une création Studio)."""
    from .planner import product_family
    if is_studio(e.layout):
        c = load_pool().get(studio_id(e.layout))
        if c:
            return families_of(c, planner.all_products, planner.families, product_family)
    p = next((x for x in planner.all_products if x.handle == e.reference), None)
    f = product_family(p, planner.families) if p else None
    return {f} if f else set()


def pick(planner, day: date, surface: str, uid: str, pool=None, choices=None, need: set | None = None) -> Creation | None:
    """Création ❤️ pour ce créneau produit, ou None (AutoPost garde son visuel standard)."""
    st = settings(planner.s)
    if not st["enabled"]:
        return None
    pool = load_pool() if pool is None else pool
    choices = load_choices() if choices is None else choices
    pins = {k: int(v) for k, v in st["pins"].items()}
    from .planner import product_family                     # import local : pas de cycle
    if uid in pins:                                         # créneau validé nommément par David
        c = pool.get(pins[uid])
        if not (c and c.surface == surface and eligible(c, choices, planner.all_products)
                and not used_recently(planner.h, c.id, day, st["cooldown_days"], exclude_uid=uid)):
            return None
        fams = families_of(c, planner.all_products, planner.families, product_family)
        if len(fams) == 1 and fams & family_days_blocked(planner, day, exclude_uid=uid):
            return None                                     # jamais la même famille que la veille / le jour même
        return c
    reserved = {cid for u, cid in pins.items() if u[:10] >= day.isoformat()}
    blocked = {f for f in planner.families
               if any(d in (day, day - timedelta(days=1)) for d in planner._family_days(f, day))}
    multi_yesterday = any(is_studio(e.layout) and e.surface == surface and e.status not in ("missed", "skipped")
                          and e.date == (day - timedelta(days=1)).isoformat()
                          and len(families_of(pool[studio_id(e.layout)], planner.all_products, planner.families,
                                              product_family)) > 1
                          for e in planner.h.entries if is_studio(e.layout) and studio_id(e.layout) in pool)
    cands = []
    for c in pool.values():
        if c.surface != surface or c.id in reserved or not eligible(c, choices, planner.all_products):
            continue
        if used_recently(planner.h, c.id, day, st["cooldown_days"]):
            continue
        fams = families_of(c, planner.all_products, planner.families, product_family)
        if need and not (fams & need):
            continue                      # la rotation doit montrer cette famille cette semaine
        if len(fams) <= 1:
            if fams & blocked:
                continue
        elif multi_yesterday:
            continue
        last = planner.h.last_date(layout=c.layout) or date(2000, 1, 1)
        cands.append((last, c.id, c))
    return min(cands)[2] if cands else None


def fill(item, c: Creation, catalog):
    """Transforme un créneau produit en publication Studio (famille « product » conservée :
    la répartition éditoriale et la rotation des familles restent exactes)."""
    from .planner import model_key
    p = next(x for x in catalog if x.handle == c.main)
    item.family = "product"
    item.subject, item.reference, item.category = model_key(p), p.handle, p.category
    item.price, item.lot_size, item.title, item.url = str(p.price), p.lot_size, p.display_name, p.url
    item.photo_url, item.photo_source, item.layout = c.image, "studio", c.layout
    item.reason = ""
    item.payload = {}
    return item


# ------------------------------------------------------------------ légendes
def _unit(price: Decimal, lot: int) -> str:
    u = (price / lot).quantize(Decimal("0.01"))
    from .catalog import format_price
    s = format_price(u)
    return s.replace(",00\u00a0€", "\u00a0€").replace(",00 €", " €")


def caption(c: Creation, catalog, platform: str, seed: str) -> str:
    """Légende factuelle construite avec les prix Shopify du moment (identiques au visuel)."""
    from . import captions as cap
    from .catalog import format_price
    prods = [next(x for x in catalog if x.handle == sp["handle"]) for sp in c.products]
    o = c.caption or {}
    lines: list[str] = []
    if len(prods) == 1:
        p = prods[0]
        lines.append(o.get("title") or p.display_name)
        unit = f" (soit {_unit(p.price, p.lot_size)} l'unité)" if p.lot_size > 1 else ""
        lot = "À l'unité" if p.lot_size == 1 else f"Lot de {p.lot_size}"
        lines += [f"{lot} — {format_price(p.price)}{unit}", ""]
        lines.append(o.get("headline") or cap.pick(cap.PRODUCT_OPENERS, seed + "o"))
        lines.append(cap.LOT_LINES["single"] if p.lot_size == 1 else cap.LOT_LINES["lot"].format(n=p.lot_size))
        url = p.url
    else:
        lines.append(o.get("title") or "Notre sélection d'instruments rotatifs.")
        for p in prods:
            lot = "à l'unité" if p.lot_size == 1 else f"lot de {p.lot_size}"
            lines.append(f"{p.display_name} — {lot} : {format_price(p.price)}")
        lines += ["", o.get("headline") or "Pour compléter l'équipement de votre cabinet."]
        url = cap.STORE_URL
    lines.append("")
    if platform == "facebook":
        lines.append(f"Fiche produit : {url}" if url != cap.STORE_URL else f"Boutique : {url}")
    else:
        lines.append(o.get("cta") or cap.pick(cap.PRODUCT_CTA_IG, seed + "c"))
        cats = []
        for p in prods:
            if p.category not in cats:
                cats.append(p.category)
        lines += ["", cap.tags(*cats)]
    return "\n".join(lines)


# ------------------------------------------------------------- réconciliation
def check_item_errors(q: dict, catalog, pool=None, choices=None) -> list[str]:
    """Contrôle avant publication d'un créneau Studio. Aucun message ne contient « régénérer » :
    une création Studio n'est jamais régénérée, elle est bloquée (et remplacée en amont par refresh)."""
    pool = load_pool() if pool is None else pool
    choices = load_choices() if choices is None else choices
    cid = studio_id(q["layout"])
    c = pool.get(cid)
    if c is None:
        return [f"création Studio n°{cid:02d} introuvable"]
    errs = []
    if not liked(cid, choices):
        errs.append(f"création Studio n°{cid:02d} n'est plus marquée ❤️ : publication interdite")
    errs += [f"création Studio n°{cid:02d} : {e}" for e in price_errors(c, catalog)]
    if c.surface != q["surface"]:
        errs.append(f"création Studio n°{cid:02d} : format {c.surface} sur un créneau {q['surface']}")
    return errs
