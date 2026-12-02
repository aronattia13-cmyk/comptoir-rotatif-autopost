"""Visuels produits supplémentaires validés par David le 02/12/2026 (même charte A : logo intact,
vraies photos Shopify, prix exacts, aucun slogan).

  v-prix-piece  post + story : visuel produit habituel + « soit X € par <instrument> » (prix dans le lot)
  v-deux-lots   post + story : même instrument, lot de 5 et lot de 50 côte à côte (fond brume)
  v-fiche       post         : fiche technique (caractéristiques tirées du nom Shopify uniquement)
  v-trio        post + story : turbine, contre-angle 1:5 et 1:1 en lot de 5
  v-gamme       post         : « Rotatifs, en lots. » — les trois produits phares, fond bleu très pâle

Toute nouvelle mise en page doit être validée par David avant d'être ajoutée ici.
"""
from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP

from PIL import Image, ImageDraw

from . import design as D
from .catalog import Product, format_price as fp

BLUE = (55, 117, 183)          # --color-accent du site
PALE = (240, 244, 248)
RULE = (230, 231, 233)
DIVIDER = (215, 215, 212)

LAYOUTS = ["v-prix-piece", "v-deux-lots", "v-fiche", "v-trio", "v-gamme"]
POST_ONLY = {"v-fiche", "v-gamme"}
MULTI = {"v-trio", "v-gamme"}
TRIO_FAMILIES = [("turbine", "Turbine KaVo", "raccord rapide · LED · triple spray"),
                 ("contre-angle-rouge", "Contre-angle 1:5", "bague rouge · LED · spray"),
                 ("contre-angle-bleu", "Contre-angle 1:1", "bague bleue · LED · 40 000 tr/min")]


def _model(p: Product) -> str:
    words = re.sub(r"[^\w\s:]", " ", p.display_name.lower()).split()
    return f"{p.category}|{' '.join(w[:-1] if w.endswith('s') and len(w) > 3 else w for w in words)}"


def _family(p: Product, families: dict) -> str | None:
    t = f"{p.category} {p.display_name}".lower()
    for fam, words in families.items():
        if all(w in t for w in words):
            return fam
    return None


def sibling(p: Product, products: list[Product]) -> Product | None:
    """Même instrument, autre taille de lot (5 ↔ 50)."""
    return next((x for x in products if x.handle != p.handle and x.available and _model(x) == _model(p)
                 and x.lot_size != p.lot_size), None)


def trio(products: list[Product], families: dict) -> list[tuple[Product, str, str]] | None:
    out = []
    for fam, name, spec in TRIO_FAMILIES:
        p = next((x for x in products if x.available and x.lot_size == 5 and _family(x, families) == fam), None)
        if not p:
            return None
        out.append((p, name, spec))
    return out


def eligible(layout: str, p: Product, surface: str, products: list[Product], families: dict) -> bool:
    if layout not in LAYOUTS:
        return True
    if surface == "story" and layout in POST_ONLY:
        return False
    if layout == "v-prix-piece":
        return p.lot_size > 1
    if layout == "v-deux-lots":
        return sibling(p, products) is not None
    if layout == "v-fiche":
        return len(specs(p)) >= 3
    if layout in MULTI:
        t = trio(products, families)
        return bool(t) and any(x.handle == p.handle for x, _, _ in t)
    return True


def extra_products(layout: str, p: Product, products: list[Product], families: dict) -> list[Product]:
    """Autres produits dont le prix figure sur le visuel (contrôlés avant publication)."""
    if layout == "v-deux-lots":
        s = sibling(p, products)
        return [s] if s else []
    if layout in MULTI:
        return [x for x, _, _ in (trio(products, families) or []) if x.handle != p.handle]
    return []


def noun(p: Product) -> str:
    return {"turbine": "par turbine", "contre-angle": "par contre-angle", "detartreur": "par détartreur"}.get(p.category, "la pièce")


def unit(p: Product) -> str:
    return fp((p.price / p.lot_size).quantize(Decimal("0.01"), ROUND_HALF_UP))


def specs(p: Product) -> list[tuple[str, str]]:
    """Caractéristiques présentes dans le nom Shopify uniquement — rien n'est inventé."""
    n = p.display_name.lower()
    rows = []
    m = re.search(r"\b(1:\d+)\b", n)
    if m:
        rows.append(("Rapport", m.group(1)))
    for c in ("rouge", "bleue", "verte"):
        if c in n:
            rows.append(("Bague", c))
    if "raccord rapide" in n:
        rows.append(("Raccord", "rapide type KaVo" if "kavo" in n else "rapide"))
    for brand in ("satelec dte", "ems woodpecker"):
        if brand in n:
            rows.append(("Compatibilité", brand.replace("satelec dte", "Satelec DTE").replace("ems woodpecker", "EMS Woodpecker")))
    m = re.search(r"(?<![\d:])(\d{1,3}(?:[\s\u202f\u00a0]\d{3})+|\d{4,6})\s*tr/min", n)
    if m:
        rows.append(("Vitesse", re.sub(r"[\s\u202f\u00a0]", "\u202f", m.group(1)) + " tr/min"))
    if "sans led" in n:
        rows.append(("Éclairage", "sans LED"))
    elif "led" in n:
        rows.append(("Éclairage", "LED"))
    if "triple spray" in n:
        rows.append(("Spray", "triple"))
    elif "simple spray" in n:
        rows.append(("Spray", "simple"))
    elif "spray" in n:
        rows.append(("Spray", "intégré"))
    return rows


