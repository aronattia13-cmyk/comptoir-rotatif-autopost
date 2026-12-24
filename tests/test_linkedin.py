import json
from datetime import datetime, timedelta

import pytest
import requests

from comptoir import linkedin as L

NOW = datetime(2027, 1, 3, 18, 40, tzinfo=L.PARIS)


@pytest.fixture
def racine(tmp_path):
    (tmp_path / "data/linkedin").mkdir(parents=True)
    (tmp_path / "assets/linkedin").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "assets/linkedin/a.pdf").write_bytes(b"%PDF")
    pubs = [{"id": f"P{i}", "jour": i * 2, "heure": "12:30", "sujet": "S", "niveau": "vert", "valide": True,
             "media": "a.pdf" if i == 0 else "", "texte": f"Organisation du cabinet {i}"} for i in range(20)]
    (tmp_path / "data/linkedin/calendrier.json").write_text(json.dumps({"premier_lundi": "2027-01-04", "publications": pubs}))
    return tmp_path


class Faux:
    def __init__(self, erreur=None):
        self.envois, self.erreur = [], erreur
    organisation = lambda self: "o"
    canal = lambda self, o, c: {"name": "CDR"}
    televerser = lambda self, p, o: "asset"

    def programmer(self, canal, texte, quand, media):
        self.envois.append((texte, quand, media))
        if self.erreur:
            raise self.erreur
        return f"b{len(self.envois)}"


def etat(r):
    return json.loads((r / "data/linkedin/envois.json").read_text())


@pytest.mark.parametrize("t", ["Turbine à 549,99 €", "le lot de 5", "raccord KaVo", "CDR-TUR-KV-LED-L5",
                               "https://lecomptoirdurotatif.com/products/turbine", "110 euros l'unité", "4 709,99 €"])
def test_contenu_promotionnel_bloque(t):
    assert L.conformite(t)


def test_type_de_dispositif_exige_orange():
    p = {"texte": "Combien de turbines ?", "valide": True, "niveau": "vert"}
    assert L.controles(p) and not L.controles({**p, "niveau": "orange"})


def test_non_validee_refusee():
    assert L.controles({"texte": "Bonjour"}) == ["non validée par David"]


def test_simulation_sans_interrupteur(racine):
    f = Faux()
    assert all(l.startswith("SIMULATION") for l in L.envoyer(f, "c", NOW, racine)) and not f.envois


def test_envoi_reel_puis_aucun_doublon(racine):
    (racine / "config/LINKEDIN_ENABLED").touch()
    f = Faux()
    assert len(L.envoyer(f, "c", NOW, racine)) == 7            # 14 jours, une tous les deux jours
    assert f.envois[0][2] == ("document", "asset", "S")
    assert L.envoyer(f, "c", NOW, racine) == [] and len(f.envois) == 7


def test_incertain_jamais_renvoye(racine):
    (racine / "config/LINKEDIN_ENABLED").touch()
    f = Faux(L.EnvoiIncertain("délai"))
    L.envoyer(f, "c", NOW, racine)
    n = len(f.envois)
    assert {e["statut"] for e in etat(racine).values()} == {"incertain"}
    L.envoyer(f, "c", NOW, racine)
    assert len(f.envois) == n


def test_refus_libere_la_reservation(racine):
    (racine / "config/LINKEDIN_ENABLED").touch()
    with pytest.raises(L.BufferError):
        L.envoyer(Faux(L.BufferError("refusé")), "c", NOW, racine)
    assert etat(racine) == {}


def test_reservation_non_enregistree_rien_envoye(racine):
    (racine / "config/LINKEDIN_ENABLED").touch()
    f = Faux()
    with pytest.raises(L.BufferError):
        L.envoyer(f, "c", NOW, racine, persister=lambda m: False)
    assert not f.envois


def test_pas_de_rattrapage_et_file_limitee(racine):
    cal = json.loads((racine / "data/linkedin/calendrier.json").read_text())
    assert all(q > NOW + timedelta(days=9) for _, q in L.a_envoyer(cal, {}, NOW + timedelta(days=10), racine))
    pleins = {f"X{i}": {"due_at": "2027-02-01"} for i in range(8)}
    assert len(L.a_envoyer(cal, pleins, NOW, racine)) == 2


def test_heure_de_paris_en_utc():
    recu = {}

    class S:
        def post(self, url, json=None, **k):
            recu.update(json["variables"]["i"])
            r = requests.Response(); r.status_code = 200
            r._content = b'{"data":{"createPost":{"post":{"id":"1"}}}}'
            return r
    b = L.Buffer("cle", S())
    b.programmer("c", "t", datetime(2027, 1, 4, 12, 30, tzinfo=L.PARIS), None)
    assert recu["dueAt"] == "2027-01-04T11:30:00.000Z"
    b.programmer("c", "t", datetime(2027, 3, 29, 12, 30, tzinfo=L.PARIS), None)
    assert recu["dueAt"] == "2027-03-29T10:30:00.000Z"


def test_calendrier_livre():
    cal = json.loads((L.ROOT / "data/linkedin/calendrier.json").read_text("utf-8"))
    for p in cal["publications"]:
        assert L.controles({**p, "valide": True}) == [], p["id"]
