"""Bibliothèques séparées : posts (usage unique) et stories (réutilisables).

Règles (validées par David le 21/12/2026) :
- un post n'est publié qu'UNE fois. Ce qui compte est la création, pas le produit : un même produit
  peut revenir autant de fois que voulu avec une création vraiment différente ;
- seules des créations validées sont publiées : ❤️ du Studio, ou visuel standard déjà validé et listé
  dans data/bibliotheque/. Rien d'autre n'entre dans la rotation ;
- les stories validées restent dans la bibliothèque et tournent, sans dépendre des posts ;
- un stock vide laisse le créneau vide : ce n'est jamais une erreur.

Fichiers :
  data/bibliotheque/posts.json     posts standard validés, encore disponibles (en plus des ❤️ du Studio)
  data/bibliotheque/stories.json   stories standard validées (en plus des ❤️ du Studio)
  data/archives/posts.json         posts déjà publiés, conservés pour toujours
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from . import studio

ROOT = Path(__file__).resolve().parents[2]
POSTS = ROOT / "data" / "bibliotheque" / "posts.json"
STORIES = ROOT / "data" / "bibliotheque" / "stories.json"
ARCHIVE = ROOT / "data" / "archives" / "posts.json"

# Un canal dans un de ces états a été envoyé, ou l'a peut-être été : le post ne repart jamais.
ENVOYE = {"published", "uncertain", "reserve"}
# Un créneau dans un de ces états occupe sa création.
OCCUPE = {"planned", "partial", "published", "uncertain", "simulated"}


class ArchiveIllisible(RuntimeError):
    """Archive endommagée : aucun post ne part tant qu'elle n'est pas réparée (les stories continuent)."""


def actif(settings: dict) -> bool:
    return bool((settings.get("bibliotheques") or {}).get("enabled", False))


# ------------------------------------------------------------------ identité d'une création
def cle(surface: str, family: str, reference: str, layout: str, subject: str) -> str:
    """Identité d'une création. Indépendante de la date et du prix : un nouveau prix ou un nouveau
    créneau ne rend pas une création « nouvelle »."""
    if studio.is_studio(layout):
        return layout
    if family == "product":
        return f"produit|{reference}|{layout}"
    if family == "blog":
        return f"article|{reference}"
    # Post : le message fait la création (changer le fond ne suffit pas). Story : message + fond.
    return f"{family}|{subject}" + (f"|{layout}" if surface == "story" else "")


def cle_de(x) -> str:
    g = x.get if isinstance(x, dict) else lambda k: getattr(x, k)
    return cle(g("surface"), g("family"), g("reference"), g("layout"), g("subject"))


# ------------------------------------------------------------------ archive permanente des posts
def envoye(e) -> bool:
    return e.status in ("published", "uncertain") or any(v.get("status") in ENVOYE for v in e.platforms.values())


def lire_archive(path: Path | None = None) -> list[dict]:
    path = path or ARCHIVE
    if not path.exists():
        return []                              # reconstruite depuis l'historique par archiver()
    try:
        posts = json.loads(path.read_text())["posts"]
        for p in posts:
            p["cle"], p["uid"]                 # structure attendue
        return posts
    except (ValueError, KeyError, TypeError) as exc:
        raise ArchiveIllisible(f"{path.name} illisible ({type(exc).__name__})") from exc


def archiver(history, queue: list[dict] | None = None, path: Path | None = None) -> int:
    """Ajoute à l'archive tout post envoyé (ou peut-être envoyé). N'enlève jamais rien."""
    path = path or ARCHIVE
    posts = lire_archive(path)
    par_uid = {p["uid"]: p for p in posts}
    q_par_uid = {q["uid"]: q for q in queue or []}
    avant = json.dumps(posts, sort_keys=True)
    ajoutes = 0
    for e in history.entries:
        if e.surface != "post" or not envoye(e):
            continue
        p = par_uid.get(e.uid)
        if p is None:
            p = {"cle": cle_de(e), "uid": e.uid, "date": e.date}
            posts.append(p)
            par_uid[e.uid] = p
            ajoutes += 1
        p["statut"] = e.status
        for reseau in ("instagram", "facebook"):
            v = e.platforms.get(reseau) or {}
            if v.get("id"):
                p[reseau] = {"id": v["id"], "lien": v.get("permalink", "")}
        q = q_par_uid.get(e.uid)
        if q:
            pay = q.get("payload") or {}
            p.update(titre=q.get("title", ""), image=pay.get("image", ""), sha256=pay.get("image_sha256", ""),
                     legende=pay.get("caption_instagram", ""))
    if json.dumps(posts, sort_keys=True) != avant or not path.exists():
        posts.sort(key=lambda p: (p["date"], p["uid"]))
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")          # écriture atomique : jamais d'archive à moitié écrite
        tmp.write_text(json.dumps({"note": "Posts déjà publiés. Ne jamais supprimer d'entrée : cette archive "
                                           "empêche leur republication.", "posts": posts},
                                  ensure_ascii=False, indent=1) + "\n")
        tmp.replace(path)
    return ajoutes


def retirer_publies(history, pool: Path | None = None, posts: Path | None = None) -> list[str]:
    """Sort du stock tout post entièrement publié (demande de David, 24/12/2026) : image supprimée, création
    marquée « publié » dans pool.json, visuel standard ôté de posts.json. L'archive garde la trace qui empêche
    la republication. Un envoi incertain ou partiel n'est pas touché. Les stories ne sont pas concernées."""
    pool, posts = pool or studio.POOL, posts or POSTS
    archives = {p["cle"] for p in lire_archive()}
    finis = {cle_de(e) for e in history.entries if e.surface == "post" and e.status == "published"
             and all(v.get("status") not in ("uncertain", "reserve") for v in e.platforms.values())} & archives
    sortis = []
    if pool.exists():
        d = json.loads(pool.read_text())
        for c in d.get("creations", []):
            k = f"{studio.PREFIX}{int(c['id']):02d}"
            if c.get("surface") == "post" and k in finis and not c.get("retire"):
                c["retire"] = "publié"
                (studio.ROOT / c["image"]).unlink(missing_ok=True)
                sortis.append(k)
        if sortis:
            _ecrire(pool, d)
    if posts.exists():
        d = json.loads(posts.read_text())
        garde = [x for x in d.get("pieces", []) if cle("post", x["family"], x["reference"], x["layout"], x["subject"]) not in finis]
        if len(garde) != len(d.get("pieces", [])):
            sortis += [f"standard : {len(d['pieces']) - len(garde)}"]
            d["pieces"] = garde
            _ecrire(posts, d)
    return sortis


