import xml.etree.ElementTree as ET
import requests
import feedparser
import trafilatura
from collections import defaultdict
from bs4 import BeautifulSoup
from readability import Document
from transformers import pipeline
from curl_cffi import requests as cffi_requests
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse
import os
import json
from zoneinfo import ZoneInfo
from pyairtable import Api

LINKS = [
    "https://www.pewresearch.org/feed/",
    "https://www.weforum.org/sitemap/articles/",
    "https://www.ces.tech/sitemap.xml",
    "https://slate.com/feeds/all.rss",
    "https://www.euronews.com/rss?format=mrss&level=theme&name=news",
    "https://www.icij.org/feed/",
    "https://theintercept.com/feed/",
    "https://www.realclearpolitics.com/index.xml",
    "https://www.realclearinvestigations.com/index.xml",
    "https://feeds.feedburner.com/motherjones/feed",
    "https://chaski.huffpost.com/us/auto/vertical/entertainment",
    "https://chaski.huffpost.com/us/auto/vertical/business",
    "https://chaski.huffpost.com/us/auto/vertical/travel",
    "https://chaski.huffpost.com/us/auto/vertical/women",
    "https://chaski.huffpost.com/us/auto/vertical/healthy-living",
    "https://chaski.huffpost.com/us/auto/vertical/money",
    "https://chaski.huffpost.com/us/auto/vertical/technology",
    "https://chaski.huffpost.com/us/auto/vertical/celebrity",
]

SOURCES = { # source domains and source names associated with each host link (when we use 'read full article' logic this may break down)
    "https://www.pewresearch.org/feed/":{
        'domain':'pewresearch.org',
        'name':'Pew Research Center'
    },
    "https://www.weforum.org/sitemap/articles/":{
        'domain':'weforum.org',
        'name':'World Economic Forum'
    },
    "https://www.ces.tech/sitemap.xml":{
        'domain':'ces.tech',
        'name':'Consumer Electrinics Show'
    },
    "https://slate.com/feeds/all.rss":{
        'domain':'slate.com',
        'name':'Slate'
    },
    "https://www.euronews.com/rss?format=mrss&level=theme&name=news":{
        'domain':'euronews.com',
        'name':'Euro News'
    },
    "https://www.icij.org/feed/":{
        'domain':'icij.org',
        'name':'International Consortium of Investigative Journalists'
    },
    "https://theintercept.com/feed/":{
        'domain':'theintercept.com',
        'name':'The Intercept'
    },
    "https://www.realclearpolitics.com/index.xml":{
        'domain':'realclearpolitics.com',
        'name':'RealClear Politics'
    },
    "https://www.realclearinvestigations.com/index.xml":{
        'domain':'realclearinvestigations.com',
        'name':'RealClear Investigations'
    },
    "https://feeds.feedburner.com/motherjones/feed":{
        'domain':'motherjones.com',
        'name':'Mother Jones'
    },
    "https://chaski.huffpost.com/us/auto/vertical/entertainment":{
        'domain':'huffpost.com',
        'name':'Huffington Post'
    },
    "https://chaski.huffpost.com/us/auto/vertical/business":{
        'domain':'huffpost.com',
        'name':'Huffington Post'
    },
    "https://chaski.huffpost.com/us/auto/vertical/travel":{
        'domain':'huffpost.com',
        'name':'Huffington Post'
    },
    "https://chaski.huffpost.com/us/auto/vertical/women":{
        'domain':'huffpost.com',
        'name':'Huffington Post'
    },
    "https://chaski.huffpost.com/us/auto/vertical/healthy-living":{
        'domain':'huffpost.com',
        'name':'Huffington Post'
    },
    "https://chaski.huffpost.com/us/auto/vertical/money":{
        'domain':'huffpost.com',
        'name':'Huffington Post'
    },
    "https://chaski.huffpost.com/us/auto/vertical/technology":{
        'domain':'huffpost.com',
        'name':'Huffington Post'
    },
    "https://chaski.huffpost.com/us/auto/vertical/celebrity":{
        'domain':'huffpost.com',
        'name':'Huffington Post'
    },
}

WINDOW_START = datetime(2026, 8, 8, tzinfo=timezone.utc)
WINDOW_END = datetime.now(timezone.utc)


def watch_rss(url, start, end): # pew / slate / euronews
    feed = feedparser.parse(url)
    return [
        e.link
        for e in feed.entries
        if start <= (pub := datetime(*e.published_parsed[:6], tzinfo=timezone.utc)) <= end
    ]

def watch_rss2(url, start, end):
    feed = feedparser.parse(url)
    results = []
    for e in feed.entries:
        pub = None
        date_struct = e.get('published_parsed') or e.get('updated_parsed')
        if date_struct is not None:
            pub = datetime(*date_struct[:6], tzinfo=timezone.utc)
        else:
            raw = e.get('published') or e.get('updated')
            if raw:
                try:
                    pub = parsedate_to_datetime(raw)
                    if pub.tzinfo is None:
                        pub = pub.replace(tzinfo=timezone.utc)
                except (TypeError, ValueError):
                    pub = None
        if pub is None:
            continue  # genuinely no usable date — skip rather than crash
        if start <= pub <= end:
            results.append(e.link)
    return results


def watch_xml_sitemap(url, start, end, path_filter=None): # ces
    resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (compatible; NewsBot/1.0)"})
    ns = {'sm': 'https://www.sitemaps.org/schemas/sitemap/0.9'}
    root = ET.fromstring(resp.content)
    results = []
    for url_el in root.findall('sm:url', ns):
        loc = url_el.find('sm:loc', ns).text
        if path_filter and path_filter not in loc:
            continue
        lastmod_el = url_el.find('sm:lastmod', ns)
        if lastmod_el is not None:
            lastmod = datetime.fromisoformat(lastmod_el.text)
            if start <= lastmod <= end:
                results.append(loc)
    return results


