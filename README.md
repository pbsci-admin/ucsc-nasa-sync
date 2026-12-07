# ucsc-nasa-sync

Sync open NASA STEM Gateway opportunities into a WordPress (CampusPress) custom post type.

## Run locally (Git Bash on Windows)
    python -m venv .venv && . .venv/Scripts/activate    # macOS/Linux: .venv/bin/activate
    pip install -r requirements.txt
    playwright install chromium                          # Linux: add --with-deps
    set -a; . ./.env; set +a                             # .env holds WP_URL, WP_USER, WP_APP_PASSWORD
    python check_wp.py                                   # read-only setup check
    python sync.py                                       # dry run: out/opportunities.csv, out/plan.csv
    python sync.py --apply --limit 1                     # create one draft
    python sync.py --apply                               # full sync

Never commit `.env`.

## How the sync behaves
- Listings come from the search request that the NASA explore page makes itself.
- Posts are matched on the `source_id` field. Posts without one are never touched.
- `sync.py` creates drafts unless `--new-status publish` is given. The GitHub workflow publishes.
- Changed listings overwrite the title, content, fields and terms, including manual edits.
  The post status is left alone.
- Listings that disappear from NASA are moved to draft. Nothing is deleted.
  A post moved to draft is not republished automatically if its listing returns.
- Trashed posts are not recreated, as long as they are still in the trash.
- The post body holds only the description. The deadline (`close_date`), NASA link (`source_url`)
  and credit (`source_credit`) are custom fields for the theme or FacetWP template to display.
- Pictures are not copied to WordPress. `image_url` points at the copy hosted by NASA, and
  `image_alt` comes from `config/image-alt.json`, keyed by NASA's file name. A new NASA picture
  gets the default image until it is described there; the run shows a warning naming it.
  File names under `use_default` always get the default image, without a warning.
- Writes are spaced three seconds apart. Refused requests (HTTP 429) are retried after a wait, as are
  dropped connections for reads, updates and terms. A dropped post creation is picked up by the next run.
- Education levels are reduced to `K-12`, `Undergraduate` and `Graduate & Postdoctoral`.
- `last_synced` is the last time the sync wrote that post.
- Safety stop: nothing changes if NASA returns very few listings, or many posts with a
  future deadline vanish at once. `--force` overrides it.

## WordPress setup
- Post type `opportunity` (REST base `opportunity`), "Show in REST API" on, supports title and editor.
- Taxonomies `opportunity-type` and `education-level`, REST on.
- ACF > Tools > Import `config/acf-opportunity.json`.

## GitHub Actions
- Secrets `WP_URL`, `WP_USER`, `WP_APP_PASSWORD`
  (Settings > Secrets and variables > Actions). No quotes around the password there.
- Actions > sync > Run workflow. The default mode is a dry run; the CSVs are attached to the run.
- It also runs nightly at 10:00 UTC and applies changes. To pause it, remove `schedule` from
  `.github/workflows/sync.yml` or disable the workflow in the Actions tab.

## Notes
- The WordPress host drops the default `python-requests` User-Agent, so the scripts send `stem-sync/0.1`.
- The NASA server omits an intermediate TLS certificate. Chromium has coped with this locally.
  If it reports a certificate error elsewhere, add `certs/sectigo-dv-r36-intermediate.pem` to the
  trust store. Never disable verification.
- `discover.py` records the page's data requests, for debugging if NASA changes the site.
- Before publishing listings, check NASA's terms. Credit NASA STEM Gateway; do not use the NASA logo.
