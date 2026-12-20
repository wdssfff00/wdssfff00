"""Generate dual-theme SVG profile cards for a GitHub account.

Design goals
------------
* Every number rendered here is derived from PUBLIC data only: the
  /users/<login> response (public_repos) plus repos where private == false.
  Private repositories are filtered out at the source, never aggregated,
  never counted, never hinted at.
* No contribution graph / streak card: GitHub folds private-repo activity
  into those counters, so they would leak private activity volume.
* Standard library only, so a GitHub Action can run it with no install step.

Usage
-----
    GITHUB_TOKEN=xxx python gen_profile.py --profile acct0 --out out/acct0
    GITHUB_TOKEN=xxx python gen_profile.py --profile acct1 --out out/acct1
"""

import argparse
import datetime
import json
import os
import sys
import urllib.request
from html import escape

API = os.environ.get("PROFILE_API", "https://api.github.com")

SANS = "-apple-system,BlinkMacSystemFont,'Inter','Segoe UI','PingFang SC','Noto Sans CJK SC','Helvetica Neue',Arial,sans-serif"
MONO = "'JetBrains Mono','SFMono-Regular','Cascadia Code','DejaVu Sans Mono',ui-monospace,monospace"
COND = "'Inter','Segoe UI','Roboto','Helvetica Neue',Arial,sans-serif"

# --------------------------------------------------------------------------
# Category rules for the tech-radar. Ordered: first match wins, so the
# narrow/specific buckets come before the generic ones.
# --------------------------------------------------------------------------
CATEGORIES = [
    ("FIRMWARE / NET", "#f59e0b", [
        "openwrt", "immortalwrt", "ax6", "cr6608", "padavan", "breed",
        "firmware", "router", "wrt", "openwrt-ci", "proxyip", "proxy",
        "vpngate", "vless", "edgetunnel", "new-pac", "sub", "clash",
        "mihomo", "node", "unlock",
    ]),
    ("EDGE / WORKERS", "#38bdf8", [
        "cf-workers", "cf-pages", "worker", "workers", "cloudflare",
        "pages-", "workers-",
    ]),
    ("AUTOMATION", "#34d399", [
        "checkin", "check-in", "signin", "sign-in", "qiandao", "sign",
        "auto", "script", "jd", "ql_", "task", "cron", "sync", "lottery",
        "claim", "study", "coupon", "checkinbox", "update",
    ]),
    ("BOTS / PLATFORM", "#a78bfa", [
        "yunzai", "trss", "bot", "onebot", "teleagent", "bncr", "qq",
        "telegram", "chat", "bili", "bilibili", "danmaku", "coolapk",
        "desktop", "nav",
    ]),
    ("REVERSE / SEC", "#f472b6", [
        "unidbg", "jadx", "reverse", "frida", "poc", "pentest", "crack",
        "hook", "dump", "jailbreak", "magisk", "debug", "decode", "exploit",
        "penetration", "dictionary", "blasting", "heretic", "workbench",
    ]),
    ("GAME / MEDIA / AI", "#fb923c", [
        "mihoyo", "genshin", "hoyo", "korepi", "game", "epic", "spine",
        "bbs", "wzry", "image", "img", "imgs", "music", "netease", "album",
        "pic", "photo", "video", "docs", "radar", "trend", "ai", "gpt",
        "llm", "openai", "gemini", "kimi", "ppt", "nsfw", "gpu",
    ]),
]

FALLBACK_CAT = ("OTHER", "#94a3b8", [])

# --------------------------------------------------------------------------
# Text metrics — SVG has no auto-wrap, so widths are estimated per glyph.
# --------------------------------------------------------------------------
def char_w(ch, size, mono=False):
    o = ord(ch)
    if o > 0x2E80:            # CJK / fullwidth
        return size * 1.0
    if mono:
        return size * 0.60
    if ch in "iljtfrI.,:;'|!()[]":
        return size * 0.30
    if ch in "MW@%":
        return size * 0.85
    return size * 0.55


def text_w(s, size, mono=False):
    return sum(char_w(c, size, mono) for c in s)


def fit(s, max_w, size, mono=False):
    """Truncate with an ellipsis so text never overflows its card."""
    if text_w(s, size, mono) <= max_w:
        return s
    out = ""
    for ch in s:
        if text_w(out + ch + "\u2026", size, mono) > max_w:
            break
        out += ch
    return out.rstrip() + "\u2026"


def pill(x, y, label, color, t, size=10.5, h=23, pad=11, mono=True):
    """Return (svg, width) for one tinted rounded label."""
    w = text_w(label, size, mono) + pad * 2
    fam = MONO if mono else SANS
    svg = (
        f'<rect x="{x:.1f}" y="{y}" width="{w:.1f}" height="{h}" rx="{h/2 if h > 26 else 7}" '
        f'fill="{color}" fill-opacity="{t["tint"]}" '
        f'stroke="{color}" stroke-opacity="{t["pill_border"]}"/>'
        f'<text x="{x + w/2:.1f}" y="{y + h/2 + size*0.36:.1f}" text-anchor="middle" '
        f'fill="{color}" font-family="{fam}" font-size="{size}" font-weight="600">{escape(label)}</text>'
    )
    return svg, w