def extract_wef_date(html):
    soup = BeautifulSoup(html, "html.parser")
    time_tag = soup.find("time", attrs={"datetime": True})
    if time_tag is None:
        return None
    raw = time_tag["datetime"].replace("Z", "+00:00")
    return datetime.fromisoformat(raw)
def watch_weforum(url, seen_urls, start, end): # wef
    resp = cffi_requests.get(url, impersonate="chrome")
    soup = BeautifulSoup(resp.text, "html.parser")
    candidates = [a['href'] for a in soup.select("a[href*='/stories/']") if a['href'] not in seen_urls]

    confirmed = []
    for link in candidates:
        article_resp = cffi_requests.get(link, impersonate="chrome")
        pub_date = extract_wef_date(article_resp.text)
        if pub_date is None:
            continue
        if pub_date < start:
            break  # reverse-chronological listing — everything after this is older still
        if pub_date <= end:
            confirmed.append(link)
    return confirmed


def watch():
    new_pages = []
    new_pages += watch_rss(LINKS[0], WINDOW_START, WINDOW_END)
    new_pages += watch_weforum(LINKS[1], [], WINDOW_START, WINDOW_END)
    new_pages += watch_xml_sitemap(LINKS[2], WINDOW_START, WINDOW_END, path_filter="/articles/")
    new_pages += watch_rss(LINKS[3], WINDOW_START, WINDOW_END)
    new_pages += watch_rss(LINKS[4], WINDOW_START, WINDOW_END)
    new_pages += watch_rss2(LINKS[5], WINDOW_START, WINDOW_END)
    new_pages += watch_rss(LINKS[6], WINDOW_START, WINDOW_END)
    # new_pages += watch_rss(LINKS[7], WINDOW_START, WINDOW_END) # realclearpolitics captcha
    new_pages += watch_rss(LINKS[8], WINDOW_START, WINDOW_END)
    new_pages += watch_rss(LINKS[9], WINDOW_START, WINDOW_END)
    new_pages += watch_rss(LINKS[10], WINDOW_START, WINDOW_END)
    new_pages += watch_rss(LINKS[11], WINDOW_START, WINDOW_END)
    new_pages += watch_rss(LINKS[12], WINDOW_START, WINDOW_END)
    new_pages += watch_rss(LINKS[13], WINDOW_START, WINDOW_END)
    new_pages += watch_rss(LINKS[14], WINDOW_START, WINDOW_END)
    new_pages += watch_rss(LINKS[15], WINDOW_START, WINDOW_END)
    new_pages += watch_rss(LINKS[16], WINDOW_START, WINDOW_END)
    new_pages += watch_rss(LINKS[17], WINDOW_START, WINDOW_END)
    return new_pages

FULL_ARTICLE_PATTERNS = [
    "full article",
    "read the full article",
    "read full article",
    "read more",
    "continue reading",
    "view full story",
    "full story",
]
def find_full_article_link(html, base_url):
    """Look for an anchor whose visible text signals a link out to the full/original article."""
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        link_text = a.get_text(strip=True).lower()
        if any(pattern in link_text for pattern in FULL_ARTICLE_PATTERNS):
            href = urljoin(base_url, a["href"])
            if href != base_url:
                return href
    return None


CENTRAL_TZ = ZoneInfo("America/Chicago")  # handles CST/CDT switch automatically


def parse_flexible_date(raw):
    """Parse a raw date string from whatever format the source gave us
    (ISO 8601 with time, ISO date-only, or RFC 822 from a <meta> fallback).
    Returns (datetime, had_time) — had_time is False for date-only strings,
    since those should be anchored to Central midnight rather than converted
    from an assumed UTC instant (which would roll the date back a day)."""
    if not raw:
        return None, False
    raw = raw.strip()

    try:  # ISO date-only, e.g. "2026-07-16" — no time component given
        return datetime.strptime(raw, "%Y-%m-%d"), False
    except ValueError:
        pass

    try:  # ISO 8601 with time, e.g. "2026-07-16T15:33:00Z"
        return datetime.fromisoformat(raw.replace("Z", "+00:00")), True
    except ValueError:
        pass

    try:  # RFC 822, e.g. "Wed, 16 Jul 2026 12:00:00 GMT"
        return parsedate_to_datetime(raw), True
    except (TypeError, ValueError):
        pass

    return None, False


def normalize_pub_date(raw):
    """Returns a timezone-aware datetime in US Central time, or None if unparseable."""
    dt, had_time = parse_flexible_date(raw)
    if dt is None:
        return None
    if not had_time:
        # date-only: anchor directly to Central midnight, don't convert from UTC
        return dt.replace(tzinfo=CENTRAL_TZ)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)  # assume UTC if the source gave no offset
    return dt.astimezone(CENTRAL_TZ)


def extract_metadata_fallback(html):
    """Best-effort title/author/date from common meta tags or a <time datetime> tag —
    used when trafilatura's own metadata extraction comes back thin (e.g. WEF, where
    the publish date lives in a <time> tag rather than standard <meta> tags)."""
    soup = BeautifulSoup(html, "html.parser")

    def meta(*names):
        for name in names:
            tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
            if tag and tag.get("content"):
                return tag["content"]
        return None

    title = meta("og:title", "twitter:title")
    if not title and soup.title and soup.title.string:
        title = soup.title.string.strip()

    author = meta("author", "article:author", "dc.creator")

    date = meta("article:published_time", "og:published_time", "date", "dc.date")
    if not date:
        time_tag = soup.find("time", attrs={"datetime": True})
        if time_tag:
            date = time_tag["datetime"]

    return {"title": title, "author": author, "date": date}
TEASER_LENGTH_THRESHOLD = 600  # below this, treat as a likely excerpt/teaser and look for a "full article" link

