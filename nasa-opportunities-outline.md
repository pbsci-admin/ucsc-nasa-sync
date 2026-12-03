# NASA STEM Gateway opportunities on a CampusPress site: proposed setup

## What I checked (2026-12-03)
- The site is Salesforce Experience Cloud. The page HTML is an empty app shell; listings load with JavaScript.
- robots.txt allows crawling and publishes a sitemap. The course-offering sitemaps (apparently the opportunities) hold about 26,000 URLs, many probably closed, plus a weekly file with 149.
- I found no public API or export.
- The server omits an intermediate TLS certificate. A script must add that certificate (do not turn verification off).
- CampusPress's public plugin list includes Custom Post Type UI, ACF PRO, Advanced WordPress Importer (XML import as an API service), Advanced Tables and a JSON feed. WP All Import is not listed. Gravity Forms is not listed there, but you have it.

## Not yet verified
- Which request returns the listing data, and which fields it has.
- Whether your CampusPress site allows REST API writes / Application Passwords.

## Architecture
    Scheduler (external) -> Scraper -> Normalize + diff -> WordPress (custom post type) -> Search page

CampusPress is unlikely to let you run a scraper, so run it elsewhere.

### 1. Scraper
- Python + Playwright (headless browser). Load the explore page and capture the JSON the page itself requests. Prefer that over parsing HTML.
- Use the sitemap and its lastmod dates to detect new or changed records.
- Import only open opportunities. Throttle (about 1 request/second) and identify the bot generically.

### 2. Local database
- SQLite, keyed on the Salesforce record ID in each URL.
- Store a content hash so only changes are sent to WordPress.

### 3. WordPress content model
- Custom post type `opportunity` (CPT UI), with "Show in REST API" on.
- ACF fields: source_id, source_url, type, location, grade level, open date, close date, last_synced. Enable REST for the field group.
- Taxonomies: type, education level, location.

### 4. Getting data in (pick after testing)
- A. Push (preferred): the scraper creates/updates posts through the REST API using an Application Password for a dedicated low-privilege user (Editor or less).
- B. Pull/import: the scraper produces a CSV/XML file. Ask CampusPress to enable Advanced WordPress Importer or WP All Import (scheduled import).
- C. Gravity Forms: REST API v2 submits entries and the Advanced Post Creation add-on turns them into posts. More moving parts, and updating existing posts is awkward. Last resort for syncing; better for letting people suggest opportunities.

### 5. Schedule
- Daily is plenty. Options: GitHub Actions cron (free tier, easy to hand off), an institutional server, or a Docker container on a home server for prototyping.
- For an organizational site, avoid depending long term on one person's hardware.

### 6. Upkeep
- Closed or vanished listings: set to draft, do not delete.
- Safety stop: if a run returns zero or far fewer records than last time, change nothing and send an alert.
- Show "Source: NASA STEM Gateway", a link to the original to apply, and the last-updated date.

## Permission and policy
- robots.txt allowing crawling is not the same as permission to republish. Check the site terms, and consider emailing NASA's Office of STEM Engagement (they may offer a feed).
- Do not use the NASA logo or imply endorsement. Do not collect applicant data.

## Questions for CampusPress
1. Are REST API writes and Application Passwords allowed on our site?
2. Can CPT UI and ACF PRO be enabled, with REST exposure?
3. If not REST: can you enable Advanced WordPress Importer or WP All Import with scheduled runs?
4. Any rate limits or firewall rules for automated requests? Any content volume limits?

Quick self-check: open https://YOURSITE/wp-json/ and look for "application-passwords" under "authentication". In your user profile, look for an "Application Passwords" section.

## Phases
1. Proof of concept: capture the data and produce a CSV (no WordPress access needed).
2. Create the post type and fields; import a small sample by hand.
3. Automate sync, schedule and alerts.
4. Build the search/filter page.

## Sources
- https://stemgateway.nasa.gov/robots.txt
- https://stemgateway.nasa.gov/public/s/sitemap.xml
- https://campuspress.com/plugin-list/
- https://docs.gravityforms.com/
