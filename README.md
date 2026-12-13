# Texas & Remote Job Tracker (Public Edition)

Automated daily job tracker for **14 employers** filtered specifically to **Texas** and **US Remote** non-tech roles:
Arch, The Hartford, Cigna, Sun Life, **City of Dallas**, Chubb, **Chase (JPMC)**, Crum & Forster, Berkley, MetLife, MassMutual, **State Farm**, AXA XL, and The Hanover.

## Features
- **Sortable & Filterable Web Dashboard (`index.html`):** Click any column header to sort, search by keyword, or filter by Company, NEW, Leadership, Texas, or Remote.
- **Auto-Refreshing Data:** Automatically fetches `jobs_data.json` every 15 minutes (plus a manual **Refresh Now** button) and displays both the **Data Last Updated** and **Page Last Refreshed** timestamps in local time.
- **One-Click Excel Export (`texas_jobs_report.xlsx`):** Generates a styled Excel workbook with clickable links, frozen headers, and filters—accessible directly from the web dashboard without visiting GitHub.

## Setup Instructions (Repo Owner)
1. Create a new **Public** GitHub repository (check **Add a README file**).
2. Upload `job_tracker.py` and `requirements.txt` via **Add file -> Upload files**.
3. Open **Actions -> set up a workflow yourself**, name it `track_jobs.yml`, paste `.github/workflows/track_jobs.yml`, and commit.
4. Go to **Settings -> Secrets and variables -> Actions** and add `GEMINI_API_KEY` (and optional Slack/Gmail secrets).
5. Go to **Settings -> Pages**, set Branch to `main` and folder to `/ (root)`, and click **Save**.
6. Go to **Actions -> Daily Texas & Remote Job Tracker -> Run workflow**.

## Sharing with the End User (No GitHub Account Needed)
Send the recipient these two direct links:
- **Live Sortable Dashboard:** `https://<your-username>.github.io/<your-repo-name>/`
- **Direct Excel Download:** `https://<your-username>.github.io/<your-repo-name>/texas_jobs_report.xlsx`