def pill_row(x0, y, items, t, gap=8, **kw):
    """Lay out pills left to right at absolute coords. Returns (svg, total_width)."""
    parts, x = [], x0
    for label, color in items:
        svg, w = pill(x, y, label, color, t, **kw)
        parts.append(svg)
        x += w + gap
    return "".join(parts), x - x0 - gap if parts else 0


# --------------------------------------------------------------------------
# Data layer — public-only, enforced here and nowhere else.
# --------------------------------------------------------------------------
def api_get(path, token=None):
    req = urllib.request.Request(API + path)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "profile-svg-generator")
    tok = token or os.environ.get("GITHUB_TOKEN")
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def collect(login, token=None):
    """Return a stats dict built strictly from public repositories."""
    user = api_get(f"/users/{login}", token)

    repos, seen, page = [], set(), 1
    while True:
        # No sort= here: unstable server-side ordering can repeat entries across
        # pages, which inflates any count derived from the list.
        batch = api_get(f"/users/{login}/repos?per_page=100&page={page}", token)
        if not batch:
            break
        for r in batch:
            if r["id"] not in seen:
                seen.add(r["id"])
                repos.append(r)
        if len(batch) < 100:
            break
        page += 1
        if page > 20:          # hard stop, ~2000 repos
            break

    # ---- the only place `private` is allowed to appear ----
    # The profile repo itself must not count as a self-built project: it holds
    # this generator's output, and would otherwise win the "featured" slot.
    public = [
        r for r in repos
        if r.get("private") is False and r["name"].lower() != login.lower()
    ]
    owned = [r for r in public if not r.get("fork")]
    forked = [r for r in public if r.get("fork")]

    # Category bucketing over the whole public set.
    buckets = {}
    for r in public:
        hay = f"{r['name']} {(r.get('description') or '')}".lower()
        hit = FALLBACK_CAT
        for name, color, keys in CATEGORIES:
            if any(k in hay for k in keys):
                hit = (name, color, keys)
                break
        buckets.setdefault(hit[0], {"color": hit[1], "repos": []})["repos"].append(r)

    radar = sorted(
        (
            {"name": n, "color": v["color"], "count": len(v["repos"])}
            for n, v in buckets.items()
            if n != FALLBACK_CAT[0]
        ),
        key=lambda d: -d["count"],
    )

    # Language spread across public repos (self-owned carry more weight).
    lang_weight = {}
    for r in public:
        l = r.get("language")
        if l:
            lang_weight[l] = lang_weight.get(l, 0) + (3 if not r.get("fork") else 1)
    langs = sorted(lang_weight.items(), key=lambda kv: -kv[1])

    # Plain repo-count share per language, for the stacked mix bar.
    # Top 5 get their own segment; everything else is folded into OTHERS so
    # the bar always sums to 100% instead of trailing off into blank space.
    lang_counts = {}
    for r in public:
        l = r.get("language")
        if l:
            lang_counts[l] = lang_counts.get(l, 0) + 1
    lang_total = sum(lang_counts.values()) or 1
    ordered = sorted(lang_counts.items(), key=lambda kv: -kv[1])
    head, tail = ordered[:5], ordered[5:]
    lang_mix = [(l, n, n / lang_total) for l, n in head]
    if tail:
        rest = sum(n for _, n in tail)
        lang_mix.append(("OTHERS", rest, rest / lang_total))

    # Featured = highest-signal self-owned repo (stars, then recency).
    featured = sorted(
        owned, key=lambda r: (r["stargazers_count"], r["pushed_at"]), reverse=True
    )
    latest_push = max((r["pushed_at"] for r in public), default=user["created_at"])

    return {
        "login": user["login"],
        "name": user.get("name") or user["login"],
        "bio": user.get("bio") or "",
        "created": user["created_at"][:10],
        "public_repos": user["public_repos"],
        "followers": user["followers"],
        "following": user["following"],
        "total_public": len(public),
        "owned": owned,
        "owned_sorted": featured,
        "forked": forked,
        "radar": radar,
        "languages": langs,
        "lang_mix": lang_mix,
        "lang_total": lang_total,
        "latest_push": latest_push[:10],
        "stars": sum(r["stargazers_count"] for r in public),
        "recent": sorted(public, key=lambda r: r["pushed_at"], reverse=True)[:6],
    }


