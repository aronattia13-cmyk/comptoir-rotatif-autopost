"""Bibliothèques séparées : posts à usage unique, stories réutilisables, stocks vides, pannes."""
import json
import os
import re
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from comptoir import bibliotheque as b
from comptoir.history import Entry, History

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
REEL = json.loads((ROOT / "config" / "settings.json").read_text())


def simuler(jours, scenario, graine=1):
    """Dans un processus à part : le simulateur remplace l'horloge et Meta."""
    out = subprocess.run([sys.executable, str(ROOT / "scripts" / "simulation.py"), "--jours", str(jours),
                          "--scenario", scenario, "--graine", str(graine), "--debut", "2026-12-22",
                          "--etat", str(ROOT / "tests" / "fixtures" / "etat_2026-12-21")], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


def sans_doublon(r):
    assert r["posts_en_double_instagram"] == r["posts_en_double_facebook"] == r["anciens_posts_republies"] == 0, r
    assert r["creations_en_double"] == [] and r["stories_max_par_jour"] <= 1 and r["posts_max_par_jour"] <= 1, r


def entree(uid, layout="a-blanc", ref="turbine", statut="published", surface="post", famille="product", sujet="s", **p):
    return Entry(uid=uid, date=uid[:10], slot="x", family=famille, surface=surface, subject=sujet, reference=ref,
                 layout=layout, category="turbine", status=statut, platforms=p)


# ------------------------------------------------------------ simulations de bout en bout
def test_soixante_jours_stock_reel_sans_erreur_ni_doublon():
    r = simuler(60, "actuel")
    sans_doublon(r)
    assert r["stories"] == 60 and r["sorties_en_erreur"] == []
    assert r["stories_ecart_mini_jours"] >= 28


def test_nouveaux_favoris_publies_une_seule_fois():
    r = simuler(40, "alimente")
    sans_doublon(r)
    assert r["posts_instagram"] > 15 and r["stories"] == 40 and r["sorties_en_erreur"] == []


@pytest.mark.parametrize("scenario,posts,stories", [("vide", 0, 0), ("sans_posts", 0, 12), ("sans_stories", None, 0)])
def test_stock_vide_aucune_erreur(scenario, posts, stories):
    r = simuler(12, scenario)
    assert r["sorties_en_erreur"] == [] and r["stories"] == stories
    assert posts is None or r["posts_instagram"] == posts
    sans_doublon(r)


def test_photos_shopify_injoignables_les_stories_continuent():
    """Une story dont la photo est injoignable est remplacée par une autre ; rien ne bloque."""
    r = simuler(20, "sans_photos")
    assert r["sorties_en_erreur"] == [] and r["stories"] >= 14
    sans_doublon(r)


@pytest.mark.parametrize("graine", [1, 2, 3])
def test_pannes_et_relances_jamais_de_doublon(graine):
    r = simuler(30, "pannes", graine)
    assert sum(r["incidents"].values()) > 10          # les pannes ont bien eu lieu
    sans_doublon(r)


# ------------------------------------------------------------ archive
def test_prix_et_date_ne_rendent_pas_un_post_nouveau():
    a, c = entree("2026-11-24-tue-post"), entree("2027-05-01-sat-post", statut="planned")
    c.price = "1.00"
    assert b.cle_de(a) == b.cle_de(c)


def test_meme_produit_autre_creation_autorisee():
    assert b.cle_de(entree("2026-12-19-a", layout="studio-02")) != b.cle_de(entree("2026-12-20-a", layout="studio-45"))


def test_archive_jamais_reduite_et_complementaire_de_l_historique(tmp_path):
    f = tmp_path / "a.json"
    h = History([entree("2026-11-24-tue-post", instagram={"status": "published", "id": "1"})], tmp_path / "h.json")
    assert b.archiver(h, path=f) == 1 and b.archiver(h, path=f) == 0
    k = b.cle_de(h.entries[0])
    assert k in b.cles_archivees(History([], tmp_path / "h.json"), path=f)               # historique perdu
    assert k in b.cles_archivees(h, path=tmp_path / "absent.json")                       # archive perdue
    b.archiver(History([], tmp_path / "h.json"), path=f)
    assert len(b.lire_archive(f)) == 1


@pytest.mark.parametrize("statut", ["reserve", "uncertain", "published"])
def test_envoi_possible_compte_comme_envoye(statut):
    assert b.envoye(entree("2026-12-22-a", statut="planned", instagram={"status": statut}))


@pytest.mark.parametrize("statut", ["missed", "failed", "planned"])
def test_post_non_envoye_reste_disponible(statut):
    assert not b.envoye(entree("2026-12-22-a", statut=statut))


def test_archive_illisible_suspend_les_posts(tmp_path):
    f = tmp_path / "a.json"
    f.write_text("{cassé")
    with pytest.raises(b.ArchiveIllisible):
        b.lire_archive(f)


def test_archive_reelle_contient_les_30_posts_publies():
    uids = {p["uid"] for p in b.lire_archive(ROOT / "data" / "archives" / "posts.json")}
    assert len(uids) >= 30 and "2026-11-16-mon-product" in uids and "2026-12-21-mon-post" in uids


def test_bibliotheque_posts_ne_contient_rien_de_deja_publie():
    archives = {p["cle"] for p in b.lire_archive(ROOT / "data" / "archives" / "posts.json")}
    sur = {b.cle("post", x["family"], x["reference"], x["layout"], x["subject"])
           for x in json.loads(b.POSTS.read_text())["pieces"]}
    # après publication, une pièce peut figurer dans les deux : c'est l'archive qui l'emporte
    h = History([], Path("x"))
    assert not ({k for k in sur if k not in archives} & b.cles_archivees(h, path=ROOT / "data/archives/posts.json"))


# ------------------------------------------------------------ rotation des stories
def pieces(n, groupes=3):
    return [{"cle": f"produit|p{i}|a", "groupe": f"g{i % groupes}", "subject": f"s{i}"} for i in range(n)]


def story(jour, i, groupes=3):
    e = entree(f"{jour}-s", layout="a", ref=f"p{i}", surface="story", sujet=f"s{i}")
    return e, {f"p{k}": f"g{k % groupes}" for k in range(50)}


def test_petite_bibliotheque_les_regles_s_assouplissent():
    j, h = date(2027, 1, 1), History([], Path("x"))
    for n in range(60):                                  # 9 stories seulement : jamais bloquée, jamais < 7 jours
        c = b.choisir_story(pieces(9), h, j + timedelta(days=n), {f"p{k}": f"g{k % 3}" for k in range(9)}, REEL)
        assert c, n
        h.entries.append(story((j + timedelta(days=n)).isoformat(), int(c["cle"].split("|")[1][1:]))[0])
    vus = {}
    for e in h.entries:
        if e.reference in vus:
            assert (date.fromisoformat(e.date) - vus[e.reference]).days >= 7
        vus[e.reference] = date.fromisoformat(e.date)


def test_posts_sans_influence_sur_les_stories():
    j, g = date(2027, 1, 10), {f"p{k}": f"g{k % 3}" for k in range(9)}
    vide = b.choisir_story(pieces(9), History([], Path("x")), j, g, REEL)
    posts = [entree(f"2027-01-{d:02d}-p", layout="a", ref=f"p{d % 9}", sujet=f"s{d % 9}") for d in range(1, 11)]
    assert b.choisir_story(pieces(9), History(posts, Path("x")), j, g, REEL) == vide


def test_bibliotheque_vide_renvoie_rien():
    h = History([], Path("x"))
    assert b.choisir_story([], h, date(2027, 1, 1), {}, REEL) is None and b.choisir_post([], h, date(2027, 1, 1), {}) is None


# ------------------------------------------------------------ workflows
@pytest.mark.parametrize("f", ["due.yml", "rattrapage.yml", "publish-test.yml"])
def test_chaque_workflow_qui_publie_reserve_avant_l_envoi(f):
    s = (ROOT / ".github/workflows" / f).read_text()
    assert "AUTOPOST_PERSIST: git" in s and "contents: write" in s and "group: comptoir-state" in s
    assert re.search(r"checkout@v5\n\s+with: \{ ref: main \}", s)


def test_la_planification_ne_depend_pas_des_tests():
    assert "pytest" not in (ROOT / ".github/workflows/weekly.yml").read_text()


def git(d, *a):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=d, capture_output=True, text=True, check=True).stdout


