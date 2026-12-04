"""Find the RIGHT photo for each beat: the actual person / company / product being talked about.

People, companies, products, places:
  1. The subject's own Wikipedia lead image (e.g. Jensen Huang's portrait, Nvidia's HQ).
  2. Wikimedia Commons photos whose file name contains the subject's name.
  3. Companies/products: their logo from Commons.
  With an Anthropic key, Claude also looks at every candidate and rejects ones that don't show
  the subject. Without a key, only name-matched files are kept.
Generic scenes ("courtroom", "data center"): Pexels (if PEXELS_API_KEY) then Openverse.

Licenses: only free ones (public domain, CC0, CC BY, CC BY-SA); never non-commercial or
no-derivatives, and never the news articles' own (publisher/Getty/AP) photos. Every CC BY / BY-SA
photo is credited in the video description.
"""
import base64
import hashlib
import io
import json
import os
import random
import re
import time
from pathlib import Path

import certifi
import httpx
from PIL import Image

UA = {"User-Agent": "AIDailyBriefBot/1.0 (automated daily news digest; python-httpx)"}
COMMONS = "https://commons.wikimedia.org/w/api.php"
WIKI = "https://en.wikipedia.org/w/api.php"
MIN_W = 700
AI_ART = ("ai generated", "ai-generated", "aiart", "ai art", "midjourney", "stable diffusion",
          "stablediffusion", "dall-e", "dalle", "generative art", "nightcafe", "ai image")


def _client():
    return httpx.Client(headers=UA, timeout=25, follow_redirects=True, verify=certifi.where())


def _license_ok(lic: str) -> bool:
    l = (lic or "").lower()
    if re.search(r"\bnc\b|\bnd\b|fair use|non-free", l):
        return False
    return "public domain" in l or l.startswith("pd") or l.startswith("cc0") or bool(re.match(r"cc[ -]by(-sa)?\b", l))


def _strip_html(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).strip()


def _get_json(c, url, params):
    for attempt in range(4):  # Wikimedia sometimes throttles; back off and retry
        r = c.get(url, params=params)
        try:
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError):
            time.sleep(2 * (attempt + 1))
    return {}


def _commons_info(c, params: dict) -> list[dict]:
    data = _get_json(c, COMMONS, {"action": "query", "format": "json", "prop": "imageinfo",
                               "iiprop": "url|extmetadata|size", "iiurlwidth": 1920,
                               "iiextmetadatafilter": "LicenseShortName|Artist", **params})
    out = []
    for p in (data.get("query", {}).get("pages", {}) or {}).values():
        if "imageinfo" not in p:
            continue
        ii = p["imageinfo"][0]
        meta = ii.get("extmetadata") or {}
        if not isinstance(meta, dict):  # Commons sometimes sends [] instead of {} for files without metadata
            continue
        lic = meta.get("LicenseShortName", {}).get("value", "")
        if not _license_ok(lic):
            continue
        credit = None
        if "by" in lic.lower():
            artist = _strip_html(meta.get("Artist", {}).get("value", "")) or "unknown"
            credit = f"\"{p['title'][5:]}\" by {artist} ({lic}) {ii.get('descriptionurl', '')}"
        out.append({"url": ii.get("thumburl") or ii["url"], "title": p["title"], "credit": credit,
                    "index": p.get("index", 0)})
    return sorted(out, key=lambda x: x["index"])


def _lead_image(c, subject: str) -> list[dict]:
    data = _get_json(c, WIKI, {"action": "query", "format": "json", "titles": subject, "redirects": 1,
                               "prop": "pageimages", "piprop": "name"})
    pages = data.get("query", {}).get("pages", {})
    names = [p.get("pageimage") for p in pages.values() if p.get("pageimage")]
    if not names or names[0].lower().endswith(".svg"):
        return []
    return _commons_info(c, {"titles": "File:" + names[0]})  # empty if the file is non-free / local


def _commons_search(c, query: str, filetype="bitmap", limit=12, newest=False) -> list[dict]:
    params = {"generator": "search", "gsrsearch": f"filetype:{filetype} {query}", "gsrnamespace": 6, "gsrlimit": limit}
    if newest:  # most recently uploaded first: current photos of people, offices, products
        params["gsrsort"] = "create_timestamp_desc"
    return _commons_info(c, params)


def _name_match(subject: str, title: str) -> bool:
    t = re.sub(r"[_\-()]", " ", title.lower())
    toks = [w for w in re.findall(r"[a-z0-9]+", subject.lower()) if len(w) > 1]
    return bool(toks) and all(w in t for w in toks)


def _pexels(c, query, n):
    key = os.environ.get("PEXELS_API_KEY")
    if not key:
        return []
    r = c.get("https://api.pexels.com/v1/search", headers={"Authorization": key},
              params={"query": query, "per_page": n * 3, "orientation": "landscape",
                      "page": random.randint(1, 3)})
    return [{"url": p["src"]["large2x"], "title": p.get("alt", ""), "credit": None}
            for p in r.json().get("photos", [])] if r.status_code == 200 else []


