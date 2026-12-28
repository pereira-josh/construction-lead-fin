import streamlit as st
import requests
from bs4 import BeautifulSoup
import re
import math
import pandas as pd
from urllib.parse import urlparse
import concurrent.futures
import io

try:
    from ddgs import DDGS
    DDGS_AVAILABLE = True
except ImportError:
    DDGS_AVAILABLE = False

# Set page configuration
st.set_page_config(
    page_title="Commercial Construction Lead Finder",
    page_icon="🏗️",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom CSS
st.markdown("""
<style>
    .main-header { font-size: 2.2rem; font-weight: 700; color: #1E3A8A; margin-bottom: 0.5rem; }
    .sub-header { font-size: 1.1rem; color: #4B5563; margin-bottom: 1.5rem; }
    .card { background-color: #F3F4F6; border-radius: 8px; padding: 15px; border-left: 5px solid #1E3A8A; }
    .stButton>button { width: 100%; background-color: #1E3A8A; color: white; border-radius: 6px; }
    .stButton>button:hover { background-color: #1D4ED8; color: white; }
</style>
""", unsafe_allow_html=True)

# -----------------------------------------------------------------------------
# DISTANCE & CONTACT SCRAPER HELPERS
# -----------------------------------------------------------------------------

EMAIL_REGEX = re.compile(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,6}')
PHONE_REGEX = re.compile(r'(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}')

def haversine_miles(lat1, lon1, lat2, lon2):
    """Calculate straight-line distance in miles between two coordinates."""
    R = 3958.8
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return round(2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 1)

def get_city_coordinates(location_str, api_key):
    """Get lat/lng of the searched city using Places API (New)."""
    url = "https://places.googleapis.com/v1/places:searchText"
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": "places.location"
    }
    try:
        res = requests.post(url, headers=headers, json={"textQuery": location_str, "pageSize": 1}, timeout=10)
        if res.status_code == 200:
            places = res.json().get("places", [])
            if places and "location" in places[0]:
                loc = places[0]["location"]
                return loc.get("latitude"), loc.get("longitude")
    except Exception:
        pass
    return None, None

def clean_url(url):
    if not url:
        return ""
    url = url.strip()
    if not url.startswith(('http://', 'https://')):
        url = 'https://' + url
    return url

def extract_emails_from_text(text):
    emails = set(EMAIL_REGEX.findall(text))
    ignore_terms = ('.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.pdf', '.wix', '.mp4', 'example.com', 'domain.com', 'sentry.io', 'wixpress')
    return [e.lower() for e in emails if not any(term in e.lower() for term in ignore_terms)]

def extract_phones_from_text(text):
    matches = PHONE_REGEX.findall(text)
    cleaned = []
    for m in matches:
        digits = re.sub(r'\D', '', m)
        if len(digits) == 11 and digits.startswith('1'):
            digits = digits[1:]
        if len(digits) == 10 and not digits.startswith(('0', '1')):
            formatted = f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
            if formatted not in cleaned:
                cleaned.append(formatted)
    return cleaned

def scrape_website_for_contacts(website_url, need_phone=True):
    """Crawls homepage and contact pages to extract emails and phone numbers."""
    url = clean_url(website_url)
    if not url:
        return "No Website", "N/A"

    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36'
    }

    emails = []
    phones = []

    def parse_soup(soup):
        for mailto in soup.select('a[href^="mailto:"]'):
            e = mailto.get('href', '').replace('mailto:', '').split('?')[0].strip()
            if '@' in e:
                emails.append(e.lower())
        if need_phone:
            for tel in soup.select('a[href^="tel:"]'):
                p = tel.get('href', '').replace('tel:', '').strip()
                phones.extend(extract_phones_from_text(p))
        text = soup.get_text(" ", strip=True)
        emails.extend(extract_emails_from_text(text))
        if need_phone:
            phones.extend(extract_phones_from_text(text))

    try:
        res = requests.get(url, headers=headers, timeout=8, allow_redirects=True)
        if res.status_code == 200:
            parse_soup(BeautifulSoup(res.text, 'html.parser'))

        if not emails or (need_phone and not phones):
            parsed = urlparse(res.url if res.status_code == 200 else url)
            base_domain = f"{parsed.scheme}://{parsed.netloc}"
                        for path in ['/contact', '/contact-us', '/about', '/about-us', '/bids', '/estimating']:
                try:
                    c_res = requests.get(f"{base_domain}{path}", headers=headers, timeout=5)
                    if c_res.status_code == 200:
                        
                
