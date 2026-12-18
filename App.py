import streamlit as st
import requests
from bs4 import BeautifulSoup
import re
import pandas as pd
from urllib.parse import urlparse, quote_plus
import time
import concurrent.futures

# Set page configuration
st.set_page_config(
    page_title="Commercial Construction Lead Finder",
    page_icon="🏗️",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom CSS for styling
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
# HELPER FUNCTIONS & EMAIL SCRAPER
# -----------------------------------------------------------------------------

EMAIL_REGEX = re.compile(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,4}')

def clean_url(url):
    """Normalize and clean URL."""
    if not url:
        return ""
    url = url.strip()
    if not url.startswith(('http://', 'https://')):
        url = 'https://' + url
    return url

def extract_emails_from_text(text):
    """Find emails while avoiding common image/file extensions."""
    emails = set(EMAIL_REGEX.findall(text))
    filtered = []
    ignore_exts = ('.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.pdf', '.wix', '.mp4', 'example.com', 'domain.com')
    for email in emails:
        email_lower = email.lower()
        if not any(email_lower.endswith(ext) for ext in ignore_exts):
            filtered.append(email_lower)
    return list(set(filtered))

def scrape_website_for_email(website_url):
    """
    Crawls a company website's homepage and likely contact pages 
    to extract contact email addresses.
    """
    url = clean_url(website_url)
    if not url:
        return "No Website"
    
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36'
    }
    
    try:
        # 1. Fetch Homepage
        res = requests.get(url, headers=headers, timeout=8, allow_redirects=True)
        soup = BeautifulSoup(res.text, 'html.parser')
        
        # Check homepage text & mailto links
        emails = []
        for mailto in soup.select('a[href^="mailto:"]'):
            href = mailto.get('href', '')
            email_part = href.replace('mailto:', '').split('?')[0].strip()
            emails.append(email_part)
            
        emails.extend(extract_emails_from_text(soup.get_text()))
        
        # 2. Look for Contact/About pages if no emails found
        if not emails:
            parsed_base = urlparse(url)
            base_domain = f"{parsed_base.scheme}://{parsed_base.netloc}"
            
            contact_paths = ['/contact', '/contact-us', '/about', '/about-us', '/contactus', '/bids', '/estimating']
            for path in contact_paths:
                contact_url = f"{base_domain.rstrip('/')}{path}"
                try:
                    c_res = requests.get(contact_url, headers=headers, timeout=5)
                    if c_res.status_code == 200:
                        c_soup = BeautifulSoup(c_res.text, 'html.parser')
                        for mailto in c_soup.select('a[href^="mailto:"]'):
                            href = mailto.get('href', '')
                            emails.append(href.replace('mailto:', '').split('?')[0].strip())
                        emails.extend(extract_emails_from_text(c_soup.get_text()))
                        if emails:
                            break
                except:
                    continue
                    
        cleaned_emails = list(set([e.strip().lower() for e in emails if '@' in e]))
        return ", ".join(cleaned_emails[:3]) if cleaned_emails else "Contact Form / Not Found"
        
    except Exception as e:
        return "Not Scraped (Connection Error)"

# -----------------------------------------------------------------------------
# CATEGORIZATION ENGINE
# -----------------------------------------------------------------------------

def categorize_company(name, types_list, snippet=""):
    """Categorize commercial construction companies based on keywords."""
    full_text = f"{name} {' '.join(types_list)} {snippet}".lower()
    
    categories = {
        "General Contractor": ["general contractor", "gc", "commercial builder", "construction group", "general contracting", "construction services"],
        "Design-Build": ["design build", "design-build", "architectural construction", "design & build"],
        "Commercial / Retail Fit-Out": ["interior", "fit-out", "tenant improvement", "retail", "remodeling", "renovation", "office renovation"],
        "Civil & Infrastructure": ["civil", "concrete", "paving", "infrastructure", "excavation", "site work", "roadwork", "masonry", "earthwork"],
        "Mechanical, Electrical & Plumbing (MEP)": ["electrical", "electric", "mechanical", "hvac", "plumbing", "piping", "fire protection"],
        "Industrial & Specialty": ["industrial", "steel", "metal", "warehouse", "roofing", "facade", "demolition", "glazing", "glass"],
    }
    
    for category, keywords in categories.items():
        if any(kw in full_text for kw in keywords):
            return category
            
    return "Commercial General Construction"