def _openverse(c, query, n):
    r = c.get("https://api.openverse.org/v1/images/", params={
        "q": query, "license": "cc0,pdm,by", "page_size": n * 4, "mature": "false",
        "page": random.randint(1, 3)})
    if r.status_code != 200:
        return []
    out = []
    for it in r.json().get("results", []):
        meta = (it.get("title") or "") + " " + " ".join(t.get("name", "") for t in it.get("tags") or [])
        if (it.get("width") or MIN_W) < 1000 or any(k in meta.lower() for k in AI_ART):
            continue
        credit = None
        if it.get("license") == "by":
            credit = (f"\"{it.get('title') or 'Photo'}\" by {it.get('creator') or 'unknown'} "
                      f"(CC BY {it.get('license_version', '')}) {it.get('foreign_landing_url', '')}")
        out.append({"url": it["url"], "title": it.get("title") or "", "credit": credit})
    return out


def _download(c, cand, dest: Path, logo=False):
    time.sleep(0.3)  # be polite to Wikimedia
    try:
        r = c.get(cand["url"])
        r.raise_for_status()
        img = Image.open(io.BytesIO(r.content))
        img.load()
    except Exception:
        return None
    if img.width < MIN_W and not logo:
        return None
    name = ("logo_" if logo else "") + hashlib.md5(cand["url"].encode()).hexdigest()[:12]
    if logo:
        p = dest / f"{name}.png"
        img.convert("RGBA").save(p)
    else:
        p = dest / f"{name}.jpg"
        img = img.convert("RGB")
        img.thumbnail((2600, 2600))
        img.save(p, quality=90)
    return p


