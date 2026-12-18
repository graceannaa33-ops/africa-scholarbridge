# University directory: sources and limits

`data/universities_worldwide.json` (version 2026-12-16.1) holds 7,370 institutions in 193 countries and territories. No record was written from memory.

| Source | What it supplied | Records |
|---|---|---|
| Research Organization Registry (ROR) v2.17, 14 Dec 2026, CC0 | Name, city, website, founding year, registry number | 7,329 |
| University Domains List (Hipo), MIT licence | Second check that the institution and its website match | 5,492 |
| European Tertiary Education Register (ETER) | Second check; subject areas taught | 1,397 |
| US Department of Education, IPEDS 2023–24 | Admission page, financial-aid page, degree levels, programmes, awards to international students | 817 |
| German Rectors' Conference register (Hochschulkompass) | Public/private status; right to award doctorates | 328 |
| Australian Government CRICOS register | Degree levels and courses open to international students | 45 |

ROR came from its official GitHub repository. IPEDS, CRICOS, ETER and Hochschulkompass were read from copies published on GitHub, because the registers' own sites could not be reached from the build environment. Credit the registers if you republish the data, and check the ETER and Hochschulkompass terms before any use beyond this directory.

## Rules used
- Two pieces of evidence for each institution (a second register, or a restricted academic web domain in Africa). US records without a ROR match rely on IPEDS alone (41). 46 well-known institutions found only in ROR were accepted individually.
- Hospitals, departments, schools, branch campuses, civil-service and police academies were left out.
- The US list contains public and non-profit institutions that made at least 20 bachelor's, master's or doctoral awards to international students in 2023–24.
- Missing information stays empty and the page says so. Nothing is estimated.

## What is confirmed for how many universities
Official website: 7,370. Subject areas: 2,259. Degree levels: 946. Programme list: 862. Admission page: 814. Scholarship page: 813.
Detailed records are mainly in the USA, Australia, Germany and (subjects only) the rest of Europe. Fill the gaps in **Admin → Universities**: filter by "Admission page to add", or download the CSV, complete it and import it.

Guinea-Bissau has no record that met the rules.

A listing is not an accreditation. Registers can lag behind closures and mergers, and links were not opened one by one. Use **Deactivate** to hide a record; it is never deleted.

University of Adelaide: merged into Adelaide University (ROR). The old record is kept, and hidden only if no application uses it.

## Logos and pictures
None are included: logos and campus photographs belong to the universities or photographers. Upload them in the edit form when you have permission.