def _ecrire(path: Path, d: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n")
    tmp.replace(path)


def cles_archivees(history, sauf_uid: str | None = None, path: Path | None = None) -> set[str]:
    """Archive + historique : la perte de l'un des deux ne permet jamais une republication."""
    out = {p["cle"] for p in lire_archive(path) if p["uid"] != sauf_uid}
    return out | {cle_de(e) for e in history.entries if e.surface == "post" and envoye(e) and e.uid != sauf_uid}


# ------------------------------------------------------------------ bibliothèques
def _pieces(path: Path) -> list[dict]:
    return json.loads(path.read_text()).get("pieces", []) if path.exists() else []


def _famille(p, families: dict) -> str:
    from .planner import product_family
    return product_family(p, families) or p.category


def disponibles(surface: str, settings: dict, products, services: dict, publiables=None) -> list[dict]:
    """Créations validées et utilisables maintenant sur ce support : ❤️ du Studio (prix exacts)
    puis visuels standard validés. Un produit indisponible ou un message désactivé est écarté."""
    from .planner import model_key
    publiables = products if publiables is None else publiables
    par_handle = {p.handle: p for p in publiables}
    fam = settings.get("product_families") or {}
    out = []

    def ajoute(p, layout):
        out.append({"family": "product", "reference": p.handle, "layout": layout, "subject": model_key(p),
                    "surface": surface, "groupe": _famille(p, fam),
                    "cle": cle(surface, "product", p.handle, layout, "")})

    for (handle, s), layouts in studio.library(settings, products).items():
        if s == surface and handle in par_handle:
            for layout in layouts:
                ajoute(par_handle[handle], layout)
    for c in studio.sans_produit(settings, surface):
        out.append({"family": studio.THEMES[c.theme], "reference": c.theme, "layout": c.layout, "subject": c.layout,
                    "surface": surface, "groupe": c.theme, "cle": c.layout,
                    **({"theme": c.theme} if c.theme == "gravure" else {})})
    out.sort(key=lambda c: studio.studio_id(c["layout"]))
    for x in _pieces(POSTS if surface == "post" else STORIES):
        if x["family"] == "product":
            if x["reference"] in par_handle:
                ajoute(par_handle[x["reference"]], x["layout"])
        elif x["family"] == "service":
            svc = services.get(x["reference"]) or {}
            if svc.get("enabled") and any(m["id"] == x["subject"] and m.get("validated", True)
                                          for m in svc.get("messages", [])):
                out.append({**{k: x[k] for k in ("family", "reference", "layout", "subject")}, "surface": surface,
                            "theme": x["reference"],
                            "groupe": x["reference"],
                            "cle": cle(surface, "service", x["reference"], x["layout"], x["subject"])})
    vues, uniques = set(), []
    for c in out:
        if c["cle"] not in vues:
            vues.add(c["cle"])
            uniques.append(c)
    return uniques


def posts_libres(history, settings, products, services, publiables=None, sauf_uid=None) -> list[dict]:
    """Posts validés, jamais publiés et pas déjà programmés."""
    pris = cles_archivees(history, sauf_uid) | {cle_de(e) for e in history.entries if e.surface == "post"
                                                and e.status in OCCUPE and e.uid != sauf_uid}
    return [c for c in disponibles("post", settings, products, services, publiables) if c["cle"] not in pris]


# ------------------------------------------------------------------ choix
def _ecarts(history, surface: str, jour: date, groupes: dict, sauf_uid=None):
    """Distance en jours (avant ou après) entre `jour` et la dernière utilisation de chaque visuel,
    groupe et produit, sur CE support uniquement : posts et stories ne s'influencent jamais."""
    visuel, groupe, sujet = {}, {}, {}
    for e in history.entries:
        if e.surface != surface or e.uid == sauf_uid or not (e.status in OCCUPE or envoye(e)):
            continue
        d = abs((jour - date.fromisoformat(e.date)).days)
        g = groupes.get(e.reference, e.reference if e.family == "service" else e.category)
        # Gravure : deux messages différents restent le même thème, à espacer comme un même produit.
        theme = e.reference if e.family == "service" else e.subject
        for tab, k in ((visuel, cle_de(e)), (groupe, g), (sujet, theme)):
            tab[k] = min(d, tab.get(k, 9999))
    return visuel, groupe, sujet


def choisir_post(libres: list[dict], history, jour: date, groupes: dict, sauf_uid=None) -> dict | None:
    """Rotation par produit : la famille la moins récente, sinon n'importe quel post validé. None si vide."""
    if not libres:
        return None
    _, groupe, sujet = _ecarts(history, "post", jour, groupes, sauf_uid)
    return max(enumerate(libres), key=lambda t: (groupe.get(t[1]["groupe"], 9999), sujet.get(t[1].get("theme", t[1]["subject"]), 9999), -t[0]))[1]


def paliers(settings: dict) -> list[tuple[int, int, int]]:
    """Exigences (visuel, famille, produit), en jours, de la plus stricte à la plus souple."""
    s = (settings.get("bibliotheques") or {}).get("stories", {})
    v, f, p = s.get("visuel_jours", 38), s.get("famille_jours", 2), s.get("produit_jours", 5)
    mini = s.get("minimum_jours", 7)
    return [(v, f, p), (28, f, p), (28, f, 3), (28, f, 0), (21, f, 0), (14, f, 0), (14, 0, 0), (mini, 0, 0)]


def choisir_story(pieces: list[dict], history, jour: date, groupes: dict, settings: dict, sauf_uid=None) -> dict | None:
    """Le visuel le moins récent qui respecte les règles ; si aucun ne convient, les règles s'assouplissent
    par paliers. Seule limite absolue : jamais le même visuel à moins de `minimum_jours`."""
    visuel, groupe, sujet = _ecarts(history, "story", jour, groupes, sauf_uid)
    for dv, dg, dp in paliers(settings):
        ok = [(i, c) for i, c in enumerate(pieces) if visuel.get(c["cle"], 9999) >= dv
              and groupe.get(c["groupe"], 9999) >= dg and sujet.get(c.get("theme", c["subject"]), 9999) >= dp]
        if ok:
            return max(ok, key=lambda t: (visuel.get(t[1]["cle"], 9999), groupe.get(t[1]["groupe"], 9999),
                                          sujet.get(t[1].get("theme", t[1]["subject"]), 9999), -t[0]))[1]
    return None


# ------------------------------------------------------------------ contrôle avant envoi
def motifs_refus(q: dict, history, settings, products, services, publiables=None) -> list[str]:
    """Raisons pour lesquelles ce créneau ne doit PAS être publié (liste vide = autorisé)."""
    k, uid = cle_de(q), q["uid"]
    motifs = []
    if q["surface"] == "post":
        try:
            if k in cles_archivees(history, uid):
                motifs.append("post déjà publié : jamais republié")
            sha = (q.get("payload") or {}).get("image_sha256")
            if sha and any(p.get("sha256") == sha and p["uid"] != uid for p in lire_archive()):
                motifs.append("image identique à un post déjà publié")
        except ArchiveIllisible as exc:
            motifs.append(str(exc))
        if any(e.surface == "post" and e.uid < uid and e.status in OCCUPE and cle_de(e) == k for e in history.entries):
            motifs.append("même création déjà programmée plus tôt")
    if k not in {c["cle"] for c in disponibles(q["surface"], settings, products, services, publiables)}:
        motifs.append("création non validée, prix périmé ou produit indisponible")
    return motifs


def stock(history, settings, products, services, publiables=None, aujourd_hui: str = "") -> dict:
    """Stock de posts : programmés à venir + validés encore libres."""
    prog = sum(e.surface == "post" and e.status == "planned" and e.date >= aujourd_hui for e in history.entries)
    try:
        libres = len(posts_libres(history, settings, products, services, publiables))
    except ArchiveIllisible:
        libres = 0
    return {"posts_programmes": prog, "posts_libres": libres, "posts": prog + libres,
            "stories": len(disponibles("story", settings, products, services, publiables)),
            "seuil_posts": (settings.get("bibliotheques") or {}).get("seuil_alerte_posts", 7)}