def fetch_html(url, timeout=15):
    """Fetch raw HTML using a real browser TLS/header fingerprint. Several
    sources (WEF, RealClearPolitics) sit behind Cloudflare-style bot detection
    that blocks trafilatura's own downloader and plain `requests` calls
    outright, even though the content is publicly accessible — this is the
    same fix already used for WEF's article-listing page during discovery,
    now applied everywhere extraction happens."""
    try:
        resp = cffi_requests.get(url, impersonate="chrome", timeout=timeout)
        if resp.status_code == 200:
            return resp.text
    except Exception:
        pass
    return None


def extract_article(url, _follow=True, _original_url=None):
    """Returns article text + metadata (title, author, pub_date), or None if extraction failed.

    `url` in the returned dict is always the ORIGINAL link discovered by the
    watcher — constant even if a "full article" redirect is followed.
    `source_url` is always wherever the actual content was pulled from — equal
    to `url` when no redirect happened, or the destination link when one was
    followed. This matters for provenance: use `url`'s domain to know which of
    our configured SOURCES this article came from, and `source_url` to know
    where the full text actually lives.

    Only searches for a "full article" / "read more" link when the initial
    extraction looks like a short teaser (below TEASER_LENGTH_THRESHOLD) — this
    keeps the follow behavior scoped to aggregator-style pages (RealClearPolitics)
    without misfiring on complete articles that happen to also have unrelated
    "read more" links elsewhere on the page (e.g. related-stories widgets).
    """
    original_url = _original_url or url

    html = fetch_html(url)
    if html is None:
        return None  # fetch itself failed (blocked, timed out, or non-200) — nothing to extract

    result_json = trafilatura.extract(html, with_metadata=True, output_format="json")
    meta = {}
    text = None
    if result_json:
        try:
            meta = json.loads(result_json)
            text = meta.get("text")
        except (json.JSONDecodeError, TypeError):
            pass

    if text and len(text.strip()) > 200:
        if _follow and len(text.strip()) < TEASER_LENGTH_THRESHOLD:
            full_link = find_full_article_link(html, url)
            if full_link:
                followed = extract_article(full_link, _follow=False, _original_url=original_url)
                if followed:
                    return followed

        title, author, pub_date = meta.get("title"), meta.get("author"), meta.get("date")
        if not (title and author and pub_date):
            fb = extract_metadata_fallback(html)
            title = title or fb["title"]
            author = author or fb["author"]
            pub_date = pub_date or fb["date"]

        return {
            "url": original_url, "source_url": url, "text": text, "method": "trafilatura",
            "title": title, "author": author, "pub_date": normalize_pub_date(pub_date),
        }

    # trafilatura couldn't parse usable text from this page — try readability
    # on the SAME already-fetched html rather than fetching again.
    try:
        doc = Document(html)
        text = BeautifulSoup(doc.summary(), "html.parser").get_text(separator="\n").strip()
        if text and len(text) > 200:
            if _follow and len(text) < TEASER_LENGTH_THRESHOLD:
                full_link = find_full_article_link(html, url)
                if full_link:
                    followed = extract_article(full_link, _follow=False, _original_url=original_url)
                    if followed:
                        return followed

            fb = extract_metadata_fallback(html)
            title = fb["title"] or doc.short_title()

            return {
                "url": original_url, "source_url": url, "text": text, "method": "readability",
                "title": title, "author": fb["author"], "pub_date": normalize_pub_date(fb["date"]),
            }
    except Exception:
        pass

    return None  # both failed — likely JS-rendered, paywalled, or blocked; flag for review


classifier = pipeline("zero-shot-classification",
                       model="MoritzLaurer/deberta-v3-large-zeroshot-v2.0",
                       framework="pt")

