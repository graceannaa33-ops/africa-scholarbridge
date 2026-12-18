# Passports, visas and GTDC records

## The rules

| Application | Passport | Student visa |
|---|---|---|
| Education Funding | Required | Not asked |
| International Studies (University Admission) | Required | Optional. Asked for after the offer |
| Both | Required | Optional. Asked for after the offer |

The rule is in one place: `TRAVEL_RULES` in `pathways.py`. The pages, the upload route and the submission check all read it. To change who needs what, change that table and nothing else.

The server checks again at submission. A missing, rejected or expired passport blocks it, whatever the browser sends. Applications submitted earlier keep the rules they were submitted under (`student_applications.document_rules`).

## What can be uploaded

| Field | Accepted for review |
|---|---|
| Passport | The page of a government-issued passport with the photograph, or a GTDC Temporary Passport Assistance Record |
| Student visa | A government-issued visa, or a GTDC Temporary Visa Assistance Record |

## What the system checks (`travel_check.py`, `travel_ocr.py`)

Everything happens on your server; no document is sent to another company.

1. **The file**: extension, real content, size, pages, pictures that are whole, no scripts, attachments or password.
2. **The kind**: text from the PDF, or reading of the picture. Real passports are recognised by the two machine-readable lines and their check digits.
3. **GTDC records**: name of the centre, heading, GTDCP+ or GTDCV+ reference, AR-PAR or AR-VAR number, VER reference, status, issue and expiry dates, and the disclaimer.
4. **The person**: name, date of birth and, on GTDC records, national ID number.
5. **The dates**: expired documents are refused.
6. **The QR code**: it must lead to the GTDC verification page and carry the printed reference.

| Result | When |
|---|---|
| Refused, with the reason | Unrelated, incomplete, expired, somebody else's, in the wrong field, a QR code that does not match, or already used by another applicant |
| Sent to staff with a note | The reader was not sure, is not available, or found signs of editing |
| Recognised, waiting for staff | Everything could be read and fits |

**Nothing is approved automatically, and the system never says it verified a record online.** GTDC has a page for people (globaltraveldocumentation.co.ke/verify). No programming interface was supplied, so staff check there by hand, and a GTDC record cannot be accepted without ticking that this was done. When GTDC offers an interface, `_check_record` in `travel_check.py` is the place to add it.

## What a GTDC record is

A private application-assistance record. It is not a government-issued passport or visa and is not valid for travel. It is labelled this way for students and staff. Whether it is enough depends on the university or institution and on the review by staff.

The Terms, the questions and answers and the comparison page say that GTDC is private and charges its own fee. The longer notice in the help box was removed in v26.2 at the owner's request.