# --------------------------------------------------------------------------
# Theme tables
# --------------------------------------------------------------------------
THEMES = {
    "acct0": {  # industrial / terminal
        "dark": dict(
            bg="#080d0b", card="#0d1512", card2="#111b17", border="#1e2e28", border_soft="#16241f",
            text="#e9f3ef", sub="#9fb5ac", muted="#6b837a",
            a1="#2dd4bf", a2="#f59e0b", a3="#34d399", a4="#38bdf8",
            grad1="#e9f3ef", grad2="#5eead4", grad3="#fbbf24",
            dot="#243830", mesh=("0.22", "0.14", "0.10"),
            tint="0.12", pill_border="0.40", glow="0.13", track="#17241f",
        ),
        "light": dict(
            bg="#ffffff", card="#f7faf8", card2="#ffffff", border="#d3e0da", border_soft="#e6efeb",
            text="#08110e", sub="#3f534b", muted="#6b7f77",
            a1="#0d9488", a2="#b45309", a3="#047857", a4="#0369a1",
            grad1="#08110e", grad2="#0d9488", grad3="#b45309",
            dot="#a9bdb4", mesh=("0.13", "0.10", "0.08"),
            tint="0.09", pill_border="0.32", glow="0.09", track="#e2ece7",
        ),
    },
    "acct1": {  # bright / indigo
        "dark": dict(
            bg="#0a0f1f", card="#111931", card2="#151f3d", border="#26314f", border_soft="#1c2540",
            text="#eef2ff", sub="#a5b0d0", muted="#7683a8",
            a1="#818cf8", a2="#38bdf8", a3="#34d399", a4="#f472b6",
            grad1="#ffffff", grad2="#a5b4fc", grad3="#7dd3fc",
            dot="#2b3757", mesh=("0.24", "0.16", "0.11"),
            tint="0.13", pill_border="0.42", glow="0.15", track="#1a2340",
        ),
        "light": dict(
            bg="#ffffff", card="#f7f8ff", card2="#ffffff", border="#dbe0f4", border_soft="#e9ecf9",
            text="#10142e", sub="#414a6e", muted="#68718f",
            a1="#4f46e5", a2="#0284c7", a3="#047857", a4="#be185d",
            grad1="#10142e", grad2="#4f46e5", grad3="#0284c7",
            dot="#b3bcd9", mesh=("0.14", "0.11", "0.08"),
            tint="0.09", pill_border="0.33", glow="0.10", track="#e6e9f7",
        ),
    },
}

PROFILES = {
    "acct0": dict(
        theme="acct0",
        login="wdssfff00",
        display="Public Build Log",
        kicker="PUBLIC PROFILE",
        tagline_pre="Firmware, edge runtime & automation.",
        tagline_post="Tracks upstream closely; ships small, sharp tools.",
        status="PUBLIC-ONLY DATA",
        status_color="a3",
        domains=[("FIRMWARE", "a2"), ("EDGE / CF", "a4"), ("AUTOMATION", "a3")],
        featured_tag="SELF-BUILT",
        radar_title="TECH RADAR",
        stack_title="UPSTREAM STACK",
        snap_title="PUBLIC SNAPSHOT",
        recent_title="RECENT PUBLIC PUSHES",
        alt="Firmware, edge runtime and automation tracking",
    ),
    "acct1": dict(
        theme="acct1",
        login="wdss133",
        display="Build & Integrate",
        kicker="PUBLIC PROFILE",
        tagline_pre="Embedded networking & edge delivery.",
        tagline_post="Custom OpenWRT layers, Cloudflare Workers, reproducible CI.",
        status="PUBLIC-ONLY DATA",
        status_color="a3",
        domains=[("OPENWRT", "a2"), ("WORKERS", "a4"), ("SHELL / CI", "a3")],
        featured_tag="SELF-BUILT",
        radar_title="TECH RADAR",
        stack_title="RELATED STACK",
        snap_title="PUBLIC SNAPSHOT",
        recent_title="RECENT PUBLIC PUSHES",
        alt="Embedded networking and edge delivery",
    ),
}

# login -> profile key, so one script serves every account
BY_LOGIN = {p["login"].lower(): k for k, p in PROFILES.items()}


# --------------------------------------------------------------------------
# Shared SVG scaffolding
# --------------------------------------------------------------------------
def defs(W, H, t, uid):
    return f'''<defs>
    <linearGradient id="bg{uid}" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="{t['card']}"/><stop offset="100%" stop-color="{t['card2']}"/>
    </linearGradient>
    <linearGradient id="edge{uid}" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="{t['a1']}"/><stop offset="50%" stop-color="{t['a2']}"/><stop offset="100%" stop-color="{t['a4']}"/>
    </linearGradient>
    <linearGradient id="title{uid}" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="{t['grad1']}"/><stop offset="56%" stop-color="{t['grad1']}"/><stop offset="100%" stop-color="{t['grad2']}"/>
    </linearGradient>
    <radialGradient id="g1{uid}" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="{t['a1']}" stop-opacity="{t['mesh'][0]}"/><stop offset="100%" stop-color="{t['a1']}" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="g2{uid}" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="{t['a2']}" stop-opacity="{t['mesh'][1]}"/><stop offset="100%" stop-color="{t['a2']}" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="g3{uid}" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="{t['a4']}" stop-opacity="{t['mesh'][2]}"/><stop offset="100%" stop-color="{t['a4']}" stop-opacity="0"/>
    </radialGradient>
    <pattern id="dots{uid}" width="17" height="17" patternUnits="userSpaceOnUse">
      <circle cx="1.4" cy="1.4" r="0.95" fill="{t['dot']}"/>
    </pattern>
    <linearGradient id="fade{uid}" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#000" stop-opacity="0.04"/>
      <stop offset="42%" stop-color="#fff" stop-opacity="0.20"/>
      <stop offset="100%" stop-color="#fff" stop-opacity="0.66"/>
    </linearGradient>
    <mask id="m{uid}"><rect width="{W}" height="{H}" fill="url(#fade{uid})"/></mask>
    <clipPath id="c{uid}"><rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="14"/></clipPath>
  </defs>'''


