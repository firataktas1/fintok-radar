import concurrent.futures
import html
import json
import math
import os
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import requests
import yt_dlp

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DOCS_DIR = BASE_DIR / "docs"
DATA_DIR.mkdir(exist_ok=True)
DOCS_DIR.mkdir(exist_ok=True)

CACHE_FILE = DATA_DIR / "cache.json"
DOCS_FEED_FILE = DOCS_DIR / "feed.json"
COMMENTS_CACHE_FILE = DATA_DIR / "comments_cache.json"
SAVED_FILE = DATA_DIR / "saved.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/xml, */*",
}

REDDIT_SOURCES = [
    {"sub": "MiddleClassFinance", "category": "budget", "label": "Bütçe & Borç"},
    {"sub": "personalfinance", "category": "budget", "label": "Bütçe & Borç"},
    {"sub": "Debt", "category": "budget", "label": "Bütçe & Borç"},
    {"sub": "LinkedInLunatics", "category": "gurus", "label": "Sahte Gurular", "require_finance": True},
    {"sub": "antiMLM", "category": "gurus", "label": "Sahte Gurular"},
    {"sub": "wallstreetbets", "category": "losses", "label": "Borsa Kayıpları"},
    {"sub": "EndTipping", "category": "traps", "label": "Şirket Tuzakları"},
    {"sub": "shrinkflation", "category": "traps", "label": "Şirket Tuzakları"},
    {"sub": "assholedesign", "category": "traps", "label": "Şirket Tuzakları", "require_finance": True},
]

FINANCE_KEYWORDS = [
    "debt", "doordash", "ubereats", "klarna", "affirm", "afterpay", "bnpl",
    "budget", "paycheck", "credit card", "credit score", "fico", "salary",
    "broke", "rent", "mortgage", "loan", "apr", "interest", "fee", "fees",
    "tip", "tipping", "subscription", "cancel", "scam", "guru", "course",
    "millionaire", "crypto", "options", "loss", "margin", "portfolio",
    "black friday", "discount", "price", "shrinkflation", "inflation",
    "bank", "overdraft", "car payment", "student loan", "invest", "401k",
    "tax", "taxes", "irs", "k", "$", "dollar", "money", "finance", "fintok",
    "spent", "spending", "income", "afford", "bill", "charge", "charged",
]

SPICY_ROAST_WORDS = [
    "doordash", "klarna", "broke", "paycheck to paycheck", "credit card",
    "scam", "guru", "fake", "debt", "delusional", "worst", "insane", "ridiculous",
    "tip", "fee", "cancel", "lost", "bankrupt", "car payment", "interest",
    "millionaire", "hack", "glitch", "exposed", "roast", "audit", "black friday",
]

# Raw roast targets on YouTube (actual gurus/bad hacks/flexes — NOT other YouTubers exposing them!)
EXCLUDE_COMMENTARY_WORDS = [
    "exposed", "debunked", "debunking", "roasted", "roasting", "reacts", "reaction",
    "scam alert", "documentary", "honest ads", "why gurus", "fake guru", "financial audit",
    "coffeezilla", "spencer cornelia", "caleb hammer",
]

YOUTUBE_QUERIES = [
    # Direct raw roast targets (actual gurus, crazy trading/credit-card claims, raw budgets)
    {"query": "how I made 100k a month at 20 dropshipping shorts", "category": "gurus", "label": "Sahte Gurular", "count": 5, "raw_only": True},
    {"query": "quit your 9 to 5 millionaire mindset passive income shorts", "category": "gurus", "label": "Sahte Gurular", "count": 5, "raw_only": True},
    {"query": "credit card hack free money loophole shorts", "category": "hacks", "label": "FinTok Hileleri", "count": 5, "raw_only": True},
    {"query": "make 1000 a day day trading strategy beginner shorts", "category": "hacks", "label": "FinTok Hileleri", "count": 5, "raw_only": True},
    {"query": "my monthly budget paycheck to paycheck living in USA shorts", "category": "budget", "label": "Bütçe & Borç", "count": 4, "raw_only": True},
    # Dedicated Inspiration & Clip-Mining Pool (compilations & competitor roasts to mine clips/ideas from)
    {"query": "Zac Rios OR Caleb Hammer awful credit card debt compilation", "category": "inspo", "label": "İlham & Klip", "count": 6, "raw_only": False},
    {"query": "fake finance guru exposed OR fintok worst advice compilation", "category": "inspo", "label": "İlham & Klip", "count": 6, "raw_only": False},
]