TAGS = {
    "Local Politics":[
        "City Council",
        "County Government",
        "Municipal Elections",
        "School Boards",
        "Local Ordinances",
        "Public Meetings",
        "Community Development",
        "Property Taxes",
        "Local Infrastructure",
        "Public Services",
        "Zoning Laws",
        "Local Economy",
        "Civic Engagement",
        "Neighborhood Issues",
        "Local Leadership",
        "Houston",
        "Chicago",
        "Detroit",
        "Miami",
        "Los Angeles",
        "San Francisco",
        "New York City",
        "Manhattan",
        "Queens",
        "Bronx",
        "Brooklyn",
        "Staten Island",
        "District of Columbia",
    ],
    "State Politics":[
        "State Legislature",
        "Governor",
        "State Budget",
        "State Elections",
        "Public Policy",
        "State Agencies",
        "Tax Reform",
        "Infrastructure Funding",
        "Education Policy",
        "Healthcare Policy",
        "Criminal Justice Reform",
        "State Supreme Court",
        "Ballot Measures",
        "Legislative Session",
        "State Economy",
        "Alabama",
        "Alaska",
        "Arizona",
        "Arkansas",
        "California",
        "Colorado",
        "Connecticut",
        "Delaware",
        "Florida",
        "Georgia",
        "Hawaii",
        "Idaho",
        "Illinois",
        "Indiana",
        "Iowa",
        "Kansas",
        "Kentucky",
        "Louisiana",
        "Maine",
        "Maryland",
        "Massachusetts",
        "Michigan",
        "Minnesota",
        "Mississippi",
        "Missouri",
        "Montana",
        "Nebraska",
        "Nevada",
        "New Hampshire",
        "New Jersey",
        "New Mexico",
        "New York",
        "North Carolina",
        "North Dakota",
        "Ohio",
        "Oklahoma",
        "Oregon",
        "Pennsylvania",
        "Rhode Island",
        "South Carolina",
        "South Dakota",
        "Tennessee",
        "Texas",
        "Utah",
        "Vermont",
        "Virginia",
        "Washington",
        "West Virginia",
        "Wisconsin",
        "Wyoming",
    ],
    "National Politics":[
        "Congress",
        "White House",
        "Federal Government",
        "Public Policy",
        "Elections",
        "Political Parties",
        "National Security",
        "Immigration",
        "Healthcare Reform",
        "Federal Budget",
        "Supreme Court",
        "Campaign Finance",
        "Economic Policy",
        "Voting Rights",
        "Bipartisan Policy",
        "United States of America",
    ],
    "Judicial":[
        "Civil Rights",
        "Equal Justice",
        "Criminal Justice",
        "Police Reform",
        "Judicial System",
        "Constitutional Rights",
        "Legal Reform",
        "Human Rights",
        "Due Process",
        "Public Defenders",
        "Sentencing Reform",
        "Wrongful Convictions",
        "Judicial Accountability",
        "Court Cases",
        "Rule of Law",
    ],
    "Environmental":[
        "Climate Action",
        "Conservation",
        "Sustainability",
        "Renewable Energy",
        "Carbon Emissions",
        "Recycling",
        "Environmental Justice",
        "Wildlife Protection",
        "Water Conservation",
        "Air Quality",
        "Public Lands",
        "Green Technology",
        "Climate Policy",
        "Clean Energy",
        "Biodiversity",
    ],
    "Social":[
        "Community Outreach",
        "Grassroots Movements",
        "Economic Equality",
        "Housing Rights",
        "Healthcare Access",
        "Education Equity",
        "Food Security",
        "Nonprofit Organizations",
        "Community Service",
        "Public Welfare",
        "Diversity & Inclusion",
        "Civic Engagement",
        "Volunteerism",
        "Youth Advocacy",
        "Social Impact",
        "Native American",
        "African American", 
        "African Diaspora",
        "Asian American",
        "Indian American",
        "Irish American",
        "Hispanic American",
    ],
    "Political":[
        "International Relations",
        "Diplomacy",
        "Democracy",
        "Global Affairs",
        "Elections Worldwide",
        "Political Systems",
        "Foreign Policy",
        "International Law",
        "Human Rights",
        "Global Leadership",
        "Government Reform",
        "Geopolitics",
        "Public Administration",
        "Global Security",
        "International Organizations",
    ],
    "Climate / Nature":[
        "Climate Agreements",
        "Global Sustainability",
        "Renewable Resources",
        "International Conservation",
        "Ocean Protection",
        "Environmental Policy",
        "Carbon Neutrality",
        "Climate Innovation",
        "Natural Resources",
        "Green Economy",
        "Sustainable Development",
        "Global Warming",
        "Biodiversity",
        "Environmental Research",
        "Eco Initiatives",
    ],
    "Social":[
        "Global Communities",
        "Humanitarian Aid",
        "International Development",
        "Public Health",
        "Education Access",
        "Social Equality",
        "Global Migration",
        "Cultural Exchange",
        "Poverty Reduction",
        "Community Empowerment",
        "Global Citizenship",
        "Women\'s Rights",
        "Child Welfare",
        "Economic Opportunity",
        "International Cooperation",
    ],
    "Budgeting":[
        "Saving Money",
        "Monthly Budget",
        "Emergency Fund",
        "Household Expenses",
        "Financial Planning",
        "Debt Management",
        "Expense Tracking",
        "Money Habits",
        "Frugal Living",
        "Personal Savings",
        "Cash Flow",
        "Financial Goals",
        "Family Budget",
        "Budget Apps",
        "Smart Spending",
    ],
    "Financial Strategy":[
        "Wealth Building",
        "Investing",
        "Retirement Planning",
        "Passive Income",
        "Financial Freedom",
        "Tax Planning",
        "Asset Allocation",
        "Risk Management",
        "Long-Term Investing",
        "Diversification",
        "Financial Literacy",
        "Estate Planning",
        "Credit Management",
        "Net Worth",
        "Money Mindset",
    ],
    "Entreprenuership":[
        "Small Business",
        "Startups",
        "Business Growth",
        "Leadership",
        "Innovation",
        "Business Strategy",
        "Venture Capital",
        "Business Development",
        "Founder Stories",
        "Marketing",
        "Sales",
        "Customer Experience",
        "Scaling",
        "Business Operations",
        "Side Hustles",
    ],
    "Career":[
        "Career Growth",
        "Resume Tips",
        "Interview Skills",
        "Professional Development",
        "Leadership",
        "Workplace Culture",
        "Career Coaching",
        "Job Search",
        "Networking",
        "Employee Benefits",
        "Work-Life Balance",
        "Remote Work",
        "Hiring Trends",
        "Career Planning",
        "Salary Negotiation",
    ],
    "Economic Trends":[
        "Artificial Intelligence",
        "Automation",
        "Digital Economy",
        "Emerging Markets",
        "Global Trade",
        "Inflation",
        "Supply Chains",
        "Economic Forecast",
        "Future of Work",
        "Green Economy",
        "Innovation",
        "Cryptocurrency",
        "Financial Technology",
        "Smart Cities",
        "Sustainability",
    ],
    "Personal Growth":[
        "Lifelong Learning",
        "Critical Thinking",
        "Memory",
        "Problem Solving",
        "Reading",
        "Brain Health",
        "Curiosity",
        "Education",
        "Research",
        "Self Improvement",
        "Productivity",
        "Focus",
        "Personal Growth",
        "Decision Making",
        "Learning Skills",
    ],
    "Mental Fortitude":[
        "Resilience",
        "Confidence",
        "Emotional Intelligence",
        "Stress Management",
        "Mindfulness",
        "Self Discipline",
        "Mental Toughness",
        "Positive Thinking",
        "Motivation",
        "Anxiety Management",
        "Goal Setting",
        "Growth Mindset",
        "Self Awareness",
        "Focus",
        "Perseverance",
    ],
    "Fitness":[
        "Strength Training",
        "Cardio",
        "Weight Loss",
        "Muscle Building",
        "Running",
        "Flexibility",
        "Home Workouts",
        "Gym Training",
        "Functional Fitness",
        "Recovery",
        "Endurance",
        "Mobility",
        "Exercise Routine",
        "Healthy Lifestyle",
        "Personal Training",
    ],
    "Physical Health":[
        "Healthy Eating",
        "Meal Planning",
        "Vitamins",
        "Preventive Care",
        "Heart Health",
        "Sleep Health",
        "Healthy Recipes",
        "Medical Research",
        "Wellness",
        "Healthcare",
        "Immune Health",
        "Diet Plans",
        "Nutrition Science",
        "Public Health",
        "Healthy Living",
    ],
    "Sports":[
        "Team Sports",
        "Individual Sports",
        "Youth Sports",
        "Athletic Performance",
        "Sports Medicine",
        "Coaching",
        "Training",
        "Competition",
        "Outdoor Sports",
        "Fitness Recovery",
        "Sports Psychology",
        "Endurance Sports",
        "Amateur Athletics",
        "Professional Sports",
        "Recreation",
        "Futbol",
        "Cricket",
        "Tennis",
        "UFC",
        "Rugby",
        "World Cup",
        "Swimming",
        "Fencing",
        "Martial Arts",
        "Football",
        "American Football",
        "FIFA",
        "NFL",
        "Baseball",
        "MLB",
        "Olympics",
    ],
    "Religion":[
        "Christianity",
        "Buddism",
        "Judaism",
        "Islam",
        "Muslim",
        "Agnostic",
        "Atheism",
        "Bible Study",
        "Faith",
        "Prayer",
        "Worship",
        "Theology",
        "Scripture",
        "Ministry",
        "Spiritual Growth",
        "Christian Community",
        "Biblical Teaching",
        "Devotionals",
        "Faith Journey",
    ],
    "Spiritual":[
        "Meditation",
        "Inner Peace",
        "Gratitude",
        "Purpose",
        "Self Reflection",
        "Mindfulness",
        "Personal Growth",
        "Compassion",
        "Spiritual Wellness",
        "Daily Inspiration",
        "Hope",
        "Healing",
        "Encouragement",
        "Positive Living",
        "Balance",
        "Manifestation",
    ],
    "Family Fun":[
        "Family Activities",
        "Outdoor Games",
        "STEM Projects",
        "Arts & Crafts",
        "Summer Activities",
        "Youth Events",
        "Creative Learning",
        "Team Building",
        "Weekend Activities",
        "Community Events",
        "Educational Games",
        "Kids Entertainment",
        "Adventure",
        "Recreation",
    ],
    "Primary School (K-8)":[
        "Elementary Education",
        "Classroom Learning",
        "Reading Skills",
        "Math Skills",
        "Science Activities",
        "Homework Help",
        "Parent Resources",
        "Student Success",
        "Educational Games",
        "School Readiness",
        "Teacher Resources",
        "Literacy",
        "STEM Learning",
        "Childhood Education",
        "Academic Growth",
        "Kindergarten",
        "First Grade",
        "Second Grade",
        "Third Grade",
        "Fourth Grade",
        "Fifth Grade",
        "Sixth Grade",
        "Seventh Grade",
        "Eighth Grade",
    ],
    "Secondary School (9-12)":[
        "High School",
        "College Preparation",
        "SAT Prep",
        "ACT Prep",
        "Career Exploration",
        "Student Leadership",
        "STEM Education",
        "Scholarships",
        "Academic Success",
        "Extracurricular Activities",
        "Study Skills",
        "Graduation",
        "Teen Development",
        "School Counseling",
        "Student Life",
        "Ninth Grade",
        "Tenth Grade",
        "Eleventh Grade",
        "Twelfth Grade",
    ],
    "College":[
        "Undergraduate Education",
        "College Life",
        "University Students",
        "Master\'s Degree",
        "Student Organizations",
        "Scholarships",
        "Financial Aid",
        "Internships",
        "Career Preparation",
        "Study Abroad",
        "Academic Writing",
        "Professional Development",
        "Thesis",
        "Graduate Admissions",
        "Fellowships",
        "Graduate Programs",
        "Career Advancement",
        "Research Methods",
        "University Life",
        "Networking",
        "Scholarly Work",
        "Academic Success",
        "College Student",
        "University Student",
        "Research Candidate",
    ],
    "Graduate School":[
        "Doctoral Programs",
        "PhD Research",
        "Continuing Education",
        "Executive Education",
        "Professional Certification",
        "Academic Careers",
        "Leadership Development",
        "Specialized Training",
        "Higher Education",
        "Research Innovation",
        "Lifelong Learning",
        "Career Advancement",
        "Industry Expertise",
        "Mentorship",
        "Advanced Studies",
        "Graduate Research",
        "Graduate Students",
        "Graduate Student",
        "Docturate Candidate",
        "Student Research",
    ],
    "Social Science":[
        "Sociology",
        "Psychology",
        "Anthropology",
        "Economics",
        "Political Science",
        "Human Behavior",
        "Society",
        "Culture",
        "Demographics",
        "Public Opinion",
        "Social Research",
        "Community Studies",
        "Behavioral Science",
        "Social Trends",
        "Civic Society",
    ],
    "Philosophy":[
        "Ethics",
        "World Religions",
        "Philosophy",
        "Theology",
        "Logic",
        "Moral Reasoning",
        "Ancient Philosophy",
        "Comparative Religion",
        "Existentialism",
        "Faith & Reason",
        "Human Nature",
        "Virtue",
        "Wisdom",
        "Spiritual Thought",
        "Classical Philosophy",
    ],
    "Natural Science":[
        "Biology",
        "Chemistry",
        "Physics",
        "Earth Science",
        "Astronomy",
        "Ecology",
        "Scientific Research",
        "Environmental Science",
        "Scientific Discovery",
        "Innovation",
        "Evolution",
        "Space Exploration",
        "Genetics",
        "Climate Science",
        "Laboratory Research",
    ],
    "Architecture":[
        "Urban Design",
        "Sustainable Design",
        "Green Building",
        "Interior Design",
        "City Planning",
        "Historic Preservation",
        "Residential Design",
        "Commercial Design",
        "Landscape Architecture",
        "Construction",
        "Modern Architecture",
        "Smart Buildings",
        "Building Materials",
        "Architectural History",
        "Public Spaces",
    ],
    "Technology":[
        "UX Design",
        "UI Design",
        "Product Design",
        "Graphic Design",
        "Web Design",
        "Artificial Intelligence",
        "Automation",
        "Digital Innovation",
        "Software Development",
        "User Experience",
        "Human Centered Design",
        "Creative Technology",
        "Design Thinking",
        "Interactive Media",
        "Digital Transformation",
    ],
    "Math / Engineering":[
        "Geometry",
        "Engineering",
        "Data Visualization",
        "Algorithms",
        "Computational Design",
        "Mathematical Modeling",
        "Statistics",
        "CAD Design",
        "Precision",
        "Measurement",
        "Analytical Thinking",
        "Problem Solving",
        "Technical Drawing",
        "Structural Design",
        "Applied Mathematics",
    ],
    "Fine Arts / Literature":[
        "Painting",
        "Sculpture",
        "Poetry",
        "Creative Writing",
        "Authors",
        "Novels",
        "Museums",
        "Art History",
        "Photography",
        "Storytelling",
        "Literary Analysis",
        "Art Exhibitions",
        "Book Reviews",
        "Independent Artists",
        "Creative Expression",
    ],
    "Music / Performance":[
        "Live Music",
        "Theater",
        "Dance",
        "Concerts",
        "Music Production",
        "Songwriting",
        "Independent Artists",
        "Orchestra",
        "Choir",
        "Performing Arts",
        "Stage Performance",
        "Music Festivals",
        "Entertainment News",
        "Music Industry",
        "Cultural Performance",
    ],
    "Events":[
        "Upcoming Events",
        "Community Calendar",
        "Festivals",
        "Conferences",
        "Workshops",
        "Concerts",
        "Holiday Events",
        "Exhibitions",
        "Local Events",
        "Family Activities",
        "Networking Events",
        "Cultural Celebrations",
        "Live Performances",
        "Public Gatherings",
        "Seasonal Events",
        "Calendar",
    ],
    "Trendsetters":[
        "Influencers",
        "Lifestyle Brands",
        "Emerging Trends",
        "Consumer Trends",
        "Product Launches",
        "Innovation",
        "Style Leaders",
        "Popular Brands",
        "Market Trends",
        "Luxury Lifestyle",
        "Digital Creators",
        "Shopping Trends",
        "Social Media Trends",
        "Modern Living",
        "Brand Culture",
    ],
    "Fashion":[
        "Streetwear",
        "Designer Brands",
        "Accessories",
        "Men\'s Fashion",
        "Women\'s Fashion",
        "Sustainable Fashion",
        "Seasonal Fashion",
        "Style Tips",
        "Wardrobe Essentials",
        "Luxury Fashion",
        "Casual Wear",
        "Footwear",
        "Fashion Trends",
        "Personal Style",
        "Fashion Industry",
    ],
    "Gear":[
        "Outdoor Gear",
        "Travel Gear",
        "Tech Accessories",
        "Camping Equipment",
        "Everyday Carry",
        "Product Reviews",
        "Buying Guides",
        "Performance Gear",
        "Smart Gadgets",
        "Home Essentials",
        "Fitness Equipment",
        "Work Gear",
        "Survival Gear",
        "Best Products",
        "Consumer Electronics",
    ],
    "Product Reviews":[
        "Product Ratings",
        "Best Of Lists",
        "Buying Guide",
        "Expert Picks",
        "Consumer Ratings",
        "Top Products",
        "Comparison Reviews",
        "Value Picks",
        "Editor\'s Choice",
        "Product Testing",
        "Quality Standards",
        "Customer Favorites",
        "Price Comparison",
        "Recommended Products",
        "Product Rankings",
    ],
    "Gaming":[
        "Esports",
        "PC Gaming",
        "Console Gaming",
        "Mobile Gaming",
        "Indie Games",
        "Game Reviews",
        "Streaming",
        "Virtual Reality",
        "Multiplayer",
        "RPG Games",
        "Strategy Games",
        "Game Development",
        "Gaming News",
        "Competitive Gaming",
        "Gaming Hardware",
    ],
    "Mobile Technology":[
        "Mobile Apps",
        "App Reviews",
        "Streaming",
        "Productivity Apps",
        "Digital Trends",
    ],
    "Digital Spaces":[
        "Social Media",
        "Streaming",
        "Content Creation",
        "Digital Marketing",
        "Creator Economy",
        "AI Tools",
        "Productivity Apps",
        "Online Communities",
        "Privacy",
        "Cybersecurity",
        "Cloud Computing",
        "Digital Trends",
    ],
    "Innovation":[
        "Artificial Intelligence",
        "Robotics",
        "Automation",
        "Future Technology",
        "Startups",
        "Smart Cities",
        "Biotechnology",
        "Clean Technology",
        "Space Technology",
        "Wearable Technology",
        "Machine Learning",
        "Internet of Things",
        "Innovation Labs",
        "Emerging Technology",
        "Digital Transformation",
    ],
    "Food":[
        "Local Cuisine",
        "Street Food",
        "Restaurants",
        "Culinary Travel",
        "Food Festivals",
        "Coffee Culture",
        "Fine Dining",
        "Family Dining",
        "Budget Eats",
        "International Cuisine",
        "Chef Spotlight",
        "Regional Specialties",
        "Food Reviews",
        "Dessert Guide",
        "Farmers Markets",
    ],
    "Language":[
        "Language Learning",
        "Cultural Etiquette",
        "Travel Phrases",
        "Translation Tips",
        "Multilingual Travel",
        "Local Communication",
        "Cultural Exchange",
        "Study Abroad",
        "International Travel",
        "Language Apps",
        "Global Culture",
        "World Languages",
        "Travel Vocabulary",
        "Cross Cultural Communication",
        "Conversation Skills",
    ],
    "Air Travel":[
        "Planes",
        "Airlines",
        "Airports",
        "Flight Deals",
        "Travel Tips",
        "Aviation",
        "Frequent Flyer",
        "Airport Lounges",
        "Carry-On Tips",
        "International Flights",
        "Flight Safety",
        "Business Travel",
        "Travel Planning",
        "Airline Reviews",
        "Boarding Pass",
    ],
    "Land Travel":[
        "Road Trips",
        "Car Rentals",
        "Scenic Drives",
        "Electric Vehicles",
        "Travel Routes",
        "Automotive Travel",
        "Highway Safety",
        "Family Travel",
        "Vehicle Reviews",
        "Off Road Adventures",
        "RV Travel",
        "Fuel Efficiency",
        "Driving Tips",
        "Weekend Getaways",
        "Navigation",
        "Bus Travel",
        "Train Travel",
    ],
    "Nautical Travel":[
        "Cruises",
        "Sailing",
        "Marinas",
        "Waterfront Destinations",
        "Fishing",
        "Yacht Travel",
        "Boating Safety",
        "River Cruises",
        "Ocean Adventures",
        "Island Hopping",
        "Water Sports",
        "Charter Boats",
        "Coastal Travel",
        "Marine Life",
        "Nautical Tourism",
    ],
    "Travel / Tourism":[
        "National Parks",
        "Hiking",
        "Camping",
        "Adventure Travel",
        "Beach Destinations",
        "Historic Sites",
        "Museums",
        "Outdoor Recreation",
        "Family Vacations",
        "Cultural Tourism",
        "City Guides",
        "Weekend Getaways",
        "Travel Itineraries",
        "Sightseeing",
        "Bucket List Destinations",
    ],
}

