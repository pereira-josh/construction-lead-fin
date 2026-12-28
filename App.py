import streamlit as st
import requests
from bs4 import BeautifulSoup
import re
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
# HELPER FUNCTIONS & CONTACT SCRAPER (EMAILS + PHONES)
# -----------------------------------------------------------------------------

EMAIL_REGEX = re.compile(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,6}')
PHONE_REGEX = re.compile(r'(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}')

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
                        parse_soup(BeautifulSoup(c_res.text, 'html.parser'))
                        if emails and (not need_phone or phones):
                            break
                except Exception:
                    continue

        unique_emails = list(dict.fromkeys([e for e in emails if '@' in e]))
        unique_phones = list(dict.fromkeys(phones))

        email_str = ", ".join(unique_emails[:3]) if unique_emails else "Contact Form / Not Found"
        phone_str = unique_phones[0] if unique_phones else "Not Found"
        return email_str, phone_str

    except Exception:
        return "Site Blocked / Timeout", "Not Found"

# -----------------------------------------------------------------------------
# CATEGORIZATION ENGINE
# -----------------------------------------------------------------------------

def categorize_company(name, types_list, snippet=""):
    full_text = f"{name} {' '.join(types_list)} {snippet}".lower()
    categories = {
        "General Contractor": ["general contractor", "gc", "commercial builder", "construction group", "general contracting", "construction services"],
        "Design-Build": ["design build", "design-build", "architectural construction", "design & build"],
        "Commercial / Retail Fit-Out": ["interior", "fit-out", "tenant improvement", "retail", "remodeling", "renovation", "office renovation"],
        "Civil & Masonry": ["civil", "concrete", "paving", "infrastructure", "excavation", "site work", "roadwork", "masonry", "brick", "stone", "earthwork"],
        "Mechanical, Electrical & Plumbing (MEP)": ["electrical", "electric", "mechanical", "hvac", "plumbing", "piping", "fire protection"],
        "Industrial & Specialty": ["industrial", "steel", "metal", "warehouse", "roofing", "facade", "demolition", "glazing", "glass"],
    }
    for category, keywords in categories.items():
        if any(kw in full_text for kw in keywords):
            return category
    return "Commercial General Construction"

# -----------------------------------------------------------------------------
# SEARCH ENGINES
# -----------------------------------------------------------------------------

def search_companies_via_places_new(query, api_key, max_results=20, min_rating=4.0):
    """Fetch companies with 4.0+ star ratings using Google Places API (New)."""
    url = "https://places.googleapis.com/v1/places:searchText"
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": "places.displayName,places.formattedAddress,places.nationalPhoneNumber,places.websiteUri,places.rating,places.userRatingCount,places.types,nextPageToken"
    }

    results = []
    next_page_token = None

    while len(results) < max_results:
        payload = {
            "textQuery": query,
            "pageSize": min(20, max_results - len(results)),
            "minRating": min_rating
        }
        if next_page_token:
            payload["pageToken"] = next_page_token

        res = requests.post(url, headers=headers, json=payload, timeout=15)
        data = res.json()

        if res.status_code != 200:
            err_msg = data.get("error", {}).get("message", res.text)
            raise RuntimeError(f"Google Places API Error ({res.status_code}): {err_msg}")

        places = data.get("places", [])
        if not places:
            break

        for item in places:
            rating = item.get("rating")
            # Strictly enforce 4.0+ stars and skip unrated companies
            if rating is None or float(rating) < min_rating:
                continue

            name = item.get("displayName", {}).get("text", "N/A")
            address = item.get("formattedAddress", "N/A")
            phone = item.get("nationalPhoneNumber", "Not Found")
            website = item.get("websiteUri", "")
            reviews = item.get("userRatingCount", 0)
            types = item.get("types", [])

            results.append({
                "Company Name": name,
                "Category": categorize_company(name, types, address),
                "Phone Number": phone,
                "Email Address": "Scanning...",
                "Website": website,
                "Address": address,
                "Google Rating": f"{rating} ★ ({reviews} reviews)",
                "Raw Website": website
            })

        next_page_token = data.get("nextPageToken")
        if not next_page_token:
            break

    return results[:max_results]

