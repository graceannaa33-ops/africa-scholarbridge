"""Search engine metadata: titles, descriptions, canonical addresses, structured data, sitemap.xml and robots.txt.

Only the pages listed in PAGES and DETAIL_PAGES may be indexed. Every other page (accounts, applications, documents,
administration, login, registration) is marked "noindex" and is never in the sitemap.
"""
import os
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

NAME = "Africa ScholarBridge"


def site_url():
    """The public address, without a slash at the end. Set SITE_URL only when the domain changes."""
    value = (os.environ.get("SITE_URL") or "").strip().rstrip("/")
    return value if urlsplit(value).scheme in ("http", "https") and urlsplit(value).netloc else "https://africascholarbridge.co.ke"


def site_host():
    return urlsplit(site_url()).hostname


# endpoint: (title, description). Titles are kept near 60 characters and descriptions near 155.
PAGES = {
    "index": ("Africa ScholarBridge | Study Abroad & Scholarships for Africans",  # owner's choice, 21 Dec 2026 (v27.5)
              "Explore international universities, scholarships and education funding opportunities for African students with Africa ScholarBridge. Discover study opportunities and manage your applications."),
    "universities": ("Universities Abroad for African Students | Africa ScholarBridge",
                     "Search universities in 190+ countries and territories by name, country, degree level and subject, then apply for a place through one Africa ScholarBridge account."),
    "university_countries": ("Study Destinations by Country | Africa ScholarBridge",
                             "Countries where Africa ScholarBridge lists universities with published study details: degree levels, subject areas, cities and open scholarships."),
    "scholarships": ("Open Scholarships for African Students | Africa ScholarBridge",
                     "Scholarships open now to African students, for undergraduate, master's and PhD study abroad. See who can apply, what each one covers and the documents to prepare."),
    "scholarship_providers": ("Scholarship Providers for African Students | Africa ScholarBridge",
                              "Governments, universities, foundations and organisations that offer scholarships to African students, with their study levels and how to apply."),
    "opportunities": ("Education Funding for African Students | Africa ScholarBridge",
                      "Request support with tuition, accommodation, learning materials and living costs. See the two yearly funding cycles, what you need and how approved funding is paid."),
    "how_it_works": ("How to Apply for University and Funding | Africa ScholarBridge",
                     "How Africa ScholarBridge works: four steps from account to decision, what each application needs, and what happens to a university or funding application."),
    "compare_applications": ("University, Funding or Both: What You Need | Africa ScholarBridge",
                             "Compare the three applications: Education Funding, University Admission, or Both. See the documents, passport and visa requirements and stages of each one."),
    "apply_pathway": ("Apply for University, Funding or Both | Africa ScholarBridge",
                      "Start a free application for university admission abroad, education funding, or both together. Your personal and academic details are entered only once."),
    "about": ("About Us: Our Mission for African Students | Africa ScholarBridge",
              "Africa ScholarBridge is a privately operated platform that helps African students reach international universities, scholarships and education funding."),
    "guides": ("Application Guides for African Students | Africa ScholarBridge",
               "Guides for African students applying to universities abroad and for education funding: documents, passports and visas, deadlines, payments and account safety."),
    "contact": ("Contact Us | Africa ScholarBridge",
                "Ask the Africa ScholarBridge team about universities, scholarships, education funding, your application or a technical problem."),
    "scam_alerts": ("Scholarship Scam Alerts and How to Report | Africa ScholarBridge",
                    "Learn the warning signs of fake scholarships, agents and application fees that target African students, and report a suspicious opportunity."),
    "privacy": ("Privacy Policy | Africa ScholarBridge",
                "What personal information Africa ScholarBridge collects from students, why it is needed, who can see it and how it is protected."),
    "terms": ("Terms of Use | Africa ScholarBridge",
              "The terms for using Africa ScholarBridge: applications, funding, documents, passports and visas, and your responsibilities as an applicant."),
}
DETAIL_PAGES = ("university_detail", "scholarship_detail", "scholarship_provider", "university_country")
# Same page, several addresses: the one search engines should keep.
SAME_AS = {"funding": "opportunities"}
TRAIL = {"university_detail": "universities", "university_country": "universities", "scholarship_detail": "scholarships", "scholarship_provider": "scholarship_providers"}
TRAIL_NAMES = {"universities": "Universities", "scholarships": "Scholarships", "scholarship_providers": "Scholarship Providers", "opportunities": "Education Funding",
               "how_it_works": "How It Works", "about": "About Us", "guides": "Guides", "contact": "Contact", "compare_applications": "What You Need",
               "university_countries": "Study Destinations"}
TITLE_LIMIT = 65  # longer titles are usually cut off in search results
SUFFIX = " | " + NAME


def fit_title(*cores):
    """The first wording that fits with the brand; otherwise the first that fits without it; otherwise the shortest."""
    for core in cores:
        if len(core + SUFFIX) <= TITLE_LIMIT:
            return core + SUFFIX
    for core in cores:
        if len(core) <= TITLE_LIMIT:
            return core
    return min(cores, key=len)


def shorten(text, limit=158):
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0].rstrip(",;:. ") + "…"