# -----------------------------------------------------------------------------
# GOOGLE SEARCH / PLACES FETCHING
# -----------------------------------------------------------------------------

def search_companies_via_places(query, api_key, max_results=20):
    """
    Fetch commercial construction companies using Google Places API.
    Provides reliable, exact business details.
    """
    url = f"https://maps.googleapis.com/maps/api/place/textsearch/json?query={quote_plus(query)}&key={api_key}"
    results = []
    next_page_token = None
    
    while len(results) < max_results:
        target_url = url
        if next_page_token:
            target_url = f"{url}&pagetoken={next_page_token}"
            time.sleep(2)  # Google requires a small delay for next page token
            
        res = requests.get(target_url).json()
        
        if 'results' not in res:
            break
            
        for item in res['results']:
            # Extract details
            place_id = item.get('place_id')
            name = item.get('name', 'N/A')
            address = item.get('formatted_address', 'N/A')
            rating = item.get('rating', 'N/A')
            reviews = item.get('user_ratings_total', 0)
            types = item.get('types', [])
            
            # Fetch Place Details for Phone & Website
            phone = "N/A"
            website = ""
            if place_id:
                details_url = f"https://maps.googleapis.com/maps/api/place/details/json?place_id={place_id}&fields=formatted_phone_number,website&key={api_key}"
                d_res = requests.get(details_url).json().get('result', {})
                phone = d_res.get('formatted_phone_number', 'N/A')
                website = d_res.get('website', '')
            
            category = categorize_company(name, types, address)
            
            results.append({
                "Company Name": name,
                "Category": category,
                "Phone Number": phone,
                "Email Address": "Scanning...",
                "Website": website,
                "Address": address,
                "Google Rating": f"{rating} ★ ({reviews} reviews)" if rating != 'N/A' else "N/A",
                "Raw Website": website
            })
            
            if len(results) >= max_results:
                break
                
        next_page_token = res.get('next_page_token')
        if not next_page_token:
            break
            
    return results[:max_results]

def search_companies_fallback(query, max_results=20):
    """
    Open-source fallback that extracts businesses from Google Search results 
    when an API key is not provided.
    """
    search_url = f"https://www.google.com/search?q={quote_plus(query)}&num={max_results + 10}"
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36'
    }
    res = requests.get(search_url, headers=headers)
    soup = BeautifulSoup(res.text, 'html.parser')
    
    companies = []
    # Parse standard search result links
    for g in soup.find_all('div', class_='g'):
        anchors = g.find_all('a')
        if anchors:
            link = anchors[0].get('href', '')
            title_el = g.find('h3')
            snippet_el = g.find('div', class_=['VwiC3b', 'yXK7lf'])
            
            if title_el and link and 'google.com' not in link:
                title = title_el.get_text()
                snippet = snippet_el.get_text() if snippet_el else ""
                
                # Filter out construction informational articles or directories
                bad_keywords = ['wikipedia', 'yelp', 'directory', 'list', 'news', 'rankings', 'top 10', 'best']
                if any(bad in link.lower() or bad in title.lower() for bad in bad_keywords):
                    continue
                
                company_name = title.split(' - ')[0].split(' | ')[0].strip()
                category = categorize_company(company_name, [], snippet)
                
                companies.append({
                    "Company Name": company_name,
                    "Category": category,
                    "Phone Number": "Check website",
                    "Email Address": "Scanning...",
                    "Website": link,
                    "Address": "Search Result Location",
                    "Google Rating": "N/A",
                    "Raw Website": link
                })
                if len(companies) >= max_results:
                    break
                    
    return companies