PRIMARY_THRESHOLD = 0.7
SECONDARY_THRESHOLD = 0.7
PRIMARY_LABELS = list(TAGS.keys())

def classify_batch(articles):  # articles: list of {"url": ..., "text": ...}
    texts = [a["text"] for a in articles]
    primary_results = classifier(texts, PRIMARY_LABELS, multi_label=True, batch_size=16)

    for article, result in zip(articles, primary_results):
        article["primary_scores"] = dict(zip(result["labels"], result["scores"]))
        article["primary_tags"] = [l for l, s in zip(result["labels"], result["scores"]) if s > PRIMARY_THRESHOLD]
        article["secondary_tags"] = {}

    # group article indices by which primary they matched
    groups = defaultdict(list)
    for i, article in enumerate(articles):
        for primary in article["primary_tags"]:
            groups[primary].append(i)

    # one batched call per primary category, covering every article that matched it
    for primary, indices in groups.items():
        candidates = TAGS[primary]
        if not candidates:
            continue
        group_texts = [articles[i]["text"] for i in indices]
        sec_results = classifier(group_texts, candidates, multi_label=True, batch_size=16)
        for i, sec_result in zip(indices, sec_results):
            matched = {l: s for l, s in zip(sec_result["labels"], sec_result["scores"]) if s > SECONDARY_THRESHOLD}
            if matched:
                articles[i]["secondary_tags"][primary] = matched

    return articles