def _claude_check(subject: str, kind: str, paths: list[Path]) -> set[int]:
    """Ask Claude which candidate images really show the subject. Returns kept indices."""
    import anthropic
    from pydantic import BaseModel

    class Verdict(BaseModel):
        matching_images: list[int]

    content = []
    for i, p in enumerate(paths):
        im = Image.open(p).convert("RGB")
        im.thumbnail((512, 512))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)
        content += [{"type": "text", "text": f"Image {i}:"},
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                 "data": base64.b64encode(buf.getvalue()).decode()}}]
    rule = {"person": f"the person {subject} is clearly visible as the main subject (not a crowd shot)",
            "company": f"it shows {subject}: its logo, products, offices, signage, or its well-known executives",
            "product": f"it shows {subject} itself (the product, its logo, or its interface)",
            "place": f"it shows {subject}"}.get(kind, f"it clearly depicts {subject}")
    content.append({"type": "text", "text": f"These are candidate pictures for a news video segment about {subject}. "
                                            f"Keep an image only if {rule}. Reject unrelated, misleading, "
                                            f"low-quality or text-heavy images (screenshots, documents, charts, artworks), "
                                            f"and photos of unrelated specific events such as protests, riots or disasters. Return the indices to keep."})
    try:
        resp = anthropic.Anthropic().beta.messages.parse(
            model="claude-opus-5-5", max_tokens=2000, messages=[{"role": "user", "content": content}],
            output_format=Verdict, output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        return set(resp.parsed_output.matching_images) if resp.parsed_output else set()
    except Exception as e:
        print(f"    ! image check failed for {subject}: {e}")
        return set()


def _looks_like_document(path) -> bool:
    """Screenshots, scanned documents and charts: mostly flat white/black with little colour."""
    import numpy as np
    a = np.asarray(Image.open(path).convert("RGB").resize((160, 90)), dtype=np.float32)
    lum = a.mean(axis=2)
    flat = ((lum > 225) | (lum < 25)).mean()
    rg, yb = a[..., 0] - a[..., 1], 0.5 * (a[..., 0] + a[..., 1]) - a[..., 2]
    colourful = np.sqrt(rg.std() ** 2 + yb.std() ** 2)
    return flat > 0.55 or (flat > 0.35 and colourful < 15)


BAD_TITLE = r"logo|screenshot|screen shot|diagram|chart|map|google art project|cultural institute|painting|certificate|document|letter|poster"


def _dhash(path) -> int:
    im = Image.open(path).convert("L").resize((9, 8))
    px = list(im.getdata())
    return sum(1 << i for i in range(64) if px[(i // 8) * 9 + i % 8] > px[(i // 8) * 9 + i % 8 + 1])


_cache: dict[tuple, list] = {}

# Photos shown in recent editions (url -> date), saved in the repo so every edition prefers
# pictures viewers haven't seen yet. A used photo is only shown again when nothing new exists.
USED_FILE = Path(__file__).resolve().parent / "scripts" / "photos_used.json"
FRESH_DAYS = 14


def _load_used() -> dict:
    try:
        used = json.loads(USED_FILE.read_text())
    except (OSError, ValueError):
        return {}
    from datetime import date, timedelta
    cutoff = (date.today() - timedelta(days=FRESH_DAYS)).isoformat()
    return {u: d for u, d in used.items() if d >= cutoff}


_used = _load_used()
_now_used: set[str] = set()


def _unused_first(cands: list[dict]) -> list[dict]:
    return sorted(cands, key=lambda f: f["url"] in _used)  # stable: keeps the order within each group


def save_used(day) -> None:
    """Record this edition's photos (call once the video is built)."""
    for u in _now_used:
        _used[u] = day.isoformat()
    USED_FILE.parent.mkdir(exist_ok=True)
    USED_FILE.write_text(json.dumps(dict(sorted(_used.items(), key=lambda x: x[1])), indent=0))


def find(subject: str, kind: str, dest: Path, want: int = 3) -> list[dict]:
    """Up to `want` photos [{path, credit}] that show `subject` (+ a logo for companies). Cached per subject."""
    key = (subject.lower(), kind)
    if key in _cache:
        return _cache[key]
    dest.mkdir(parents=True, exist_ok=True)
    can_check = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
    trusted, maybe, logos = [], [], []
    with _client() as c:
        try:
            if kind == "scene":
                maybe = _pexels(c, subject, 4) + _openverse(c, subject, 4)
            else:
                trusted = _lead_image(c, subject)
                # newest uploads first, then the most relevant; anything shown recently goes last
                found = _commons_search(c, subject, newest=True) + _commons_search(c, subject)
                seen_urls = {t["url"] for t in trusted}
                maybe = []
                for f in found:
                    if f["url"] not in seen_urls and not re.search(BAD_TITLE, f["title"].lower()):
                        seen_urls.add(f["url"])
                        maybe.append(f)
                if not can_check:
                    # Without Claude's visual check, only trust what we can verify from file names:
                    # people -> their name in the file name; companies -> name + a building/event word;
                    # products and places -> their own Wikipedia picture (+ logo) only.
                    if kind == "person":
                        maybe = [f for f in maybe if _name_match(subject, f["title"])]
                    elif kind == "company":
                        maybe = [f for f in maybe if _name_match(subject, f["title"]) and re.search(
                            r"headquarter|\bhq\b|office|campus|building|sign|store|booth|keynote|conference|summit|event|ceo|chip|gpu|server|data ?center", f["title"].lower())]
                    else:
                        maybe = []
                if kind in ("company", "product"):
                    logos = [f for f in _commons_search(c, f"{subject} logo", "drawing", 12)
                             if _name_match(subject, f["title"]) and "logo" in f["title"].lower()
                             and not re.search(r"\b(old|former|historic|19\d\d|200\d)\b", f["title"].lower())]
                    # newest logo first (file names often carry the year it was introduced)
                    logos.sort(key=lambda f: max(map(int, re.findall(r"20[1-3]\d", f["title"])), default=0), reverse=True)
                    logos = logos[:1]
        except Exception as e:  # a photo search problem must never stop the video
            print(f"    ! photo search failed for {subject}: {e}")

        # the Wikipedia portrait is the surest match, but don't open with it every time
        maybe = _unused_first(maybe)
        if trusted and all(t["url"] in _used for t in trusted):
            later, trusted = trusted, []
        else:
            later = []
        results, hashes = [], []

        def fresh(path):  # drop near-duplicates (same photo, different crop)
            h = _dhash(path)
            if any(bin(h ^ o).count("1") < 12 for o in hashes):
                return False
            hashes.append(h)
            return True

        for cand in trusted:
            p = _download(c, cand, dest)
            if p and fresh(p):
                results.append({"path": p, "credit": cand["credit"], "url": cand["url"]})
        dl = []
        for cand in maybe[:10]:
            if len(dl) >= want * 2:
                break
            p = _download(c, cand, dest)
            if p and (kind == "scene" or not _looks_like_document(p)) and fresh(p):
                dl.append((p, cand))
        if dl and can_check and kind != "scene":
            keep = _claude_check(subject, kind, [p for p, _ in dl])
            dl = [d for i, d in enumerate(dl) if i in keep]
        results += [{"path": p, "credit": cand["credit"], "url": cand["url"]} for p, cand in dl]
        for cand in later:  # recently shown portrait: only if nothing new was found
            if len(results) >= want:
                break
            p = _download(c, cand, dest)
            if p and fresh(p):
                results.append({"path": p, "credit": cand["credit"], "url": cand["url"]})
        results = results[:want]
        _now_used.update(r["url"] for r in results if r.get("url"))
        for cand in logos:
            p = _download(c, cand, dest, logo=True)
            if p:
                results.append({"path": p, "credit": cand["credit"]})
    _cache[key] = results
    return results