def card_open(W, H, t, uid, rx=14):
    return (
        f'<g clip-path="url(#c{uid})">'
        f'<rect width="{W}" height="{H}" fill="url(#bg{uid})"/>'
        f'<ellipse cx="{W*0.12:.0f}" cy="0" rx="{W*0.42:.0f}" ry="{H*0.9:.0f}" fill="url(#g1{uid})"/>'
        f'<ellipse cx="{W*0.88:.0f}" cy="{H:.0f}" rx="{W*0.38:.0f}" ry="{H*0.85:.0f}" fill="url(#g2{uid})"/>'
        f'<ellipse cx="{W*0.55:.0f}" cy="0" rx="{W*0.30:.0f}" ry="{H*0.7:.0f}" fill="url(#g3{uid})"/>'
        f'<rect width="{W}" height="{H}" fill="url(#dots{uid})" mask="url(#m{uid})"/>'
        '</g>'
    )


def card_border(W, H, t, uid, rx=14):
    return (
        f'<rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="{rx}" fill="none" '
        f'stroke="url(#edge{uid})" stroke-opacity="0.42" stroke-width="1"/>'
        f'<rect x="0" y="0" width="{W}" height="2.5" fill="url(#edge{uid})" opacity="0.85"/>'
    )


# --------------------------------------------------------------------------
# Cards
# --------------------------------------------------------------------------
def render_hero(s, p, t, uid="h"):
    W, H = 860, 210
    pill_svg, pw = pill(0, 0, p["status"], t[p["status_color"]], t, size=10, h=22)
    px = W - 34 - pw
    emblem_cx, emblem_cy = W - 132, 104

    domains, _ = pill_row(
        34, 172, [(lbl, t[c]) for lbl, c in p["domains"]], t, gap=8, size=10, h=24
    )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="{escape(s['login'])} public profile">
  {defs(W, H, t, uid)}
  {card_open(W, H, t, uid)}
  <g transform="translate({px:.1f},22)">{pill_svg}</g>
  {card_border(W, H, t, uid)}

  <text x="34" y="46" fill="{t['a1']}" font-family="{MONO}" font-size="10.5" font-weight="700" letter-spacing="2.4">{escape(s['login'].upper())}  /  {p['kicker']}</text>

  <text x="34" y="104" fill="url(#title{uid})" font-family="{SANS}" font-size="41" font-weight="800" letter-spacing="-0.9">{escape(fit(p['display'], 500, 41))}</text>

  <text x="34" y="138" fill="{t['text']}" font-family="{SANS}" font-size="14.5" font-weight="600">{escape(fit(p['tagline_pre'], 520, 14.5))}</text>
  <text x="34" y="159" fill="{t['sub']}" font-family="{SANS}" font-size="13">{escape(fit(p['tagline_post'], 540, 13))}</text>

  {domains}

  <g transform="translate({emblem_cx},{emblem_cy})" fill="none">
    <circle r="54" stroke="{t['a1']}" stroke-opacity="0.28" stroke-width="1" stroke-dasharray="2.5 6.5"/>
    <circle r="37" stroke="{t['a2']}" stroke-opacity="0.24" stroke-width="1"/>
    <circle r="5" fill="{t['a1']}" fill-opacity="0.9"/>
    <circle r="5" fill="{t['a1']}" fill-opacity="0.28" stroke="{t['a1']}" stroke-opacity="0.5" stroke-width="1">
      <animate attributeName="r" values="5;17;5" dur="3.4s" repeatCount="indefinite"/>
      <animate attributeName="fill-opacity" values="0.30;0;0.30" dur="3.4s" repeatCount="indefinite"/>
    </circle>
    <g stroke="{t['a4']}" stroke-opacity="0.5" stroke-width="1.2">
      <line x1="0" y1="-54" x2="0" y2="-47"/><line x1="0" y1="47" x2="0" y2="54"/>
      <line x1="-54" y1="0" x2="-47" y2="0"/><line x1="47" y1="0" x2="54" y2="0"/>
    </g>
    <circle cx="38" cy="-38" r="2.8" fill="{t['a2']}"/>
    <circle cx="-39" cy="37" r="2" fill="{t['a4']}"/>
    <circle cx="-38" cy="-39" r="1.6" fill="{t['a4']}" fill-opacity="0.7"/>
  </g>