def test_reservation_enregistree_meme_si_le_depot_a_bouge(tmp_path):
    d, x, y = tmp_path / "distant.git", tmp_path / "x", tmp_path / "y"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(d))
    git(tmp_path, "clone", "-q", str(d), str(x))
    (x / "data").mkdir()
    (x / "data/history.json").write_text("[]")
    git(x, "checkout", "-q", "-B", "main")
    git(x, "add", "."), git(x, "commit", "-qm", "0"), git(x, "push", "-q", "origin", "main")
    git(tmp_path, "clone", "-q", str(d), str(y))
    (y / "data/choices.json").write_text("{}")           # le Studio enregistre un ❤️ au même moment
    git(y, "add", "."), git(y, "commit", "-qm", "studio"), git(y, "push", "-q", "origin", "main")
    (x / "data/history.json").write_text('["reserve"]')
    r = subprocess.run(["bash", str(ROOT / "scripts/enregistrer.sh"), "Réservation"], cwd=x, env={**os.environ, "HOME": str(tmp_path)})
    assert r.returncode == 0
    assert "reserve" in git(d, "show", "main:data/history.json") and git(d, "show", "main:data/choices.json")


def test_reservation_impossible_signalee(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main", ".")
    (tmp_path / "data").mkdir()
    (tmp_path / "data/h.json").write_text("[]")
    env = {**os.environ, "HOME": str(tmp_path), "PATH": f"{tmp_path}/bin:{os.environ['PATH']}"}
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/sleep").write_text("#!/bin/sh\n"), (tmp_path / "bin/sleep").chmod(0o755)
    assert subprocess.run(["bash", str(ROOT / "scripts/enregistrer.sh"), "R"], cwd=tmp_path, env=env, capture_output=True).returncode == 1


# ------------------------------------------------------------ sortie du stock après publication
def test_post_publie_sort_du_stock_mais_reste_archive():
    from comptoir import studio
    ok = {"instagram": {"status": "published", "id": "1"}, "facebook": {"status": "published", "id": "2"}}
    partiel = {"instagram": {"status": "published", "id": "3"}, "facebook": {"status": "uncertain"}}
    p = json.loads(b.POSTS.read_text())["pieces"][0]
    std = Entry(uid="2026-12-23-p", date="2026-12-23", slot="x", family=p["family"], surface="post", subject=p["subject"],
                reference=p["reference"], layout=p["layout"], category="c", status="published", platforms=ok)
    h = History([entree("2026-12-22-p", layout="studio-04", **ok), std,
                 entree("2026-12-24-p", layout="studio-03", statut="uncertain", **partiel),
                 entree("2026-12-24-s", layout="studio-13", surface="story", instagram={"status": "published", "id": "4"})])
    b.archiver(h)
    n = len(json.loads(b.POSTS.read_text())["pieces"])
    assert "studio-04" in b.retirer_publies(h)
    assert len(json.loads(b.POSTS.read_text())["pieces"]) == n - 1
    pool = studio.load_pool()
    assert 4 not in pool and 3 in pool and 13 in pool                 # partiel et story : conservés
    assert not (studio.ROOT / "data/studio/pool/04.jpg").exists() and (studio.ROOT / "data/studio/pool/13.jpg").exists()
    assert "studio-04" in b.cles_archivees(h) and b.cle_de(std) in b.cles_archivees(h)
    assert b.retirer_publies(h) == []                                # relance sans effet


def test_sans_archive_rien_n_est_supprime():
    from comptoir import studio
    h = History([entree("2026-12-22-p", layout="studio-04", instagram={"status": "published", "id": "1"})])
    assert b.retirer_publies(h) == [] and 4 in studio.load_pool()