def process_new_links(urls):
    # Extraction stays per-URL (it's I/O bound, not GPU work) — collect everything first,
    # then hand the whole batch to classify_batch in one shot.
    articles = []
    for url in urls:
        article = extract_article(url)
        if article is None:
            print(f"EXTRACTION FAILED: {url}")
            continue
        articles.append(article)

    return classify_batch(articles)


def format_score(score):
    """3 significant figures, as a percentage — e.g. 0.87342 -> '87.3%'."""
    return f"{score * 100:.3g}%"


def write_results(articles, path=None):
    if path is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results.txt")
    with open(path, "w", encoding="utf-8") as f:
        for a in articles:
            f.write(f"URL (source): {a['url']}\n")
            if a.get("source_url") and a["source_url"] != a["url"]:
                f.write(f"Full article URL (followed redirect): {a['source_url']}\n")
            f.write(f"Title: {a.get('title') or 'n/a'}\n")
            f.write(f"Author: {a.get('author') or 'n/a'}\n")
            pub_date = a.get("pub_date")
            f.write(f"Published (CT): {pub_date.strftime('%Y-%m-%d %H:%M %Z') if pub_date else 'n/a'}\n")
            f.write(f"Extraction method: {a.get('method', 'n/a')}\n")

            if a["primary_tags"]:
                f.write("Primary tags:\n")
                for tag in a["primary_tags"]:
                    f.write(f"  {tag} ({format_score(a['primary_scores'][tag])})\n")
            else:
                f.write("Primary tags: None\n")

            if a["secondary_tags"]:
                f.write("Secondary tags:\n")
                for primary, tag_scores in a["secondary_tags"].items():
                    f.write(f"  {primary}:\n")
                    for tag, score in tag_scores.items():
                        f.write(f"    {tag} ({format_score(score)})\n")

            f.write("\n" + "-" * 60 + "\n\n")