</svg>'''


def card_frame(W, H, t, uid, accent, rx=13, glow_side="right"):
    """Shared card chrome: soft corner glow, gradient hairline, accent top rule."""
    gx = W * 0.84 if glow_side == "right" else W * 0.16
    return f'''<defs>
    <clipPath id="c{uid}"><rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="{rx}"/></clipPath>
    <linearGradient id="f{uid}" x1="0" y1="0" x2="0.65" y2="1">
      <stop offset="0%" stop-color="{t['card2']}"/><stop offset="100%" stop-color="{t['card']}"/>
    </linearGradient>
    <linearGradient id="e{uid}" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="{accent}" stop-opacity="0.30"/>
      <stop offset="48%" stop-color="{t['border']}" stop-opacity="0.95"/>
      <stop offset="100%" stop-color="{accent}" stop-opacity="0.42"/>
    </linearGradient>
    <radialGradient id="gl{uid}" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="{accent}" stop-opacity="{t['glow']}"/>
      <stop offset="100%" stop-color="{accent}" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <g clip-path="url(#c{uid})">
    <rect width="{W}" height="{H}" fill="url(#f{uid})"/>
    <ellipse cx="{gx:.0f}" cy="0" rx="{W*0.46:.0f}" ry="{H*0.62:.0f}" fill="url(#gl{uid})"/>
  </g>
  <rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="{rx}" fill="none" stroke="url(#e{uid})" stroke-width="1"/>
  <rect x="0" y="0" width="{W}" height="2" fill="{accent}" opacity="0.6"/>'''


def render_bento(s, p, t, uid="b"):
    W = 860
    cw, gap = 424, 12
    col2 = cw + gap
    top_h, bot_h = 248, 210
    A = render_featured(s, p, t, cw, top_h, "fa")
    B = render_radar_card(s, p, t, cw, top_h, "rb")
    C = render_stack(s, p, t, cw, bot_h, "sc")
    D = render_snapshot(s, p, t, cw, bot_h, "sd")
    H = top_h + gap + bot_h
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="Featured project, tech radar, stack and public snapshot">
  {defs(W, H, t, uid)}
  <g transform="translate(0,0)">{A}</g>
  <g transform="translate({col2},0)">{B}</g>
  <g transform="translate(0,{top_h+gap})">{C}</g>
  <g transform="translate({col2},{top_h+gap})">{D}</g>
</svg>'''


def wrap(s, max_w, size, max_lines=2, mono=False):
    """Greedy wrap into at most max_lines, ellipsis on the last line."""
    if not s:
        return []
    lines, cur = [], ""
    for word in s.replace("\n", " ").split(" "):
        trial = f"{cur} {word}".strip()
        if text_w(trial, size, mono) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
            if len(lines) == max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if len(lines) == max_lines:
        lines[-1] = fit(lines[-1], max_w, size, mono)
        # if content was dropped, ellipsize the tail
        consumed = sum(len(l) for l in lines)
        if consumed < len(s.replace("\n", " ")):
            lines[-1] = fit(lines[-1].rstrip("\u2026") + "\u2026", max_w, size, mono)
    return lines


def render_featured(s, p, t, W, H, uid):
    repo = s["owned_sorted"][0] if s["owned_sorted"] else None
    body = ""
    if repo:
        name = fit(repo["name"], W - 130, 24, mono=False)
        raw_desc = repo.get("description") or "Self-built tooling, maintained alongside daily work."
        lines = wrap(raw_desc, W - 48, 12.5, 2)
        desc_svg = "".join(
            f'<text x="24" y="{129 + i*19}" fill="{t["sub"]}" font-family="{SANS}" font-size="12.5">{escape(l)}</text>'
            for i, l in enumerate(lines)
        )
        lang = repo.get("language") or "n/a"
        lcolor = t["a2"] if lang != "n/a" else t["muted"]
        tag_svg, tag_w = pill(0, 0, p["featured_tag"], t["a3"], t, size=9.5, h=21)
        size_kb = repo.get("size", 0)
        size_txt = f"{size_kb/1024:.1f} MB" if size_kb >= 1024 else f"{size_kb} KB"
        body = f'''
  <text x="24" y="30" fill="{t['muted']}" font-family="{MONO}" font-size="9.5" font-weight="700" letter-spacing="1.9">FEATURED  /  PUBLIC REPO</text>
  <g transform="translate({W-24-tag_w:.1f},18)">{tag_svg}</g>
  <text x="24" y="69" fill="{t['text']}" font-family="{SANS}" font-size="24" font-weight="750" letter-spacing="-0.4">{escape(name)}</text>
  <g transform="translate(24,83)">{pill(0,0,lang,lcolor,t,size=9.5,h=20)[0]}</g>
  {desc_svg}

  <g transform="translate(24,{H-92})" font-family="{MONO}" font-size="9">
    <text x="0" y="0" fill="{t['muted']}" letter-spacing="0.8">CREATED</text>
    <text x="62" y="0" fill="{t['sub']}">{repo['created_at'][:10]}</text>
    <text x="176" y="0" fill="{t['muted']}" letter-spacing="0.8">SIZE</text>
    <text x="216" y="0" fill="{t['sub']}">{size_txt}</text>
    <text x="300" y="0" fill="{t['muted']}" letter-spacing="0.8">BRANCH</text>
    <text x="{W-48}" y="0" fill="{t['sub']}" text-anchor="end">{escape(fit(repo.get('default_branch','main'), 70, 9, True))}</text>
  </g>

  <line x1="24" y1="{H-62}" x2="{W-24}" y2="{H-62}" stroke="{t['border_soft']}" stroke-width="1"/>
  <g transform="translate(24,{H-34})">
    <circle cx="3" cy="0" r="3" fill="{t['a2']}"/>
    <text x="14" y="4" fill="{t['text']}" font-family="{MONO}" font-size="14" font-weight="700">{repo['stargazers_count']}</text>
    <text x="{14 + len(str(repo['stargazers_count']))*9 + 6}" y="4" fill="{t['muted']}" font-family="{SANS}" font-size="11.5">stars</text>
    <circle cx="110" cy="0" r="3" fill="{t['a4']}"/>
    <text x="121" y="4" fill="{t['text']}" font-family="{MONO}" font-size="14" font-weight="700">{repo['forks_count']}</text>
    <text x="{121 + len(str(repo['forks_count']))*9 + 6}" y="4" fill="{t['muted']}" font-family="{SANS}" font-size="11.5">forks</text>
    <text x="{W-48}" y="4" text-anchor="end" fill="{t['muted']}" font-family="{MONO}" font-size="10.5">{repo['pushed_at'][:10]}</text>
  </g>'''
    else:
        body = f'<text x="24" y="69" fill="{t["sub"]}" font-family="{SANS}" font-size="13">No self-built public repo yet.</text>'
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img">
  {card_frame(W, H, t, uid, t['a1'])}
  {body}
