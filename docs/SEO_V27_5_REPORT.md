# Africa ScholarBridge v27.5: SEO change report

Branch `seo/v27.5`, made from `release/v27.4` (a7906a0, v27.4.1). Built on 21 December 2026 and **not merged or deployed**.
Search Console, production data and DNS were not touched. No indexing was requested.

## 1. Starting point (Search Console, 20 December 2026)

| Item | Finding |
|---|---|
| Property | `https://africascholarbridge.co.ke/` (URL prefix), reachable through Markifact |
| Clicks, impressions, queries | None yet, in web or image search. Google first crawled the site on 20 December 2026 |
| Sitemap | `sitemap.xml` read on 20 December: 2,357 addresses, 0 errors, 0 warnings |
| Indexed (48 addresses inspected) | 4: Home, How It Works, Scam Alerts, Terms. The other 44 were "unknown to Google" (not yet visited) |
| Canonicals | Google agreed with the site's canonical on all 4 indexed pages |
| PageSpeed (mobile, homepage) | Performance 99, Accessibility 100, Best Practices 100, SEO 100 |

So the work focuses on helping Google **find** pages and on page quality, not on fixing rankings.

## 2. What changed (approved items 1 to 5)

### 2.1 Country pages (new addresses only)
* `/universities/countries`: **Study destinations**, the countries with a page, grouped by continent.
* `/universities/country/<country>` (for example `/universities/country/germany`): one page per country with at least
  **10 universities with published study details** (degree levels, subject areas or programmes). That gives **30 countries**.
* Each page shows only counts made from the records: number of universities and cities, degree levels, subject areas,
  institution types, cities with the most universities, open scholarships for that country, and every university of
  the country in pages of 48 (`?page=2`, ...). Each page names itself as its canonical address.
* African countries have no page yet: none of the 1,016 African universities has degree levels, subjects or programmes
  recorded. They get a page by themselves once 10 universities of the country have such details (no code change needed).
* A country below the threshold, an unknown country or a page number outside the list answers **404** with `noindex`.

### 2.2 Internal links
* Homepage, Featured universities: **Popular study destinations** (12 country pages) and **All study destinations**.
* University directory: a **Study destinations** block (all 30), and when filtered on a country with a page, a link to it.
* University page: the breadcrumb's country links to the country page (where one exists, otherwise the filtered
  directory, as before). **More in [country]** is now shown on phones too and ends with **All universities in [country]**.
  The structured breadcrumb (JSON-LD) now reads Home > Universities > Country > University.

Clicks from the homepage to the 2,264 university pages in the sitemap (measured by following every public link):

| | Before | After |
|---|---|---|
| Within 3 clicks | 86 | **2,222** |
| 4 to 10 clicks | 527 | 1 |
| More than 10 clicks | 1,651 | 41 |
| Median | 22 clicks | **3 clicks** |

The 41 still far away are in countries with fewer than 10 detailed universities. African universities: unchanged (median 18).

### 2.3 Page numbers that do not exist
`/universities?page=N` beyond the last page, or below 1, now answers **404** with `noindex` and no canonical
(before: the last page, with a canonical of its own). `?page=abc` still shows the first page. Same rule on country pages.

### 2.4 Titles
Rule: keep " | Africa ScholarBridge" when the title still fits in 65 characters; otherwise keep the page's own name
without the brand. Applied to university, scholarship, provider, comparison and list pages.

| Sitemap pages | Before | After |
|---|---|---|
| Titles over 65 characters | 1,279 | 19 (names that are long on their own) |
| Of those, ending in " \| Africa ScholarBridge" | 1,278 | 0 |
| Duplicate titles | 0 | 0 |
| Descriptions cut mid-sentence ("…") | 1,118 | 59 (scholarship and provider pages; no university page) |

Two fixed titles were shortened: Universities ("Universities Abroad for African Students") and the three
"What You Need" comparison pages. The homepage title became Option B after your approval (see section 5).

### 2.5 University pages
* New **"[University] at a glance"** box at the top of the main column, built only from the record: location, country,
  type, founded, degree levels, number of programmes listed, subject areas. A line is left out when the value is not
  recorded; nothing is estimated. Type and Founded moved from "About" into this box; "Degree levels: Not confirmed yet"
  still shows when levels are missing.
* Meta descriptions are built from whole sentences (type, city, subjects, programmes, levels) and stop before 160
  characters instead of being cut.
* No links to university websites were added: the owner's v17 decision ("students apply here") stays, and its test passes.
* Unchanged: admission requirements text, the passport and visa sentence, How it works, application buttons, dates note.

Unique text per university page (words not shared with 5 % or more of other university pages, sample of 700):

| | Before (median) | After (median) |
|---|---|---|
| Pages in the sitemap | 51 | 80 |
| Pages outside the sitemap | 38 | 52 |

## 3. Audit of the 4,090 non-African university pages outside the sitemap (item 6)

**No `noindex` was added.** These pages stay as they are: open to Google, not in the sitemap.

| Measure | Result |
|---|---|
| Pages | 4,090 (Asia 2,584, South America 567, Europe 533, North America 385, Oceania 21) |
| Largest countries | Japan 469, India 322, China 300, South Korea 184, Russia 179, Indonesia 178, Brazil 157 |
| Data on every page | Name, city, country, one-line description, data source |
| Founded year / institution type | 4,032 / 82 |
| Degree levels, subjects, programmes, international facts | None (that is why they are outside the sitemap) |
| Total words (median) | about 305 |
| Unique words (median, min to max) | 52 (23 to 83) after v27.5; 38 before |
| Duplication | The description follows one pattern ("Public university in City, Country, founded in YEAR."); the rest of the page is shared text |
| Well-known names among them | 34 featured or curated, for example McGill, McMaster, Dalhousie, Carleton, Concordia, King Saud, Istanbul University |
| In a country that now has a page | 357 (now 1 to 3 clicks from the homepage) |