# -----------------------------------------------------------------------------
# MAIN APP INTERFACE
# -----------------------------------------------------------------------------

# Sidebar Controls
st.sidebar.image("https://img.icons8.com/color/96/commercial.png", width=60)
st.sidebar.markdown("### Search Settings")

search_query = st.sidebar.text_input(
    "Search Query", 
    value="commercial construction companies Atlanta GA",
    help="Enter keyword + city/state (e.g. 'general contractors Dallas TX')"
)

max_leads = st.sidebar.slider("Maximum Results", min_value=5, max_value=100, value=20, step=5)

st.sidebar.markdown("---")
st.sidebar.markdown("### Data Enrichment Settings")
extract_emails = st.sidebar.checkbox("Extract Emails (Crawl Websites)", value=True)
api_choice = st.sidebar.radio("Data Source", ["Free Search Scraper (Fallback)", "Google Places API (Recommended)"])

google_api_key = ""
if api_choice == "Google Places API (Recommended)":
    google_api_key = st.sidebar.text_input("Google Places API Key", type="password")
    st.sidebar.info("Using Google Places API ensures phone numbers, exact names, and website URLs are loaded reliably.")

run_search = st.sidebar.button("Run Search & Scraping 🚀")

# Main Dashboard view
st.markdown('<div class="main-header">🏗️ Commercial Construction Lead Finder</div>', unsafe_allow_html=True)
st.markdown('<div class="sub-header">Search, extract, categorize, and sort commercial construction company leads on-demand.</div>', unsafe_allow_html=True)

# Session state initialization
if "scraped_data" not in st.session_state:
    st.session_state.scraped_data = None

if run_search:
    st.session_state.scraped_data = None
    with st.spinner("Finding construction companies on Google..."):
        if api_choice == "Google Places API (Recommended)" and not google_api_key:
            st.error("Please enter your Google Places API Key or switch to the Free Search Scraper.")
        else:
            try:
                # 1. Fetch initial company data
                if api_choice == "Google Places API (Recommended)":
                    raw_results = search_companies_via_places(search_query, google_api_key, max_leads)
                else:
                    raw_results = search_companies_fallback(search_query, max_leads)
                
                if not raw_results:
                    st.warning("No results found. Try adjusting your search query.")
                else:
                    # 2. Enrich with Emails if requested
                    if extract_emails:
                        progress_bar = st.progress(0)
                        status_text = st.empty()
                        
                        total = len(raw_results)
                        
                        # Use ThreadPool for fast parallel crawling
                        def fetch_email_task(item):
                            site = item["Raw Website"]
                            if site:
                                item["Email Address"] = scrape_website_for_email(site)
                            else:
                                item["Email Address"] = "No Website"
                            return item
                        
                        status_text.text(f"Crawling {total} company websites for contact emails...")
                        enriched_results = []
                        
                        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
                            futures = {executor.submit(fetch_email_task, item): i for i, item in enumerate(raw_results)}
                            for idx, future in enumerate(concurrent.futures.as_completed(futures)):
                                res = future.result()
                                enriched_results.append(res)
                                progress_bar.progress((idx + 1) / total)
                                status_text.text(f"Scraped {idx + 1}/{total} company websites...")
                        
                        progress_bar.empty()
                        status_text.empty()
                        raw_results = enriched_results
                    else:
                        for r in raw_results:
                            r["Email Address"] = "Skipped"
                    
                    df = pd.DataFrame(raw_results)
                    # Drop temporary raw website column
                    if "Raw Website" in df.columns:
                        df = df.drop(columns=["Raw Website"])
                        
                    st.session_state.scraped_data = df
                    st.success(f"Successfully pulled and enriched {len(df)} construction companies!")
            except Exception as e:
                st.error(f"An error occurred: {e}")

