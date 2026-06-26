#!/usr/bin/env python3
"""prcr.py — lib commune du pipeline Player-CR générique (class-agnostic).

Toute donnée class-spécifique vient du registre (registry/classes/<class>.json) ;
aucun spell-ID ni nom de spé n'est codé en dur dans les étages. Tous les scripts
déterministes importent ce module et obtiennent leur contexte via prcr.context().

Conventions de tables raid.db (génériques, inchangées vs Jakpit) :
  jp_*  = JOUEUR PRINCIPAL analysé (pas "Jakpit" — "joueur principal")
  tp_*  = cohorte TOP-20 (benchmark)
  wcl_raw / done_marker = infra cache (schema.sql du skill)
"""
import os, sys, json, argparse

# Racine du repo = parent de engine/. Override possible via PLAYER_CR_ROOT.
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import wcl  # noqa: E402  (lib WCL stdlib-only, VENDORÉE dans engine/ — class-agnostic)
ROOT = os.environ.get("PLAYER_CR_ROOT") or os.path.dirname(HERE)

DIFFNAME = {1: "LFR", 3: "NM", 4: "HM", 5: "M"}


# ---------- chargement registre ----------
def load_class(cls):
    p = os.path.join(ROOT, "registry", "classes", f"{cls}.json")
    return json.load(open(p, encoding="utf-8"))


def load_raid(slug="soo"):
    p = os.path.join(ROOT, "registry", "raid", f"{slug}.json")
    return json.load(open(p, encoding="utf-8"))


def load_raid_burst(slug="soo"):
    """Topologie de BURST PAR BOSS (raid/<slug>_burst.json) — couplée au RAID, pas à
    la classe. {boss_en -> {"kind": pull|execute|mid, "note": str}}. Fichier absent =>
    {} (le module opener dégrade en burst_kind='?' au lieu de crasher)."""
    p = os.path.join(ROOT, "registry", "raid", f"{slug}_burst.json")
    if not os.path.exists(p):
        return {}
    return (json.load(open(p, encoding="utf-8")) or {}).get("burst", {})


def spec_of(reg, spec):
    """spec dict, accepte la clé spec ('affliction') ou le wcl_spec_name ('Affliction')."""
    if spec in reg["specs"]:
        return reg["specs"][spec]
    for k, sd in reg["specs"].items():
        if sd.get("wcl_spec_name") == spec:
            return sd
    raise KeyError(f"spec {spec} absente du registre {reg['class']}")


# ---------- helpers d'IDs (tous dérivés du registre) ----------
def _items(d):
    """items d'un dict de registre en IGNORANT les clés-commentaire (_*) — les registres
    utilisent des clés `_note`/`_xxx` pour documenter ; int('_note') planterait."""
    return [(k, v) for k, v in (d or {}).items() if not str(k).startswith("_")]


def merged_sig(reg):
    """{id(int) -> wcl_spec_name} : signatures de casts pour inférer la spé (specID=0 en MoP)."""
    out = {}
    for sd in reg["specs"].values():
        for i, _ in _items(sd.get("sig")):
            out[int(i)] = sd["wcl_spec_name"]
    return out


def sig_by_spec(reg):
    """{wcl_spec_name -> {id(int): nom}} (scoring d'inférence de spé)."""
    return {sd["wcl_spec_name"]: {int(i): n for i, n in _items(sd.get("sig"))}
            for sd in reg["specs"].values()}


def lust_ids(reg):
    """liste d'ids des effets type Lust/Héroïsme à pister sur le joueur (registre seul ;
    NE PAS hardcoder Drums/146555 ici — s'il manque, l'ajouter dans reg['lust_ids'])."""
    return [int(i) for i in reg.get("lust_ids", [])]


def potion_ids(reg):
    """ids des potions DPS in-combat (1 seule autorisée par combat, invariant A13)."""
    return [int(i) for i in reg.get("potions_in_combat", [])]


def snapshot_cd(reg, spec):
    """id pivot du snapshot DoT de la spé (type Dark Soul), ou None si pas de snapshot."""
    v = spec_of(reg, spec).get("snapshot_cd")
    return int(v) if v else None


def snap_set(reg, spec=None):
    """set d'ids de buffs snapshot/burst à pister (lust + potions + snap_hint de la/les spé)."""
    s = set(reg.get("lust_ids", [])) | set(reg.get("potions_in_combat", []))
    specs = [spec] if spec else list(reg["specs"])
    for sp in specs:
        for i, _ in _items(spec_of(reg, sp).get("snap_hint")):
            s.add(int(i))
    return s


def snap_names(reg):
    """{id(int) -> nom} pour tous les buffs snapshot/burst connus du registre."""
    out = {i: "Lust/Héroïsme" for i in reg.get("lust_ids", [])}
    for i in reg.get("potions_in_combat", []):
        out[i] = "Potion"
    for sd in reg["specs"].values():
        for i, n in _items(sd.get("snap_hint")):
            out[int(i)] = n
    return out