PROMO_SPAM_WORDS = [
    "on sale", "rice cooker", "tote", "travel deals", "drops to", "gift guide",
    "best deals", "promo code", "coupon", "shop now", "beauty", "skincare",
]

SOCIAL_RSS_QUERIES = [
    {"platform": "tiktok", "query": "TikTok viral budget OR debt OR Klarna OR DoorDash OR paycheck when:14d", "category": "budget", "label": "Bütçe & Borç"},
    {"platform": "tiktok", "query": "TikTok FinTok credit card hack OR passive income OR debt confession when:30d", "category": "hacks", "label": "FinTok Hileleri"},
    {"platform": "tiktok", "query": "TikTok tipping outrage OR shrinkflation OR hidden fee when:30d", "category": "traps", "label": "Şirket Tuzakları"},
    {"platform": "instagram", "query": "Instagram scam OR crypto guru OR finance influencer OR fraud when:30d", "category": "gurus", "label": "Sahte Gurular"},
    {"platform": "instagram", "query": "Instagram viral debt OR tipping OR budget OR paycheck when:30d", "category": "budget", "label": "Bütçe & Borç"},
]


def _clean_text(text: str, max_len: int = 320) -> str:
    if not text:
        return ""
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text


def _count_keyword_hits(text: str, words: list[str]) -> list[str]:
    low = text.lower()
    hits = []
    for w in words:
        if w == "$":
            if re.search(r"\$\d", text):
                hits.append("$amount")
        elif w == "k":
            if re.search(r"\b\d+k\b", low):
                hits.append("$K")
        else:
            if re.search(r"\b" + re.escape(w) + r"\b", low):
                hits.append(w)
    return hits


def _human_age(ts: float | None) -> str:
    if not ts:
        return "Güncel"
    diff = max(0, time.time() - ts)
    if diff < 3600:
        return f"{int(diff // 60)}dk"
    if diff < 86400:
        return f"{int(diff // 3600)}sa"
    return f"{int(diff // 86400)}g"


def _fmt_num(n: int) -> str:
    if n >= 1_000_000:
        return f"{n/1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n/1_000:.1f}K"
    return str(n)


