# Texas & Remote Job Tracker (v2)

## What's New in v2
- **Pulls ALL City of Dallas Roles:** Removed corporate keyword filtering for City of Dallas (`pull_all=True`, up to 300 roles) and added an automatic Playwright fallback if the Workday API returns 0 postings.
- **Fixed Tech Filter:** Switched `is_excluded_tech_role()` to whole-word matching so municipal titles containing *Audit*, *Transit*, *Permit*, or *Unit* are no longer accidentally excluded by `"it "`.
- **Workday JSON Headers:** Added explicit `Content-Type: application/json` headers to Workday API requests.

## How to Update Your GitHub Repo
1. Unzip `texas-job-tracker-v2.zip`.
2. In your GitHub repo, click **Add file -> Upload files**, drag `job_tracker.py` in to overwrite the old version, and click **Commit changes**.
3. Go to **Actions -> Daily Texas & Remote Job Tracker -> Run workflow**.
