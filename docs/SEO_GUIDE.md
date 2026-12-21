# Google, Bing and the sitemap

The site is prepared for search engines. Being found still takes time: nobody can promise when pages appear or how high.

## What the site does

- Every public page has its own title, description, canonical address and sharing picture (`seo.py`).
- `https://africascholarbridge.co.ke/sitemap.xml` lists the public pages, open scholarships, providers and the universities with more than a name on their page. It updates itself.
- `https://africascholarbridge.co.ke/robots.txt` allows public pages and excludes accounts, applications and administration.
- Login, registration and every private page are marked "noindex". So are copies on Render's own address.
- Structured data describes Africa ScholarBridge as an organisation with a website. It is not described as a university, a government office or a scholarship provider.

## Google Search Console

1. Open https://search.google.com/search-console and sign in with the organisation's Google account.
2. **Add property → Domain**, enter `africascholarbridge.co.ke`.
3. Google shows a TXT record. Add it where the domain's DNS is managed, wait some minutes to some hours, then press **Verify**. Leave the record there.
   *Without access to DNS:* choose **URL prefix**, then **HTML tag**, copy only the code inside `content="…"`, set it in Render as `GOOGLE_SITE_VERIFICATION`, deploy, and press Verify.
4. **Sitemaps** → enter `sitemap.xml` → Submit. The status becomes "Success" after Google has read it.
5. **URL inspection** → enter `https://africascholarbridge.co.ke/` → **Request indexing**. Do the same for Universities, Scholarships and Education Funding.

## Bing Webmaster Tools

1. Open https://www.bing.com/webmasters and sign in.
2. **Import from Google Search Console** is quickest. Or add the site and use the HTML tag: put the code in `BING_SITE_VERIFICATION`.
3. **Sitemaps → Submit sitemap**: `https://africascholarbridge.co.ke/sitemap.xml`.

## Every month

- Search Console → **Pages**: why pages are not indexed. "Excluded by noindex" is right for login and registration.
- **Core Web Vitals** and **HTTPS**: should show no problems.

## What helps most from here

1. Links from other sites: schools, student groups, news, your social media pages.
2. Texts written by you: guides about studying in one country or preparing one document.
3. Real photographs and a clear contact address.
4. University pages with your own information. Many hold little more than public data, and search engines often leave such pages out.

Do not buy links or repeat search words without need; both can lower the site's position.

## Readiness check of 18 December 2026

Checked on a copy of the site on a test computer, not on the live domain.

| Point | Result |
|---|---|
| Links | 900 addresses followed from the homepage: no broken link |
| Titles, descriptions, canonical addresses, sharing data, structured data | Present and valid on all of the roughly 700 public pages opened |
| Headings | One main heading on each |
| Sitemap | 2,357 addresses. All fixed pages and a sample of the others open and may be indexed (automated test) |
| robots.txt and private pages | Accounts, applications, letters and administration are excluded (automated test) |
| Name | "Africa ScholarBridge" and "Africa Scholar Bridge" are both on the homepage |
| Corrected in v27 | Descriptions of universities and scholarships were up to 200 characters and would be cut off in results; now at most 160. The three comparison pages had the same title; each has its own |
| Left as it is | The homepage title and description are the texts you supplied. They are longer than Google usually shows |
| Left as it is | Some long university names make titles over 70 characters |
| Only on the live site | Core Web Vitals, HTTPS, Search Console and Bing |

## Country pages (v27.5)

- `/universities/countries` lists the study destinations; `/universities/country/<country>` shows one country.
- A country gets a page by itself once at least 10 of its universities have degree levels, subject areas or programmes recorded (`directory.COUNTRY_PAGE_MIN`). Today that is 30 countries; no African country yet.
- Every number on a country page is counted from the directory. Country pages and their further pages are in the sitemap.
- A page number outside a list, and a country without a page, answer "not found" (404) and are never indexed.
- Titles keep " | Africa ScholarBridge" only when the whole title fits in 65 characters (`seo.fit_title`).
- Details and measurements: `docs/SEO_V27_5_REPORT.md`.
