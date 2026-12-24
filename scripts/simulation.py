"""Simulation complète d'AutoPost, jour par jour, sur une COPIE jetable du dépôt.

Rejoue les vraies commandes (weekly, refresh, due, check) aux vrais horaires, avec un faux Meta et une
fausse horloge. Aucun appel à Meta, aucune écriture dans le dépôt.

  python scripts/simulation.py --jours 60 --scenario actuel          stock réel, aucun nouveau ❤️
  python scripts/simulation.py --jours 60 --scenario alimente        nouveaux ❤️ chaque semaine
  python scripts/simulation.py --jours 60 --scenario pannes          pannes, relances et coupures aléatoires
  python scripts/simulation.py --jours 10 --scenario vide            aucun post, aucune story
"""
import argparse
import contextlib
import hashlib
import io
import json
import os
import random
import shutil
import sys
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Paris")
SOURCE = Path(__file__).resolve().parents[1]
ETAT = None
PASSAGES = ["09:07", "09:31", "09:37", "09:50", "10:07", "16:07", "16:31", "16:37", "16:50", "17:07"]


class Mort(BaseException):
    """La machine GitHub s'arrête net : rien de ce qui n'a pas été poussé n'est conservé."""


class Horloge(datetime):
    t = None

    @classmethod
    def now(cls, tz=None):
        return cls.t.astimezone(tz) if tz else cls.t.replace(tzinfo=None)


class FauxMeta:
    def __init__(self, monde):
        self.m, self.n = monde, 0
        self.ig, self.fb, self.stories, self.conteneurs = [], [], [], {}

    def _id(self):
        self.n += 1
        return f"M{self.n}"

    def _pub(self, bac, **k):
        x = {"id": self._id(), "quand": Horloge.t, **k}
        x["timestamp"] = x["created_time"] = Horloge.t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")
        x["permalink"] = x["permalink_url"] = "https://exemple/" + x["id"]
        bac.append(x)
        return x["id"]

    def ig_create_container(self, url, caption="", story=False):
        self.m.incident("conteneur")
        c = "C" + self._id()
        self.conteneurs[c] = dict(url=url, caption=caption, story=story)
        return c

    def ig_wait_container(self, cid, poll=5, timeout=180):
        return "FINISHED"

    def ig_publish(self, cid):
        c = self.conteneurs[cid]
        self.m.incident("avant")
        i = self._pub(self.stories if c["story"] else self.ig, url=c["url"], caption=c["caption"], sha=self.m.sha(c["url"]))
        self.m.incident("apres")
        return i

    def fb_photo(self, url, caption, published=True):
        self.m.incident("avant_fb")
        i = self._pub(self.fb, url=url, message=caption, sha=self.m.sha(url))
        self.m.incident("apres")
        return {"post_id": i}

    def _lire(self, bac, n):
        self.m.incident("lecture")
        return list(reversed(bac))[:n]

    def ig_recent_media(self, n=10): return self._lire(self.ig, n)
    def fb_recent_posts(self, n=10): return self._lire(self.fb, n)
    def ig_recent_stories(self): return [s for s in self._lire(self.stories, 50) if Horloge.t - s["quand"] < timedelta(hours=24)]
    def ig_permalink(self, i): return "https://exemple/" + i
    fb_permalink = ig_permalink