def _build_directions(
    title: str,
    snippet: str,
    category: str,
    platform: str,
    comments_count: int,
    debate_ratio: float,
) -> list[dict[str, str]]:
    """Generate 3 concise, tailored Ryth-style video direction suggestions (without writing the script)."""
    text = f"{title} {snippet}"
    low = text.lower()
    amounts = re.findall(r"\$[\d,\.]+[kKmMbB]?|\b\d+[kK]\b", text)
    amt_ref = f" ({amounts[0]} rakamını ekrana büyütüp)" if amounts else ""

    # Special tailored directions for Competitor / Compilation Inspiration items
    if category == "inspo":
        return [
            {
                "badge": "Kaynak 1 · Tek Klip Cımbızla",
                "title": "İçinden En Absürt 1 Hikayeyi Çıkar",
                "desc": "Bu videonun tamamını değil, içindeki en uç tek bir TikTok/borç klibini (ör. 10 saniyelik itirafı) bulup sadece onun üzerine kendi 30 saniyelik videonu kur.",
            },
            {
                "badge": "Kaynak 2 · Yorum Madenciliği",
                "title": "Yorumlardaki Tartışmadan Yeni Konu Çıkar",
                "desc": "Aşağıdaki en çok beğeni alan yorumlara bak—izleyicinin en çok sinirlendiği ortak nokta bir sonraki videonun ana başlığıdır.",
            },
            {
                "badge": "Kaynak 3 · Daha Sert & Kısa Anlat",
                "title": "20 Dakikalık Konuyu 25 Saniyeye Sıkıştır",
                "desc": "Rakip kanal bunu uzun uzun anlatmış; sen en vurucu tek detayı alıp Ryth temposuyla 25 saniyede vurup çık.",
            },
        ]

    # Direction 1: Primary Ryth Roast / Hook Angle tailored to exact subject
    if any(w in low for w in ["doordash", "ubereats", "klarna", "affirm", "afterpay", "bnpl", "credit card", "debt", "minimum"]):
        d1 = {
            "badge": "Yön 1 · Sert Roast",
            "title": "Harcama Deliliğini Göm (Ryth Tarzı)",
            "desc": f"İlk 2 saniyede borç/harcama saçmalığına{amt_ref} karikatür avatarın şok tepkisiyle gir; insanların 'neden param yok' derken yaptığı absürtlüğü iğnele.",
        }
    elif any(w in low for w in ["guru", "scam", "fake", "crypto", "polymarket", "course", "millionaire", "influencer"]):
        d1 = {
            "badge": "Yön 1 · İfşa & Alay",
            "title": "Sahte Guruyu / Tuzağı 20 Saniyede Sök",
            "desc": f"Vaat edilen kolay parayla gerçek sonuç arasındaki uçurumu{amt_ref} alaycı bir tonla karşılaştır; izleyiciye 'buna nasıl inanıyorsunuz' refleksi verdir.",
        }
    elif any(w in low for w in ["house", "mortgage", "rent", "tax", "taxes", "property", "salary", "paycheck", "income"]):
        d1 = {
            "badge": "Yön 1 · Acı Matematik",
            "title": "Rakamlarla Gerçeklik Tokadı",
            "desc": f"Başlıktaki büyük geliri/peşinatı{amt_ref} hızlıca vergi ve gizli masraflarla böl; 'kağıt üzerinde zengin, cebinde parasız' ironisini öne çıkar.",
        }
    elif any(w in low for w in ["fee", "tip", "tipping", "shrinkflation", "black friday", "discount", "subscription", "cancel"]):
        d1 = {
            "badge": "Yön 1 · Tüketici Öfkesi",
            "title": "Şirketin Yüzsüzlüğünü Ekranda İşaretle",
            "desc": f"Görseli/fiyat hilesini{amt_ref} yakınlaştırarak 'bizi aptal yerine koyuyorlar' tonuyla kısa ve öfkeli bir tüketici savunması yap.",
        }
    else:
        d1 = {
            "badge": "Yön 1 · Direkt Tepki",
            "title": "En Absürt Detayla Hızlı Giriş",
            "desc": f"Uzun girizgâh yapmadan olayın en saçma rakamını{amt_ref} ilk 3 saniyede söyle ve karikatür avatarın abartılı tepkisiyle tempoyu yükselt.",
        }

    # Direction 2: Two-sided Debate / Comment War Angle
    if debate_ratio >= 50 or comments_count >= 60:
        d2 = {
            "badge": "Yön 2 · Yorum Kavgası",
            "title": "İzleyiciyi İkiye Böl (Haklı mı, Haksız mı?)",
            "desc": "Bu gönderide insanlar zaten ikiye bölünmüş durumda. Önce olayı anlat, sonra 'Suçlu sistem/şirket mi yoksa bunu yapan kişi mi?' diyerek yorum savaşını ateşle.",
        }
    else:
        d2 = {
            "badge": "Yön 2 · Empati vs. Sert Gerçek",
            "title": "Önce Hak Ver, Sonra Ters Köşe Yap",
            "desc": "İlk 10 saniyede olaya hak veriyormuş gibi girip ardından acı finans gerçeğiyle ters köşe yap; savunanlarla eleştirenler yorumda kapışır.",
        }

    # Direction 3: Practical Takeaway / Sponsor-Friendly Finance Angle
    if category in ("gurus", "hacks", "traps"):
        d3 = {
            "badge": "Yön 3 · Finans Dersi (Yüksek Sponsor)",
            "title": "Tuzağı Göster + 5 Saniyelik Korunma Kuralı",
            "desc": "Son 5 saniyede bu tuzağa düşmemek için tek net para kuralı ver. Videoyu eğlenceden çıkarıp bütçe/fintech sponsorlarının sevdiği akıllı finans çizgisine taşır.",
        }
    else:
        d3 = {
            "badge": "Yön 3 · Yorumlardan Punchline Çek",
            "title": "En Komik Üst Yorumu Final Şakası Yap",
            "desc": "Aşağıdaki en çok beğeni alan yorumu ekrana koyup kendi sesinle iğneleyici biçimde yorumla; zaten tuttuğu kanıtlanmış mizahı hazır kullanmış olursun.",
        }

    return [d1, d2, d3]


