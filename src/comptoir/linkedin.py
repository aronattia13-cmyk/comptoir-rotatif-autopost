"""LinkedIn (page Entreprise) via l'API Buffer, forfait gratuit.

Module séparé : Instagram et Facebook ne passent jamais par ici.

Verrous, tous nécessaires pour un envoi réel :
  1. le fichier config/LINKEDIN_ENABLED existe (créé par David) ;
  2. la publication porte "valide": true dans data/linkedin/calendrier.json ;
  3. le contrôle de conformité ne trouve rien (ni prix, ni lot, ni référence, ni lien produit) ;
  4. elle n'a jamais été envoyée (data/linkedin/envois.json, réservée AVANT l'envoi).

Secret : BUFFER_API_KEY. Variable : BUFFER_LINKEDIN_CHANNEL_ID.
Commandes : python -m comptoir.linkedin etat | verifier | envoyer | mesures
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parents[2]
PARIS = ZoneInfo("Europe/Paris")
API, UPLOADS = "https://api.buffer.com", "https://uploads.buffer.com/uploads"
HORIZON_JOURS = 14          # la file gratuite est limitée à 10 publications
FILE_MAX = 10
LONGUEUR_MAX = 1200

# Position ANSM (groupe de travail du 11/06/2025) : LinkedIn = réseau ouvert. Une publication qui
# promeut un dispositif exige des mentions et la désactivation des réactions : elle est donc bloquée ici.
INTERDITS = {
    "prix": r"\d[\d\s\u202f\u00a0.,]*\s?(€|euros?\b)",
    "lot chiffré": r"\blots?\s+de\s+\d+",
    "référence": r"\bCDR-[A-Z0-9-]+",
    "marque ou modèle": r"\b(kavo|satelec|woodpecker|ems|dte|nsk|multiflex|ti-?max)\b",
    "lien produit": r"lecomptoirdurotatif\.(com|fr)/(products|collections)",
}
A_RELIRE = r"\b(turbines?|contre-angles?|détartreurs?|pièces? à main|autoclaves?)\b"


class BufferError(RuntimeError):
    pass


class EnvoiIncertain(BufferError):
    """La requête a pu aboutir : ne jamais renvoyer automatiquement."""


def conformite(texte: str) -> list[str]:
    return [nom for nom, motif in INTERDITS.items() if re.search(motif, texte, re.I)]


def controles(p: dict, racine: Path = ROOT) -> list[str]:
    """Motifs de refus d'une publication (liste vide = envoyable)."""
    motifs = [f"contenu promotionnel : {m}" for m in conformite(p["texte"])]
    if p.get("niveau") != "orange" and re.search(A_RELIRE, p["texte"], re.I):
        motifs.append("cite un type de dispositif : à classer « orange » et à relire")
    if p.get("valide") is not True:
        motifs.append("non validée par David")
    if len(p["texte"]) > LONGUEUR_MAX:
        motifs.append(f"texte trop long ({len(p['texte'])} > {LONGUEUR_MAX})")
    if p.get("media") and not (racine / "assets" / "linkedin" / p["media"]).is_file():
        motifs.append(f"visuel introuvable : {p['media']}")
    return motifs


def horaire(cal: dict, p: dict) -> datetime:
    h, m = map(int, p["heure"].split(":"))
    j = date.fromisoformat(cal["premier_lundi"]) + timedelta(days=p["jour"])
    return datetime(j.year, j.month, j.day, h, m, tzinfo=PARIS)


def a_envoyer(cal: dict, envois: dict, now: datetime, racine: Path = ROOT) -> list[tuple[dict, datetime]]:
    """Publications à programmer. Une date passée n'est jamais rattrapée."""
    en_file = sum(1 for e in envois.values() if e.get("due_at", "") > now.astimezone(timezone.utc).isoformat())
    out = []
    for p in sorted(cal["publications"], key=lambda x: x["jour"]):
        quand = horaire(cal, p)
        if p["id"] not in envois and now + timedelta(minutes=30) < quand <= now + timedelta(days=HORIZON_JOURS) \
                and not controles(p, racine):
            out.append((p, quand))
    return out[:max(0, FILE_MAX - en_file)]


