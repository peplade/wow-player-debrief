#!/usr/bin/env python3
"""build_cr.py — renderer GÉNÉRIQUE (class-agnostic) du Player-CR.

Généralise ~/raids/jakpit-warlock/build_jakpit.py : le MOTEUR de rendu (markdown→HTML,
tables génériques, dossiers accordéons, CSS, JS Chart.js, linkify wowhead, badges) est
repris TEL QUEL ; seul le CONTENU class/joueur-spécifique est paramétré, depuis trois sources :

  1. ctx (prcr.context)        — identité (joueur, classe), chemins (workdir), raid (boss FR/slug).
  2. le REGISTRE              — WH_IDS (fusion des wh_ids de chaque spé + raid/<slug>_whids.json),
                                noms de spé + clé/axes/modules, labels de DoT.
  3. digests/page_copy.json   — TOUTE la prose éditoriale (hero, intros de section, méthode).
                                Clé absente → fallback NEUTRE générique (zéro prose class-spé en dur).

Sections conditionnées par classe/spé (activées depuis le registre) :
  - pets             ssi reg["has_pets"].
  - snapshot_dot     ssi module 'snapshot_dot' dans section_modules de la spé principale.
  - haste/stats      ssi module 'haste'|'stats' présent ET digest section_haste présent.
  - resource_overcap / procs / prepot : ssi module présent ET digest présent.
  - spec (table N specs), standing/paliers/phase-par-phase/survie/dossiers/méthode : universels.
Digest attendu absent ⇒ section sautée avec un log [skip] ; JAMAIS de crash, JAMAIS de
prose de remplacement en dur.

Garanties conservées de l'original :
  - sources/caveats des digests = JAMAIS rendus (privés) — render_meta_block() = "".
  - linkify_ids : regex token-entier (lookbehind/ahead [\\d./=]), backticks consommés ;
    map issue de l'allowlist registre → aucun nombre DPS/rating ne peut devenir un lien.
  - <meta robots noindex> ; sortie ctx.workdir/pages/index.html.

Aucun fallback chiffré en dur (Malkorok 260583, trinket 308308, plafonds…) : tout vient du
digest ou est neutralisé. Si la source manque, la sous-partie est omise.

Usage :
  python3 build_cr.py --player Jakpit --class warlock --raid soo \\
      [--main-spec affliction] [--workdir ~/raids/jakpit-warlock]
"""
import os
import re
import json
import html
import statistics as _stats

import prcr


# =====================================================================================
#  CONTEXTE + CHARGEMENT DIGESTS
# =====================================================================================
def _extra(p):
    p.add_argument("--main-spec", default="",
                   help="spé principale (clé registre ou wcl_spec_name). Défaut = 1ʳᵉ spé du registre.")


ctx, ARGS = prcr.context(extra=_extra)
REG = ctx.reg
D = os.path.join(ctx.workdir, "digests")
OUT = os.path.join(ctx.workdir, "pages", "index.html")
os.makedirs(os.path.dirname(OUT), exist_ok=True)


def L(name):
    """Charge un digest JSON ou None s'il est absent (jamais de crash)."""
    path = os.path.join(D, name)
    return json.load(open(path, encoding="utf-8")) if os.path.exists(path) else None


def _skip(section, why):
    print(f"[skip] section '{section}' : {why}", flush=True)


# --- spé principale (pilote les modules conditionnels + la lecture sim) -------------
def _resolve_main_spec():
    if ARGS.main_spec:
        try:
            sd = prcr.spec_of(REG, ARGS.main_spec)
            for k, v in REG["specs"].items():
                if v is sd:
                    return k
        except KeyError:
            print(f"[warn] --main-spec '{ARGS.main_spec}' inconnue → 1ʳᵉ spé du registre", flush=True)
    return next(iter(REG["specs"]))


MAIN_SPEC = _resolve_main_spec()
MAIN_SD = REG["specs"][MAIN_SPEC]
MAIN_SPEC_FR = MAIN_SD.get("wcl_spec_name", MAIN_SPEC.capitalize())
PLAYER = ctx.player
CLASS_FR = REG.get("class_fr") or REG["class"].capitalize()
RAID_FR = ctx.raid.get("raid", ctx.raid.get("raid_slug", "raid"))


def has_module(mod):
    return prcr.has_module(REG, MAIN_SPEC, mod)


# --- digests source-de-vérité (tous optionnels) -------------------------------------
sim = L("sim_summary.json")
phv = L("phases_v2.json")
perc = L("percentiles.json") or {}
arche = {a["key"]: a for a in (L("archetype_map.json") or [])}
timeline = L("timeline.json") or {}
sec_gear = L("section_gear.json")
sec_haste = L("section_haste.json")
sec_spec = L("section_spec.json")
sec_fuites = L("section_fuites.json")
sec_pets = L("section_pets.json")
sec_survie = L("section_survie.json")
sec_prepot = L("section_prepot.json")
sec_ouvertures = L("section_ouvertures.json")
sec_snapshot = L("section_snapshot.json") or L("section_snapshot_dot.json")
sec_resource = L("section_resource.json") or L("section_resource_overcap.json")
sec_procs = L("section_procs.json")
sec_stats = L("section_stats.json")  # alias "stats" du module haste pour certaines classes

# page_copy = TOUTE la prose éditoriale par-run (class/joueur-spécifique)
COPY = L("page_copy.json") or {}
COPY_INTROS = COPY.get("section_intros", {}) or {}
if not COPY:
    print("[warn] digests/page_copy.json absent → prose neutre générique partout (aucun contenu inventé)", flush=True)


# =====================================================================================
#  NOMS DE BOSS (FR/slug/ordre) — depuis le registre raid via ctx
# =====================================================================================
ORDER_EN = [b["en"] for b in ctx.raid["bosses"]]
ORDER_INDEX = {en: i for i, en in enumerate(ORDER_EN)}


def base_boss(n):
    return n.split(" (")[0].strip()


def fr(en):
    """Nom FR via le registre raid (ctx.boss_fr gère le nom de base)."""
    return ctx.boss_fr(base_boss(en))


def fmt(n):
    try:
        return f"{round(n):,}".replace(",", " ")
    except Exception:
        return str(n)


def pct_fr(x, plus=True):
    """Pourcentage à la française : point décimal → virgule, espace avant %."""
    try:
        s = f"{x:+.1f}" if plus else f"{x:.1f}"
        return s.replace(".", ",") + " %"
    except Exception:
        return str(x)


def esc(s):
    return html.escape(str(s), quote=False)


def diff_badge(diff):
    d = (diff or "").strip()
    cls = "hm" if d.upper() in ("HM", "H", "HÉROÏQUE", "HEROIC", "M", "MYTHIC") else "nm"
    return f"<span class='badge {cls}'>{esc(d) if d else '—'}</span>"


# Percentile lookup par nom-de-base
PERC_BY_BASE = {base_boss(k): v for k, v in perc.items()}

# Standing → dict par key (ordre raid) — dégrade proprement si phases_v2 absent
STANDING = {s["key"]: s for s in (phv["standing"] if phv else [])}
KEY_BOSS = {s["key"]: s["boss"] for s in (phv["standing"] if phv else [])}


def keys_in_order():
    by_base = {}
    for k, b in KEY_BOSS.items():
        by_base.setdefault(base_boss(b), k)
    out = []
    for en in ORDER_EN:
        if en in by_base:
            out.append(by_base[en])
    for k in STANDING:
        if k not in out:
            out.append(k)
    return out


KK = keys_in_order()


def pct_color(p):
    return "g" if p is not None and p >= 75 else ("o" if p is not None and p >= 50 else "r")


def gap_color(g):
    if g is None:
        return ""
    if g >= -12:
        return "g"
    if g >= -28:
        return "o"
    return "r"


# =====================================================================================
#  LIENS WOWHEAD (#18) — allowlist depuis le REGISTRE (fusion specs + raid)
#  MOTEUR linkify_ids INCHANGÉ : seule la SOURCE de la map change.
#  Map = union des wh_ids de chaque spé (reg["specs"][*]["wh_ids"]) + IDs de raid communs
#        (registry/raid/<slug>_whids.json) si présent (trinkets/tier partagés).
#  Format valeur : (kind, nom, [whid]) où whid (optionnel) = l'ID RÉEL côté wowhead quand
#  il diffère de l'ID cité dans le texte (cas des ENCHANTS : effectId cité ≠ spellId wowhead).
# =====================================================================================
def _norm_kind(k):
    # le registre stocke kind ∈ {item, spell, trinket, enchant, gem, ...} ; wowhead n'a que
    # item= / spell= → trinket/gem/item → item= ; le reste (spell/enchant/talent/buff) → spell=
    return "item" if str(k).lower() in ("item", "trinket", "gem", "consumable", "conso") else "spell"


def _build_wh_ids():
    """{id(int) -> (kind, nom, whid?)} fusionné depuis le registre."""
    out = {}

    def ingest(d):
        for k, v in (d or {}).items():
            try:
                i = int(k)
            except (TypeError, ValueError):
                continue
            if not isinstance(v, (list, tuple)) or len(v) < 2:
                continue
            kind, name = v[0], v[1]
            if len(v) > 2 and v[2] not in (None, "", 0):
                out[i] = (kind, name, int(v[2]))
            else:
                out[i] = (kind, name)

    for sd in REG.get("specs", {}).values():
        ingest(sd.get("wh_ids"))
    # IDs de raid communs (trinkets/tier partagés) — couplés au RAID, pas à la classe
    rpath = os.path.join(prcr.ROOT, "registry", "raid", f"{ctx.raid_slug}_whids.json")
    if os.path.exists(rpath):
        try:
            rw = json.load(open(rpath, encoding="utf-8"))
            ingest(rw.get("wh_ids", rw))  # accepte {"wh_ids":{...}} ou {...} direct
        except Exception as e:
            print(f"[warn] {rpath} illisible ({e}) — ignoré", flush=True)
    return out


WH_IDS = _build_wh_ids()
WH_LINK_COUNT = [0]

if WH_IDS:
    _WH_RE = re.compile(r"`?(?<![\d./=])(" + "|".join(str(i) for i in sorted(WH_IDS)) + r")(?![\d./])`?")
else:
    _WH_RE = None  # aucun ID allowlisté → linkify = no-op
    print("[warn] aucun wh_id dans le registre → liens wowhead désactivés (texte brut)", flush=True)


def _wh_sub(m):
    i = int(m.group(1))
    v = WH_IDS[i]
    typ, name = v[0], v[1]
    whid = v[2] if len(v) > 2 else i
    kind = _norm_kind(typ)
    WH_LINK_COUNT[0] += 1
    return (f'<a class="wh" href="https://www.wowhead.com/mop-classic/{kind}={whid}" '
            f'target="_blank" rel="noopener">{esc(name)}</a>')


def linkify_ids(t):
    """Remplace UNIQUEMENT les IDs de l'allowlist (token entier, backticks optionnels) par un
    lien wowhead. Sûr par construction : la map ne contient aucun nombre DPS/rating."""
    if _WH_RE is None:
        return t
    return _WH_RE.sub(_wh_sub, t)


# =====================================================================================
#  Markdown → HTML  (MOTEUR INCHANGÉ vs original)
# =====================================================================================
def md_inline(t):
    t = esc(t)
    t = linkify_ids(t)
    codes = []

    def _stash(m):
        codes.append(m.group(1))
        return f"\x00C{len(codes)-1}\x00"
    t = re.sub(r"`([^`]+)`", _stash, t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t, flags=re.S)
    t = re.sub(r"(?<!\*)\*(?!\*)([^*\n]+?)\*(?!\*)", r"<em>\1</em>", t)
    t = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', t)
    t = re.sub(r"\x00C(\d+)\x00", lambda m: f"<code>{codes[int(m.group(1))]}</code>", t)
    return t