def _score_reddit_post(post: dict[str, Any], require_finance: bool = False) -> tuple[int, list[str], float]:
    title = post.get("title") or ""
    body = post.get("selftext") or ""
    combined = f"{title} {body[:500]}"
    score = max(int(post.get("score") or 0), 0)
    comments = max(int(post.get("num_comments") or 0), 0)
    created = float(post.get("created_utc") or time.time())
    age_hours = max(1.0, (time.time() - created) / 3600.0)

    fin_hits = _count_keyword_hits(combined, FINANCE_KEYWORDS)
    spicy_hits = _count_keyword_hits(combined, SPICY_ROAST_WORDS)

    if require_finance and len(set(fin_hits)) < 2:
        return 0, [], 0.0

    ratio = round(min(999.0, (comments / max(score, 1)) * 100.0), 1)
    comment_pts = min(38.0, math.log10(comments + 1) * 14.5)
    score_pts = min(18.0, math.log10(score + 1) * 5.2)
    ratio_pts = min(22.0, (comments / max(score, 1)) * 18.0) if comments >= 20 else 0.0
    keyword_pts = min(14.0, len(set(fin_hits)) * 2.5 + len(set(spicy_hits)) * 3.0)
    recency_pts = 8.0 if age_hours <= 48 else (5.0 if age_hours <= 168 else 2.0)
    len_penalty = 4.0 if len(body) > 2600 else 0.0

    total = int(max(1, min(99, round(comment_pts + score_pts + ratio_pts + keyword_pts + recency_pts - len_penalty))))

    reasons = []
    if comments >= 25 and ratio >= 45:
        reasons.append(f"%{int(ratio)} Tartışma")
    if comments >= 80:
        reasons.append(f"{comments} Yorum")
    if spicy_hits:
        reasons.append(list(dict.fromkeys(spicy_hits))[0].title())
    elif fin_hits:
        reasons.append(list(dict.fromkeys(fin_hits))[0].title())
    if age_hours <= 48:
        reasons.append("Taze")

    return total, reasons[:3], ratio