def search_companies_free(query, max_results=20):
    """Free web search fallback (note: does not have Google star ratings)."""
    if not DDGS_AVAILABLE:
        raise RuntimeError("Missing 'ddgs' library. Add 'ddgs' to requirements.txt.")

    bad_domains = [
        'yelp.com', 'yellowpages.com', 'bbb.org', 'angi.com', 'homeadvisor.com',
        'thumbtack.com', 'linkedin.com', 'facebook.com', 'instagram.com',
        'wikipedia.org', 'mapquest.com', 'buildzoom.com', 'houzz.com',
        'glassdoor.com', 'indeed.com', 'ziprecruiter.com', 'reddit.com',
        'youtube.com', 'clutch.co', 'expertise.com', 'forbes.com', 'enr.com',
        'homedepot.com', 'lowes.com', 'menards.com', 'acehardware.com',
        'thespruce.com', 'familyhandyman.com', 'wikihow.com', 'bobvila.com',
        'thisoldhouse.com', 'hgtv.com', 'merriam-webster.com', 'britannica.com'
    ]

    refined_query = f'{query} "contact" OR "services" -site:homedepot.com -site:lowes.com -site:yelp.com'
    raw_hits = DDGS().text(refined_query, region="us-en", max_results=max_results * 3)
    companies = []
    seen_domains = set()

    for hit in raw_hits:
        link = hit.get("href", "")
        title = hit.get("title", "")
        snippet = hit.get("body", "")
        if not link or not title:
            continue

        domain = urlparse(link).netloc.lower().replace("www.", "")
        if not domain or domain in seen_domains or any(bad in domain for bad in bad_domains):
            continue

        seen_domains.add(domain)
        company_name = title.split(" - ")[0].split(" | ")[0].split(" — ")[0].strip()

        companies.append({
            "Company Name": company_name,
            "Category": categorize_company(company_name, [], snippet),
            "Phone Number": "Scanning...",
            "Email Address": "Scanning...",
            "Website": f"https://{domain}",
            "Address": "See Website",
            "Google Rating": "N/A",
            "Raw Website": link
        })
        if len(companies) >= max_results:
            break

    return companies

# -----------------------------------------------------------------------------
# MAIN APP INTERFACE
# -----------------------------------------------------------------------------

st.sidebar.markdown("### Search Settings")

construction_type = st.sidebar.text_input(
    "Type of Construction",
    value="masonry",
    placeholder="e.g., masonry, general contractor, roofing, electrical"
)

location = st.sidebar.text_input(
    "Location",
    value="Atlanta, GA",
    placeholder="e.g., Atlanta, GA or Savannah, GA"
)

max_leads = st.sidebar.slider("Maximum Results", min_value=5, max_value=50, value=20, step=5)
st.sidebar.caption("⭐ Filtered to **4.0+ star** rated companies only (Google Places).")

st.sidebar.markdown("---")
st.sidebar.markdown("### Data Source")
extract_contacts = st.sidebar.checkbox("Crawl Websites for Emails & Phones", value=True)
api_choice = st.sidebar.radio("Search Engine", ["Google Places API (New)", "Free Web Search (No Ratings)"])

google_api_key = ""
if api_choice == "Google Places API (New)":
    default_key = st.secrets.get("GOOGLE_API_KEY", "") if hasattr(st, "secrets") else ""
    google_api_key = st.sidebar.text_input("Google Places API Key", value=default_key, type="password")

run_search = st.sidebar.button("Run Search & Scraping 🚀")

st.markdown('<div class="main-header">🏗️ Commercial Construction Lead Finder</div>', unsafe_allow_html=True)
st.markdown('<div class="sub-header">Find 4.0★+ commercial construction companies by trade and location.</div>', unsafe_allow_html=True)

if "scraped_data" not in st.session_state:
    st.session_state.scraped_data = None
if "last_label" not in st.session_state:
    st.session_state.last_label = "leads"