def md_to_html(md):
    """body_md riche → HTML : titres, paragraphes, listes, tableaux GFM, blockquotes, code."""
    lines = md.split("\n")
    out = []
    i = 0
    n = len(lines)

    def flush_para(buf):
        if buf:
            out.append("<p>" + md_inline(" ".join(buf).strip()) + "</p>")
            buf.clear()

    para = []
    while i < n:
        ln = lines[i]
        s = ln.strip()

        if s.startswith("```"):
            flush_para(para)
            i += 1
            code = []
            while i < n and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            out.append("<pre class='code'>" + esc("\n".join(code)) + "</pre>")
            continue

        if s.startswith("|") and i + 1 < n and re.match(r"^\s*\|?[\s:|-]+\|?\s*$", lines[i + 1]) and "-" in lines[i + 1]:
            flush_para(para)
            header = [c.strip() for c in s.strip("|").split("|")]
            sep = [c.strip() for c in lines[i + 1].strip().strip("|").split("|")]
            aligns = []
            for c in sep:
                r_ = c.endswith(":")
                l_ = c.startswith(":")
                aligns.append("center" if (l_ and r_) else ("right" if r_ else "left"))
            i += 2
            rows = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            ncol = len(header)
            numcol = [True] * ncol
            for r in rows:
                for ci in range(min(ncol, len(r))):
                    v = r[ci].strip()
                    if v in ("", "—", "-"):
                        continue
                    if not re.fullmatch(r"[+\-−]?[\d  .,]+\s*%?", v):
                        numcol[ci] = False

            def colcls(ci):
                a = aligns[ci] if ci < len(aligns) else "left"
                isnum = numcol[ci] if ci < len(numcol) else False
                if a == "right" or (a == "left" and isnum):
                    return " class='num'"
                if a == "center":
                    return " class='ctr'"
                return ""
            th = "".join(f"<th{colcls(ci)}>{md_inline(h)}</th>" for ci, h in enumerate(header))
            trs = ""
            for r in rows:
                cells = r[:ncol] if len(r) > ncol else r
                tds = "".join(f"<td{colcls(ci)}>{md_inline(c)}</td>" for ci, c in enumerate(cells))
                trs += f"<tr>{tds}</tr>"
            out.append(f"<div class='tablewrap'><table class='md'><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>")
            continue

        m = re.match(r"^(#{1,6})\s+(.*)$", s)
        if m:
            flush_para(para)
            lvl = min(len(m.group(1)) + 1, 6)
            out.append(f"<h{lvl}>{md_inline(m.group(2))}</h{lvl}>")
            i += 1
            continue

        if s.startswith(">"):
            flush_para(para)
            q = []
            while i < n and lines[i].strip().startswith(">"):
                q.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            out.append("<blockquote class='md'>" + md_to_html("\n".join(q)) + "</blockquote>")
            continue

        if re.match(r"^[-*]\s+", s) or re.match(r"^\d+\.\s+", s):
            flush_para(para)
            ordered = bool(re.match(r"^\d+\.\s+", s))
            tag = "ol" if ordered else "ul"
            items = []
            while i < n:
                cur = lines[i].strip()
                mm = re.match(r"^(?:[-*]\s+|\d+\.\s+)(.*)$", cur)
                if mm:
                    items.append(mm.group(1))
                    i += 1
                elif cur == "":
                    if i + 1 < n and (re.match(r"^[-*]\s+", lines[i + 1].strip()) or re.match(r"^\d+\.\s+", lines[i + 1].strip())):
                        i += 1
                        continue
                    break
                else:
                    break
            lis = "".join(f"<li>{md_inline(it)}</li>" for it in items)
            out.append(f"<{tag}>{lis}</{tag}>")
            continue

        if re.match(r"^---+$", s):
            flush_para(para)
            out.append("<hr>")
            i += 1
            continue

        if s == "":
            flush_para(para)
            i += 1
            continue

        para.append(s)
        i += 1

    flush_para(para)
    return "\n".join(out)


# =====================================================================================
#  prose page_copy → encadrés .note (générique ; fallback = pas d'encadré)
# =====================================================================================
_TONE_CLS = {"info": "", "good": " good", "warn": " warn", "crit": " crit"}


def note(intro_key, fallback="", default_tone="info"):
    """Rend un <div class=note> depuis page_copy.section_intros[intro_key].
    - string  → encadré ton 'default_tone'.
    - {tone,text} → encadré du ton choisi.
    - absent  → 'fallback' (souvent "" → AUCUN encadré ; jamais de prose class-spé inventée)."""
    v = COPY_INTROS.get(intro_key)
    if v is None:
        if not fallback:
            return ""
        cls = _TONE_CLS.get(default_tone, "")
        return f"<div class='note{cls}'>{md_inline(fallback)}</div>"
    if isinstance(v, dict):
        tone = v.get("tone", default_tone)
        text = v.get("text", "")
    else:
        tone, text = default_tone, str(v)
    if not text:
        return ""
    cls = _TONE_CLS.get(tone, "")
    # le markdown multi-paragraphe est supporté (md_to_html), mais on garde un <div.note>
    # compact : si la prose tient sur un bloc on passe par md_inline, sinon md_to_html.
    body = md_to_html(text) if ("\n" in text.strip()) else md_inline(text)
    return f"<div class='note{cls}'>{body}</div>"


def copy_text(path, fallback=""):
    """Lit une string nichée dans page_copy via un chemin pointé (ex 'hero_intro.lead')."""
    cur = COPY
    for part in path.split("."):
        if not isinstance(cur, dict):
            return fallback
        cur = cur.get(part)
        if cur is None:
            return fallback
    return cur if isinstance(cur, str) else fallback


# =====================================================================================
#  Tables génériques / fixes / sections  (MOTEUR INCHANGÉ vs original)
# =====================================================================================
def _is_num(v):
    if isinstance(v, (int, float)):
        return True
    if isinstance(v, str):
        return bool(re.fullmatch(r"[+\-−]?[\d  .,]+\s*%?", v.strip())) and any(ch.isdigit() for ch in v)
    return False


def render_section_table(rows):
    if not rows:
        return ""
    cols = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    numcol = {}
    for c in cols:
        vals = [r[c] for r in rows if r.get(c) not in (None, "", "—")]
        numcol[c] = bool(vals) and all(_is_num(v) for v in vals)
    HEAD_FR = {"boss": "Boss", "diff": "Diff.", "spec": "Spé", "verdict": "Verdict",
               "levier": "Levier", "effet_dps": "Effet DPS", "source": "Source", "priorite": "Priorité"}

    def head(c):
        return HEAD_FR.get(c, c.replace("_", " "))
    th = "".join(f"<th{(' class=num' if numcol[c] else '')}>{esc(head(c))}</th>" for c in cols)
    trs = ""
    for r in rows:
        tds = ""
        for c in cols:
            v = r.get(c, None)
            if c == "diff" and v:
                tds += f"<td>{diff_badge(str(v))}</td>"
            elif v is None or v == "":
                cls = "num" if numcol[c] else "wrap"
                tds += f"<td class='{cls}'>—</td>"
            elif numcol[c]:
                tds += f"<td class='num'>{md_inline(str(v))}</td>"
            else:
                tds += f"<td class='wrap'>{md_inline(str(v))}</td>"
        trs += f"<tr>{tds}</tr>"
    return (f"<div class='tablewrap'><table class='md sortable'><thead><tr>{th}</tr></thead>"
            f"<tbody>{trs}</tbody></table></div>")


def _split_lead(s):
    s = str(s).strip()
    if s.startswith("**"):
        return None, s
    m = re.match(r"^([^:—]{2,60}?)\s*(?::|—)\s+(.*)$", s, flags=re.S)
    if m and "\n" not in m.group(1):
        return m.group(1).strip(), m.group(2).strip()
    return None, s


def render_fixes(fixes, title="Correctifs concrets"):
    if not fixes:
        return ""
    cards = ""
    for f in fixes:
        lead, body = _split_lead(f)
        if lead:
            cards += (f"<div class='fixrow'><div class='fixlead'>{md_inline(lead)}</div>"
                      f"<div class='fixbody'>{md_inline(body)}</div></div>")
        else:
            cards += f"<div class='fixrow'><div class='fixbody'>{md_inline(body)}</div></div>"
    return (f"<div class='fixes'><h4>{esc(title)}</h4><div class='fixlist'>{cards}</div></div>")


def render_meta_block(d):
    """Méthodologie / sources / caveats RETIRÉS du livrable (gardés privés dans les digests)."""
    return ""


def render_full_section(d, extra_top=""):
    """Rend une section_*.json complète : body_md + extra + table + fixes (+ meta = vide)."""
    if not d:
        return "<div class='note warn'>Section indisponible.</div>"
    parts = []
    if extra_top:
        parts.append(extra_top)
    if d.get("body_md"):
        parts.append(f"<div class='prose'>{md_to_html(d['body_md'])}</div>")
    if d.get("table"):
        parts.append("<h4 class='subhdr'>Tableau de synthèse</h4>" + render_section_table(d["table"]))
    if d.get("fixes"):
        parts.append(render_fixes(d["fixes"]))
    parts.append(render_meta_block(d))
    return "\n".join(parts)


# =====================================================================================
#  SIM : lecture DÉFENSIVE (deux schémas possibles)
#    A) schéma "rich" hand-curé (Jakpit) : dps_by_spec_targets / ep_by_spec /
#       haste_breakpoints_<spec> — clés à la racine.
#    B) schéma sim_driver.py générique : {specs:{spec:{dps, ep, actions}}} — pas de
#       breakdown par cibles ni de breakpoints. Les parties qui en dépendent sont alors
#       OMISES (table de plafonds par cibles / chart de hâte), jamais inventées.
# =====================================================================================
def sim_ceil_st():
    """Plafond ST (1 cible) de la spé principale, ou None si indisponible."""
    if not sim:
        return None
    dbt = sim.get("dps_by_spec_targets")
    if dbt:
        # clé spé = wcl_spec_name lower OU clé registre lower
        for cand in (MAIN_SPEC.lower(), MAIN_SPEC_FR.lower()):
            for k, v in dbt.items():
                if k.lower() == cand and isinstance(v, dict):
                    return v.get("1") or v.get(1)
    sp = sim.get("specs", {})
    for cand in (MAIN_SPEC, MAIN_SPEC_FR):
        if cand in sp and isinstance(sp[cand], dict):
            return sp[cand].get("dps")
    return None


CEIL_ST = sim_ceil_st()


def haste_breakpoints():
    """Liste de breakpoints de la spé principale. Tolère plusieurs conventions de clé :
      - sim['haste_breakpoints_<spec>'] où <spec> = clé registre, wcl_spec_name, ou ABRÉVIATION
        (ex legacy 'haste_breakpoints_aff' pour 'affliction' — préfixe de la clé de spé) ;
      - sim['haste_breakpoints'][<spec>] (dict) ; ou sim['haste_breakpoints'] (liste directe).
    Schéma item : {label, ticks, mult, rating_to_reach}. None si introuvable."""
    if not sim:
        return None
    cands = {MAIN_SPEC.lower(), MAIN_SPEC_FR.lower()}
    # 1) clés racine haste_breakpoints_<suffixe> : match exact OU suffixe préfixe d'une clé de spé
    for k, v in sim.items():
        if not k.startswith("haste_breakpoints_") or not isinstance(v, list):
            continue
        suf = k[len("haste_breakpoints_"):].lower()
        if suf in cands or any(c.startswith(suf) or suf.startswith(c[:3]) for c in cands if len(suf) >= 3):
            return v
    # 2) dict imbriqué
    hb = sim.get("haste_breakpoints")
    if isinstance(hb, dict):
        for dk, dv in hb.items():
            if dk.lower() in cands or any(c.startswith(dk.lower()) for c in cands):
                return dv
    if isinstance(hb, list):
        return hb
    return None


def spec_dps_targets_table():
    """Table N specs × {1,2,3,5} cibles depuis dps_by_spec_targets, gagnant par colonne en vert.
    Itère TOUTES les specs du registre (pas de noms en dur). None si le digest ne l'a pas."""
    if not sim:
        return None
    dbt = sim.get("dps_by_spec_targets")
    if not dbt:
        return None
    # ordre des specs = ordre du registre ; label = wcl_spec_name (ou clé capitalisée)
    spec_rows = []
    for skey, sd in REG["specs"].items():
        # retrouve l'entrée du digest (clé = clé registre OU wcl_spec_name, insensible casse)
        wcl = sd.get("wcl_spec_name", skey)
        entry = None
        for dk, dv in dbt.items():
            if dk.lower() in (skey.lower(), wcl.lower()):
                entry = dv
                break
        if isinstance(entry, dict):
            spec_rows.append((wcl, entry))
    if not spec_rows:
        return None
    # colonnes = union triée des nb de cibles présents
    tcols = set()
    for _, e in spec_rows:
        for c in e:
            tcols.add(str(c))
    cols = [c for c in ("1", "2", "3", "4", "5") if c in tcols] or sorted(tcols, key=lambda x: int(x) if x.isdigit() else 99)
    head = "<th>Spé</th>" + "".join(f"<th>{c} cible{'s' if c != '1' else ''}</th>" for c in cols)

    def cell_val(entry, c):
        return entry.get(c, entry.get(int(c) if c.isdigit() else c))
    winner = {}
    for c in cols:
        best = None
        for lab, e in spec_rows:
            v = cell_val(e, c)
            if v is not None and (best is None or v > best[1]):
                best = (lab, v)
        winner[c] = best[0] if best else None
    rows = ""
    for lab, e in spec_rows:
        cells = ""
        for c in cols:
            v = cell_val(e, c)
            cls = "g" if winner[c] == lab else ""
            cells += f"<td class='{cls}'>{fmt(v) if v is not None else '—'}</td>"
        rows += f"<tr><td>{esc(lab)}</td>{cells}</tr>"
    return f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>"