Examples (after v27.5):

| Address | Data recorded | Unique words |
|---|---|---|
| `/universities/1941` AKAD University, Germany | Type, founded 1959, city | 68 |
| `/universities/1948` Alanus University, Germany | Type, founded 1973, city | 63 |
| `/universities/2003` Eberswalde University for Health Professions, Germany | Type, city | 54 |
| `/universities/3049` Al Rasheed University College, Iraq | City only | 46 |
| `/universities/3050` Al-Ayen Iraqi University, Iraq | City only | 42 |

**Proposed indexing decision (for your approval, not implemented):**

| Group | Pages | Proposal |
|---|---|---|
| Featured or curated (well-known) | 34 | Keep indexable. Add their details first |
| In a country with a page | 357 | Keep indexable: now well linked |
| Founded year and/or type recorded | about 3,700 others | Keep indexable, outside the sitemap. Decide after 6 to 8 weeks of Search Console data |
| City only | 51 | Keep for now; first candidates if Google reports many "Crawled, currently not indexed" |

A `noindex` decision is best made from Search Console's **Pages** report ("Crawled – currently not indexed",
"Discovered – currently not indexed") once Google has visited the site for some weeks. Adding details (degree levels,
subjects) from the registers already used would move a page into the sitemap automatically.

## 4. Sample pages, before and after

| Address | Before | After |
|---|---|---|
| `/` | Title unchanged; no country links | Title unchanged; 12 country links + All study destinations |
| `/universities` | "Universities Worldwide for African Students \| Africa ScholarBridge" (66) | "Universities Abroad for African Students \| Africa ScholarBridge" (63); 30 country links |
| `/universities/country/germany` | 404 | 200, "Universities in Germany \| Africa ScholarBridge", 348 universities over 8 pages |
| `/universities/1` University of Melbourne | Description cut after "Study information for…" | "University of Melbourne: public university in Melbourne, Australia. Subjects include Agriculture, Forestry & Veterinary, Arts & Humanities." (complete sentences) |
| `/universities/6579` Daybreak University | "Daybreak University, United States of America \| Africa ScholarBridge" (69) | "Daybreak University \| Africa ScholarBridge" (42) |
| `/universities/2145` RPTU Kaiserslautern-Landau | Title 70 characters, description cut | Title 60, complete description |
| `/applications/compare/both` | "Funding and University Together: What You Need to Apply \| Africa ScholarBridge" (79) | "Funding and University: What You Need \| Africa ScholarBridge" (60) |
| `/universities?page=309` | 200, a copy of page 308 | 404, noindex |

Screenshots (desktop 1280 px and phone 390 px): Heidelberg University before and after, Germany country page,
Study destinations, homepage destinations. Automated accessibility check (axe, WCAG 2.1 AA): no problems; no page
wider than the screen; no browser errors.

## 5. Homepage title: Option B approved on 21 December 2026 and applied

| | Title | Length |
|---|---|---|
| Current (your text) | Africa ScholarBridge \| Scholarships, Education Funding & Global University Opportunities | 87 |
| Option A | Africa ScholarBridge \| Scholarships, Funding & Universities Abroad | 66 |
| Option B | Africa ScholarBridge \| Study Abroad & Scholarships for Africans | 63 |

The homepage description (196 characters) and the descriptions of Universities, Scholarships and Education Funding
(161 to 196) are also longer than Google usually shows. They were not changed because that was not in the approval.

## 6. Address and sitemap counts

| | Before | After |
|---|---|---|
| Sitemap addresses | 2,357 | 2,424 (+1 Study destinations, +66 country list pages: 30 first pages and 36 further pages) |
| Existing addresses removed or changed | | **None**. Every earlier sitemap address is still listed |
| New indexable addresses | | 67 |
| Addresses that now answer 404 | | University list pages beyond the last (`?page=309` and higher, `?page=0` and lower) |
| robots.txt | | Unchanged |
| Google/Bing verification tags | | Unchanged (`GOOGLE_SITE_VERIFICATION`, `BING_SITE_VERIFICATION`; tested on the new pages too) |

## 7. Not touched
Passport and visa requirements and texts, GTDC handling, applications and their workflows, accounts and sign-in,
staff roles, payments and funding safeguards, records, uploads, backups, OCR queue, `render.yaml`, environment
variables, Search Console settings, DNS.

## 8. Tests
Complete suite run on the final commit: see the summary in section 9. New file `tests/test_v275_seo.py` (17 tests).
Two existing expectations were changed because the behaviour was approved to change, and nothing else:

* `test_v16_worldwide.test_pagination_keeps_filters_and_shows_every_record_once`: a page beyond the list was expected
  to show the last page; it now must answer 404, and the real last page must still open.
* `test_v16_worldwide.test_hostile_and_unknown_values_are_harmless`: `page=-4` now answers 404 (still checked for
  injected script); the other four addresses must still answer 200.

## 9. Results
Full suite on the final commit, 21 December 2026: **514 tests, 514 passed, 0 failed, 0 skipped** (497 earlier + 17 new).
The messages printed during the run (emails that could not be sent, a missing letter file, a backup) come from tests
that check those failures on purpose; they appeared in v27.4.1 too.