if run_search:
    st.session_state.scraped_data = None

    if not construction_type.strip() or not location.strip():
        st.error("Please enter both a **Type of Construction** and a **Location**.")
    else:
        # Build clean commercial search query from the two boxes
        c_type = construction_type.strip()
        loc = location.strip()
        prefix = "" if "commercial" in c_type.lower() else "commercial "
        combined_query = f"{prefix}{c_type} contractors in {loc}"
        st.session_state.last_label = f"{c_type}_{loc}".replace(" ", "_").replace(",", "")

        with st.spinner(f"Searching for 4.0★+ {combined_query}..."):
            if api_choice == "Google Places API (New)" and not google_api_key:
                st.error("Please enter your Google Places API Key.")
            else:
                try:
                    if api_choice == "Google Places API (New)":
                        raw_results = search_companies_via_places_new(combined_query, google_api_key, max_leads, min_rating=4.0)
                    else:
                        raw_results = search_companies_free(combined_query, max_leads)

                    if not raw_results:
                        st.warning(f"No 4.0★+ results found for '{combined_query}'. Try a broader trade or nearby city.")
                    else:
                        if extract_contacts:
                            progress_bar = st.progress(0)
                            status_text = st.empty()
                            total = len(raw_results)

                            def enrich_task(item):
                                site = item["Raw Website"]
                                need_phone = item["Phone Number"] in ("Scanning...", "Not Found", "N/A")
                                email, phone = scrape_website_for_contacts(site, need_phone=need_phone)
                                item["Email Address"] = email
                                if need_phone:
                                    item["Phone Number"] = phone
                                return item

                            status_text.text(f"Crawling {total} company websites for emails & phone numbers...")
                            enriched_results = []
                            with concurrent.futures.ThreadPoolExecutor(max

            "Website": f"https://{domain}",
            "Address": "See Website",
            "Google Rating": "N/A",
            "Raw Website": link
        })

        if len(companies) >= max_results:
            break

    return companies

# -----------------------------------------------------------------------------
# MAIN APP INTERFACE
# -----------------------------------------------------------------------------

st.sidebar.markdown("### Search Settings")
search_query = st.sidebar.text_input(
    "Search Query",
    value="commercial construction companies Atlanta GA",
    help="Enter keyword + city/state (e.g. 'general contractors Dallas TX')"
)
max_leads = st.sidebar.slider("Maximum Results", min_value=5, max_value=50, value=15, step=5)

st.sidebar.markdown("---")
st.sidebar.markdown("### Data Source")
extract_contacts = st.sidebar.checkbox("Crawl Websites for Emails & Phones", value=True)
api_choice = st.sidebar.radio("Search Engine", ["Free Web Search (No Key Needed)", "Google Places API (New)"])

google_api_key = ""
if api_choice == "Google Places API (New)":
    google_api_key = st.sidebar.text_input("Google Places API Key", value=st.secrets.get("GOOGLE_API_KEY", ""), type="password")

    st.sidebar.info("Make sure 'Places API (New)' is enabled in your Google Cloud Console.")

run_search = st.sidebar.button("Run Search & Scraping 🚀")

st.markdown('<div class="main-header">🏗️ Commercial Construction Lead Finder</div>', unsafe_allow_html=True)
st.markdown('<div class="sub-header">Search, extract, categorize, and sort commercial construction company leads on-demand.</div>', unsafe_allow_html=True)

if "scraped_data" not in st.session_state:
    st.session_state.scraped_data = None

if run_search:
    st.session_state.scraped_data = None
    with st.spinner("Searching for commercial construction companies..."):
        if api_choice == "Google Places API (New)" and not google_api_key:
            st.error("Please enter your Google Places API Key or switch to Free Web Search.")
        else:
            try:
                if api_choice == "Google Places API (New)":
                    raw_results = search_companies_via_places_new(search_query, google_api_key, max_leads)
                else:
                    raw_results = search_companies_free(search_query, max_leads)

                if not raw_results:
                    st.warning("No results found. Try a broader search query (e.g., 'commercial general contractor Atlanta').")
                else:
                    if extract_contacts:
                        progress_bar = st.progress(0)
                        status_text = st.empty()
                        total = len(raw_results)

                        def enrich_task(item):
                            site = item["Raw Website"]
                            need_phone = item["Phone Number"] in ("Scanning...", "Not Found", "N/A")
                            email, phone = scrape_website_for_contacts(site, need_phone=need_phone)
                            item["Email Address"] = email
                            if need_phone:
                                item["Phone Number"] = phone
                            return item

                        status_text.text(f"Crawling {total} company websites for emails & phone numbers...")
                        enriched_results = []
                        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
                            futures = [executor.submit(enrich_task, item) for item in raw_results]
                            for idx, future in enumerate(concurrent.futures.as_completed(futures)):
                                enriched_results.append(future.result())
                                progress_bar.progress((idx + 1) / total)
                                status_text.text(f"Scraped {idx + 1}/{total} websites...")

                        progress_bar.empty()
                        status_text.empty()
                        raw_results = enriched_results
                    else:
                        for r in raw_results:
                            r["Email Address"] = "Skipped"
                            if r["Phone Number"] == "Scanning...":
                                r["Phone Number"] = "Skipped"

                    df = pd.DataFrame(raw_results).drop(columns=["Raw Website"], errors="ignore")
                    st.session_state.scraped_data = df
                    st.success(f"Found and processed {len(df)} construction companies!")
            except Exception as e:
                st.error(f"Error: {e}")