# =====================================================================================
#  RADAR — axes depuis le REGISTRE (radar_axes), métriques CALCULÉES (plus de dette en dur)
#  Chaque axe = {label, metric}. Métriques supportées (dérivées des digests) :
#    best_patchwerk_dps/ceil_st         → meilleur jp_dps patchwerk (perc) / plafond sim ST
#    uptime_ratio:<DoT name>            → moy(jp_uptime[DoT]) / moy(cohort_uptime[DoT]) (phases wcl)
#    opener_dps_ratio                   → moy ratios fenêtre 0-20s (phases 'opener'/P1) JP/cohorte
#    ds_window_amp_ratio                → amplification fenêtre snapshot/CD (steady) JP/cohorte
#    active_time_ratio                  → engagement = timeshare JP / cohorte (phases)
#    cd_align_ratio[:<buff>]            → alignement burst JP/cohorte
#  Une métrique non calculable depuis les digests présents ⇒ axe OMIS (jamais de valeur devinée).
# =====================================================================================
def _patchwerk_best_dps():
    """Meilleur DPS patchwerk réel = max jp_dps sur les boss à 1 cible moyenne (archétype patchwerk)."""
    best = None
    for k, v in PERC_BY_BASE.items():
        am = arche.get(k) or next((a for a in arche.values() if base_boss(a.get("boss", "")) == k), {})
        mt = am.get("mean_tgt")
        jp = v.get("jp_dps")
        if jp and (mt is None or mt <= 1.2):
            best = jp if best is None else max(best, jp)
    if best is None:
        # fallback : meilleur jp_dps tout court (toujours réel, jamais inventé)
        vals = [v.get("jp_dps") for v in PERC_BY_BASE.values() if v.get("jp_dps")]
        best = max(vals) if vals else None
    return best