# Display results if available
if st.session_state.scraped_data is not None and not st.session_state.scraped_data.empty:
    df = st.session_state.scraped_data.copy()
    
    # KPI Metrics cards
    total_leads = len(df)
    emails_found = df[df["Email Address"].str.contains("@", na=False)].shape[0]
    phones_found = df[df["Phone Number"].astype(str).str.contains(r'\d', na=False)].shape[0]
    
    col1, col2, col3 = st.columns(3)
    with col1:
        st.markdown(f'<div class="card"><strong>Total Leads Found</strong><br><span style="font-size:1.8rem; font-weight:bold; color:#1E3A8A;">{total_leads}</span></div>', unsafe_allow_html=True)
    with col2:
        st.markdown(f'<div class="card"><strong>Emails Extracted</strong><br><span style="font-size:1.8rem; font-weight:bold; color:#10B981;">{emails_found} ({int(emails_found/total_leads*100) if total_leads else 0}%)</span></div>', unsafe_allow_html=True)
    with col3:
        st.markdown(f'<div class="card"><strong>Phone Numbers</strong><br><span style="font-size:1.8rem; font-weight:bold; color:#3B82F6;">{phones_found} ({int(phones_found/total_leads*100) if total_leads else 0}%)</span></div>', unsafe_allow_html=True)
    
    st.markdown("---")
    
    # Sorting and Category Filters row
    col_filter, col_sort = st.columns([2, 1])
    
    with col_filter:
        categories_available = ["All"] + list(df["Category"].unique())
        selected_category = st.selectbox("Filter by Construction Category:", categories_available)
    
    with col_sort:
        sort_by = st.selectbox("Sort Table By:", ["Company Name", "Category", "Google Rating", "Email Address", "Phone Number"])
    
    # Apply category filter
    if selected_category != "All":
        df_filtered = df[df["Category"] == selected_category]
    else:
        df_filtered = df
        
    # Apply sorting
    if sort_by == "Google Rating":
        # Sort rating numerically
        def extract_rating(r_str):
            try:
                return float(r_str.split(" ★")[0])
            except:
                return -1.0
        df_filtered["_rating_val"] = df_filtered["Google Rating"].apply(extract_rating)
        df_filtered = df_filtered.sort_values(by="_rating_val", ascending=False).drop(columns=["_rating_val"])
    else:
        df_filtered = df_filtered.sort_values(by=sort_by, ascending=True)
        
    st.markdown(f"**Showing {len(df_filtered)} leads** ({selected_category}):")
    
    # Interactive Data Table
    st.dataframe(
        df_filtered,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Company Name": st.column_config.TextColumn("Company Name", width="medium"),
            "Category": st.column_config.TextColumn("Category", width="small"),
            "Phone Number": st.column_config.TextColumn("Phone Number", width="small"),
            "Email Address": st.column_config.TextColumn("Email Address", width="medium"),
            "Website": st.column_config.LinkColumn("Website", width="small"),
            "Address": st.column_config.TextColumn("Address", width="medium"),
            "Google Rating": st.column_config.TextColumn("Rating", width="small")
        }
    )
    
    # Export Actions
    st.markdown("### Export Leads")
    col_csv, col_xlsx, _ = st.columns([1, 1, 3])
    
    csv_data = df_filtered.to_csv(index=False).encode('utf-8')
    with col_csv:
        st.download_button(
            label="📥 Export as CSV",
            data=csv_data,
            file_name=f"commercial_construction_{search_query.replace(' ', '_')}.csv",
            mime='text/csv'
        )
        
    with col_xlsx:
        # Excel export
        try:
            import io
            buffer = io.BytesIO()
            with pd.ExcelWriter(buffer, engine='openpyxl') as writer:
                df_filtered.to_excel(writer, index=False, sheet_name='Construction Leads')
            st.download_button(
                label="📊 Export as Excel",
                data=buffer.getvalue(),
                file_name=f"commercial_construction_{search_query.replace(' ', '_')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
        except Exception as e:
            st.write("Install `openpyxl` for Excel export.")
else:
    st.info("Enter a commercial construction search query in the sidebar and click 'Run Search & Scraping' to begin.")
