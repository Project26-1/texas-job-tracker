# Texas & Remote Job Tracker (v6)

## What's Fixed in v6
- **The Hanover:** Fixed the Dayforce portal URL from `/hanover/CANDIDATEPORTAL` to the live `/en-US/thg/ALLCAREERS` portal.
- **Crum & Forster + Berkley (iCIMS):** Added a full Playwright browser fallback (`fetch_icims_playwright`) that reads inside iCIMS's `icims_content_iframe` whenever HTTP requests hit `405`/`403` WAF blocks.
- **MetLife:** Switched to MetLife's official US filter (`12310=[116627]`) with `jobRecordsPerPage=25` pagination, date parsing (`DD-Mon-YYYY`), and a Playwright fallback.
- **City of Dallas:** Upgraded the Playwright browser context with a realistic desktop Chrome User-Agent, viewport, and `/CODCareers` entry URL.