def _ascii_fold(s):
    """minuscule + sans accents (résolution de clé robuste FR label ↔ EN digest)."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", str(s).lower())
                   if unicodedata.category(c) != "Mn")


def _all_uptime_keys():
    keys = set()
    for k in KK:
        for ph in (phv["bosses"].get(k, {}).get("phases", []) if phv else []):
            for d in (ph.get("jp_uptime"), ph.get("cohort_uptime")):
                for kk in (d or {}):
                    if kk != "note":
                        keys.add(kk)
    return keys


def _resolve_uptime_key(dotname):
    """Le radar_axes du registre cite le label de DoT (souvent FR : 'Agonie'), mais les digests
    phases_v2 indexent l'uptime par clé EN ('Agony'). On résout : match exact, sinon fold-prefix,
    sinon alias FR→EN connus. None si rien ne matche (l'axe sera alors omis)."""
    keys = _all_uptime_keys()
    if dotname in keys:
        return dotname
    want = _ascii_fold(dotname)
    folded = {_ascii_fold(k): k for k in keys}
    if want in folded:
        return folded[want]
    # préfixe (Agonie↔Agony : 'agon') — préférer la clé CANONIQUE (la plus courte, sans
    # suffixe _980/_room1_best/_main) parmi les candidats, pas la 1ʳᵉ rencontrée.
    cands = [ok for fk, ok in folded.items()
             if fk and (fk.startswith(want[:4]) or want.startswith(fk[:4]))]
    if cands:
        # canonique = pas de '_' (Agony) > avec '_' ; à égalité, la plus courte
        cands.sort(key=lambda k: ("_" in k, len(k)))
        return cands[0]
    # aliases FR→EN génériques (DoT MoP courants ; pas spécifique à un joueur)
    aliases = {"agonie": "Agony", "affliction instable": "UnstableAffliction",
               "instable": "UnstableAffliction", "ua": "UA", "corruption": "Corruption",
               "hantise": "Haunt", "immolation": "Immolate",
               "morsure du serpent": "Serpent Sting", "fleche noire": "Black Arrow"}
    al = aliases.get(want)
    if al and al in keys:
        return al
    if al:  # retente sur la version foldée de l'alias
        af = _ascii_fold(al)
        if af in folded:
            return folded[af]
    return None


def _uptime_ratio(dotname):
    key = _resolve_uptime_key(dotname)
    if key is None:
        return None
    ups = []
    for k in KK:
        for ph in (phv["bosses"].get(k, {}).get("phases", []) if phv else []):
            ju = (ph.get("jp_uptime") or {}).get(key)
            cu = (ph.get("cohort_uptime") or {}).get(key)
            if ju and cu:
                # uptimes parfois en fraction (0.8) parfois en % (80) — normaliser
                ju2 = ju * 100 if ju <= 1.5 else ju
                cu2 = cu * 100 if cu <= 1.5 else cu
                if cu2 >= 40:
                    ups.append(min(120, ju2 / cu2 * 100))
    return round(sum(ups) / len(ups)) if ups else None


def _opener_ratio():
    """Ratio fenêtre d'ouverture : moyenne des gap_pct des phases marquées opener/P1 → standing 0-100.
    standing = 100 + gap_pct moyen (borné [0,120]). None si aucune phase opener identifiable."""
    gaps = []
    for k in KK:
        for ph in (phv["bosses"].get(k, {}).get("phases", []) if phv else []):
            lab = (ph.get("label", "") + " " + ph.get("window", "")).lower()
            if any(t in lab for t in ("ouvert", "opener", "0-20", "0–20", "p1", "pull", "burst")):
                g = ph.get("gap_pct")
                if g is not None:
                    gaps.append(g)
    if not gaps:
        return None
    return max(0, min(120, round(100 + sum(gaps) / len(gaps))))


def _active_time_ratio():
    """Engagement = moyenne(jp_timeshare / cohort_timeshare) sur les phases. None si absent."""
    rs = []
    for k in KK:
        for ph in (phv["bosses"].get(k, {}).get("phases", []) if phv else []):
            jt = ph.get("jp_timeshare_pct")
            ct = ph.get("cohort_timeshare_pct")
            if jt and ct and ct > 0:
                rs.append(min(120, jt / ct * 100))
    return round(sum(rs) / len(rs)) if rs else None


def _ds_window_amp_ratio():
    """Amplification = standing relatif des phases steady-state (band) : 100 + moy(gap_pct). None si absent."""
    gaps = []
    for k in KK:
        for ph in (phv["bosses"].get(k, {}).get("phases", []) if phv else []):
            if ph.get("kind") == "band":
                g = ph.get("gap_pct")
                if g is not None:
                    gaps.append(g)
    if not gaps:
        return None
    return max(0, min(120, round(100 + sum(gaps) / len(gaps))))


def _wcl_percentile_mean():
    """Standing global = moyenne des percentiles WCL réels (population complète) sur les boss couverts.
    Directement 0-100. C'est LE chiffre de standing du joueur (≠ rang interne cohorte)."""
    ps = [v.get("percentile") for v in PERC_BY_BASE.values() if v.get("percentile") is not None]
    return round(sum(ps) / len(ps)) if ps else None


def _opener_open30_ratio():
    """Ouverture = moyenne du ratio open30 (DPS 0-30s joueur / médiane cohorte) sur les boss, en %.
    Exclut les ouvertures à 0 (artefact de mort dans la fenêtre, comptées en survie, pas en ouverture)."""
    op = L("opener.json") or {}
    rs = [v.get("open_ratio") for v in op.values()
          if isinstance(v, dict) and v.get("open_ratio")]  # >0 (exclut 0.0 death-artefact)
    return max(0, min(100, round(sum(rs) / len(rs) * 100))) if rs else None


def _engagement_ratio():
    """Engagement = moyenne(temps actif joueur / temps actif cohorte) sur les boss (behavior downtime),
    en %. active = 100 - downtime. Borné 100."""
    bh = L("behavior.json") or {}
    rs = []
    for v in bh.values():
        if not isinstance(v, dict):
            continue
        dj, dc = v.get("downtime_jp_pct"), v.get("downtime_cohort_med_pct")
        if dj is None or dc is None:
            continue
        aj, ac = 100 - dj, 100 - dc
        if ac > 0:
            rs.append(min(120, aj / ac * 100))
    return min(100, round(sum(rs) / len(rs))) if rs else None


def _survie_score():
    """Survie = score 0-100 dérivé des morts par kill (archetype_map n_deaths/n_kills agrégés).
    0 mort = 100 ; 0,6 mort/kill ou plus = 0. C'est le levier n°1 du joueur, il a sa place au radar."""
    rows = L("archetype_map.json") or []
    d = sum(r.get("n_deaths", 0) for r in rows)
    k = sum(r.get("n_kills", 0) for r in rows)
    if not k:
        return None
    dpk = d / k
    return max(0, round(100 * (1 - dpk / 0.6)))


def _metric_value(metric):
    """Calcule la valeur d'un axe radar depuis les digests. None si non calculable."""
    m = metric.strip()
    if m == "best_patchwerk_dps/ceil_st":
        best = _patchwerk_best_dps()
        if best and CEIL_ST:
            return round(min(100, best / CEIL_ST * 100))
        return None
    if m == "wcl_percentile_mean":
        return _wcl_percentile_mean()
    if m == "opener_open30_ratio":
        return _opener_open30_ratio()
    if m == "engagement_ratio":
        return _engagement_ratio()
    if m == "survie_score":
        return _survie_score()
    if m.startswith("uptime_ratio:"):
        return min(100, _uptime_ratio(m.split(":", 1)[1].strip()) or 0) or None
    if m == "opener_dps_ratio":
        return _opener_ratio()
    if m in ("ds_window_amp_ratio", "amp_ratio"):
        return _ds_window_amp_ratio()
    if m == "active_time_ratio":
        v = _active_time_ratio()
        return min(100, v) if v is not None else None
    if m.startswith("cd_align_ratio"):
        # pas de signal dédié dans les digests v2 → réutilise l'amplification steady (proxy honnête)
        return _ds_window_amp_ratio()
    return None


def radar_scores():
    """{label -> score 0-100} depuis radar_axes du registre. Axe non calculable = OMIS (pas de dette)."""
    axes = MAIN_SD.get("radar_axes") or []
    out = {}
    skipped = []
    for ax in axes:
        lab = ax.get("label")
        met = ax.get("metric", "")
        if not lab:
            continue
        val = _metric_value(met)
        if val is None:
            skipped.append(f"{lab}({met})")
            continue
        out[lab] = val
    if skipped:
        print(f"[radar] axes omis (métrique non calculable depuis les digests présents) : {', '.join(skipped)}", flush=True)
    return out


RS = radar_scores()
COH_REF = {k: 100 for k in RS}


# =====================================================================================
#  CSS  (IDENTIQUE à l'original — Bourlingo-derived + prose markdown / accordéons)
# =====================================================================================
CSS = """
:root{--bg:#14171c;--panel:#1b1f27;--line:#2a2f3a;--tx:#e6e6e6;--mut:#8a93a2;--acc:#c0a14f;--blue:#6db3f2;--green:#3fb950;--red:#e0744f;--purp:#9b87f5}
*{box-sizing:border-box}body{font:14px/1.55 system-ui,sans-serif;margin:0;background:var(--bg);color:var(--tx)}
a{color:var(--blue);text-decoration:none}a:hover{text-decoration:underline}
a.wh{color:#d6b97a;text-decoration:none;border-bottom:1px dotted #8a7a4a;white-space:nowrap}
a.wh:hover{color:#f0d79a;border-bottom-color:#c0a14f}
.prose a.wh,td a.wh,dd a.wh,li a.wh{font-weight:500}
header.hero{padding:28px 24px 18px;background:linear-gradient(180deg,#231b2a,#14171c);border-bottom:1px solid var(--line)}
.hero h1{margin:0 0 4px;font-size:26px}.hero h1 em{color:var(--purp);font-style:normal}
.hero .sub{color:var(--mut)}.hero .stats{display:flex;gap:14px;flex-wrap:wrap;margin-top:16px}
.hero .srcline{margin-top:12px;padding:8px 12px;background:rgba(192,161,79,.08);border-left:3px solid var(--acc);border-radius:0 6px 6px 0;color:#cbd0d8;font-size:12.5px;line-height:1.5}
.stat{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 16px;text-align:center}
.stat b{display:block;font-size:21px}.stat span{color:var(--mut);font-size:11.5px;text-transform:uppercase;letter-spacing:.4px}
nav.toc{position:sticky;top:0;z-index:50;background:rgba(20,23,28,.96);backdrop-filter:blur(6px);border-bottom:1px solid var(--line);padding:8px 24px;display:flex;gap:13px;flex-wrap:wrap}
nav.toc a{color:var(--tx);font-size:12.5px}nav.toc a:hover{color:var(--acc)}
main{max-width:1180px;margin:0 auto;padding:24px}
h2{font-size:20px;border-left:4px solid var(--acc);padding-left:10px;margin:46px 0 6px;scroll-margin-top:54px}
h2 small{color:var(--mut);font-weight:400;font-size:13px}
h3{font-size:16px;margin:24px 0 6px;color:#dfe6ef}
h4{font-size:13.5px;margin:18px 0 6px;color:#cbd5e3}
h4.subhdr{color:var(--mut);font-size:12px;text-transform:uppercase;letter-spacing:.5px;margin-top:18px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:18px}@media(max-width:900px){.grid2{grid-template-columns:1fr}}
.grid3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:14px}@media(max-width:900px){.grid3{grid-template-columns:1fr}}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px}
.panel h4{margin:0 0 10px;color:var(--mut);font-size:12px;text-transform:uppercase;letter-spacing:.5px}
.chartbox{position:relative;min-height:280px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:6px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap;vertical-align:top}
th:first-child,td:first-child{text-align:left}
thead th{color:#cbd5e3;font-weight:700;font-size:11.5px;background:#222936;border-bottom:2px solid #333a48;text-transform:uppercase;letter-spacing:.3px;position:sticky;top:0}
tbody tr:nth-child(even){background:rgba(255,255,255,.022)}
tbody tr:hover{background:rgba(109,179,242,.06)}
td.g,.g{color:var(--green)}td.o,.o{color:#e0a44f}td.r,.r{color:var(--red)}
td.wrap{white-space:normal;text-align:left;min-width:110px}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
td.ctr,th.ctr{text-align:center}
.tablewrap{overflow-x:auto;margin:12px 0;border:1px solid var(--line);border-radius:8px}
.tablewrap table{margin:0}
.tablewrap table tbody tr:last-child td{border-bottom:0}
footer{color:var(--mut);font-size:12px;padding:30px 24px;border-top:1px solid var(--line);margin-top:40px}
.note{border-left:3px solid var(--blue);background:#1a2230;padding:10px 14px;border-radius:0 8px 8px 0;font-size:13px;color:#c9d4e3;margin:14px 0}
.note.warn{border-color:#e0a44f;background:#241f15;color:#e3d4b8}
.note.good{border-color:#3fb950;background:#15241a;color:#bfe3c8}
.note.crit{border-color:#e0744f;background:#241a17;color:#e8c3b4}
.badge{background:#232938;border:1px solid var(--line);border-radius:999px;padding:3px 11px;font-size:12px;color:var(--mut)}
.badge.g{background:#15241a;border-color:#2c4a32;color:#9be3a8}.badge.r{background:#2a1f1f;border-color:#4a2c2c;color:#e3b1a1}
.badge.o{background:#241f15;border-color:#4a3c2c;color:#e3d0a1}.badge.p{background:#211c2e;border-color:#3a3158;color:#c3b7ef}
.badge.hm{background:#2c1a16;border-color:#7a3b2c;color:#f0b89a;font-weight:700;letter-spacing:.4px}
.badge.nm{background:#20242d;border-color:#333a48;color:#8a93a2;font-weight:400}
.measure{color:var(--mut);font-size:12.5px;display:block;margin-top:5px}
article.boss{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px;margin:18px 0;scroll-margin-top:54px}
article.boss>header{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:6px}
.pbadge{background:#232938;border:1px solid var(--line);border-radius:8px;padding:4px 10px;font-weight:700;color:#dfe6ef}
.pbadge.g{background:#15241a;border-color:#2c4a32;color:#9be3a8}.pbadge.o{background:#241f15;border-color:#4a3c2c;color:#e3d0a1}.pbadge.r{background:#2a1f1f;border-color:#4a2c2c;color:#e3b1a1}
article.boss .meta{color:var(--mut);font-size:12.5px;margin-left:auto;text-align:right}
.tlwrap{position:relative;height:240px;background:#11141a;border:1px solid var(--line);border-radius:8px;padding:8px;margin:10px 0}
.legend{font-size:12px;color:var(--mut);margin:6px 0}
.legend i{display:inline-block;width:11px;height:11px;border-radius:3px;margin:0 4px -1px 10px}
.headline{border-left:3px solid var(--purp);background:#1d1a27;padding:10px 14px;border-radius:0 8px 8px 0;margin:10px 0;font-size:13px;color:#d8d2ec}
.headline b{color:#efeaff}
.narr{font-size:13px;color:#c9d4e3;margin:8px 0 4px}
/* prose markdown */
.prose{font-size:13.5px;line-height:1.62;color:#d3dae4}
.prose h3{font-size:17px;color:#e7eaf0;border-left:3px solid var(--acc);padding-left:9px;margin:26px 0 8px}
.prose h4{font-size:14.5px;color:#dbe3ef;margin:18px 0 6px}
.prose h5,.prose h6{font-size:13px;color:#cbd5e3;margin:14px 0 4px}
.prose p{margin:8px 0}
.prose ul,.prose ol{margin:8px 0 8px 4px;padding-left:20px}
.prose li{margin:3px 0}
.prose strong{color:#f0ead8}.prose em{color:#cdd6e4}
.prose code{background:#0f1218;border:1px solid #262c38;border-radius:4px;padding:1px 5px;font-size:12px;color:#d6b97a}
.prose pre.code{background:#0d1015;border:1px solid #262c38;border-radius:8px;padding:12px 14px;overflow-x:auto;font-size:12.5px;color:#c8d2e0;line-height:1.5;white-space:pre}
.prose hr{border:0;border-top:1px solid var(--line);margin:18px 0}
blockquote.md{border-left:3px solid var(--blue);background:#161d29;padding:6px 14px;border-radius:0 6px 6px 0;margin:12px 0;color:#bfcbdb}
/* tables markdown / phase : texte aligné à gauche par défaut, nombres à droite via .num (#14) */
table.md{font-size:12.8px}
table.md td,table.phtab td{white-space:normal;vertical-align:top;text-align:left}
table.md td.num,table.phtab td.num{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
table.md td.ctr,table.phtab td.ctr{text-align:center}
table.md th,table.phtab th{text-align:left}
table.md th.num,table.phtab th.num{text-align:right}
table.md th.ctr,table.phtab th.ctr{text-align:center}
table.md thead th,table.phtab thead th{position:sticky;top:0}
.fixes{border-left:3px solid var(--green);background:#13211a;border-radius:0 8px 8px 0;padding:12px 16px;margin:16px 0}
.fixes h4{color:#9be3a8;margin:0 0 10px;font-size:13px;text-transform:uppercase;letter-spacing:.5px}
.fixes ul{margin:0;padding-left:18px}.fixes li{margin:5px 0;color:#cfe3d6;font-size:13px}
.fixlist{display:flex;flex-direction:column;gap:10px}
.fixrow{background:rgba(63,185,80,.05);border:1px solid #1f3a29;border-radius:8px;padding:9px 12px}
.fixrow .fixlead{font-weight:700;color:#aee8b8;font-size:13px;margin-bottom:3px;line-height:1.4}
.fixrow .fixbody{color:#cfe3d6;font-size:12.8px;line-height:1.55}
.fixrow .fixlead+.fixbody{color:#bcd6c4}
details.meta-fold{margin:10px 0;border:1px solid var(--line);border-radius:8px;background:#161a21}
details.meta-fold summary{cursor:pointer;padding:8px 12px;color:var(--mut);font-size:12.5px;font-weight:600}
details.meta-fold[open] summary{border-bottom:1px solid var(--line);color:#c9d4e3}
details.meta-fold p,details.meta-fold ul{padding:8px 14px;margin:0;font-size:12.5px;color:#aab4c2}
details.meta-fold li{margin:4px 0}
/* dossiers accordéons */
details.dossier{border:1px solid var(--line);border-radius:12px;background:var(--panel);margin:12px 0;scroll-margin-top:54px}
details.dossier>summary{cursor:pointer;list-style:none;padding:13px 16px;display:flex;align-items:center;gap:10px;flex-wrap:wrap}
details.dossier>summary::-webkit-details-marker{display:none}
details.dossier>summary::before{content:'▸';color:var(--acc);font-size:13px;transition:transform .15s}
details.dossier[open]>summary::before{transform:rotate(90deg)}
details.dossier>summary b{font-size:15px;color:#e7eaf0}
details.dossier .body{padding:4px 16px 16px;border-top:1px solid var(--line)}
.dsec{margin:14px 0}
.dsec>h5{font-size:13px;text-transform:uppercase;letter-spacing:.5px;color:var(--acc);margin:0 0 6px;border-bottom:1px solid var(--line);padding-bottom:4px}
.kvlist{display:grid;grid-template-columns:auto 1fr;gap:3px 14px;font-size:12.8px;margin:6px 0}
.kvlist dt{color:var(--mut);white-space:nowrap}.kvlist dd{margin:0;color:#d3dae4}
.leakcard{border-left:3px solid var(--red);background:#201a18;border-radius:0 8px 8px 0;padding:9px 13px;margin:9px 0;font-size:12.8px}
.leakcard .lt{font-weight:700;color:#e8c3b4;margin-bottom:4px}
.leakcard dl{display:grid;grid-template-columns:auto 1fr;gap:2px 12px;margin:4px 0}
.leakcard dt{color:var(--mut)}.leakcard dd{margin:0;color:#d6cabf}
.bullets{margin:6px 0;padding-left:18px}.bullets li{margin:3px 0;font-size:12.8px;color:#d3dae4}
.phtab td.wrap{min-width:140px}
"""

# =====================================================================================
#  JS (axe temps réel + radar + percentile bar + scan hâte) — MOTEUR INCHANGÉ
# =====================================================================================
SCRIPT = r"""
Chart.defaults.color='#8a93a2';Chart.defaults.borderColor='#2a2f3a';Chart.defaults.font.size=11;
const PHC=["rgba(109,179,242,.13)","rgba(229,204,128,.13)","rgba(63,185,80,.13)","rgba(155,135,245,.13)","rgba(226,104,168,.13)","rgba(163,53,238,.13)"];
function tlChart(c){
 const d=JSON.parse(c.dataset.tl);const anns={};
 (d.phases||[]).forEach((p,i)=>{anns['p'+i]={type:'box',xMin:p.a,xMax:p.b,backgroundColor:PHC[i%6],borderWidth:0,
  label:{display:true,content:p.name+' '+Math.round(p.dps/1000)+'k',position:{x:'center',y:'start'},color:'#aab7c9',font:{size:9}}};});
 (d.events||[]).forEach((e,i)=>{const m=e.k==='lust'?['#e0744f','BL']:(e.k==='pot'?['#3fb950','pot']:['#9b87f5',(e.lbl||'CD').slice(0,11)]);
  anns['e'+i]={type:'line',xMin:e.t,xMax:e.t,borderColor:m[0],borderWidth:1.3,borderDash:[4,3],
   label:{display:true,content:m[1],position:'end',backgroundColor:'transparent',color:m[0],font:{size:9.5}}};});
 const J=d.tl.map(p=>({x:p[0],y:p[1]}));
 const ds=[{label:'__PLAYER__ DPS',data:J,borderColor:'#9b87f5',backgroundColor:'rgba(155,135,245,.10)',fill:true,pointRadius:0,borderWidth:1.7,tension:.25}];
 if(d.overlay&&d.overlay.length)ds.push({label:'médiane top-20',data:d.overlay.map(p=>({x:p[0],y:p[1]})),borderColor:'#6db3f2',pointRadius:0,borderWidth:1.2,borderDash:[6,3],tension:.25,fill:false});
 new Chart(c,{type:'line',data:{datasets:ds},options:{animation:false,
  plugins:{legend:{labels:{boxWidth:10,font:{size:10}}},annotation:{annotations:anns},tooltip:{callbacks:{title:x=>Math.round(x[0].parsed.x)+' s'}}},
  scales:{x:{type:'linear',min:0,max:d.dur,ticks:{callback:v=>v+'s',maxTicksLimit:12},grid:{display:false}},
  y:{ticks:{callback:v=>Math.round(v/1000)+'k'},grid:{color:'#202633'}}},maintainAspectRatio:false}});
}
const io=new IntersectionObserver(es=>{for(const e of es){if(!e.isIntersecting)continue;const c=e.target;if(c.dataset.done)continue;c.dataset.done=1;tlChart(c);io.unobserve(c);}},{rootMargin:'320px'});
document.querySelectorAll('canvas[data-tl]').forEach(c=>io.observe(c));
const RADAR_LBL=__RADAR_LBL__;
if(RADAR_LBL.length){
const co={plugins:{legend:{labels:{color:'#e6e6e6'}}},scales:{r:{angleLines:{color:'#2a2f3a'},grid:{color:'#2a2f3a'},pointLabels:{color:'#c9d4e3',font:{size:11}},ticks:{display:false},suggestedMin:0,suggestedMax:100}},maintainAspectRatio:false};
const rc=document.getElementById('cRadar');
if(rc)new Chart(rc,{type:'radar',data:{labels:RADAR_LBL,datasets:[
{label:'__PLAYER__ (standing relatif)',data:__RADAR_JP__,backgroundColor:'rgba(155,135,245,.25)',borderColor:'#9b87f5'},
{label:'top-20 aspirationnel (réf=100)',data:__RADAR_COH__,backgroundColor:'rgba(63,185,80,.12)',borderColor:'#3fb950'}]},options:co});
}
const PCT_LBL=__PCT_LBL__;
const pc=document.getElementById('cPct');
if(pc&&PCT_LBL.length)new Chart(pc,{type:'bar',data:{labels:PCT_LBL,datasets:[{label:'percentile WCL',data:__PCT_DATA__,backgroundColor:__PCT_COL__,borderRadius:4}]},
options:{indexAxis:'y',plugins:{legend:{display:false},tooltip:{callbacks:{label:x=>'p'+x.parsed.x+' ('+x.label+')'}}},scales:{x:{min:0,max:100,grid:{color:'#202633'}},y:{grid:{display:false},ticks:{font:{size:10.5}}}},maintainAspectRatio:false}});
const HRUNG=__HASTE_RUNGS__;
const hs=document.getElementById('cHaste');if(hs&&HRUNG.length)new Chart(hs,{type:'line',data:{datasets:[{label:'palier de tick',data:HRUNG.map(r=>({x:r.x,y:r.mult})),borderColor:'#6db3f2',backgroundColor:'rgba(109,179,242,.10)',fill:true,pointRadius:4,pointHoverRadius:6,pointBackgroundColor:'#6db3f2',borderWidth:1.8,stepped:false,tension:0}]},
options:{plugins:{legend:{display:false},tooltip:{callbacks:{title:x=>HRUNG[x[0].dataIndex].lbl,label:x=>'×'+HRUNG[x[0].dataIndex].mult+' ticks · +'+HRUNG[x[0].dataIndex].x+' rating'}}},
scales:{x:{type:'linear',min:0,grid:{display:false},title:{display:true,text:'rating de hâte à acheter (frame rating, 0 = stuff actuel)',color:'#8a93a2'}},y:{title:{display:true,text:'multiplicateur de ticks (×base)',color:'#8a93a2'},grid:{color:'#202633'}}},maintainAspectRatio:false}});
document.querySelectorAll('table.sortable th').forEach((th,i)=>{th.style.cursor='pointer';th.onclick=()=>{const tb=th.closest('table').querySelector('tbody');const rows=[...tb.rows];const num=r=>parseFloat((r.cells[i].textContent||'').replace(/[^0-9.,-]/g,'').replace(',','.'))||0;const asc=th.dataset.asc!=='1';th.dataset.asc=asc?'1':'0';rows.sort((a,b)=>asc?num(a)-num(b):num(b)-num(a));rows.forEach(r=>tb.appendChild(r));};});
"""

# --- ladder hâte pour le chart (breakpoints réels) — vide si le digest ne les a pas ---
HB = haste_breakpoints()
if HB:
    hb_pos = [r for r in HB if r.get("rating_to_reach", 0) >= 0]
    hb_pos = sorted(hb_pos, key=lambda r: r["rating_to_reach"])[:11]

    def _hb_label(r):
        lab = str(r.get("label", "")).replace("UnstableAffliction", "UA").replace("Corruption", "Corr").replace("Agony", "Agonie")
        return f"{lab} ({r.get('ticks','?')}t)"
    HASTE_LBL = [_hb_label(r) for r in hb_pos]
    HASTE_X = [r["rating_to_reach"] for r in hb_pos]
    HASTE_MULT = [r["mult"] for r in hb_pos]
    HASTE_RUNGS = [{"x": x, "mult": round(m, 4), "lbl": l} for x, m, l in zip(HASTE_X, HASTE_MULT, HASTE_LBL)]
else:
    HASTE_RUNGS = []

# --- percentiles (réels) pour le bar horizontal, trié décroissant ---
PC_ROWS = sorted(((fr(k), v) for k, v in perc.items()), key=lambda x: -x[1]["percentile"])
PCT_LBL = [f"{nm} ({v['diff']})" for nm, v in PC_ROWS]
PCT_DATA = [round(v["percentile"]) for nm, v in PC_ROWS]
PCT_COL = [("#3fb950" if v["percentile"] >= 75 else ("#e0a44f" if v["percentile"] >= 50 else "#e0744f")) for nm, v in PC_ROWS]

SCRIPT = (SCRIPT
          .replace("__PLAYER__", esc(PLAYER))
          .replace("__RADAR_LBL__", json.dumps(list(RS), ensure_ascii=False))
          .replace("__RADAR_JP__", json.dumps([RS[k] for k in RS]))
          .replace("__RADAR_COH__", json.dumps([COH_REF[k] for k in RS]))
          .replace("__PCT_LBL__", json.dumps(PCT_LBL, ensure_ascii=False))
          .replace("__PCT_DATA__", json.dumps(PCT_DATA))
          .replace("__PCT_COL__", json.dumps(PCT_COL))
          .replace("__HASTE_RUNGS__", json.dumps(HASTE_RUNGS, ensure_ascii=False)))
SCRIPT_TAG = "<scr" + "ipt>" + SCRIPT + "</scr" + "ipt>"


# =====================================================================================
#  CARTE PAR-BOSS  (MOTEUR INCHANGÉ ; spec-badge = spé principale ; légende 'CD' générique)
# =====================================================================================
def boss_card(k):
    st = STANDING[k]
    bo = phv["bosses"].get(k, {}) if phv else {}
    bname_en = base_boss(st["boss"])
    frn = fr(st["boss"])
    diff = st["diff"]
    am = arche.get(k, {})
    pc = PERC_BY_BASE.get(bname_en, {})

    p = pc.get("percentile")
    if p is not None:
        pb = f"<span class='pbadge {pct_color(p)}'>p{round(p)}<small> WCL · {diff}</small></span>"
    else:
        pb = f"<span class='pbadge'>{diff}</span>"

    gap = st.get("gap_pct")
    meta = (f"{fmt(st['jp_dps'])} DPS · {round(st['jp_dur'])}s · "
            f"cohorte méd. {fmt(st['cohort_med'])} ({round(st.get('cohort_dur', st['jp_dur']))}s)")

    tj = timeline.get(f"{bname_en}|{diff}", {})
    dtl = json.dumps({"tl": tj.get("tl", []), "overlay": tj.get("overlay", []),
                      "phases": tj.get("phases", []), "events": tj.get("events", []),
                      "dur": tj.get("dur", st["jp_dur"])}, ensure_ascii=False).replace("'", "&#39;")

    arch_lbl = am.get("archetype", "?")
    mt = am.get("mean_tgt")
    stand = (f"<div class='note'><b>Standing relatif</b> : {fmt(st['jp_dps'])} DPS vs médiane top-20 "
             f"{fmt(st['cohort_med'])} — écart <b class='{gap_color(gap)}'>{pct_fr(gap)}</b> "
             f"(distance au meilleur, <b>PAS</b> un coût soustractif). "
             f"Archétype <span class='badge'>{esc(arch_lbl)}</span> · {mt} cible(s) moy. · "
             f"percentile WCL <b class='{pct_color(p)}'>p{round(p)}</b> (rang {pc.get('rank','?')}/{pc.get('total','?')})."
             f"</div>") if p is not None else (
             f"<div class='note'><b>Standing relatif</b> : {fmt(st['jp_dps'])} DPS vs médiane top-20 "
             f"{fmt(st['cohort_med'])} — écart <b class='{gap_color(gap)}'>{pct_fr(gap)}</b>. "
             f"Archétype <span class='badge'>{esc(arch_lbl)}</span> · {mt} cible(s) moy.</div>")

    hl = bo.get("headline", {})
    headline = ""
    if hl:
        headline = (f"<div class='headline'><b>Point de bascule — {esc(hl.get('phase',''))} "
                    f"({hl.get('gap_pct','?')}%)</b><br>{md_inline(hl.get('driver',''))}</div>")

    ptab = ""
    phs = bo.get("phases", [])
    if phs:
        rows = ""
        for ph in phs:
            g = ph.get("gap_pct")
            gcl = gap_color(g)
            jpu = ph.get("jp_uptime", {})
            cou = ph.get("cohort_uptime", {})

            def up_cell(d):
                if not d:
                    return "—"
                labs = [x for x in d.keys() if x != "note"]
                return " / ".join(f"{lab[:2]} {d.get(lab,'?')}" for lab in labs[:3])
            coh = ph.get("cohort_med_dps")
            gcell = pct_fr(g) if g is not None else "<span class='measure' style='display:inline'>avail-limité</span>"
            # Colonne ACTIVITÉ, spé-aware : si la spé entretient des DoT pertinents sur cette phase
            # (Survie : Flèche noire / Tir explosif), montrer l'uptime DoT JP vs cohorte. Sinon
            # (Beast Mastery : pas de DoT entretenu → uptime 0 inutile), montrer la CADENCE de
            # boutons clés /min (la vraie métrique d'activité de la spé).
            dot_labs = [x for x in (jpu or {}) if x != "note" and (jpu.get(x) or 0) > 0]
            if dot_labs:
                act_cell = (f"{esc(up_cell(jpu))}<br><span class='measure' style='display:inline'>coh {esc(up_cell(cou))}</span>")
            else:
                cpmv = ph.get("cpm")
                act_cell = (f"<b>{fmt(cpmv)}</b>/min <span class='measure' style='display:inline'>boutons clés</span>"
                            if cpmv else "<span class='measure' style='display:inline'>—</span>")
            rows += (f"<tr><td class='wrap'><b>{esc(ph.get('label','?'))}</b>"
                     f"<span class='measure' style='display:inline'> {esc(ph.get('window',''))}</span></td>"
                     f"<td class='num'>{fmt(ph.get('jp_dps',0))}</td>"
                     f"<td class='num'>{fmt(coh) if coh else '—'}</td>"
                     f"<td class='num {gcl}'>{gcell}</td>"
                     f"<td class='num'>{ph.get('ds_overlap_s','—')}s</td>"
                     f"<td class='wrap'>{act_cell}</td>"
                     f"<td class='wrap'>{md_inline(ph.get('key_casts',''))}</td></tr>")
        ptab = (f"<h4 class='subhdr'>Phase-par-phase · DPS / cohorte / écart relatif / fenêtre CD / activité / casts</h4>"
                f"<div class='tablewrap'><table class='phtab'><thead><tr>"
                f"<th>Phase &amp; fenêtre</th><th class='num'>DPS</th><th class='num'>cohorte</th><th class='num'>écart</th><th class='num'>CD</th>"
                f"<th class='wrap'>uptime DoT · cadence</th><th class='wrap'>boutons clés / driver d'activité</th></tr></thead>"
                f"<tbody>{rows}</tbody></table></div>")
        drivers = "".join(
            f"<div class='leakcard' style='border-color:{('#e0744f' if (ph.get('gap_pct') or 0) < -28 else '#e0a44f')}'>"
            f"<div class='lt'>{esc(ph.get('label','?'))} · {ph.get('gap_pct','?')}% "
            f"<span class='badge {('r' if (ph.get('gap_pct') or 0)<-28 else 'o')}'>{esc(ph.get('confidence','?'))}</span></div>"
            f"<div class='prose'>{md_to_html(ph.get('driver',''))}</div></div>"
            for ph in phs if ph.get("driver"))
        ptab += f"<details class='meta-fold' open><summary>Drivers détaillés par phase ({len(phs)})</summary><div style='padding:8px 12px'>{drivers}</div></details>"
    else:
        ptab = "<div class='note'>Combat mono-phase — lecture sur la timeline ci-dessus.</div>"

    narr = bo.get("narrative", "")
    narrative = f"<div class='narr'>{md_inline(narr)}</div>" if narr else ""

    return (f"<article class='boss' id='b-{k}'>"
            f"<header>{pb}<b>{esc(frn)}</b> <span class='badge p'>{esc(MAIN_SPEC_FR)}</span>"
            f"<span class='meta'>{meta}</span></header>"
            f"{stand}"
            f"<div class='tlwrap'><canvas data-tl='{dtl}'></canvas></div>"
            f"<div class='legend'><i style='background:#9b87f5'></i>{esc(PLAYER)} · <i style='background:#6db3f2'></i>médiane top-20 · "
            f"boîtes = phases (DPS) · <span style='color:#9b87f5'>CD</span>=cooldown burst · "
            f"<span style='color:#e0744f'>BL</span>=Bloodlust · <span style='color:#3fb950'>pot</span>=potion.</div>"
            f"{headline}{narrative}{ptab}</article>")


BOSS_CARDS = "\n".join(boss_card(k) for k in KK) if (phv and KK) else ""
if phv:
    print("boss cards ready:", len(KK), flush=True)


# =====================================================================================
#  STANDING  (MOTEUR INCHANGÉ)
# =====================================================================================
def standing_rows():
    rows = ""
    for k in KK:
        st = STANDING[k]
        pc = PERC_BY_BASE.get(base_boss(st["boss"]), {})
        am = arche.get(k, {})
        gap = st.get("gap_pct")
        p = pc.get("percentile")
        rows += (f"<tr><td><a href='#b-{k}'>{esc(fr(st['boss']))}</a> "
                 f"{diff_badge(st['diff'])}</td>"
                 f"<td class='num' style='font-weight:600'>{fmt(st['jp_dps'])}</td>"
                 f"<td class='num'>{fmt(st['cohort_med'])}</td>"
                 f"<td class='num {gap_color(gap)}'>{pct_fr(gap)}</td>"
                 f"<td class='num {pct_color(p)}'>{('p'+str(round(p))) if p is not None else '—'}</td>"
                 f"<td class='num'>{pc.get('rank','—')}/{pc.get('total','—')}</td>"
                 f"<td><span class='badge'>{esc(am.get('archetype','?'))}</span></td>"
                 f"<td class='num'>{am.get('mean_tgt','?')}</td>"
                 f"<td class='num'>{round(st['jp_dur'])}s</td></tr>")
    return rows


STANDING_ROWS = standing_rows()


# =====================================================================================
#  PALIERS  (MOTEUR INCHANGÉ)
# =====================================================================================
def palier_rows():
    rows = ""
    for k in KK:
        st = STANDING[k]
        pc = PERC_BY_BASE.get(base_boss(st["boss"]))
        if not pc:
            continue
        j = pc["jp_dps"]

        def cell(th):
            return f"<td class='num {'g' if j>=th else ''}'>{fmt(th)}</td>"
        p = pc["percentile"]
        rows += (f"<tr><td><a href='#b-{k}'>{esc(fr(st['boss']))}</a> "
                 f"{diff_badge(pc['diff'])}</td>"
                 f"<td class='num' style='font-weight:600'>{fmt(j)}</td>"
                 f"<td class='num {pct_color(p)}'>p{round(p)}</td>"
                 f"<td class='num'>{pc['rank']}/{pc['total']}</td>"
                 f"{cell(pc['p50'])}{cell(pc['p75'])}{cell(pc['p90'])}{cell(pc.get('p95', pc['p90']))}{cell(pc['p99'])}</tr>")
    return rows


PALIER_ROWS = palier_rows()

# bornes percentile pour le récit (None-safe)
if perc:
    PVALS = sorted((v["percentile"], fr(k)) for k, v in perc.items())
    P_MIN, P_MIN_BOSS = PVALS[0]
    P_MAX, P_MAX_BOSS = PVALS[-1]
    P_MED = round(_stats.median([v["percentile"] for v in perc.values()]))
else:
    P_MIN = P_MAX = P_MED = None
    P_MIN_BOSS = P_MAX_BOSS = "?"


# =====================================================================================
#  DOSSIERS PAR-BOSS — renderer GÉNÉRIQUE fidèle  (MOTEUR INCHANGÉ vs original)
# =====================================================================================
LABELS = {
    "spec_jouee": "Spec jouée", "spec_joue": "Spec jouée", "spec_played": "Spec jouée",
    "standing": "Standing", "opener": "Ouverture", "pets": "Pets", "survie": "Survie",
    "play_vs_gear": "Play vs Gear", "leaks_here": "Fuites sur ce boss", "leaks_ici": "Fuites sur ce boss",
    "clarif_sha_corruption": "Clarification mécanique",
    "strengths": "Points forts", "sources": "Sources", "source": "Source",
    "boss_mechanics": "Mécaniques du boss", "synthese": "Synthèse", "overall": "Vue d'ensemble",
    "decomposition_play_vs_gear": "Décomposition play vs gear", "data_limites": "Limites de données",
    "segment_dps": "DPS par segment", "kill_analyse": "Kill analysé", "revision_note": "Note de révision",
    "verdict": "Verdict", "lecture": "Lecture", "diagnostic": "Diagnostic", "diagnosis": "Diagnostic",
    "prepot": "Pré-pot", "pre_pot": "Pré-pot", "pre_pot_check": "Pré-pot", "prepot_confirme": "Pré-pot confirmé",
    "fix": "Correctif", "fix_concret": "Correctif concret", "weakaura": "WeakAura", "wa_trigger": "Trigger WeakAura",
    "sequence_jp": "Séquence joueur", "sequence_jakpit": "Séquence joueur", "jp_sequence": "Séquence joueur",
    "cohort_median": "Médiane cohorte", "cohort_med": "Médiane cohorte", "deltas": "Écarts mesurés",
    "jp_metrics": "Métriques joueur", "deaths": "Morts", "cd_defensifs": "CD défensifs", "cd_used": "CD utilisés",
    "honnete_pas_de_damage_taken": "Honnêteté (pas de damage-taken)", "data_honesty": "Honnêteté données",
    "analyse_usage": "Analyse d'usage", "archetype": "Archétype", "regle": "Règle",
    "phases_actives_vs_sim": "Phases actives vs sim", "ce_qui_est_play_closable": "Ce qui est PLAY (fermable)",
    "ce_qui_est_gear_throughput": "Ce qui est GEAR (throughput)", "ce_qui_est_gear": "Ce qui est GEAR",
    "pet_principal": "Pet principal", "pet_secondaire": "Pet secondaire", "grimoire": "Grimoire",
    "jp_pet_share_pct": "Part dégâts pet (%)", "verdict_split": "Verdict (play/gear)",
    "strategic_lever": "Levier stratégique", "closable_play": "Play fermable", "interpretation": "Interprétation",
    "leak": "Fuite", "ou": "Où", "chiffre": "Chiffres", "chiffres": "Chiffres", "pourquoi": "Pourquoi",
    "wa": "WeakAura", "re_derive": "Re-dérivation", "rederive": "Re-dérivation", "derivation": "Re-dérivation",
    "severity": "Sévérité", "severite": "Sévérité", "metric": "Métrique", "applies": "S'applique à",
    "gain": "Gain", "magnitude": "Magnitude", "mecanique": "Mécanique", "mecanisme": "Mécanisme",
}


def humanize(k):
    return LABELS.get(k, k.replace("_", " ").capitalize())


def is_leak_list(key):
    return key in ("leaks_here", "leaks_ici")


def render_leak(lk):
    title = lk.get("leak") or lk.get("name") or lk.get("leak_global") or lk.get("id") or "Fuite"
    rows = ""
    order = ["ou", "applies", "severity", "severite", "chiffre", "chiffres", "metric", "magnitude",
             "pourquoi", "mecanique", "mecanisme", "fix", "fix_concret", "wa", "weakaura", "wa_trigger",
             "re_derive", "rederive", "derivation", "gain", "contre_exemple", "important_nuance"]
    seen = {"leak", "name", "leak_global", "id", "sources", "caveats", "verifie"}
    for kk in order + [x for x in lk if x not in order]:
        if kk in seen or kk not in lk:
            continue
        seen.add(kk)
        v = lk[kk]
        if isinstance(v, (dict, list)):
            v = render_value(v)
        elif v is None:
            v = "—"
        else:
            v = md_inline(str(v))
        rows += f"<dt>{esc(humanize(kk))}</dt><dd>{v}</dd>"
    return f"<div class='leakcard'><div class='lt'>{md_inline(str(title))}</div><dl>{rows}</dl></div>"


def render_value(v):
    if v is None:
        return "<span class='measure' style='display:inline'>—</span>"
    if isinstance(v, str):
        return md_inline(v)
    if isinstance(v, (int, float)):
        return esc(str(v))
    if isinstance(v, list):
        if not v:
            return "—"
        if all(isinstance(x, dict) for x in v) and v and ("action" in v[0] or "t" in v[0]):
            lis = ""
            for x in v:
                t = x.get("t")
                act = x.get("action") or x.get("act") or ""
                note_ = x.get("note", "")
                lis += (f"<li><b>{esc(str(t))}s</b> — {md_inline(str(act))}"
                        f"{' · <span class=\"measure\" style=\"display:inline\">'+md_inline(str(note_))+'</span>' if note_ else ''}</li>")
            return f"<ul class='bullets'>{lis}</ul>"
        if all(isinstance(x, dict) for x in v):
            return "".join(f"<div style='margin:5px 0'>{render_dict(x)}</div>" for x in v)
        return "<ul class='bullets'>" + "".join(f"<li>{render_value(x)}</li>" for x in v) + "</ul>"
    if isinstance(v, dict):
        return render_dict(v)
    return esc(str(v))


# Champs PRIVÉS (provenance/méthodo) — JAMAIS rendus dans le livrable joueur, conformément
# à la docstring du module (sources/caveats privés) + invariant « zéro vocab interne ».
# `verifie` = marqueur de cross-check (wowhead+count) interne aux mécaniques.
PRIVATE_KEYS = {"sources", "caveats", "verifie"}


def render_dict(d):
    rows = ""
    for kk, vv in d.items():
        if kk in PRIVATE_KEYS:
            continue
        if isinstance(vv, (dict, list)):
            rows += f"<dt>{esc(humanize(kk))}</dt><dd>{render_value(vv)}</dd>"
        elif vv is None:
            rows += f"<dt>{esc(humanize(kk))}</dt><dd>—</dd>"
        else:
            rows += f"<dt>{esc(humanize(kk))}</dt><dd>{md_inline(str(vv))}</dd>"
    return f"<dl class='kvlist'>{rows}</dl>"


DOSSIER_SKIP = {"key", "boss", "diff", "fid", "report", "kill", "kill_ref", "meta", "_meta",
                "sanity", "method", "kill_analyse", "sources", "caveats", "verifie"}
DOSSIER_ORDER = ["spec_jouee", "spec_joue", "spec_played", "standing", "play_vs_gear",
                 "opener", "clarif_sha_corruption", "leaks_here", "leaks_ici", "pets", "survie", "strengths",
                 "boss_mechanics", "synthese", "overall", "decomposition_play_vs_gear",
                 "segment_dps", "revision_note", "data_limites", "sources", "source"]


def render_dossier(k):
    d = L(f"dossier_{k}.json")
    if not d:
        return ""
    st = STANDING.get(k, {})
    pc = PERC_BY_BASE.get(base_boss(st.get("boss", KEY_BOSS.get(k, k))), {})
    frn = fr(st.get("boss", KEY_BOSS.get(k, k)))
    p = pc.get("percentile")
    diff = st.get("diff", d.get("diff", ""))
    pb = (f"<span class='pbadge {pct_color(p)}'>p{round(p)}</span>") if p is not None else (
        f"<span class='pbadge'>{esc(diff)}</span>")
    summ = (f"{pb}<b>{esc(frn)}</b> "
            f"{diff_badge(diff)} "
            f"<span class='measure' style='display:inline'>{fmt(st.get('jp_dps','?'))} DPS · "
            f"écart {st.get('gap_pct','?')}% vs top-20 · {esc(arche.get(k,{}).get('archetype','?'))}</span>")

    seen = set(DOSSIER_SKIP)
    blocks = []
    for key in DOSSIER_ORDER + [x for x in d if x not in DOSSIER_ORDER]:
        if key in seen or key not in d:
            continue
        seen.add(key)
        v = d[key]
        if is_leak_list(key) and isinstance(v, list):
            body = "".join(render_leak(lk) for lk in v)
        else:
            body = render_value(v)
        blocks.append(f"<div class='dsec'><h5>{esc(humanize(key))}</h5>{body}</div>")

    return (f"<details class='dossier' id='d-{k}'><summary>{summ}</summary>"
            f"<div class='body'>{''.join(blocks)}</div></details>")


DOSSIERS = "\n".join(render_dossier(k) for k in KK)
if KK:
    print("dossiers ready:", len(KK), flush=True)


# =====================================================================================
#  SURVIE — schéma custom  (MOTEUR INCHANGÉ ; fr() générique via registre)
# =====================================================================================
def render_survie_section():
    d = sec_survie
    if not d:
        return ""
    parts = []
    kit = d.get("defensive_kit", {})
    if kit:
        rows = "".join(f"<dt>{esc(k)}</dt><dd>{md_inline(v)}</dd>" for k, v in kit.items())
        parts.append(f"<h4 class='subhdr'>Kit défensif</h4><dl class='kvlist'>{rows}</dl>")
    if d.get("talent_note"):
        parts.append(f"<div class='note'>{md_inline(d['talent_note'])}</div>")
    cc = d.get("counts_canonical", {})
    if cc:
        extras = " · ".join(f"{esc(kk)} {esc(vv)}" for kk, vv in cc.items() if kk != "note")
        parts.append(f"<div class='measure'>Comptes (kills canoniques) — {esc(cc.get('note',''))} "
                     f"<b>{extras}</b>.</div>")
    bb = d.get("by_boss", [])
    if bb:
        # colonnes dynamiques : un dict by_boss peut différer selon la classe ; on garde les
        # colonnes 'connues' si présentes, sinon on rend en kv. (Schéma Jakpit conservé.)
        rows = ""
        for r in bb:
            cells = (f"<td>{esc(fr(r.get('boss','?')))} <span class='measure' style='display:inline'>{esc(r.get('diff',''))}</span></td>"
                     f"<td class='num'>{r.get('dur_s','?')}s</td>")
            for col in ("T3", "ur", "db", "hs"):
                if col in r:
                    cells += f"<td class='wrap'>{md_inline(r.get(col,''))}</td>"
            cells += f"<td class='wrap'>{md_inline(r.get('read',''))}</td>"
            rows += f"<tr>{cells}</tr>"
        # en-tête : reprend les colonnes présentes dans le 1er enregistrement
        sample = bb[0]
        extra_th = "".join(f"<th>{esc(c)}</th>" for c in ("T3", "ur", "db", "hs") if c in sample)
        parts.append("<h4 class='subhdr'>CD défensifs par boss — usage &amp; lecture</h4>"
                     "<div class='tablewrap'><table class='phtab'><thead><tr>"
                     f"<th>Boss</th><th class='num'>durée</th>{extra_th}"
                     "<th class='wrap'>Lecture</th></tr></thead><tbody>" + rows + "</tbody></table></div>")
    pcal = d.get("proactive_calendar", {})
    if pcal:
        note_ = pcal.get("note", "")
        rows = "".join(f"<dt>{esc(fr(k))}</dt><dd>{md_inline(v)}</dd>" for k, v in pcal.items() if k != "note")
        parts.append(f"<h4 class='subhdr'>Calendrier proactif — pulses datés où poser un CD gratuit</h4>"
                     f"<div class='measure'>{md_inline(note_)}</div><dl class='kvlist'>{rows}</dl>")
    if d.get("fixes"):
        parts.append(render_fixes(d["fixes"]))
    return "\n".join(parts)


# =====================================================================================
#  HERO — stats depuis les digests (jamais de fallback chiffré en dur) + prose page_copy
# =====================================================================================
HERO = []
if P_MED is not None:
    HERO.append((f"p{P_MED}", "percentile WCL médian (boss couverts)"))
    HERO.append((f"p{round(P_MIN)}→p{round(P_MAX)}", f"plancher→sommet ({P_MIN_BOSS} → {P_MAX_BOSS})"))
if CEIL_ST:
    HERO.append((f"{fmt(CEIL_ST)}", f"plafond sim ST ({MAIN_SPEC_FR} 1-cible)"))

# levier gear / spec depuis les digests (si exposés), sinon omis (pas d'invention)
_GM = (sec_gear or {}).get("metrics", {}) or {}
trinket_gain = _GM.get("trinket_swap_gain_pct")
trinket_dps = _GM.get("trinket_swap_dps_st")
if trinket_gain is not None:
    HERO.append((pct_fr(trinket_gain), "swap bijoux possédés (gear)"))

# meilleure alternative de spé en ST depuis le sim (générique, pas de noms en dur)
alt_spec_gain = None
alt_spec_name = None
if sim and sim.get("dps_by_spec_targets") and CEIL_ST:
    dbt = sim["dps_by_spec_targets"]
    for dk, dv in dbt.items():
        if not isinstance(dv, dict):
            continue
        if dk.lower() in (MAIN_SPEC.lower(), MAIN_SPEC_FR.lower()):
            continue
        v1 = dv.get("1") or dv.get(1)
        if v1 and (alt_spec_gain is None or v1 > alt_spec_gain[1]):
            alt_spec_gain = (dk, v1)
    if alt_spec_gain and alt_spec_gain[1] > CEIL_ST:
        alt_spec_name = alt_spec_gain[0]
        g = round((alt_spec_gain[1] / CEIL_ST - 1) * 100, 1)
        HERO.append((pct_fr(g), f"{esc(alt_spec_name)} > {MAIN_SPEC_FR} en ST"))

HERO_HTML = "".join(f"<div class='stat'><b>{esc(a)}</b><span>{esc(b)}</span></div>" for a, b in HERO)

# leaks (3) + strengths depuis phases_v2 (génériques, prose vient du digest = privé OK car
# c'est de la DONNÉE re-dérivée, pas de la prose éditoriale du moteur)
LEAKS = phv["leaks"] if phv else []


def render_leak_phv(lk):
    parts = [f"<div class='panel' style='margin:12px 0'>",
             f"<h4 style='color:#e8c3b4'>Fuite n°{lk['n']} — {md_inline(lk['titre'])}</h4>",
             f"<p>{md_inline(lk['corps'])}</p>", "<dl class='kvlist'>"]
    for key, lab in (("preuves", "Preuves"), ("levier", "Levier"), ("wa", "WeakAura")):
        if lk.get(key):
            parts.append(f"<dt>{lab}</dt><dd>{md_inline(lk[key])}</dd>")
    parts.append("</dl></div>")
    return "".join(parts)


LEAKS_HTML = "".join(render_leak_phv(lk) for lk in LEAKS)
STRENGTHS_HTML = "".join(f"<li>{md_inline(s)}</li>" for s in (phv["strengths"] if phv else []))

# table plafonds par spec (générique, itère le registre) — None si digest absent
SPEC_DPS_TABLE = spec_dps_targets_table()


# =====================================================================================
#  ASSEMBLAGE — sections construites en liste (conditionnelles), pas une f-string monolithe
# =====================================================================================
def H2(anchor, title, small=""):
    sm = f" <small>{esc(small)}</small>" if small else ""
    return f'<h2 id="{anchor}">{esc(title)}{sm}</h2>'


SECTIONS = []  # (anchor, label_nav, html)


def add_section(anchor, nav_label, html_body, condition=True, skip_why=""):
    if not condition:
        if skip_why:
            _skip(anchor, skip_why)
        return
    SECTIONS.append((anchor, nav_label, html_body))


# ---- SYNTHÈSE (universelle) --------------------------------------------------------
syn_parts = [H2("synthese", "Synthèse", "le verdict en un coup d'œil")]
syn_parts.append(note("synthese", default_tone="good"))
syn_parts.append(note("synthese_cadre", default_tone="warn"))
# radar + percentiles (rendus seulement si on a la donnée)
panels = []
if RS:
    cap = copy_text("radar.caption",
                    "Standing relatif vs top-20 (réf = 100) sur les axes calculés depuis les données. "
                    "Les axes non calculables depuis les données présentes sont omis.")
    panels.append("<div class='panel'><h4>Radar — standing relatif vs top-20 (réf = 100)</h4>"
                  "<div class='chartbox'><canvas id='cRadar'></canvas></div>"
                  f"<span class='measure'>{md_inline(cap)}</span></div>")
if perc:
    panels.append("<div class='panel'><h4>Percentile WCL réel par boss</h4>"
                  "<div class='chartbox' style='min-height:340px'><canvas id='cPct'></canvas></div>"
                  "<span class='measure'>Percentiles WCL réels (paliers, pas une bande inventée) : "
                  "vert ≥ p75, orange ≥ p50, rouge &lt; p50.</span></div>")
if panels:
    syn_parts.append("<div class='grid2'>" + "".join(panels) + "</div>")
if SPEC_DPS_TABLE:
    syn_parts.append("<h3>Plafonds sim par spec &amp; nombre de cibles "
                     "<small>(gear réel — source de vérité)</small></h3>")
    syn_parts.append(SPEC_DPS_TABLE)
    syn_parts.append(note("spec_correction"))
if STRENGTHS_HTML:
    syn_parts.append("<h3>Points forts récurrents <small>(honnêtes, re-dérivés)</small></h3>")
    syn_parts.append(f"<ul class='prose'>{STRENGTHS_HTML}</ul>")
add_section("synthese", "Synthèse", "\n".join(p for p in syn_parts if p))

# ---- STANDING (universelle, si phases_v2) ------------------------------------------
if phv and STANDING_ROWS:
    body = [H2("standing", "Standing — boss couverts",
               "DPS · écart relatif top-20 · percentile WCL réel · archétype")]
    if phv.get("cross_boss_summary"):
        body.append(f"<div class='note'>{md_inline(phv['cross_boss_summary'])}</div>")
    body.append("<div class='panel'><div class='tablewrap'><table class='sortable'><thead><tr>"
                "<th>Boss</th><th class='num'>DPS " + esc(PLAYER) + "</th><th class='num'>médiane top-20</th>"
                "<th class='num'>écart relatif</th><th class='num'>%ile WCL</th><th class='num'>rang</th>"
                "<th>archétype</th><th class='num'>cibles moy.</th><th class='num'>durée</th>"
                f"</tr></thead><tbody>{STANDING_ROWS}</tbody></table></div>"
                "<span class='measure'>Écart relatif = distance à la médiane top-20 (localise, ne soustrait pas). "
                "Vert ≥ −12 %, orange ≥ −28 %, rouge en dessous.</span></div>")
    add_section("standing", "Standing", "\n".join(body))
else:
    _skip("standing", "phases_v2.json absent")

# ---- PHASE-PAR-PHASE (universelle, si cartes) --------------------------------------
if BOSS_CARDS:
    body = [H2("parboss", "Phase-par-phase",
               "timeline (burst vs phase) + table des phases + drivers + narratif")]
    body.append(note("parboss", default_tone="info",
                     fallback="Chaque carte : standing relatif, timeline DPS (joueur vs médiane top-20, "
                              "boîtes = phases), point de bascule, narratif, table phase-par-phase et "
                              "drivers détaillés dépliables."))
    body.append(BOSS_CARDS)
    add_section("parboss", "Phase-par-phase", "\n".join(body))
else:
    _skip("parboss", "aucune carte boss (phases_v2/timeline absents)")

# ---- FUITES (universelle, si données) ----------------------------------------------
if LEAKS_HTML or sec_fuites:
    body = [H2("fuites", "Fuites — où le DPS fuit, boss par boss",
               "fuites comportementales + correctifs + WeakAura")]
    body.append(note("fuites"))
    if LEAKS_HTML:
        body.append(LEAKS_HTML)
    if sec_fuites:
        body.append(render_full_section(sec_fuites))
    add_section("fuites", "Fuites", "\n".join(p for p in body if p))
else:
    _skip("fuites", "ni leaks (phases_v2) ni section_fuites")

# ---- OUVERTURES (universelle, si digest) -------------------------------------------
if sec_ouvertures:
    body = [H2("ouvertures", "Ouvertures",
               "la fenêtre premium (Lust + pré-pot + CD burst) — souvent 100 % gear-indépendante")]
    body.append(note("ouvertures"))
    body.append(note("ouvertures_contrexemples", default_tone="good"))
    body.append(render_full_section(sec_ouvertures))
    add_section("ouvertures", "Ouvertures", "\n".join(p for p in body if p))
else:
    _skip("ouvertures", "section_ouvertures.json absent")

# ---- PETS (CONDITIONNELLE : reg.has_pets) ------------------------------------------
if REG.get("has_pets"):
    if sec_pets:
        body = [H2("pets", "Pets", "le bon familier, actif, sur la bonne cible")]
        body.append(note("pets"))
        body.append(render_full_section(sec_pets))
        add_section("pets", "Pets", "\n".join(p for p in body if p))
    else:
        _skip("pets", "has_pets mais section_pets.json absent")
else:
    _skip("pets", "classe sans pets (reg.has_pets=false)")

# ---- SURVIE (universelle, si digest) -----------------------------------------------
if sec_survie:
    body = [H2("survie", "Survie", "l'enjeu = CD proactifs gratuits, pas survivre")]
    dt = sec_survie.get("deaths_total")
    if dt is not None:
        body.append(f"<div class='note good'><b>{dt} mort(s) sur les kills canoniques.</b> "
                    "Le levier ici = utiliser des CD défensifs gratuits sur des pulses datés pour "
                    "soulager les heals et sécuriser la prog, sans coût DPS.</div>")
    body.append(note("survie", default_tone="good"))
    if sec_survie.get("central_finding"):
        body.append(f"<div class='note'>{md_inline(sec_survie['central_finding'])}</div>")
    body.append(render_survie_section())
    add_section("survie", "Survie", "\n".join(p for p in body if p))
else:
    _skip("survie", "section_survie.json absent")

# ---- GEAR (universelle, si digest) -------------------------------------------------
if sec_gear:
    body = [H2("gear", "Gear — fork wowsims",
               "EP &amp; plafonds CALCULÉS par le moteur, jamais lus sur le gear")]
    body.append(note("gear", default_tone="good"))
    body.append(render_full_section(sec_gear))
    add_section("gear", "Gear", "\n".join(p for p in body if p))
else:
    _skip("gear", "section_gear.json absent")

# ---- HÂTE / STATS (CONDITIONNELLE : module haste|stats ET digest) ------------------
_haste_digest = sec_haste or sec_stats
if (has_module("haste") or has_module("stats")) and _haste_digest:
    body = [H2("haste", "Hâte / stats — y a-t-il un palier à viser ?",
               "breakpoints RÉELS le cas échéant")]
    panels = []
    if HASTE_RUNGS:
        panels.append("<div class='panel'><h4>Ladder de breakpoints (réel)</h4>"
                      "<div class='chartbox' style='min-height:240px'><canvas id='cHaste'></canvas></div>"
                      "<span class='measure'>Chaque point = un rung de tick (multiplicateur ×base) atteint "
                      "à un rating de hâte donné (frame rating, 0 = stuff actuel). "
                      "Source : <code>sim_summary.haste_breakpoints</code>.</span></div>")
    hverd = copy_text("section_intros.haste_verdict") or (
        COPY_INTROS.get("haste_verdict", {}).get("text") if isinstance(COPY_INTROS.get("haste_verdict"), dict) else "")
    if hverd:
        panels.append("<div class='panel'><h4>Le verdict en bref</h4>"
                      f"<p style='font-size:13px;color:#d3dae4'>{md_inline(hverd)}</p></div>")
    if panels:
        body.append("<div class='grid2' style='margin-bottom:12px'>" + "".join(panels) + "</div>")
    body.append(note("haste"))
    body.append(render_full_section(_haste_digest))
    add_section("haste", "Hâte", "\n".join(p for p in body if p))
else:
    _skip("haste", "module haste/stats absent ou digest section_haste manquant")

# ---- SNAPSHOT DOT (CONDITIONNELLE : module snapshot_dot ET digest) -----------------
if has_module("snapshot_dot") and sec_snapshot:
    body = [H2("snapshot_dot", "Snapshot DoT", "figer les buffs au bon moment")]
    body.append(note("snapshot_dot"))
    body.append(render_full_section(sec_snapshot))
    add_section("snapshot_dot", "Snapshot", "\n".join(p for p in body if p))
elif has_module("snapshot_dot"):
    _skip("snapshot_dot", "module présent mais section_snapshot.json absent")

# ---- RESOURCE OVERCAP (CONDITIONNELLE) ---------------------------------------------
if has_module("resource_overcap") and sec_resource:
    body = [H2("resource_overcap", "Gestion de ressource", "overcap = DPS perdu")]
    body.append(note("resource_overcap"))
    body.append(render_full_section(sec_resource))
    add_section("resource_overcap", "Ressource", "\n".join(p for p in body if p))
elif has_module("resource_overcap"):
    _skip("resource_overcap", "module présent mais section_resource.json absent")

# ---- PROCS (CONDITIONNELLE) --------------------------------------------------------
if has_module("procs") and sec_procs:
    body = [H2("procs", "Procs", "tier &amp; trinkets à exploiter")]
    body.append(note("procs"))
    body.append(render_full_section(sec_procs))
    add_section("procs", "Procs", "\n".join(p for p in body if p))
elif has_module("procs"):
    _skip("procs", "module présent mais section_procs.json absent")

# ---- SPEC (universelle, si digest) -------------------------------------------------
if sec_spec:
    body = [H2("spec", "Choix de spec",
               "arbitré par la méta réelle du top-20 ; le sim corrobore")]
    body.append(note("spec"))
    body.append(render_full_section(sec_spec))
    add_section("spec", "Spec", "\n".join(p for p in body if p))
else:
    _skip("spec", "section_spec.json absent")

# ---- PALIERS (universelle, si percentiles) -----------------------------------------
if PALIER_ROWS:
    body = [H2("paliers", "Paliers",
               "percentiles WCL RÉELS par boss (DPS, rang, p50/p75/p90/p95/p99)")]
    body.append(note("paliers", default_tone="info",
                     fallback="Vrais percentiles WCL (pas de bande inventée). Vert = palier atteint."))
    body.append("<div class='panel'><div class='tablewrap'><table class='sortable'><thead><tr>"
                "<th>Boss</th><th class='num'>DPS " + esc(PLAYER) + "</th><th class='num'>%ile</th>"
                "<th class='num'>rang</th><th class='num'>p50</th><th class='num'>p75</th>"
                "<th class='num'>p90</th><th class='num'>p95</th><th class='num'>p99</th>"
                f"</tr></thead><tbody>{PALIER_ROWS}</tbody></table></div></div>")
    add_section("paliers", "Paliers", "\n".join(p for p in body if p))
else:
    _skip("paliers", "percentiles.json absent")

# ---- PRÉ-POT (CONDITIONNELLE : digest présent) -------------------------------------
if sec_prepot:
    body = [H2("prepot", "Pré-pot &amp; re-pot", "discipline de potion")]
    body.append(note("prepot"))
    body.append(render_full_section(sec_prepot))
    add_section("prepot", "Prepot", "\n".join(p for p in body if p))
else:
    _skip("prepot", "section_prepot.json absent")

# ---- DOSSIERS (universelle, si données) --------------------------------------------
if DOSSIERS:
    body = [H2("dossiers", "Dossiers par-boss",
               "fiches complètes — spec, standing, ouverture, pets, survie, play vs gear, fuites locales")]
    body.append(note("dossiers", default_tone="info",
                     fallback="Un accordéon par boss : tout le détail re-dérivé, fidèle aux données re-calculées. "
                              "Cliquer pour déplier."))
    body.append(DOSSIERS)
    add_section("dossiers", "Dossiers", "\n".join(p for p in body if p))
else:
    _skip("dossiers", "aucun dossier_<boss>.json")

# ---- MÉTHODE (universelle ; puces depuis page_copy, sinon neutres) -----------------
method_items = COPY.get("method_note")
if not method_items:
    method_items = [
        f"**Données {esc(PLAYER)}** : events bruts WCL (casts, dégâts/sort, auras/DoT par cible, pets, "
        "phaseTransitions, morts) ; spec détectée par signatures de cast (specID=0 en MoP classic) ; "
        "dédup multi-loggers ; re-dérivé via le moteur de phases.",
        "**Bench top-20** : rankings par boss/difficulté, **même spec** (cohorte par construction → mesure "
        "à quel point il joue *bien* sa spé, PAS quelle spec le méta favorise). Standing = **relatif** "
        "(distance au meilleur), jamais soustractif.",
        "**Paliers** : **percentiles WCL réels** (rang, p50/p75/p90/p95/p99 par boss).",
        "**Stuff &amp; spec &amp; stats** : fork **wowsims** (gear WCL réel). Plafonds & EP par spec, "
        "contrefactuels — sim déterministe, jamais soustrait de la cohorte.",
    ]
method_html = "".join(f"<li>{md_inline(s)}</li>" for s in method_items)
add_section("methode", "Méthode",
            H2("methode", "Méthode &amp; sources", "tout reconstructible")
            + f"<div class='panel'><ul class='prose'>{method_html}</ul></div>")


# =====================================================================================
#  TÊTE DE PAGE + NAV + ASSEMBLAGE FINAL
# =====================================================================================
TITLE = f"{PLAYER} — {CLASS_FR} ({MAIN_SPEC_FR}) · {RAID_FR} · analyse elade"
HERO_SUB = copy_text("hero_intro.subtitle", f"· {MAIN_SPEC_FR} · {RAID_FR}")
HERO_LEAD = copy_text("hero_intro.lead",
                      "Analyse joueur : leviers réels, pas de rotation de base. Cast phase-par-phase, "
                      "bench top-20 même spec (standing relatif), stuff/spec/stats via fork wowsims.")
n_cov = len([k for k in KK]) or len(perc)
HERO_SRC = copy_text("hero_intro.source_line",
                     f"Analyse fondée sur les logs WCL ({n_cov} boss couverts) "
                     "et une simulation sur le gear exact (fork wowsims). "
                     "Les IDs de sorts et d'objets sont cliquables (survol = infobulle Wowhead).")

NAV = "".join(f'<a href="#{a}">{esc(lbl)}</a>' for a, lbl, _ in SECTIONS)
BODY = "\n".join(h for _, _, h in SECTIONS)

# pied de page : identité auto (jamais de chiffres class-spé en dur) + note optionnelle
foot_extra = copy_text("footer_note", "")
FOOTER = (f"Analyse elade · {esc(PLAYER)} · {esc(CLASS_FR)} ({esc(MAIN_SPEC_FR)}) · {esc(RAID_FR)} · "
          f"{len(KK) or len(perc)} boss")
if foot_extra:
    FOOTER += " · " + md_inline(foot_extra)

HTML = f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(TITLE)}</title>
<meta name="robots" content="noindex">
<script>const whTooltips={{colorLinks:true,iconizeLinks:false,renameLinks:false}};</script>
<script src="https://wow.zamimg.com/widgets/power.js"></script>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/chartjs-plugin-annotation@3.0.1/dist/chartjs-plugin-annotation.min.js"></script>
<style>{CSS}</style></head><body>
<header class="hero">
<h1><em>{esc(PLAYER)}</em> — {esc(CLASS_FR)} <span class="sub">{md_inline(HERO_SUB)}</span></h1>
<div class="sub">{md_inline(HERO_LEAD)}</div>
<div class="srcline">{md_inline(HERO_SRC)}</div>
<div class="stats">{HERO_HTML}</div></header>

<nav class="toc">
{NAV}
</nav>
<main>

{BODY}

</main>
<footer>{FOOTER}</footer>
{SCRIPT_TAG}
</body></html>"""

with open(OUT, "w", encoding="utf-8") as f:
    f.write(HTML)
print("wrote", OUT, f"({len(HTML)} bytes) · sections={len(SECTIONS)} · wh_links_map={len(WH_IDS)} · "
      f"radar_axes={len(RS)} · boss={len(KK)}", flush=True)