def _logo(img, size, center):
    lg = D.logo(196 if center else 170)
    x = (size[0] - lg.width) // 2 if center else D.M
    img.paste(lg, (x, D.STORY_TOP if center else D.M), lg)
    return lg


# ------------------------------------------------------------------ rendus --
def prix_piece(p: Product, shot, surface: str) -> Image.Image:
    if surface == "story":
        img = D.product_story(p, shot, "a-blanc")
        W, _ = D.STORY
        D.label(ImageDraw.Draw(img), (W / 2, D.STORY_BOTTOM + 64), f"SOIT {unit(p)} {noun(p).upper()}", 20, anchor="ms")
    else:
        img = D.product_post(p, shot, "a-blanc")
        W, H = D.POST
        D.label(ImageDraw.Draw(img), (W - D.M, H - D.M + 46), f"SOIT {unit(p)} {noun(p).upper()}", 17, anchor="rs")
    return img


def deux_lots(p: Product, shot, surface: str, products: list[Product]) -> Image.Image:
    s = sibling(p, products)
    lots = sorted([p, s], key=lambda x: x.lot_size)
    title, spec = D.split_name(lots[0].display_name)     # nom au singulier (fiche du lot le plus petit)
    if surface == "story":
        W, H = D.STORY
        img = Image.new("RGB", (W, H), D.MIST)
        d = ImageDraw.Draw(img)
        lg = _logo(img, D.STORY, True)
        base = D.STORY_BOTTOM
        for j, x in enumerate(lots):
            cx = W / 2 + (-210 if j == 0 else 210)
            D.label(d, (cx, base - 58), D.lot_text(x.lot_size).upper(), 20, anchor="ms")
            d.text((cx, base), fp(x.price), font=D.sans(500, 48), fill=D.INK, anchor="ms")
        d.line((W / 2, base - 80, W / 2, base + 4), fill=DIVIDER, width=2)
        if spec:
            d.text((W / 2, base - 150), spec, font=D.sans(400, 28), fill=D.GREY, anchor="ms")
        f_t, lines = D.fit_lines(title, lambda z: D.sans(500, z), [52, 48, 44, 40], W - 2 * D.MS, 1)
        d.text((W / 2, base - 196), lines[0], font=f_t, fill=D.INK, anchor="ms")
        D.paste_shot(img, shot, (D.MS + 60, D.STORY_TOP + lg.height + 80, W - D.MS - 60, base - 290))
        return img
    W, H = D.POST
    img = Image.new("RGB", (W, H), D.MIST)
    d = ImageDraw.Draw(img)
    lg = _logo(img, D.POST, False)
    base = H - D.M
    x5, x50 = W - D.M - 300, W - D.M
    col = x5 - 200 - D.M
    f_t, lines = D.fit_lines(title, lambda z: D.sans(500, z), [40, 36, 33, 30], col, 2)
    t_base = base - 42 if spec else base
    if spec:
        d.text((D.M, base), D.wrap(spec, D.sans(400, 24), col, 1)[0], font=D.sans(400, 24), fill=D.GREY, anchor="ls")
    for i, line in enumerate(reversed(lines)):
        d.text((D.M, t_base - i * round(f_t.size * 1.16)), line, font=f_t, fill=D.INK, anchor="ls")
    for x, lot in ((x5, lots[0]), (x50, lots[1])):
        D.label(d, (x, base - 58), D.lot_text(lot.lot_size).upper(), 18, anchor="rs")
        d.text((x, base), fp(lot.price), font=D.sans(500, 40), fill=D.INK, anchor="rs")
    d.line((x5 + 30, base - 70, x5 + 30, base + 4), fill=DIVIDER, width=2)
    D.paste_shot(img, shot, (D.M + 40, D.M + lg.height + 48, W - D.M - 40, base - 150))
    return img


def fiche(p: Product, shot, products: list[Product]) -> Image.Image:
    W, H = D.POST
    img = Image.new("RGB", (W, H), D.WHITE)
    d = ImageDraw.Draw(img)
    lg = _logo(img, D.POST, False)
    D.paste_shot(img, shot, (D.M, D.M + lg.height + 60, 500, H - D.M - 40))
    x = 560
    s5 = min([q for q in (p, sibling(p, products)) if q], key=lambda q: q.lot_size)
    title, _ = D.split_name(s5.display_name)
    D.label(d, (x, 330), "FICHE TECHNIQUE", 18, fill=BLUE, anchor="ls")
    f_t, lines = D.fit_lines(title, lambda z: D.serif(z), [60, 54, 48, 42], W - D.M - x, 2)
    y = 410
    for line in lines:
        d.text((x, y), line, font=f_t, fill=D.INK, anchor="ls")
        y += round(f_t.size * 1.08)
    y += 30
    for lab, val in specs(p)[:6]:
        d.line((x, y - 44, W - D.M, y - 44), fill=RULE, width=2)
        d.text((x, y), lab, font=D.sans(400, 26), fill=D.GREY, anchor="ls")
        d.text((W - D.M, y), val, font=D.sans(500, 28), fill=D.INK, anchor="rs")
        y += 84
    d.line((x, y - 44, W - D.M, y - 44), fill=RULE, width=2)
    s = sibling(p, products)
    for lot in sorted([q for q in (p, s) if q], key=lambda q: q.lot_size):
        D.label(d, (x, y + 40), D.lot_text(lot.lot_size).upper(), 18, anchor="ls")
        d.text((W - D.M, y + 44), fp(lot.price), font=D.sans(500, 44), fill=D.INK, anchor="rs")
        y += 90
    return img