SOURCE_DOMAIN_LOOKUP = {info["domain"]: info["name"] for info in SOURCES.values()}


def get_source_domain(url):
    if not url:
        return None
    netloc = urlparse(url).netloc
    return netloc[4:] if netloc.startswith("www.") else netloc or None


def get_source_name(domain):
    if not domain:
        return None
    for key_domain, name in SOURCE_DOMAIN_LOOKUP.items():
        if key_domain in domain or domain in key_domain:
            return name
    return domain  # not one of our configured sources — fall back to the raw domain rather than blank


def build_db_record(article):
    """Maps an internal article dict to the exact field set/naming for DB export."""
    secondary = article.get("secondary_tags", {})  # primary -> {tag: score}
    pub_date = article.get("pub_date")
    url = article.get("url")  # original watched link — always used for source lookup, even if a redirect was followed
    domain = get_source_domain(url)

    # Secondary Tags is a Multiple select field in Airtable — needs a flat list of
    # names, not the nested primary->tags structure. secondary_scores below keeps
    # the full nested detail (including which primary each tag came from) as JSON.
    flat_secondary_tags = sorted({tag for tags in secondary.values() for tag in tags})

    return {
        "url": url,
        "title": article.get("title"),
        "source_url": article.get("source_url"),  # actual link content was pulled from — == url unless a "full article" redirect was followed
        "source_domain": domain,
        "source_name": get_source_name(domain),
        "author": article.get("author"),
        "publish_date": pub_date.isoformat() if pub_date else None,
        "imported_date": datetime.now(CENTRAL_TZ).isoformat(),
        "content_type": "article",
        "content_status": "Needs Review",
        "language": "en",
        "primary_tags": article.get("primary_tags", []),
        "primary_scores": article.get("primary_scores", {}),
        "secondary_tags": flat_secondary_tags,
        "secondary_scores": secondary,
        "llm_summary": None,
        "source_text": article.get("text"),
    }