# Display Results
if st.session_state.scraped_data is not None and not st.session_state.scraped_data.empty:
    df = st.session_state.scraped_data.copy()

    total_leads = len(df)
    emails_found = df["Email Address"].astype(str).str.contains("@", na=False).sum()
    phones_found = df["Phone Number"].astype(str).str.contains(r'\d{3}', na=False).sum()

    col1, col2, col3 = st.columns(3)
    with col1:
        st.markdown(f'<div class="card"><strong>Total Leads Found</strong><br><span style="font-size:1.8rem; font-weight:bold; color:#1E3A8A;">{total_leads}</span></div>', unsafe_allow_html=True)
    with col2:
        st.markdown(f'<div class="card"><strong>Emails Extracted</strong><br><span style="font-size:1.8rem; font-weight:bold; color:#10B981;">{emails_found} ({int(emails_found/total_leads*100)}%)</span></div>', unsafe_allow_html=True)
    with col3:
        st.markdown(f'<div class="card"><strong>Phone Numbers</strong><br><span style="font-size:1.8rem; font-weight:bold; color:#3B82F6;">{phones_found} ({int(phones_found/total_leads*100)}%)</span></div>', unsafe_allow_html=True)

    st.markdown("---")

    col_filter, col_sort = st.columns([2, 1])
    with col_filter:
        selected_category = st.selectbox("Filter by Category:", ["All"] + sorted(df["Category"].unique().tolist()))
    with col_sort:
        sort_by = st.selectbox("Sort Table By:", ["Company Name", "Category", "Email Address", "Phone Number", "Google Rating"])

    df_filtered = df if selected_category == "All" else df[df["Category"] == selected_category]

    if sort_by == "Google Rating":
        def extract_rating(r_str):
            try:
                return float(str(r_str).split(" ★")[0])
            except Exception:
                return -1.0
        df_filtered = df_filtered.assign(_r=df_filtered["Google Rating"].apply(extract_rating)).sort_values("_r", ascending=False).drop(columns=["_r"])
    else:
        df_filtered = df_filtered.sort_values(by=sort_by, ascending=True)

    st.markdown(f"**Showing {len(df_filtered)} leads** ({selected_category}):")
    st.dataframe(
        df_filtered,
        use_container_width=True,
        hide_index=True,
        column_config={"Website": st.column_config.LinkColumn("Website")}
    )

    st.markdown("### Export Leads")
    col_csv, col_xlsx, _ = st.columns([1, 1, 3])
    with col_csv:
        st.download_button(
            label="📥 Export as CSV",
            data=df_filtered.to_csv(index=False).encode('utf-8'),
            file_name=f"construction_leads_{search_query.replace(' ', '_')}.csv",
            mime='text/csv'
        )
    with col_xlsx:
        buffer = io.BytesIO()
        with pd.ExcelWriter(buffer, engine='openpyxl') as writer:
            df_filtered.to_excel(writer, index=False, sheet_name='Construction Leads')
        st.download_button(
            label="📊 Export as Excel",
            data=buffer.getvalue(),
            file_name=f"construction_leads_{search_query.replace(' ', '_')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
else:
    st.info("Enter a commercial construction search query in the sidebar and click 'Run Search & Scraping 🚀' to begin.")