class Monde:
    def __init__(self, scenario="actuel", graine=1, rendu_reel=False, taux_panne=0.12):
        self.sc, self.rng, self.taux, self.armes = scenario, random.Random(graine), taux_panne, False
        self.tmp = Path(tempfile.mkdtemp(prefix="autopost-sim-"))
        self.d = self.tmp / "local"
        shutil.copytree(SOURCE, self.d, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"))
        if ETAT:                                    # état figé (tests) : indépendant de la vie du dépôt
            shutil.copytree(ETAT, self.d / "data", dirs_exist_ok=True)
            self._images_manquantes()
        self.etat = ETAT or SOURCE / "data"
        self._empreintes()
        sys.path.insert(0, str(self.d / "src"))
        for k in [k for k in sys.modules if k.split(".")[0] == "comptoir"]:
            del sys.modules[k]
        from comptoir import bibliotheque, blog, build, catalog, checks, history, meta, planner, publisher, run, studio
        self.b, self.run, self.studio, self.meta_mod, self.planner = bibliotheque, run, studio, meta, planner
        self.History = history.History
        assert str(run.ROOT) == str(self.d), run.ROOT
        run.datetime = publisher.datetime = Horloge
        (self.d / "config" / "LIVE_ENABLED").write_text("activated_at: 2026-11-16T00:30:00+01:00\n")
        os.environ["PUBLIC_BASE_URL"] = "https://pages.exemple/repo"
        os.environ["ALERT_FILE"] = str(self.tmp / "alerte.txt")
        os.environ.pop("GITHUB_OUTPUT", None)
        snap = json.loads((self.etat / "catalog.json").read_text())["products"]
        from decimal import Decimal
        self.produits = [catalog.Product(**{**p, "price": Decimal(p["price"]), "compare_at_price":
                         Decimal(p["compare_at_price"]) if p.get("compare_at_price") else None}) for p in snap]
        catalog.load_catalog = lambda **k: [p for p in self.produits]
        arts = blog.from_dicts(json.loads((self.etat / "articles.json").read_text()))
        blog.fetch_articles = lambda *a, **k: arts
        checks.check_url = lambda u: True
        self.meta = FauxMeta(self)
        run._client = lambda: self.meta
        vrai_get = publisher.net.get
        publisher.net.get = lambda u, **k: self.page(u) if u.startswith("https://pages.exemple/") else vrai_get(u, **k)
        run.persister = self.pousser
        self.sans_photos = False                    # True = photos Shopify injoignables
        if not rendu_reel:
            self._rendu_factice(build)
        self.incidents, self.sorties, self.distant = Counter(), [], None
        self.pousse()

    def _images_manquantes(self):
        """Une création publiée ou refusée depuis l'état figé n'a plus d'image dans le dépôt : image factice."""
        from PIL import Image
        for c in json.loads((self.d / "data" / "studio" / "pool.json").read_text())["creations"]:
            f, i = self.d / c["image"], int(c["id"])
            if not f.exists():
                Image.new("RGB", (1080, 1920 if c["surface"] == "story" else 1080),
                          (i * 5 % 256, i * 11 % 256, i * 23 % 256)).save(f)

    def _empreintes(self):
        """Les visuels déjà programmés de l'état figé peuvent avoir été refaits depuis : empreinte à jour."""
        f = self.d / "data" / "queue.json"
        q = json.loads(f.read_text())
        for x in q:
            for cle in ("image", "facebook_image"):
                img = self.d / ((x.get("payload") or {}).get(cle) or "absent")
                if x["status"] == "planned" and img.is_file():
                    x["payload"][cle + "_sha256"] = hashlib.sha256(img.read_bytes()).hexdigest()
        f.write_text(json.dumps(q))

    def _rendu_factice(self, build):
        """Image unie propre à chaque création : même création = même image (comme le vrai rendu)."""
        from PIL import Image
        studio, b, vrai = self.studio, self.b, build.build_item

        def rendre(it, products, articles, **k):
            if studio.is_studio(it.layout):
                return vrai(it, products, articles)
            if self.sans_photos and it.family == "product":
                raise RuntimeError("photo Shopify injoignable")
            h = hashlib.sha256((b.cle_de(it) + it.price).encode()).digest()
            im = Image.new("RGB", (1080, 1920 if it.surface == "story" else 1350), tuple(h[:3]))
            path = build.save_jpeg(im, build.MEDIA_DIR / f"{it.uid}.jpg")
            leg = "" if it.surface == "story" else f"{it.title}\n{it.subject}"
            it.payload.update(image=str(path.relative_to(build.ROOT)), image_sha256=build.file_sha256(path),
                              rendered_price=it.price, rendered_lot=it.lot_size, caption_instagram=leg,
                              caption_facebook=leg and leg + " fb", format="story" if it.surface == "story" else "portrait")
            return it
        build.build_item = rendre

    # ------------------------------------------------------------ dépôt distant et pannes
    def pousse(self):
        if self.distant:
            shutil.rmtree(self.distant)
        self.distant = self.tmp / "distant"
        shutil.copytree(self.d / "data", self.distant)

    def pousser(self, message):
        if self.armes and self.rng.random() < self.taux / 2:
            self.incidents["réservation refusée par GitHub"] += 1
            return False
        self.pousse()
        return True

    def reprendre(self):
        shutil.rmtree(self.d / "data")
        shutil.copytree(self.distant, self.d / "data")

    def incident(self, ou):
        if not self.armes or self.rng.random() >= self.taux:
            return
        if ou in ("avant", "apres", "avant_fb"):
            if self.rng.random() < .5:
                self.incidents[f"machine coupée ({ou} envoi)"] += 1
                raise Mort()
            self.incidents[f"réponse Meta perdue ({ou} envoi)"] += 1
            raise self.meta_mod.AmbiguousPublish("délai dépassé")
        self.incidents[f"Meta refuse ({ou})"] += 1
        raise self.meta_mod.MetaError("refus", status=400)

    def page(self, url, **k):
        f = self.d / "site" / url.split("/repo/", 1)[1]
        return type("R", (), {"status_code": 200 if f.exists() else 404, "headers": {"content-type": "image/jpeg"},
                              "content": f.read_bytes() if f.exists() else b""})()

    def sha(self, url):
        return hashlib.sha256(self.page(url).content).hexdigest()

    # ------------------------------------------------------------ exécution d'un workflow
    def job(self, *cmds, armes=False):
        code = 0
        try:
            for c in cmds:
                self.armes = armes and c[0] == "due"
                with contextlib.redirect_stdout(io.StringIO()):
                    try:
                        self.run.main(list(c))
                    except SystemExit as exc:
                        code = exc.code or 0
                self.armes = False
                self.pousse()                       # étape « if: always() » du workflow
                if code:
                    break
        except Mort:
            self.armes = False
            self.reprendre()                        # nouvelle machine : seul l'état poussé existe
            code = "machine coupée"
        self.sorties.append((Horloge.t, cmds[-1][0], code))
        return code

    def regler(self, jour, heure):
        h, m = map(int, heure.split(":"))
        Horloge.t = datetime(jour.year, jour.month, jour.day, h, m, tzinfo=TZ)

    def aimer(self, *ids):
        f = self.d / "data" / "studio" / "choices.json"
        d = json.loads(f.read_text())
        d["choices"].update({str(i): "like" for i in ids})
        f.write_text(json.dumps(d))
        self.pousse()

    def creer(self, n, surface, aimee=True):
        """Nouvelle création factice du Studio."""
        from PIL import Image, ImageDraw
        f = self.d / "data" / "studio" / "pool.json"
        d = json.loads(f.read_text())
        vendables = [p for p in self.produits if p.category != "autre" and not any("doublon" in w for w in p.warnings)]
        ids = []
        for _ in range(n):
            i = max(c["id"] for c in d["creations"]) + 1
            p = vendables[self.rng.randrange(len(vendables))]
            im = Image.new("RGB", (1080, 1080 if surface == "post" else 1920), (i * 7 % 256, i * 13 % 256, i * 29 % 256))
            ImageDraw.Draw(im).text((50, 50), str(i), fill="white")
            im.save(self.d / f"data/studio/pool/{i}.jpg")
            d["creations"].append({"id": i, "surface": surface, "image": f"data/studio/pool/{i}.jpg",
                                   "products": [{"handle": p.handle, "price": str(p.price), "lot": p.lot_size}],
                                   "caption": {"title": f"Création {i}"}})
            ids.append(i)
        f.write_text(json.dumps(d))
        self.aimer(*ids) if aimee else self.pousse()
        return ids

    def vider(self, posts=True, stories=True):
        for f, oui in ((self.b.POSTS, posts), (self.b.STORIES, stories)):
            if oui:
                f.write_text(json.dumps({"pieces": []}))
        pool = self.studio.load_pool()
        f = self.d / "data" / "studio" / "choices.json"
        d = json.loads(f.read_text())
        d["choices"] = {k: v for k, v in d["choices"].items()
                        if int(k) in pool and not (posts if pool[int(k)].surface == "post" else stories)}
        f.write_text(json.dumps(d))
        self.pousse()

    def jour(self, j, armes=False):
        passages = [(p, [("refresh",), ("due", "--mode", "auto")]) for p in PASSAGES]
        passages += [("10:20", [("check",)]), ("17:20", [("check",)]), ("20:20", [("weekly", "--days", "8")]),
                     ("23:20", [("weekly", "--days", "8")])]
        for h, cmds in sorted(passages, key=lambda x: x[0]):
            self.regler(j, h)
            self.job(*cmds, armes=armes)

    # ------------------------------------------------------------ bilan
    def bilan(self) -> dict:
        h = self.History.load()
        nouv = lambda bac: [x for x in bac]
        cles_ig = [x["sha"] for x in nouv(self.meta.ig)]
        cles_fb = [x["sha"] for x in nouv(self.meta.fb)]
        deja = {p.get("sha256") for p in json.loads((self.etat / "archives/posts.json").read_text())["posts"]}
        env = [e for e in h.entries if e.surface == "post" and self.b.envoye(e)]
        doubles_cle = [k for k, n in Counter(self.b.cle_de(e) for e in env).items() if n > 1]
        st = sorted(self.meta.stories, key=lambda x: x["quand"])
        vus, ecarts = {}, []
        for s in st:
            if s["sha"] in vus:
                ecarts.append((s["quand"].date() - vus[s["sha"]].date()).days)
            vus[s["sha"]] = s["quand"]
        par_jour = Counter(s["quand"].date() for s in st)
        pj = Counter(s["quand"].date() for s in self.meta.ig)
        return {"posts_instagram": len(self.meta.ig), "posts_facebook": len(self.meta.fb), "stories": len(st),
                "posts_en_double_instagram": len(cles_ig) - len(set(cles_ig)),
                "posts_en_double_facebook": len(cles_fb) - len(set(cles_fb)),
                "anciens_posts_republies": len(deja & (set(cles_ig) | set(cles_fb))),
                "creations_en_double": [k for k in doubles_cle if not k.startswith("article|")],
                "stories_max_par_jour": max(par_jour.values(), default=0), "posts_max_par_jour": max(pj.values(), default=0),
                "stories_ecart_mini_jours": min(ecarts, default=None), "stories_visuels_differents": len(vus),
                "incidents": dict(self.incidents), "sorties": Counter(str(c) for _, _, c in self.sorties),
                "sorties_en_erreur": [(t.isoformat(), c, str(x)[:160]) for t, c, x in self.sorties if x not in (0, "machine coupée")]}

    def fermer(self):
        sys.path.remove(str(self.d / "src"))
        for k in [k for k in sys.modules if k.split(".")[0] == "comptoir"]:
            del sys.modules[k]
        shutil.rmtree(self.tmp, ignore_errors=True)


def simuler(jours, scenario, graine=1, rendu_reel=False, debut=None):
    debut = debut or datetime.now(TZ).date()
    m = Monde(scenario, graine, rendu_reel)
    if scenario in ("vide", "sans_posts", "sans_stories"):
        m.vider(posts=scenario != "sans_stories", stories=scenario != "sans_posts")
    calendrier = []
    for n in range(jours):
        j = debut + timedelta(days=n)
        if scenario in ("alimente", "pannes"):
            if n == 1:                                  # David juge les 35 créations en attente : 40 % de ❤️
                m.aimer(5, 9, 22, 23, 25, 28, 30, 42, 31, 33, 35, 36, 38, 40)
            if n >= 14 and j.weekday() in (0, 3):       # puis 2 séries par semaine
                m.creer(m.rng.choice([2, 3, 4]), "post")
                m.creer(m.rng.choice([0, 1, 1]), "story")
        m.jour(j, armes=scenario == "pannes")
        ig = [x for x in m.meta.ig if x["quand"].date() == j]
        st = [x for x in m.meta.stories if x["quand"].date() == j]
        h = {e.uid: e for e in m.History.load().entries}
        e = lambda s: next((x for x in h.values() if x.date == j.isoformat() and x.surface == s), None)
        m.sans_photos = scenario == "sans_photos"
        calendrier.append({"jour": j.isoformat(), "post": bool(ig), "story": bool(st),
                           "cle_post": m.b.cle_de(e("post")) if e("post") else "", "statut_post": e("post").status if e("post") else "vide",
                           "ref_post": e("post").reference if e("post") else "",
                           "cle_story": m.b.cle_de(e("story")) if e("story") else "", "statut_story": e("story").status if e("story") else "vide",
                           "ref_story": e("story").reference if e("story") else "",
                           "groupe_story": m.planner.Planner(m.produits, [], m.History([])).groupes().get(e("story").reference, "gravure") if e("story") else ""})
    b = m.bilan()
    b["calendrier"] = calendrier
    b["stock_final"] = json.loads((m.d / "data/stock.json").read_text()) if (m.d / "data/stock.json").exists() else None
    if rendu_reel:
        b["dossier"] = str(m.d)
    else:
        m.fermer()
    return b


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--jours", type=int, default=60)
    a.add_argument("--scenario", default="actuel", choices=["actuel", "alimente", "pannes", "vide", "sans_posts", "sans_stories", "sans_photos"])
    a.add_argument("--graine", type=int, default=1)
    a.add_argument("--rendu-reel", action="store_true")
    a.add_argument("--json", default="")
    a.add_argument("--etat", default="", help="dossier data/ figé à utiliser à la place de l'état réel")
    a.add_argument("--debut", default="", help="AAAA-MM-JJ (par défaut : aujourd'hui)")
    x = a.parse_args()
    ETAT = Path(x.etat).resolve() if x.etat else None
    r = simuler(x.jours, x.scenario, x.graine, x.rendu_reel, date.fromisoformat(x.debut) if x.debut else None)
    if x.json:
        Path(x.json).write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str))
    print(json.dumps({k: v for k, v in r.items() if k != "calendrier"}, ensure_ascii=False, indent=1, default=str))