def dots(reg, spec):
    """{id(int) -> {name,dur_ms,snapshots}} des DoT entretenus de la spé."""
    return {int(i): d for i, d in _items(spec_of(reg, spec).get("dots"))}


def dot_names(reg, spec):
    return {i: d["name"] for i, d in dots(reg, spec).items()}


def core_dots(reg, spec):
    """{id -> nom} des DoT « cœur » à capturer dans la fenêtre du CD snapshot.
    = DoT avec snapshot_core==true ; à défaut (aucune entrée n'a la clé) on retombe
    sur snapshots==true. Permet d'exclure un DoT qui snapshot mais qu'on spamme en
    continu (ex Hantise/Haunt, 8s) du score de capture, SANS hardcoder d'ID dans les
    étages — l'intention vit dans le registre."""
    d = dots(reg, spec)
    has_flag = any("snapshot_core" in v for v in d.values())
    if has_flag:
        return {i: v["name"] for i, v in d.items() if v.get("snapshot_core")}
    return {i: v["name"] for i, v in d.items() if v.get("snapshots")}


def dot_dur(reg, spec):
    return {i: d["dur_ms"] for i, d in dots(reg, spec).items() if d.get("dur_ms")}


def keycast(reg, spec):
    """{id(int) -> nom court} des boutons de rotation suivis."""
    return {int(i): n for i, n in _items(spec_of(reg, spec).get("keycast"))}


def defensives(reg):
    return {int(i): n for i, n in _items(reg.get("defensives"))}


def has_module(reg, spec, mod):
    return mod in spec_of(reg, spec).get("section_modules", [])


# ---------- contexte d'exécution ----------
class Ctx:
    def __init__(self, a):
        self.player = a.player
        self.realm = a.realm
        self.region = a.region
        self.cls = a.cls
        self.raid_slug = a.raid
        default_wd = (os.environ.get("PLAYER_CR_WORKDIR")
                      or os.path.join(ROOT, "workdirs", f"{a.player.lower()}-{a.cls}"))
        self.workdir = os.path.expanduser(a.workdir or default_wd)
        os.makedirs(self.workdir, exist_ok=True)
        os.makedirs(os.path.join(self.workdir, "digests"), exist_ok=True)
        self.reg = load_class(a.cls)
        self.raid = load_raid(a.raid)
        self.burst = load_raid_burst(a.raid)  # {boss_en -> {kind,note}} ; couplé au RAID
        wcl.load_env(self.workdir)
        self._be = None

    @property
    def be(self):
        if self._be is None:
            self._be = wcl.Backend(self.workdir)
        return self._be

    def dig(self, name):
        return os.path.join(self.workdir, "digests", name)

    def coverage(self):
        return json.load(open(os.path.join(self.workdir, "coverage.json"), encoding="utf-8"))

    def boss_slug(self, en):
        for b in self.raid["bosses"]:
            if b["en"] == en:
                return b["slug"]
        return en.lower().replace(" ", "_").replace("'", "")

    def boss_fr(self, en):
        for b in self.raid["bosses"]:
            if b["en"] == en:
                return b["fr"]
        return en

    def burst_of(self, en):
        """topologie de burst (kind, note) pour ce boss — depuis le registre raid
        (raid/<slug>_burst.json), pas de table hardcodée dans les étages."""
        b = self.burst.get(en)
        if not b:
            return ("?", "")
        return (b.get("kind", "?"), b.get("note", ""))


def add_common_args(p):
    p.add_argument("--player", required=True, help="nom exact du joueur (WCL)")
    p.add_argument("--realm", default="", help="serveur slug (ex: auberdine)")
    p.add_argument("--region", default="eu")
    p.add_argument("--class", dest="cls", required=True, help="slug classe (ex: hunter)")
    p.add_argument("--raid", default="soo")
    p.add_argument("--workdir", default="", help="défaut <repo>/workdirs/<player>-<class> (ou $PLAYER_CR_WORKDIR)")
    return p


def context(argv=None, extra=None):
    p = argparse.ArgumentParser()
    add_common_args(p)
    if extra:
        extra(p)
    a = p.parse_args(argv)
    return Ctx(a), a


if __name__ == "__main__":
    ctx, a = context()
    print(f"player={ctx.player} class={ctx.cls} workdir={ctx.workdir}")
    print(f"specs={list(ctx.reg['specs'])} | merged_sig={len(merged_sig(ctx.reg))} ids | "
          f"snap={len(snap_set(ctx.reg))} ids | lust={lust_ids(ctx.reg)} | "
          f"raid={ctx.raid['raid_slug']} {len(ctx.raid['bosses'])} boss | burst={len(ctx.burst)} boss")