class Buffer:
    def __init__(self, cle: str, session=requests):
        if not cle:
            raise BufferError("secret BUFFER_API_KEY absent")
        self.h, self.s = {"Authorization": f"Bearer {cle.strip()}"}, session

    def gql(self, query: str, variables: dict | None = None, ecriture: bool = False) -> dict:
        try:
            r = self.s.post(API, json={"query": query, "variables": variables or {}}, headers=self.h, timeout=60)
        except requests.RequestException as exc:
            raise (EnvoiIncertain if ecriture else BufferError)(f"réseau : {exc.__class__.__name__}") from exc
        if r.status_code >= 500 and ecriture:
            raise EnvoiIncertain(f"HTTP {r.status_code}")
        if r.status_code != 200:
            raise BufferError(f"HTTP {r.status_code}")
        d = r.json()
        if d.get("errors"):
            raise BufferError("; ".join(e.get("message", "?") for e in d["errors"]))
        return d["data"]

    def organisation(self) -> str:
        return self.gql("query { account { organizations { id } } }")["account"]["organizations"][0]["id"]

    def canal(self, org: str, canal_id: str) -> dict:
        q = "query($o: OrganizationId!) { channels(input: {organizationId: $o}) { id name service } }"
        for c in self.gql(q, {"o": org})["channels"]:
            if c["id"] == canal_id:
                if c["service"].lower() != "linkedin":
                    raise BufferError(f"le canal configuré est « {c['service']} », pas LinkedIn")
                return c
        raise BufferError("canal LinkedIn introuvable dans Buffer")

    def televerser(self, chemin: Path, org: str) -> str:
        b = lambda s: base64.b64encode(s.encode()).decode()
        data = chemin.read_bytes()
        r = self.s.post(UPLOADS, data=data, timeout=120, headers={
            **self.h, "Tus-Resumable": "1.0.0", "Content-Type": "application/offset+octet-stream",
            "Upload-Length": str(len(data)),
            "Upload-Metadata": f"filename {b(chemin.name)},organizationId {b(org)}"})
        if r.status_code != 201:
            raise BufferError(f"envoi du visuel refusé : HTTP {r.status_code}")
        a = r.json()
        if a.get("status") != "ready":
            raise BufferError(f"visuel non prêt : {a.get('status')}")
        return a["id"]

    def programmer(self, canal: str, texte: str, quand: datetime, media: tuple[str, str, str] | None) -> str:
        entree = {"text": texte, "channelId": canal, "schedulingType": "automatic", "mode": "customScheduled",
                  "dueAt": quand.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}
        if media:
            genre, ident, titre = media
            entree["assets"] = [{genre: {"id": ident, **({"title": titre} if genre == "document" else {})}}]
        q = ("mutation($i: CreatePostInput!) { createPost(input: $i) { "
             "... on PostActionSuccess { post { id } } ... on MutationError { message } } }")
        res = self.gql(q, {"i": entree}, ecriture=True)["createPost"]
        if "post" not in res:
            raise BufferError(res.get("message", "réponse inattendue"))
        return res["post"]["id"]

    def mesures(self, post_id: str) -> dict:
        q = "query($i: PostInput!) { post(input: $i) { metrics { type value } metricsUpdatedAt } }"
        p = self.gql(q, {"i": {"id": post_id}})["post"]
        return {m["type"]: m["value"] for m in p.get("metrics") or []}


def _lire(p: Path, defaut):
    return json.loads(p.read_text("utf-8")) if p.exists() else defaut


def _ecrire(p: Path, d):
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", "utf-8")


def envoyer(client: Buffer | None, canal: str, now: datetime, racine: Path = ROOT, persister=lambda m: True) -> list[str]:
    dossier = racine / "data" / "linkedin"
    cal, f = _lire(dossier / "calendrier.json", {"publications": []}), dossier / "envois.json"
    envois = _lire(f, {})
    reel = (racine / "config" / "LINKEDIN_ENABLED").exists()
    lignes, org = [], None
    for p, quand in a_envoyer(cal, envois, now, racine):
        if not reel:
            lignes.append(f"SIMULATION {p['id']} {quand:%d/%m/%Y %H:%M} {p['sujet']}")
            continue
        if org is None:
            org = client.organisation()
            client.canal(org, canal)
        media = None
        if p.get("media"):
            chemin = racine / "assets" / "linkedin" / p["media"]
            genre = "document" if chemin.suffix == ".pdf" else "image"
            media = (genre, client.televerser(chemin, org), p["sujet"])
        envois[p["id"]] = {"statut": "réservé", "due_at": quand.astimezone(timezone.utc).isoformat()}
        _ecrire(f, envois)
        if not persister(f"LinkedIn : réservation {p['id']}"):
            raise BufferError("réservation non enregistrée : rien n'a été envoyé")
        try:
            envois[p["id"]].update(statut="programmé", buffer_id=client.programmer(canal, p["texte"], quand, media))
        except EnvoiIncertain as exc:
            envois[p["id"]].update(statut="incertain", erreur=str(exc))
        except BufferError:
            del envois[p["id"]]
            _ecrire(f, envois)
            raise
        _ecrire(f, envois)
        lignes.append(f"{envois[p['id']]['statut'].upper()} {p['id']} {quand:%d/%m/%Y %H:%M}")
    return lignes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="comptoir.linkedin")
    ap.add_argument("commande", choices=["etat", "verifier", "envoyer", "mesures"])
    cmd = ap.parse_args(argv).commande
    dossier = ROOT / "data" / "linkedin"
    cal, envois = _lire(dossier / "calendrier.json", {"publications": []}), _lire(dossier / "envois.json", {})
    if cmd == "etat":
        for p in cal["publications"]:
            m = controles(p)
            print(p["id"], f"{horaire(cal, p):%d/%m/%Y}", envois.get(p["id"], {}).get("statut") or ("prête" if not m else "; ".join(m)))
        return 0
    canal = os.environ.get("BUFFER_LINKEDIN_CHANNEL_ID", "").strip()
    if cmd == "envoyer":
        from .run import persister
        reel = (ROOT / "config" / "LINKEDIN_ENABLED").exists()
        client = Buffer(os.environ.get("BUFFER_API_KEY", "")) if reel else None
        for l in envoyer(client, canal, datetime.now(PARIS), persister=persister) or ["Rien à programmer."]:
            print(l)
        return 1 if any(e["statut"] == "incertain" for e in _lire(dossier / "envois.json", {}).values()) else 0
    client = Buffer(os.environ.get("BUFFER_API_KEY", ""))
    if cmd == "verifier":
        c = client.canal(client.organisation(), canal)
        print(f"OK : canal LinkedIn « {c['name']} ». Rien n'a été publié.")
        return 0
    mes = {i: client.mesures(e["buffer_id"]) for i, e in envois.items() if e.get("buffer_id")}
    _ecrire(dossier / "mesures.json", mes)
    print(f"{len(mes)} publication(s) mesurée(s)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BufferError as exc:
        print(f"ERREUR : {exc}")
        sys.exit(1)