def _fetch_single_subreddit(cfg: dict[str, Any], days: int = 7) -> list[dict[str, Any]]:
    sub = cfg["sub"]
    after_ts = int(time.time()) - days * 86400
    posts_raw: list[dict[str, Any]] = []

    urls = [
        f"https://arctic-shift.photon-reddit.com/api/posts/search?subreddit={sub}&after={after_ts}&limit=45&sort=desc",
        f"https://api.pullpush.io/reddit/search/submission/?subreddit={sub}&after={after_ts}&size=35",
    ]
    for url in urls:
        try:
            r = requests.get(url, headers={"User-Agent": "FinRoastRadar/2.0", "Accept": "application/json"}, timeout=12)
            if r.status_code == 200:
                data = r.json().get("data") or []
                if data:
                    posts_raw = data
                    break
        except Exception:
            continue

    items = []
    for p in posts_raw:
        title = (p.get("title") or "").strip()
        body = (p.get("selftext") or "").strip()
        author = p.get("author") or ""
        if not title or author == "AutoModerator" or p.get("stickied"):
            continue
        if body in ("[removed]", "[deleted]") or "[removed" in body.lower():
            continue
        low_title = title.lower()
        if any(skip in low_title for skip in [
            "megathread", "weekly thread", "moronic monday", "mod post",
            "subreddit rules", "daily discussion", "what are your moves tomorrow",
        ]):
            continue

        comments = int(p.get("num_comments") or 0)
        score = int(p.get("score") or 0)
        if comments < 8 and score < 25:
            continue

        roast_score, reasons, ratio = _score_reddit_post(p, require_finance=cfg.get("require_finance", False))
        if roast_score < 28:
            continue

        pid = p.get("id") or ""
        permalink = p.get("permalink") or f"/r/{sub}/comments/{pid}/"
        full_url = permalink if permalink.startswith("http") else f"https://www.reddit.com{permalink}"

        thumb = ""
        url_field = p.get("url") or ""
        if any(url_field.lower().endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp")):
            thumb = url_field
        elif isinstance(p.get("preview"), dict):
            try:
                src = p["preview"]["images"][0]["source"]["url"]
                if src:
                    thumb = html.unescape(src)
            except Exception:
                pass

        created_ts = float(p.get("created_utc") or time.time())
        items.append({
            "id": f"reddit_{pid}",
            "raw_id": pid,
            "platform": "reddit",
            "source": f"r/{sub}",
            "category": cfg["category"],
            "category_label": cfg["label"],
            "title": _clean_text(title, 200),
            "snippet": _clean_text(body, 280) if body else "",
            "full_text": _clean_text(body, 1400) if body else "",
            "url": full_url,
            "thumbnail": thumb,
            "likes": score,
            "comments_count": comments,
            "views": 0,
            "debate_ratio": ratio,
            "roast_score": roast_score,
            "reasons": reasons,
            "created_ts": created_ts,
            "age_label": _human_age(created_ts),
            "top_comments": [],
        })

    items.sort(key=lambda x: (x["roast_score"], x["comments_count"]), reverse=True)
    return items[:8]


def fetch_reddit_comments(raw_id: str, limit: int = 5) -> list[dict[str, Any]]:
    cache = _load_json(COMMENTS_CACHE_FILE, {})
    cache_key = f"reddit_{raw_id}"
    if cache_key in cache and (time.time() - cache[cache_key].get("ts", 0)) < 21600:
        return cache[cache_key].get("comments", [])

    comments_out: list[dict[str, Any]] = []
    urls = [
        f"https://arctic-shift.photon-reddit.com/api/comments/search?link_id=t3_{raw_id}&limit=60&sort=desc",
        f"https://api.pullpush.io/reddit/search/comment/?link_id={raw_id}&size=50",
    ]
    for url in urls:
        try:
            r = requests.get(url, headers={"User-Agent": "FinRoastRadar/2.0", "Accept": "application/json"}, timeout=12)
            if r.status_code == 200:
                raw = r.json().get("data") or []
                clean = []
                for c in raw:
                    author = c.get("author") or ""
                    body = (c.get("body") or "").strip()
                    if not body or author in ("AutoModerator", "[deleted]") or body in ("[deleted]", "[removed]"):
                        continue
                    is_top_level = str(c.get("parent_id") or "").startswith("t3_")
                    clean.append({
                        "author": f"u/{author}",
                        "body": _clean_text(body, 360),
                        "likes": int(c.get("score") or 0),
                        "is_top_level": is_top_level,
                    })
                clean.sort(key=lambda x: (x["likes"], 1 if x["is_top_level"] else 0), reverse=True)
                comments_out = clean[:limit]
                if comments_out:
                    break
        except Exception:
            continue

    if comments_out:
        cache[cache_key] = {"ts": time.time(), "comments": comments_out}
        _save_json(COMMENTS_CACHE_FILE, cache)
    return comments_out


def _fetch_single_youtube_query(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    q = cfg["query"]
    count = cfg.get("count", 5)
    opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
    }
    items = []
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            res = ydl.extract_info(f"ytsearch{count}:{q}", download=False)
            for e in (res or {}).get("entries") or []:
                vid = e.get("id")
                title = (e.get("title") or "").strip()
                if not vid or not title:
                    continue
                channel = e.get("channel") or e.get("uploader") or "YouTube"
                # Filter out videos from OTHER commentary/debunk channels so user gets RAW targets to roast!
                if cfg.get("raw_only"):
                    low_check = f"{title} {channel}".lower()
                    if any(bad in low_check for bad in EXCLUDE_COMMENTARY_WORDS):
                        continue
                views = int(e.get("view_count") or 0)
                duration = int(e.get("duration") or 0)
                url = f"https://www.youtube.com/watch?v={vid}"
                thumb = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"

                fin_hits = _count_keyword_hits(title, FINANCE_KEYWORDS)
                spicy_hits = _count_keyword_hits(title, SPICY_ROAST_WORDS)

                view_pts = min(46.0, math.log10(views + 1) * 7.6) if views > 0 else 20.0
                kw_pts = min(28.0, len(set(fin_hits)) * 4.5 + len(set(spicy_hits)) * 6.0)
                short_pts = 12.0 if (0 < duration <= 120) else 6.0
                roast_score = int(max(30, min(97, round(view_pts + kw_pts + short_pts))))

                reasons = []
                if views >= 100_000:
                    reasons.append(f"{_fmt_num(views)} İzlenme")
                if 0 < duration <= 90:
                    reasons.append("Shorts")
                if spicy_hits:
                    reasons.append(list(dict.fromkeys(spicy_hits))[0].title())

                items.append({
                    "id": f"youtube_{vid}",
                    "raw_id": vid,
                    "platform": "youtube",
                    "source": channel,
                    "category": cfg["category"],
                    "category_label": cfg["label"],
                    "title": _clean_text(title, 180),
                    "snippet": f"{channel}" + (f" · {duration}sn" if duration else ""),
                    "full_text": "",
                    "url": url,
                    "thumbnail": thumb,
                    "likes": 0,
                    "comments_count": 0,
                    "views": views,
                    "debate_ratio": 0.0,
                    "roast_score": roast_score,
                    "reasons": reasons[:3],
                    "created_ts": time.time() - 86400,
                    "age_label": "Trend",
                    "top_comments": [],
                })
    except Exception:
        pass
    return items


def fetch_youtube_comments(video_id: str, limit: int = 5) -> dict[str, Any]:
    cache = _load_json(COMMENTS_CACHE_FILE, {})
    cache_key = f"youtube_{video_id}"
    if cache_key in cache and (time.time() - cache[cache_key].get("ts", 0)) < 21600:
        return cache[cache_key]

    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "getcomments": True,
        "extractor_args": {
            "youtube": {
                "max_comments": [str(limit), str(limit), "0", "0"],
                "comment_sort": ["top"],
            }
        },
    }
    comments_out: list[dict[str, Any]] = []
    meta = {"likes": 0, "comments_count": 0, "views": 0}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
            if info:
                meta["likes"] = int(info.get("like_count") or 0)
                meta["comments_count"] = int(info.get("comment_count") or 0)
                meta["views"] = int(info.get("view_count") or 0)
                for c in (info.get("comments") or [])[:limit]:
                    txt = (c.get("text") or "").strip()
                    if not txt:
                        continue
                    comments_out.append({
                        "author": c.get("author") or "Viewer",
                        "body": _clean_text(txt, 360),
                        "likes": int(c.get("like_count") or 0),
                    })
    except Exception:
        pass

    result = {"ts": time.time(), "comments": comments_out, "meta": meta}
    if comments_out:
        cache[cache_key] = result
        _save_json(COMMENTS_CACHE_FILE, cache)
    return result