def trio_visual(t, shots, surface: str) -> Image.Image:
    if surface == "story":
        W, H = D.STORY
        img = Image.new("RGB", (W, H), D.WHITE)
        d = ImageDraw.Draw(img)
        lg = _logo(img, D.STORY, True)
        y0, y1 = D.STORY_TOP + lg.height + 70, D.STORY_BOTTOM
        row = (y1 - y0) / 3
        order = [1, 2, 0]                                   # 1:5, 1:1, turbine (validé)
        for i, j in enumerate(order):
            p, name, spec = t[j]
            ry = y0 + i * row
            if i:
                d.line((D.MS, ry, W - D.MS, ry), fill=(232, 232, 230), width=2)
            D.paste_shot(img, shots[j], (D.MS + 10, round(ry + 30), 470, round(ry + row - 30)))
            tx, cy = 540, ry + row / 2
            d.text((tx, cy - 40), name, font=D.sans(500, 44), fill=D.INK, anchor="ls")
            d.text((tx, cy + 4), spec, font=D.sans(400, 26), fill=D.GREY, anchor="ls")
            D.label(d, (tx, cy + 72), "LOT DE 5", 19, anchor="ls")
            d.text((tx + 150, cy + 76), fp(p.price), font=D.sans(500, 42), fill=D.INK, anchor="ls")
        return img
    W, H = D.POST
    img = Image.new("RGB", (W, H), D.WHITE)
    d = ImageDraw.Draw(img)
    lg = _logo(img, D.POST, False)
    col = (W - 2 * D.M) / 3
    top, bottom = D.M + lg.height + 120, H - D.M - 190
    for i, j in enumerate([1, 2, 0]):
        p, name, _ = t[j]
        x0 = D.M + i * col
        D.paste_shot(img, shots[j], (round(x0 + 18), top, round(x0 + col - 18), bottom))
        cx = x0 + col / 2
        d.text((cx, H - D.M - 120), name, font=D.sans(500, 30), fill=D.INK, anchor="ms")
        D.label(d, (cx, H - D.M - 74), "LOT DE 5", 17, anchor="ms")
        d.text((cx, H - D.M - 16), fp(p.price), font=D.sans(500, 36), fill=D.INK, anchor="ms")
    return img


def gamme(t, shots) -> Image.Image:
    W, H = D.POST
    img = Image.new("RGB", (W, H), PALE)
    d = ImageDraw.Draw(img)
    _logo(img, D.POST, False)
    d.text((D.M, 300), "Rotatifs,", font=D.serif(78), fill=D.INK, anchor="ls")
    d.text((D.M, 384), "en lots.", font=D.serif(78, italic=True), fill=BLUE, anchor="ls")
    col = (W - 2 * D.M) / 3
    for i, (p, name, _) in enumerate(t):                    # turbine, 1:5, 1:1 (validé)
        x0 = D.M + i * col
        D.paste_shot(img, shots[i], (round(x0 + 20), 470, round(x0 + col - 20), 1060))
        cx = x0 + col / 2
        d.text((cx, 1140), name, font=D.sans(500, 28), fill=D.INK, anchor="ms")
        D.label(d, (cx, 1182), "LOT DE 5", 16, anchor="ms")
        d.text((cx, 1226), fp(p.price), font=D.sans(500, 36), fill=D.INK, anchor="ms")
        d.text((cx, 1264), f"soit {unit(p)} la pièce", font=D.sans(400, 22), fill=D.GREY, anchor="ms")
    return img


def render(layout: str, p: Product, surface: str, products: list[Product], families: dict, shot_fn) -> Image.Image:
    """shot_fn(product) -> Shot (vraie photo Shopify, détourée)."""
    if layout == "v-prix-piece":
        return prix_piece(p, shot_fn(p), surface)
    if layout == "v-deux-lots":
        return deux_lots(p, shot_fn(p), surface, products)
    if layout == "v-fiche":
        return fiche(p, shot_fn(p), products)
    t = trio(products, families)
    shots = [shot_fn(x) for x, _, _ in t]
    if layout == "v-trio":
        return trio_visual(t, shots, surface)
    if layout == "v-gamme":
        return gamme(t, shots)
    raise ValueError(f"mise en page inconnue : {layout}")