</svg>'''


def render_radar_card(s, p, t, W, H, uid):
    rows = s["radar"][:6]
    top = max((r["count"] for r in rows), default=1)
    items = []
    y = 58
    for r in rows:
        bw = (W - 164 - 96) * (r["count"] / top) if top else 0
        bw = max(bw, 6)
        col = r["color"]
        items.append(
            f'<text x="24" y="{y+9}" fill="{t["sub"]}" font-family="{MONO}" font-size="9.5" font-weight="600" letter-spacing="0.7">{escape(fit(r["name"], 130, 9.5, True))}</text>'
            f'<rect x="164" y="{y}" width="{W-164-52}" height="7" rx="3.5" fill="{t["track"]}"/>'
            f'<rect x="164" y="{y}" width="{bw:.1f}" height="7" rx="3.5" fill="{col}" fill-opacity="0.85"/>'
            f'<text x="{W-24}" y="{y+9}" text-anchor="end" fill="{t["text"]}" font-family="{MONO}" font-size="11" font-weight="700">{r["count"]}</text>'
        )
        y += 29
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="Tech radar">
  {card_frame(W, H, t, uid, t['a4'])}
  <text x="24" y="30" fill="{t['muted']}" font-family="{MONO}" font-size="9.5" font-weight="700" letter-spacing="1.9">{escape(p['radar_title'])}</text>
  <text x="{W-24}" y="30" text-anchor="end" fill="{t['muted']}" font-family="{MONO}" font-size="9">PUBLIC REPOS</text>
  {"".join(items)}
</svg>'''