def metadata(request, url_for, page=None):
    """What the page header needs. ``page`` is given by detail pages: {"title", "description", "name", "image"}."""
    endpoint = SAME_AS.get(request.endpoint, request.endpoint)
    public = (endpoint in PAGES or endpoint in DETAIL_PAGES and bool(page)) and request.method in ("GET", "HEAD")
    if not public:
        return {"public": False}
    page = page or {}
    title, description = PAGES.get(endpoint, (None, None))
    path = url_for(endpoint, **(request.view_args or {})) if endpoint != "compare_applications" else \
        url_for(endpoint, slug=(request.view_args or {}).get("slug") or "admission")
    number = request.args.get("page", "")
    canonical = site_url() + path
    # Pages 2, 3, ... of the plain university list are pages of their own; searches and filters belong to the first page.
    if endpoint in ("universities", "university_country") and number.isdigit() and int(number) > 1 and set(request.args) == {"page"}:
        canonical += f"?page={int(number)}"
        if endpoint == "universities":
            title = fit_title(f"{title.split(' | ')[0]}, Page {int(number)}", f"Universities, Page {int(number)}")
            description = f"Page {int(number)}. " + description
        else:  # a country page: the view gives its own title and description
            page = dict(page, title=fit_title(f"{page['name']}, Page {int(number)}", f"{page['short']}, Page {int(number)}"),
                        description=f"Page {int(number)}. " + page["description"])
    if endpoint == "compare_applications":  # three addresses that open on a different application type
        kind = {"funding": "Education Funding", "both": "Funding and University Together"}.get((request.view_args or {}).get("slug"), "University Admission")
        title, description = fit_title(f"{kind}: What You Need to Apply", f"{kind}: What You Need", f"{kind.replace(' Together', '')}: What You Need"), f"{kind}: documents and steps. " + description
        description = shorten(description, 160)
    crumbs = [("Home", site_url() + "/")]
    if endpoint in TRAIL:
        crumbs.append((TRAIL_NAMES[TRAIL[endpoint]], site_url() + url_for(TRAIL[endpoint])))
        crumbs += [(name, site_url() + path) for name, path in page.get("parents", ())]  # e.g. the country of a university
        crumbs.append((page.get("crumb") or page.get("name") or page["title"], canonical))
    elif endpoint in TRAIL_NAMES:
        crumbs.append((TRAIL_NAMES[endpoint], canonical))
    return {"public": True, "title": page.get("title") or title, "description": shorten(page["description"], 160) if page.get("description") else description, "canonical": canonical,
            "image": site_url() + (page.get("image") or "/static/images/social-card.jpg"), "own_image": bool(page.get("image")),
            "type": "website", "crumbs": crumbs if len(crumbs) > 1 else []}


def structured_data(meta, founded_year=None, email=None):
    """Schema.org description of the page. Africa ScholarBridge is described as an organisation that runs a website: it is
    not a university, a government office or a scholarship provider, so no such type is used."""
    if not meta.get("public"):
        return None
    root = site_url()
    organization = {"@type": "Organization", "@id": root + "/#organization", "name": NAME, "alternateName": ["Africa Scholar Bridge", "AfricaScholarBridge"],
                    "url": root + "/", "logo": {"@type": "ImageObject", "url": root + "/static/images/logo-512.png", "width": 512, "height": 512},
                    "description": "A privately operated platform where African students explore universities, scholarships and education funding, and manage their applications.",
                    "contactPoint": {"@type": "ContactPoint", "contactType": "customer support", "url": root + "/contact", "availableLanguage": "English"}}
    if founded_year:
        organization["foundingDate"] = str(founded_year)
    website = {"@type": "WebSite", "@id": root + "/#website", "name": NAME, "alternateName": "Africa Scholar Bridge", "url": root + "/",
               "inLanguage": "en", "publisher": {"@id": root + "/#organization"}}
    page = {"@type": "WebPage", "@id": meta["canonical"] + "#webpage", "url": meta["canonical"], "name": meta["title"], "description": meta["description"],
            "inLanguage": "en", "isPartOf": {"@id": root + "/#website"}}
    graph = [organization, website, page]
    if meta["crumbs"]:
        page["breadcrumb"] = {"@id": meta["canonical"] + "#breadcrumb"}
        graph.append({"@type": "BreadcrumbList", "@id": meta["canonical"] + "#breadcrumb", "itemListElement": [
            {"@type": "ListItem", "position": n, "name": name, "item": url} for n, (name, url) in enumerate(meta["crumbs"], 1)]})
    return {"@context": "https://schema.org", "@graph": graph}


def sitemap(entries):
    """``entries``: (path, last change or None). Addresses always use the public HTTPS address."""
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for path, changed in entries:
        changed = (changed or "")[:10]
        lines.append(f"<url><loc>{escape(site_url() + path)}</loc>" + (f"<lastmod>{changed}</lastmod>" if len(changed) == 10 else "") + "</url>")
    return "\n".join(lines + ["</urlset>"]) + "\n"


# Login and registration are not listed here on purpose: search engines must be able to read their "noindex" mark.
PRIVATE_PATHS = ("/admin", "/dashboard", "/my-dashboard", "/my-scholarships", "/my-admission", "/application$", "/application/", "/documents", "/academic-documents/",
                 "/travel-documents", "/profile", "/account/", "/messages", "/notifications", "/reset-password/", "/verify-email/", "/api/",
                 "/apply/start/", "/apply/education-funding", "/universities/*/apply", "/universities/*/select", "/scholarships/*/interest", "/opportunities/*/apply")


def robots():
    return "\n".join(["User-agent: *", "Allow: /", *("Disallow: " + p for p in PRIVATE_PATHS), "", f"Sitemap: {site_url()}/sitemap.xml", ""])
