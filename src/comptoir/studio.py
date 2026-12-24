"""Bibliothèque Studio pub : les créations ❤️ de David deviennent des visuels AutoPost.

Le Studio (page de sélection) enregistre les choix like / dislike / neutral. Une tâche planifiée
de Claude les recopie dans data/studio/choices.json ; les créations (image + produits affichés)
sont dans data/studio/pool.json.

Aucune mécanique de programmation propre : AutoPost garde ses horaires, sa fréquence et sa
rotation (famille → produit). Une création ❤️ est simplement un visuel supplémentaire du produit
qu'elle présente (son produit principal), au même titre que a-blanc / a-brume / a-blanc-serif :
- proposée en priorité quand la rotation choisit ce produit sur ce support ;
- soumise à la même règle anti-répétition que tous les visuels (cooldown_days.same_visual),
  donc recyclée régulièrement ;
- utilisable seulement si elle est ❤️ et si TOUS les prix qu'elle affiche sont encore ceux de
  Shopify (sinon AutoPost prend un visuel standard ; un visuel Studio n'est jamais redessiné) ;
- ❌, ⚪ ou non jugée : jamais utilisée.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POOL = ROOT / "data" / "studio" / "pool.json"
CHOICES = ROOT / "data" / "studio" / "choices.json"
PREFIX = "studio-"
THEMES = {"gravure": "service", "article": "tip", "conseil": "tip"}      # thème → famille AutoPost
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
    theme: str = ""                  # gravure | article | conseil : création sans produit ni prix

    @property
    def layout(self) -> str:
        return f"{PREFIX}{self.id:02d}"

    @property
    def main(self) -> str:
        return self.products[0]["handle"] if self.products else self.theme


def is_studio(layout: str | None) -> bool:
    return bool(layout) and layout.startswith(PREFIX)


def studio_id(layout: str) -> int:
    return int(layout[len(PREFIX):])


def load_pool(path: Path | None = None) -> dict[int, Creation]:
    path = path or POOL
    if not path.exists():
        return {}
    out = {}
    for c in json.loads(path.read_text()).get("creations", []):
        if c.get("retire") or c.get("surface") not in ("post", "story"):
            continue
        if not c.get("products") and c.get("theme") not in THEMES:
            continue
        out[int(c["id"])] = Creation(id=int(c["id"]), surface=c["surface"], image=c["image"],
                                     products=c.get("products") or [], direction=c.get("direction", ""),
                                     theme="" if c.get("products") else c["theme"],
                                     concept=c.get("concept", ""), caption=c.get("caption") or {})
    return out


def load_choices(path: Path = CHOICES) -> dict[int, str]:
    """{id: like|dislike|neutral}. Toute autre valeur = non jugée."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text()).get("choices", {})
    return {int(k): v for k, v in raw.items() if v in VALID}


def enabled(settings: dict) -> bool:
    return bool((settings.get("studio") or {}).get("enabled", False))


def price_errors(c: Creation, catalog) -> list[str]:
    """Écarts entre le visuel et Shopify : produit absent, indisponible, prix ou lot différent."""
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


def library(settings: dict, catalog, pool=None, choices=None) -> dict[tuple[str, str], list[str]]:
    """{(produit, support): [visuels Studio utilisables]} — uniquement les ❤️ aux prix exacts."""
    if not enabled(settings):
        return {}
    pool = load_pool() if pool is None else pool
    choices = load_choices() if choices is None else choices
    out: dict[tuple[str, str], list[str]] = {}
    for c in sorted(pool.values(), key=lambda c: c.id):
        if c.theme or choices.get(c.id) != "like" or price_errors(c, catalog) or not (ROOT / c.image).exists():
            continue
        out.setdefault((c.main, c.surface), []).append(c.layout)
    return out


def sans_produit(settings: dict, surface: str, pool=None, choices=None) -> list[Creation]:
    """Créations ❤️ sans produit ni prix (gravure, article, conseil). Une création gravure invite à écrire
    sur WhatsApp : elle attend tant que le numéro n'est pas renseigné."""
    if not enabled(settings):
        return []
    from . import whatsapp
    pool = load_pool() if pool is None else pool
    choices = load_choices() if choices is None else choices
    return [c for c in sorted(pool.values(), key=lambda c: c.id)
            if c.theme and c.surface == surface and choices.get(c.id) == "like" and (ROOT / c.image).exists()
            and (c.theme != "gravure" or whatsapp.link_or_none("gravure"))]


def caption_theme(c: Creation, platform: str) -> str:
    """Légende rédigée à l'avance et montrée à David dans le Studio, complétée par le lien utile."""
    from . import captions as cap
    from . import whatsapp
    lines = [c.caption["texte"], ""]
    url = c.caption.get("url")
    if c.theme == "gravure":
        lines.append(f"Écrivez-nous sur WhatsApp : {whatsapp.link_or_none('gravure')}" if platform == "facebook"
                     else "Écrivez-nous sur WhatsApp : lien en bio.")
    elif url:
        lines.append(f"L'article complet : {url}" if platform == "facebook" else "L'article complet : lien en bio.")
    if platform != "facebook":
        lines += ["", cap.tags({"gravure": "service", "article": "blog", "conseil": "tip"}[c.theme])]
    return "\n".join(lines).strip()


def check_item_errors(q: dict, catalog, pool=None, choices=None) -> list[str]:
    """Contrôle avant publication. Aucun message ne contient « régénérer » : un visuel Studio
    n'est jamais redessiné ; s'il n'est plus valable, refresh lui substitue un visuel standard."""
    pool = load_pool() if pool is None else pool
    choices = load_choices() if choices is None else choices
    cid = studio_id(q["layout"])
    c = pool.get(cid)
    if c is None:
        return [f"création Studio n°{cid:02d} introuvable"]
    errs = []
    if choices.get(cid) != "like":
        errs.append(f"création Studio n°{cid:02d} n'est plus marquée ❤️ : publication interdite")
    if not (ROOT / c.image).exists():
        errs.append(f"création Studio n°{cid:02d} : image pas encore copiée")
    errs += [f"création Studio n°{cid:02d} : {e}" for e in price_errors(c, catalog)]
    if c.surface != q["surface"]:
        errs.append(f"création Studio n°{cid:02d} : format {c.surface} sur un créneau {q['surface']}")
    if q.get("reference") and q["reference"] != c.main:
        errs.append(f"création Studio n°{cid:02d} : produit {q['reference']} au lieu de {c.main}")
    return errs


# ------------------------------------------------------------------ légendes
def _unit(price: Decimal, lot: int) -> str:
    from .catalog import format_price
    s = format_price((price / lot).quantize(Decimal("0.01")))
    return s.replace(",00 €", " €").replace(",00 €", " €")


def caption(c: Creation, catalog, platform: str, seed: str) -> str:
    """Légende factuelle, construite avec les prix Shopify (identiques au visuel, vérifiés)."""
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
        lines.append(f"Boutique : {url}" if url == cap.STORE_URL else f"Fiche produit : {url}")
    else:
        lines.append(o.get("cta") or cap.pick(cap.PRODUCT_CTA_IG, seed + "c"))
        cats = []
        for p in prods:
            if p.category not in cats:
                cats.append(p.category)
        lines += ["", cap.tags(*cats)]
    return "\n".join(lines)