def to_db_records(articles):
    return [build_db_record(a) for a in articles]


# ---- Airtable config ----
# Reads from a GitHub Actions secret (or your local environment) rather than
# being hardcoded — this file is headed into a repo, so the key can't live in
# the source anymore. Set AIRTABLE_API_KEY as a repo secret in GitHub, or
# locally via `set AIRTABLE_API_KEY=...` before running.
AIRTABLE_API_KEY = os.environ.get("AIRTABLE_API_KEY")
AIRTABLE_BASE_ID = os.environ.get("AIRTABLE_BASE_ID")                  # from your base's URL / API docs page — fine to leave here, not a secret
AIRTABLE_TABLE_NAME = os.environ.get("AIRTABLE_TABLE_NAME")                   # your table's name, exactly as it appears

# Maps our internal record keys -> your actual Airtable column names.
# Edit the RIGHT-hand values to match the field names you created in Airtable.
FIELD_MAP = {
    "url": "url",                           # (single line text / URL) original watched link
    "title": "title",                       # (long text) article title
    "source_url": "source_url",             # (long text) actual content link (== url unless redirect followed)
    "source_domain": "source_domain",       # (long text) from SOURCES dict
    "source_name": "source_name",           # (long text) from SOURCES dict
    "author": "author",                     # (single line text)
    "published_date": "published_date",     # (date)
    "imported_date": "imported_date",       # (date) always datetime.now date
    "content_type": "content_type",         # all content from this script will fill this field with 'article' (single select)
    "content_status": "content_status",     # fill with 'Needs Review' for a human to review/change later (single select)
    "language": "language",                 # fill 'en' (single select)
    "primary_tags": "primary_tags",         # (multi select)
    "primary_scores": "primary_scores",     # (long text)
    "secondary_tags": "secondary_tags",     # (multi select)
    "secondary_scores": "secondary_scores", # (long text)
    "llm_summary": "llm_summary",           # blank (long text) for now
    "source_text": "source_text",           # (long text)
}

# Airtable has no native nested-object field type, so these are serialized as
# JSON text (use a "Long text" field in Airtable for each). primary_tags and
# secondary_tags are flat string lists (Multiple select fields), so they don't
# need JSON encoding — Airtable's write API accepts a plain array for those.
JSON_BLOB_KEYS = {"primary_scores", "secondary_scores"}


def to_airtable_fields(record):
    """Convert one build_db_record() dict into Airtable's {field_name: value} shape."""
    fields = {}
    for key, airtable_name in FIELD_MAP.items():
        value = record.get(key)
        if value is None or value == [] or value == {}:
            continue
        if key in JSON_BLOB_KEYS:
            value = json.dumps(value)
        fields[airtable_name] = value
    return fields


def write_to_airtable(articles):
    if not AIRTABLE_API_KEY:
        raise RuntimeError("Set the AIRTABLE_API_KEY environment variable before running "
                            "(create one at airtable.com/create/tokens with data.records:write scope).")

    api = Api(AIRTABLE_API_KEY)
    table = api.table(AIRTABLE_BASE_ID, AIRTABLE_TABLE_NAME)

    records = [to_airtable_fields(build_db_record(a)) for a in articles]
    if not records:
        return []

    # typecast=True lets Airtable auto-create new Multiple select options for tags
    # it hasn't seen before, instead of rejecting the write — important since your
    # tag taxonomy is large and articles will surface new combinations over time.
    created = table.batch_create(records, typecast=True)
    return created


STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.txt")


def read_last_run(default):
    """Reads the previous run's WINDOW_END from state.txt, used as this run's
    WINDOW_START. Falls back to `default` on the very first run (file doesn't
    exist yet) or if the stored value can't be parsed."""
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            raw = f.read().strip()
        return datetime.fromisoformat(raw)
    except (FileNotFoundError, ValueError):
        return default


def write_last_run(dt):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        f.write(dt.isoformat())


def main():
    global WINDOW_START, WINDOW_END
    WINDOW_START = read_last_run(WINDOW_START)
    WINDOW_END = datetime.now(timezone.utc)
    print(f"Window: {WINDOW_START} -> {WINDOW_END}")

    pages = watch()
    results = process_new_links(pages)

    created = write_to_airtable(results)
    print(f"Created {len(created)} records in Airtable ({AIRTABLE_TABLE_NAME})")

    # Only advance state after a successful write — if anything above raised,
    # this line is never reached, and the next run retries the same window
    # rather than silently skipping articles that failed to get written.
    write_last_run(WINDOW_END)


main()