def _fetch_social_rss(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    platform = cfg["platform"]
    q_enc = urllib.parse.quote_plus(cfg["query"])
    url = f"https://news.google.com/rss/search?q={q_enc}&hl=en-US&gl=US&ceid=US:en"
    items = []
    try:
        r = requests.get(url, headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return []
        root = ET.fromstring(r.text)
        for idx, elem in enumerate(root.findall(".//item")[:7]):
            raw_title = _clean_text(elem.findtext("title") or "", 200)
            link = (elem.findtext("link") or "").strip()
            pub_date = (elem.findtext("pubDate") or "").strip()
            source_el = elem.find("source")
            publisher = source_el.text.strip() if (source_el is not None and source_el.text) else ("TikTok Viral" if platform == "tiktok" else "Instagram Viral")
            if not raw_title or not link:
                continue

            title = raw_title
            if f" - {publisher}" in title:
                title = title.replace(f" - {publisher}", "").strip()

            if any(spam in title.lower() for spam in PROMO_SPAM_WORDS):
                continue
            fin_hits = _count_keyword_hits(title, FINANCE_KEYWORDS)
            spicy_hits = _count_keyword_hits(title, SPICY_ROAST_WORDS)
            if not fin_hits and not spicy_hits:
                continue

            created_ts = time.time() - (idx + 1) * 3600 * 6
            try:
                if pub_date:
                    created_ts = parsedate_to_datetime(pub_date).timestamp()
            except Exception:
                pass

            roast_score = int(max(44, min(91, 54 + len(set(fin_hits)) * 5 + len(set(spicy_hits)) * 7 - idx * 2)))
            reasons = [publisher]
            if spicy_hits:
                reasons.append(list(dict.fromkeys(spicy_hits))[0].title())
            elif fin_hits:
                reasons.append(list(dict.fromkeys(fin_hits))[0].title())

            slug = re.sub(r"[^a-zA-Z0-9]", "", title)[:18]
            items.append({
                "id": f"{platform}_{slug}_{idx}",
                "raw_id": link,
                "platform": platform,
                "source": publisher,
                "category": cfg["category"],
                "category_label": cfg["label"],
                "title": title,
                "snippet": f"{'TikTok' if platform == 'tiktok' else 'Instagram'} üzerinde gündem olan finans hikayesi ({publisher}).",
                "full_text": "",
                "url": link,
                "thumbnail": "",
                "likes": 0,
                "comments_count": 0,
                "views": 0,
                "debate_ratio": 0.0,
                "roast_score": roast_score,
                "reasons": reasons[:3],
                "created_ts": created_ts,
                "age_label": _human_age(created_ts),
                "top_comments": [],
            })
    except Exception:
        pass
    return items


def run_full_scan(days: int = 7, preload_yt_comments: int = 8) -> dict[str, Any]:
    t0 = time.time()
    all_items: list[dict[str, Any]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        futs = []
        for cfg in REDDIT_SOURCES:
            futs.append(pool.submit(_fetch_single_subreddit, cfg, days))
        for cfg in YOUTUBE_QUERIES:
            futs.append(pool.submit(_fetch_single_youtube_query, cfg))
        for cfg in SOCIAL_RSS_QUERIES:
            futs.append(pool.submit(_fetch_social_rss, cfg))
        for f in concurrent.futures.as_completed(futs):
            try:
                all_items.extend(f.result())
            except Exception:
                pass

    seen_ids = set()
    seen_urls = set()
    deduped = []
    for it in all_items:
        if it["id"] in seen_ids or it["url"] in seen_urls:
            continue
        seen_ids.add(it["id"])
        seen_urls.add(it["url"])
        deduped.append(it)

    deduped.sort(key=lambda x: (x["roast_score"], x["comments_count"], x["views"]), reverse=True)

    # Strictly cap: max 5 best items per platform in Direct feed + max 5 in Inspiration pool
    direct_caps = {"reddit": 0, "youtube": 0, "tiktok": 0, "instagram": 0}
    inspo_count = 0
    curated: list[dict[str, Any]] = []
    for it in deduped:
        if it["category"] == "inspo":
            if inspo_count < 5:
                curated.append(it)
                inspo_count += 1
        else:
            p = it["platform"]
            if direct_caps.get(p, 0) < 5:
                curated.append(it)
                direct_caps[p] = direct_caps.get(p, 0) + 1
    deduped = curated

    for it in deduped:
        it["directions"] = _build_directions(
            it["title"],
            it["snippet"],
            it["category"],
            it["platform"],
            it["comments_count"],
            it["debate_ratio"],
        )

    # Preload top comments for ALL curated Reddit & YouTube items (since capped to 5 each, super fast!)
    top_reddit = [it for it in deduped if it["platform"] == "reddit"]
    top_yt = [it for it in deduped if it["platform"] == "youtube"]

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        rfuts = {pool.submit(fetch_reddit_comments, it["raw_id"], 5): it for it in top_reddit}
        yfuts = {pool.submit(fetch_youtube_comments, it["raw_id"], 5): it for it in top_yt}
        for f, it in rfuts.items():
            try:
                it["top_comments"] = f.result()
            except Exception:
                pass
        for f, it in yfuts.items():
            try:
                res = f.result()
                it["top_comments"] = res.get("comments", [])
                meta = res.get("meta") or {}
                if meta.get("likes"):
                    it["likes"] = meta["likes"]
                if meta.get("comments_count"):
                    it["comments_count"] = meta["comments_count"]
            except Exception:
                pass

    counts = {
        "total": len(deduped),
        "reddit": sum(1 for i in deduped if i["platform"] == "reddit"),
        "youtube": sum(1 for i in deduped if i["platform"] == "youtube"),
        "tiktok": sum(1 for i in deduped if i["platform"] == "tiktok"),
        "instagram": sum(1 for i in deduped if i["platform"] == "instagram"),
    }

    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "updated_ts": time.time(),
        "days": days,
        "scan_seconds": round(time.time() - t0, 1),
        "counts": counts,
        "items": deduped,
    }
    _save_json(CACHE_FILE, payload)
    _save_json(DOCS_FEED_FILE, payload)
    return payload


def run_custom_search(query: str, days: int = 30) -> list[dict[str, Any]]:
    query = query.strip()
    if not query:
        return []
    results: list[dict[str, Any]] = []
    after_ts = int(time.time()) - days * 86400

    def search_reddit():
        out = []
        q_enc = urllib.parse.quote_plus(query)
        url = f"https://arctic-shift.photon-reddit.com/api/posts/search?title={q_enc}&after={after_ts}&limit=25&sort=desc"
        try:
            r = requests.get(url, headers={"User-Agent": "FinRoastRadar/2.0"}, timeout=12)
            if r.status_code == 200:
                for p in (r.json().get("data") or []):
                    sub = p.get("subreddit") or "reddit"
                    comments = int(p.get("num_comments") or 0)
                    score = int(p.get("score") or 0)
                    if comments < 3 and score < 10:
                        continue
                    roast_score, reasons, ratio = _score_reddit_post(p, require_finance=False)
                    pid = p.get("id") or ""
                    permalink = p.get("permalink") or f"/r/{sub}/comments/{pid}/"
                    body = (p.get("selftext") or "").strip()
                    out.append({
                        "id": f"reddit_{pid}",
                        "raw_id": pid,
                        "platform": "reddit",
                        "source": f"r/{sub}",
                        "category": "custom",
                        "category_label": "Arama",
                        "title": _clean_text(p.get("title") or "", 200),
                        "snippet": _clean_text(body, 280),
                        "full_text": _clean_text(body, 1400),
                        "url": f"https://www.reddit.com{permalink}",
                        "thumbnail": "",
                        "likes": score,
                        "comments_count": comments,
                        "views": 0,
                        "debate_ratio": ratio,
                        "roast_score": roast_score,
                        "reasons": reasons or ["Arama"],
                        "created_ts": float(p.get("created_utc") or time.time()),
                        "age_label": _human_age(float(p.get("created_utc") or time.time())),
                        "top_comments": [],
                    })
        except Exception:
            pass
        return out

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        f_red = pool.submit(search_reddit)
        f_yt = pool.submit(_fetch_single_youtube_query, {"query": f"{query} finance shorts", "category": "custom", "label": "Arama", "count": 6})
        f_tt = pool.submit(_fetch_social_rss, {"platform": "tiktok", "query": f"TikTok {query} when:30d", "category": "custom", "label": "Arama"})
        f_ig = pool.submit(_fetch_social_rss, {"platform": "instagram", "query": f"Instagram {query} when:30d", "category": "custom", "label": "Arama"})
        for f in (f_red, f_yt, f_tt, f_ig):
            try:
                results.extend(f.result())
            except Exception:
                pass

    results.sort(key=lambda x: (x["roast_score"], x["comments_count"], x["views"]), reverse=True)
    for it in results:
        it["directions"] = _build_directions(
            it["title"], it["snippet"], it["category"], it["platform"], it["comments_count"], it["debate_ratio"]
        )
    return results


def _load_json(path: Path, default: Any) -> Any:
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def _save_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def get_cached_feed() -> dict[str, Any] | None:
    return _load_json(CACHE_FILE, None)


def get_saved_items() -> list[dict[str, Any]]:
    return _load_json(SAVED_FILE, [])


def save_item(item: dict[str, Any]) -> list[dict[str, Any]]:
    saved = get_saved_items()
    existing = next((s for s in saved if s["id"] == item["id"]), None)
    if existing:
        existing["user_note"] = item.get("user_note", existing.get("user_note", ""))
    else:
        item["saved_at"] = time.time()
        item.setdefault("user_note", "")
        saved.insert(0, item)
    _save_json(SAVED_FILE, saved)
    return saved


def delete_saved_item(item_id: str) -> list[dict[str, Any]]:
    saved = [s for s in get_saved_items() if s["id"] != item_id]
    _save_json(SAVED_FILE, saved)
    return saved


if __name__ == "__main__":
    res = run_full_scan(days=7, preload_yt_comments=8)
    print(f"Scan complete: {res['counts']} in {res['scan_seconds']}s -> saved to {DOCS_FEED_FILE}")
