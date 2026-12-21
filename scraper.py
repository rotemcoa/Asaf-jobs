#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
חיפוש משרות - אסף | מנוע גריפה מודולרי (v1.0)
=============================================
אחריות:
1. גריפת משרות ממקורות רשמיים (נציבות שירות המדינה, עיריות, חברות ממשלתיות/כלכליות).
2. אכיפת כלל QA קשיח: שמירת קישור ישיר (Deep Link) לתיאור המשרה או לקובץ PDF בלבד.
3. בידוד תקלות: כשל באתר אחד לא עוצר את שאר הסקרייפרים.
4. איחוד כפילויות לפי (כותרת + ארגון) תוך עדיפות למקור הראשוני.
5. קריאת קובץ data/profile_config.json (שנלמד מהאתר של אסף) לצורך סינון ותעדוף.
"""

import hashlib
import json
import os
import random
import re
import time
from datetime import datetime
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

# --- קבועים ותיקיות ---
DATA_DIR = "data"
JOBS_FILE = os.path.join(DATA_DIR, "jobs.json")
PROFILE_FILE = os.path.join(DATA_DIR, "profile_config.json")
LOG_FILE = os.path.join(DATA_DIR, "scrape_log.json")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "he-IL,he;q=0.9,en;q=0.5",
}

# מילות ברירת מחדל אם עדיין לא הועלה profile_config.json מהאתר
DEFAULT_POSITIVE = [
    "מדיניות", "אסטרטגיה", "מנהל אגף", "מנהלת אגף", "מנהל מחלקה", "מנהלת מחלקה",
    "סמנכ", "ראש תחום", "ממשל", "רגולציה", "פרויקטים", "תקציב", "פיתוח כלכלי",
    "תחבורה", "תכנון", "יועץ בכיר", "יועצת בכירה", "מנהל תחום", "מנכ"
]
DEFAULT_NEGATIVE = ["סטודנט", "משמרות", "מזכיר", "מאבטח", "נהג", "ניקיון", "סייעת", "גננת", "שומר"]
MANAGEMENT_HINTS = ["מנהל", "מנהלת", "ראש תחום", "ראש אגף", "סמנכ", "מנכ", "ניהול עובדים", "ניהול צוות"]
JERUSALEM_HINTS = ["ירושלים", "הרל\"י", "עדן", "צוות אב", "jerusalem"]
CENTER_HINTS = ["תל אביב", "מרכז", "רמת גן", "חולון", "פתח תקווה", "הרצליה", "ראשון לציון", "גבעתיים", "נת\"ע", "גוש דן"]


# ==============================================================================
# כלי עזר, QA ואבטחת איכות נתונים
# ==============================================================================
def polite_delay():
    """השהיה אקראית מנומסת למניעת חסימות ועומס על שרתי היעד."""
    time.sleep(random.uniform(1.5, 3.0))


def is_valid_deep_link(url: str) -> bool:
    """
    כלל QA קשיח: פוסל קישורי דף בית כללי ומאשר רק קישור ישיר
    לעמוד מכרז/משרה ספציפי או קובץ PDF.
    """
    if not url or not url.startswith(("http://", "https://")):
        return False
    parsed = urlparse(url)
    path = parsed.path.rstrip("/")
    if not path or path in ("/he", "/en", "/index.html", "/default.aspx"):
        return False
    # קבצי PDF או קישורים עם פרמטר מזהה או נתיב עמוק מתקבלים
    if path.lower().endswith(".pdf"):
        return True
    if parsed.query:
        return True
    segments = [s for s in path.split("/") if s]
    return len(segments) >= 2


def make_job_id(title: str, org: str) -> str:
    """מזהה דטרמיניסטי לאיחוד כפילויות."""
    norm = re.sub(r"\s+", " ", f"{title}_{org}").strip().lower()
    return "job_" + hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]


def detect_region(text: str, default_region: str = "ירושלים") -> str:
    low = text.lower()
    if any(k in low for k in JERUSALEM_HINTS):
        return "ירושלים"
    if any(k in low for k in CENTER_HINTS):
        return "מרכז"
    return default_region


def detect_seniority(title: str) -> str:
    if any(k in title for k in ["סמנכ", "מנכ", "אגף"]):
        return "בכיר"
    if any(k in title for k in ["מחלקה", "ראש תחום", "מנהל תחום", "מנהלת תחום", "צוות"]):
        return "ניהול ביניים"
    return "מקצועי בכיר"


def load_profile():
    """טוען העדפות שנלמדו מהאתר של אסף (אם קיים קובץ)."""
    if os.path.exists(PROFILE_FILE):
        try:
            with open(PROFILE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            pos = list(data.get("positive_keywords", {}).keys()) or DEFAULT_POSITIVE
            neg = list(data.get("negative_keywords", {}).keys()) or DEFAULT_NEGATIVE
            return pos, neg
        except Exception:
            pass
    return DEFAULT_POSITIVE, DEFAULT_NEGATIVE


def is_relevant_for_asaf(title: str, summary: str, pos_kw: list, neg_kw: list) -> bool:
    blob = f"{title} {summary}".lower()
    if any(nk.lower() in blob for nk in neg_kw):
        return False
    return any(pk.lower() in blob for pk in pos_kw)


def fetch_html(url: str) -> BeautifulSoup:
    polite_delay()
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    return BeautifulSoup(resp.text, "html.parser")


# ==============================================================================
# סקרייפר 1: נציבות שירות המדינה (מכרזים פומביים + מילוי מקום ב-Gov.il)
# ==============================================================================
def scrape_gov_il_tenders() -> list:
    """
    שולף פרסומי מכרזים פומביים ומילוי מקום מתוך API הפרסומים הציבורי של gov.il.
    """
    jobs = []
    api_url = "https://www.gov.il/he/api/DynamicCollector"
    queries = [
        {
            "category": "נציבות שירות המדינה (קבוע)",
            "payload": {
                "DynamicTemplateID": "45779964-174c-4c88-a38d-a281d7a42e52",
                "QueryFilters": {"skip": {"Query": "0"}},
                "From": 0,
                "ItemsPerPage": 30,
            },
        }
    ]

    for q in queries:
        try:
            polite_delay()
            r = requests.post(api_url, json=q["payload"], headers=HEADERS, timeout=20)
            if r.status_code != 200:
                continue
            items = r.json().get("Results", [])
            for item in items:
                data = item.get("Data", {})
                title = (data.get("title") or item.get("Title") or "").strip()
                org = (data.get("office") or "שירות המדינה").strip()
                url_path = item.get("UrlName") or data.get("url") or ""
                detail_url = (
                    url_path if url_path.startswith("http")
                    else urljoin("https://www.gov.il/he/departments/publications/Call_for_bids/", url_path)
                )
                if not title or not is_valid_deep_link(detail_url):
                    continue

                is_temp = "מילוי מקום" in title or "מילוי מקום" in str(data)
                category = "נציבות שירות המדינה (מילוי מקום)" if is_temp else q["category"]
                summary = (data.get("description") or "")[:220].strip()

                jobs.append({
                    "id": make_job_id(title, org),
                    "title": title,
                    "org": org,
                    "category": category,
                    "region": detect_region(f"{title} {org} {summary}", "ירושלים"),
                    "seniority": detect_seniority(title),
                    "hasManagement": any(h in title for h in MANAGEMENT_HINTS),
                    "summary": summary or "מכרז שירות המדינה — פרטים מלאים ותנאי סף בקישור הישיר.",
                    "deadline": str(data.get("last_date") or "ראו בקישור")[:10],
                    "publishedAt": datetime.now().strftime("%d/%m/%Y 06:00"),
                    "detailUrl": detail_url,
                })
        except Exception as e:
            print(f"[WARN] Gov.il API skip: {e}")

    return jobs


# ==============================================================================
# סקרייפר 2: סורק גנרי חכם לעמודי מכרזים וקבצי PDF (עיריות וחברות ממשלתיות)
# ==============================================================================
PUBLIC_HTML_SOURCES = [
    {
        "name": "עיריית ירושלים - מכרזי כוח אדם",
        "org": "עיריית ירושלים",
        "category": "עיריות ורשויות",
        "region": "ירושלים",
        "url": "https://www.jerusalem.muni.il/he/city/jobs/",
    },
    {
        "name": "עיריית תל אביב-יפו - דרושים ומכרזים",
        "org": "עיריית תל אביב-יפו",
        "category": "עיריות ורשויות",
        "region": "מרכז",
        "url": "https://www.tel-aviv.gov.il/About/Jobs/Pages/default.aspx",
    },
    {
        "name": "הרשות לפיתוח ירושלים (הרל\"י)",
        "org": "הרשות לפיתוח ירושלים (הרל\"י)",
        "category": "חברות ממשלתיות וכלכליות",
        "region": "ירושלים",
        "url": "https://www.jda.gov.il/tenders/",
    },
    {
        "name": "צוות אב לתחבורה ירושלים",
        "org": "צוות אב לתחבורה ירושלים",
        "category": "חברות ממשלתיות וכלכליות",
        "region": "ירושלים",
        "url": "https://jet.gov.il/careers/",
    },
    {
        "name": "נת\"ע - קריירה",
        "org": "נת\"ע - נתיבי תחבורה עירוניים",
        "category": "חברות ממשלתיות וכלכליות",
        "region": "מרכז",
        "url": "https://www.nta.co.il/career",
    },
]

LINK_JOB_HINTS = ["מנהל", "מנהלת", "רכז", "רכזת", "אגף", "מחלקה", "סמנכ", "יועץ", "מכרז", "דרוש", "משרה", ".pdf"]


def scrape_html_source(src: dict) -> list:
    """
    סורק דף מכרזים/דרושים ושולף אך ורק קישורים ישירים (עמוד משרה או PDF)
    שתואמים כותרת משרה.
    """
    soup = fetch_html(src["url"])
    found = []
    seen_urls = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        if len(text) < 8 or len(text) > 140:
            continue

        full_url = urljoin(src["url"], href)
        if full_url in seen_urls or full_url.rstrip("/") == src["url"].rstrip("/"):
            continue
        if not is_valid_deep_link(full_url):
            continue

        low = (text + " " + full_url).lower()
        if not any(h in low for h in LINK_JOB_HINTS):
            continue

        seen_urls.add(full_url)
        found.append({
            "id": make_job_id(text, src["org"]),
            "title": text,
            "org": src["org"],
            "category": src["category"],
            "region": detect_region(text, src["region"]),
            "seniority": detect_seniority(text),
            "hasManagement": any(h in text for h in MANAGEMENT_HINTS),
            "summary": "נשלף ישירות מעמוד הדרושים/מכרזים הרשמי. לחץ לפתיחת התיאור המלא.",
            "deadline": "ראו במסמך המשרה",
            "publishedAt": datetime.now().strftime("%d/%m/%Y 06:00"),
            "detailUrl": full_url,
        })

    return found


# ==============================================================================
# מנוע ראשי: הרצה מודולרית, סינון, איחוד כפילויות ושמירת JSON
# ==============================================================================
def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    pos_kw, neg_kw = load_profile()

    # טעינת משרות קיימות לשמירת היסטוריה ומניעת כפילויות
    existing_jobs = []
    if os.path.exists(JOBS_FILE):
        try:
            with open(JOBS_FILE, "r", encoding="utf-8") as f:
                existing_jobs = json.load(f)
        except Exception:
            existing_jobs = []

    existing_by_id = {j["id"]: j for j in existing_jobs if "id" in j}
    run_report = {
        "timestamp": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "sources_ok": 0,
        "sources_failed": [],
        "new_jobs_added": 0,
        "duplicates_skipped": 0,
    }

    candidates = []

    # 1. נציבות שירות המדינה
    try:
        csc_jobs = scrape_gov_il_tenders()
        candidates.extend(csc_jobs)
        run_report["sources_ok"] += 1
    except Exception as e:
        run_report["sources_failed"].append(f"נציבות שירות המדינה: {e}")

    # 2. עיריות וחברות ממשלתיות/כלכליות (כל מקור מבודד)
    for src in PUBLIC_HTML_SOURCES:
        try:
            src_jobs = scrape_html_source(src)
            candidates.extend(src_jobs)
            run_report["sources_ok"] += 1
        except Exception as e:
            run_report["sources_failed"].append(f"{src['name']}: {e}")

    # סינון לפי פרופיל אסף + איחוד כפילויות
    new_list = []
    for job in candidates:
        if not is_relevant_for_asaf(job["title"], job["summary"], pos_kw, neg_kw):
            continue
        if job["id"] in existing_by_id:
            run_report["duplicates_skipped"] += 1
            continue
        existing_by_id[job["id"]] = job
        new_list.append(job)
        run_report["new_jobs_added"] += 1

    # שמירת המשרות (חדשות בראש, עד 300 משרות אחרונות)
    merged = new_list + existing_jobs
    merged = merged[:300]

    with open(JOBS_FILE, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)

    # עדכון יומן גריפה
    logs = []
    if os.path.exists(LOG_FILE):
        try:
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                logs = json.load(f)
        except Exception:
            logs = []
    logs.insert(0, run_report)
    with open(LOG_FILE, "w", encoding="utf-8") as f:
        json.dump(logs[:30], f, ensure_ascii=False, indent=2)

    print(json.dumps(run_report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