def render_stack(s, p, t, W, H, uid):
    lang_colors = {
        "JavaScript": t["a2"], "TypeScript": t["a4"], "Python": t["a1"],
        "Go": t["a4"], "Rust": t["a2"], "Shell": t["a3"], "C": t["a1"],
        "C++": t["a2"], "Java": t["a2"], "Kotlin": t["a1"], "Lua": t["a4"],
        "HTML": t["a2"], "CSS": t["a1"], "Dockerfile": t["a4"], "Makefile": t["a3"],
        "Vue": t["a3"], "PHP": t["a4"], "Batchfile": t["muted"], "PowerShell": t["a4"],
    }
    mix = s["lang_mix"]
    bar_x, bar_w, bar_y = 24, W - 48, 52

    # --- stacked share bar ---
    segs, cx = [], bar_x
    for i, (label, n, share) in enumerate(mix):
        col = t["muted"] if label == "OTHERS" else lang_colors.get(label, t["a1"])
        w = bar_w * share
        if i == len(mix) - 1:
            w = bar_x + bar_w - cx          # absorb rounding on the tail
        if w <= 0.5:
            continue
        r = 5 if i == 0 else 0
        segs.append(
            f'<rect x="{cx:.1f}" y="{bar_y}" width="{w:.1f}" height="11" fill="{col}" fill-opacity="0.85" rx="0"/>'
        )
        cx += w

    # --- legend rows (spacing adapts so a 3-language account doesn't leave a hole) ---
    rows = []
    shown = mix[:4]
    step = 25.0
    if len(shown) < 4:
        step = min(40.0, (H - 108) / max(len(shown), 1))
    for i, (label, n, share) in enumerate(shown):
        col = t["muted"] if label == "OTHERS" else lang_colors.get(label, t["a1"])
        y = 88 + i * step
        rows.append(
            f'<circle cx="27" cy="{y-4}" r="3.4" fill="{col}"/>'
            f'<text x="38" y="{y}" fill="{t["text"]}" font-family="{MONO}" font-size="11.5" font-weight="600">{escape(fit(label, 180, 11.5, True))}</text>'
            f'<text x="{W-58}" y="{y}" text-anchor="end" fill="{t["muted"]}" font-family="{MONO}" font-size="10.5">{n}</text>'
            f'<text x="{W-24}" y="{y}" text-anchor="end" fill="{col}" font-family="{MONO}" font-size="11" font-weight="700">{share*100:.0f}%</text>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="Related stack by language">
  {card_frame(W, H, t, uid, t['a3'])}
  <defs>
    <clipPath id="bar{uid}"><rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="11" rx="5.5"/></clipPath>
  </defs>
  <text x="24" y="30" fill="{t['muted']}" font-family="{MONO}" font-size="9.5" font-weight="700" letter-spacing="1.9">{escape(p['stack_title'])}</text>
  <text x="{W-24}" y="30" text-anchor="end" fill="{t['muted']}" font-family="{MONO}" font-size="9">BY LANGUAGE</text>
  <g clip-path="url(#bar{uid})">{"".join(segs)}</g>
  {"".join(rows)}
  <text x="24" y="{H-14}" fill="{t['muted']}" font-family="{MONO}" font-size="8.5">{s['lang_total']} PUBLIC REPOS WITH A DETECTED LANGUAGE</text>
</svg>'''


def render_snapshot(s, p, t, W, H, uid):
    stats = [
        ("PUBLIC REPOS", s["total_public"], t["a1"]),
        ("SELF-BUILT", len(s["owned"]), t["a3"]),
        ("FORKED", len(s["forked"]), t["a4"]),
    ]
    rows = []
    y = 58
    for label, val, col in stats:
        rows.append(
            f'<text x="24" y="{y}" fill="{t["sub"]}" font-family="{MONO}" font-size="9.5" font-weight="600" letter-spacing="0.8">{label}</text>'
            f'<text x="{W-24}" y="{y+1}" text-anchor="end" fill="{col}" font-family="{MONO}" font-size="15" font-weight="700">{val}</text>'
        )
        y += 28
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="Public snapshot">
  {card_frame(W, H, t, uid, t['a2'])}
  <text x="24" y="30" fill="{t['muted']}" font-family="{MONO}" font-size="9.5" font-weight="700" letter-spacing="1.9">{escape(p['snap_title'])}</text>
  <text x="{W-24}" y="30" text-anchor="end" fill="{t['muted']}" font-family="{MONO}" font-size="9">EXCL. PRIVATE</text>
  {"".join(rows)}
  <line x1="24" y1="{H-52}" x2="{W-24}" y2="{H-52}" stroke="{t['border_soft']}"/>
  <text x="24" y="{H-31}" fill="{t['muted']}" font-family="{MONO}" font-size="8.5" letter-spacing="0.7">LAST PUBLIC PUSH</text>
  <text x="{W-24}" y="{H-31}" text-anchor="end" fill="{t['text']}" font-family="{MONO}" font-size="10.5" font-weight="600">{s['latest_push']}</text>
  <text x="24" y="{H-14}" fill="{t['muted']}" font-family="{MONO}" font-size="8">PROFILE REPO EXCLUDED · PRIVATE NEVER COUNTED</text>
</svg>'''


def render_recent(s, p, t, uid="rc"):
    W, H = 860, 210
    rows = []
    y = 58
    for r in s["recent"][:6]:
        kind = "FORK" if r.get("fork") else "OWN"
        kcol = t["a4"] if r.get("fork") else t["a3"]
        lang = r.get("language") or "—"
        rows.append(
            f'<text x="24" y="{y}" fill="{t["text"]}" font-family="{MONO}" font-size="12" font-weight="600">{escape(fit(r["name"], 290, 12, True))}</text>'
            f'<rect x="336" y="{y-10}" width="34" height="15" rx="4" fill="{kcol}" fill-opacity="{t["tint"]}" stroke="{kcol}" stroke-opacity="{t["pill_border"]}"/>'
            f'<text x="353" y="{y+1}" text-anchor="middle" fill="{kcol}" font-family="{MONO}" font-size="8" font-weight="700">{kind}</text>'
            f'<text x="388" y="{y}" fill="{t["muted"]}" font-family="{MONO}" font-size="10">{escape(fit(lang, 110, 10, True))}</text>'
            f'<text x="{W-24}" y="{y}" text-anchor="end" fill="{t["muted"]}" font-family="{MONO}" font-size="10">{r["pushed_at"][:10]}</text>'
        )
        y += 25
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="Recent public pushes">
  {card_frame(W, H, t, uid, t['a4'])}
  <text x="24" y="30" fill="{t['muted']}" font-family="{MONO}" font-size="9.5" font-weight="700" letter-spacing="1.9">{escape(p['recent_title'])}</text>
  <text x="{W-24}" y="30" text-anchor="end" fill="{t['muted']}" font-family="{MONO}" font-size="9">PUBLIC ONLY</text>
  <line x1="24" y1="42" x2="{W-24}" y2="42" stroke="{t['border_soft']}"/>
  {"".join(rows)}
</svg>'''


def render_buttons(s, p, t, uid="bt"):
    """Small standalone nav buttons. Filenames use fixed slugs so the README
    keeps working even when the featured repo changes."""
    repo = s["owned_sorted"][0] if s["owned_sorted"] else None
    specs = []
    if repo:
        specs.append((repo["name"], t["a1"], "featured"))
    specs.append(("TECH RADAR", t["a2"], "repos"))
    out = {}
    for label, col, slug in specs:
        w = text_w(label, 11.5, True) + 54
        svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w:.0f}" height="34" viewBox="0 0 {w:.0f} 34" role="img" aria-label="{escape(label)}">
  <rect x="0.5" y="0.5" width="{w-1:.0f}" height="33" rx="9" fill="{t['card']}" stroke="{col}" stroke-opacity="{t['pill_border']}"/>
  <rect x="0.5" y="0.5" width="{w-1:.0f}" height="33" rx="9" fill="{col}" fill-opacity="{t['tint']}"/>
  <circle cx="16" cy="17" r="3" fill="{col}"/>
  <text x="28" y="21" fill="{t['text']}" font-family="{MONO}" font-size="11.5" font-weight="600">{escape(label)}</text>
  <path d="M{w-24:.0f} 13 l4.5 4 -4.5 4" fill="none" stroke="{t['muted']}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M{w-27:.0f} 17 l7 0" stroke="{t['muted']}" stroke-width="1.4" stroke-linecap="round"/>
</svg>'''
        out[f"btn-{slug}"] = svg
    return out


def render_readme(login, repo, alt, featured, manifest):
    """README that swaps SVG pairs on prefers-color-scheme."""
    base = f"https://raw.githubusercontent.com/{repo}/output"
    dark, light = manifest["themes"]["dark"], manifest["themes"]["light"]

    def pair(key, alt_text, extra=""):
        return (
            f'<picture>\n'
            f'  <source media="(prefers-color-scheme: dark)" srcset="{base}/{dark[key]}">\n'
            f'  <img src="{base}/{light[key]}" alt="{escape(alt_text)}"{extra}>\n'
            f'</picture>'
        )

    btn_links = []
    for i, name in enumerate(dark["buttons"]):
        if featured and i == 0:
            href = f"https://github.com/{login}/{featured}"
            label = featured
        else:
            href = f"https://github.com/{login}?tab=repositories"
            label = "All public repositories"
        btn_links.append(
            f'  <a href="{href}"><picture>'
            f'<source media="(prefers-color-scheme: dark)" srcset="{base}/{name}">'
            f'<img src="{base}/{light["buttons"][i]}" alt="{escape(label)}" height="32">'
            f'</picture></a>'
        )

    return f'''<div align="center">

{pair("hero", alt, ' width="100%"')}

<p>
{chr(10).join(btn_links)}
</p>

{pair("bento", "Featured project, tech radar, language mix and public snapshot", ' width="100%"')}

{pair("recent", "Most recently updated public repositories", ' width="100%"')}

</div>

<!--
  Everything above is rendered from PUBLIC repository data only.
  Regenerated by .github/workflows/profile.yml into the output branch.
  No contribution graph on purpose: GitHub folds private-repo activity
  into those counters, which would leak private activity volume.
-->
'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--profile", default="auto", choices=sorted(PROFILES) + ["auto"])
    ap.add_argument("--login", default=os.environ.get("PROFILE_LOGIN"))
    ap.add_argument("--repo", default=None, help="<login>/<repo> for README image URLs")
    ap.add_argument("--token", default=None)
    args = ap.parse_args()

    login = args.login
    if not login and args.repo:
        login = args.repo.split("/")[0]
    if not login:
        sys.exit("need --login, --repo, or PROFILE_LOGIN")

    key = args.profile
    if key == "auto":
        key = BY_LOGIN.get(login.lower())
        if not key:
            sys.exit(f"no profile configured for '{login}'; add it to PROFILES")
    if PROFILES[key]["login"].lower() != login.lower():
        sys.exit(f"--profile {key} belongs to {PROFILES[key]['login']}, not {login}")

    stats = collect(login, args.token)
    p = PROFILES[key]
    os.makedirs(args.out, exist_ok=True)

    written = []
    manifest = {"login": login, "themes": {}}
    for theme in ("dark", "light"):
        t = THEMES[p["theme"]][theme]
        btns = render_buttons(stats, p, t)
        files = {
            f"hero-{theme}.svg": render_hero(stats, p, t, "h"),
            f"bento-{theme}.svg": render_bento(stats, p, t, "b"),
            f"recent-{theme}.svg": render_recent(stats, p, t, "rc"),
        }
        files.update({f"{k}-{theme}.svg": v for k, v in btns.items()})
        for name, svg in files.items():
            with open(os.path.join(args.out, name), "w", encoding="utf-8") as f:
                f.write(svg)
            written.append(name)
        manifest["themes"][theme] = {
            "hero": f"hero-{theme}.svg",
            "bento": f"bento-{theme}.svg",
            "recent": f"recent-{theme}.svg",
            "buttons": [f"{k}-{theme}.svg" for k in btns],
        }

    with open(os.path.join(args.out, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    json.dump(
        {k: v for k, v in stats.items() if k not in ("owned", "owned_sorted", "forked", "recent")},
        open(os.path.join(args.out, "stats.json"), "w", encoding="utf-8"),
        indent=2, ensure_ascii=False,
    )

    if args.repo:
        featured = stats["owned_sorted"][0]["name"] if stats["owned_sorted"] else None
        with open(os.path.join(args.out, "README.md"), "w", encoding="utf-8") as f:
            f.write(render_readme(login, args.repo, p["alt"], featured, manifest))

    print(f"[{key}/{login}] wrote {len(written)} svg -> {args.out}")
    print(f"  public={stats['total_public']} own={len(stats['owned'])} fork={len(stats['forked'])}")
    print(f"  radar={[(r['name'], r['count']) for r in stats['radar']]}")


if __name__ == "__main__":
    main()
