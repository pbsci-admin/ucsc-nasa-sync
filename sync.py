"""Sync open NASA STEM Gateway opportunities into the WordPress `opportunity` post type.

Dry run by default: writes CSV files to out/ and changes nothing. Use --apply to write.
"""
import argparse
import csv
import datetime as dt
import html
import json
import os
import pathlib
import re
import sys
import time
import urllib.parse

import requests
from playwright.sync_api import sync_playwright

NASA = "https://stemgateway.nasa.gov/public/s"
POST_TYPE = "opportunity"  # also the REST base
TYPE_TAX = "opportunity-type"
LEVEL_TAX = "education-level"
SOURCE_CREDIT = "Source: NASA STEM Gateway"
# The WordPress host drops requests that use the default python-requests User-Agent.
USER_AGENT = "stem-sync/0.1"
STATUSES = "publish,future,draft,pending,private,trash"
DATE_FIELDS = ("open_date", "close_date", "activity_start", "activity_end")
RETRY_WAITS = (15, 30, 60, 120)  # seconds to wait after a refused or dropped request
MIN_RECORDS = 20  # NASA listed 230 on 2026-12-03
OUT = pathlib.Path("out")


# ---------------------------------------------------------------- NASA

def is_search_request(response):
    return "/sfsites/aura" in response.url and "getSearchResults" in urllib.parse.unquote_plus(
        response.request.post_data or "")


def fetch_records():
    """Load the explore page and capture the search results the page itself requests."""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        with page.expect_response(is_search_request, timeout=120_000) as info:
            page.goto(f"{NASA}/explore-opportunities", wait_until="domcontentloaded", timeout=90_000)
        response = info.value
        sent = urllib.parse.parse_qs(response.request.post_data)
        body = response.json()
        browser.close()

    action_id = next(a["id"] for a in json.loads(sent["message"][0])["actions"]
                     if a.get("params", {}).get("method") == "getSearchResults")
    action = next(a for a in body["actions"] if a["id"] == action_id)
    if action["state"] != "SUCCESS":
        raise RuntimeError(f"NASA search request returned state {action['state']}")
    value = action["returnValue"]
    return value["returnValue"] if isinstance(value, dict) else value


def level_name(code):
    if code == "K":
        return "Kindergarten"
    return f"Grade {code}" if code.isdigit() else code


def level_group(name):
    """Parent term for an education level, or None if it has no group."""
    if name == "Kindergarten" or name.startswith("Grade "):
        return "K-12"
    if name.startswith("Undergraduate "):
        return "Undergraduate"
    if name in ("Graduate Master's", "Graduate Doctoral", "Post Doctoral"):
        return "Graduate & Postdoctoral"
    return None


def paragraphs(text):
    # "[" is encoded so that listing text can never run a WordPress shortcode.
    return "\n".join(f"<p>{html.escape(line.strip(), quote=False).replace('[', '&#91;')}</p>"
                     for line in text.splitlines() if line.strip())


def image_url(record):
    """Remote address of the listing's NASA-hosted picture, or "" if it has none."""
    found = re.search(r'<img[^>]+src="(/public/servlet/rtaImage\?[^"]+)"',
                      record.get("Engagement_Opening_Image__c") or "")
    return NASA.removesuffix("/public/s") + html.unescape(found[1]) if found else ""


def normalize(record):
    source_id = record["Id"]
    url = f"{NASA}/course-offering/{source_id}"
    close = record.get("RegistrationEndDate__c") or ""
    kind = (record.get("External_Engagement_Type__c") or "").strip()
    levels = [level_name(x.strip()) for x in (record.get("AcademicLevel__c") or "").split(";") if x.strip()]
    # Group terms come first so that they exist before their children are created.
    groups = list(dict.fromkeys(g for g in map(level_group, levels) if g))
    return {
        "source_id": source_id,
        "slug": source_id.lower(),
        "title": " ".join(record["Name"].split()),
        "content": paragraphs(record.get("ProjectDescription__c") or ""),
        "terms": {TYPE_TAX: [kind] if kind else [], LEVEL_TAX: groups + levels},
        "acf": {
            "source_id": source_id,
            "source_url": url,
            "source_credit": SOURCE_CREDIT,
            "image_url": image_url(record),
            "location": record.get("Searchable_State__c") or "",
            "open_date": record.get("RegistrationStartDate__c") or "",
            "close_date": close,
            "activity_start": record.get("hed__Start_Date__c") or "",
            "activity_end": record.get("hed__End_Date__c") or "",
            "activity_format": record.get("ActivityType__c") or "",
            "audience": record.get("EligibleApplicant__c") or "",
            "citizenship": record.get("CitizenshipRestriction__c") or "",
        },
    }


def write_csv(name, header, rows):
    OUT.mkdir(exist_ok=True)

    def safe(value):  # stop spreadsheet apps treating listing text as a formula
        value = str(value)
        return "'" + value if value[:1] in ("=", "+", "-", "@") else value

    with open(OUT / name, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows([safe(v) for v in row] for row in rows)


def export(items):
    keys = list(items[0]["acf"])
    write_csv("opportunities.csv", ["title", TYPE_TAX, LEVEL_TAX, *keys, "content"],
              [[i["title"], "; ".join(i["terms"][TYPE_TAX]), "; ".join(i["terms"][LEVEL_TAX]),
                *[i["acf"][k] for k in keys], i["content"]] for i in items])


# ---------------------------------------------------------------- WordPress

class WordPressError(RuntimeError):
    def __init__(self, message, response):
        super().__init__(message)
        self.response = response


class WordPress:
    def __init__(self, url, user, password, delay=3.0):
        if not url.startswith("https://"):
            sys.exit("WP_URL must start with https://")
        self.base = url.rstrip("/") + "/wp-json/wp/v2/"
        self.session = requests.Session()
        self.session.auth = (user, password)
        self.session.headers["User-Agent"] = USER_AGENT
        self.delay = delay
        self.last_write = 0.0

    def request(self, method, path, repeatable=None, **kwargs):
        # Reading, or updating something by its ID, is safe to repeat. Creating is not.
        if repeatable is None:
            repeatable = method != "POST" or "/" in path
        for wait in (*RETRY_WAITS, None):
            if method == "POST":  # space out every write, including new terms
                time.sleep(max(0.0, self.last_write + self.delay - time.monotonic()))
            try:
                # Redirects are refused: a redirected POST silently becomes a GET.
                r = self.session.request(method, self.base + path, timeout=60, allow_redirects=False, **kwargs)
            except (requests.ConnectionError, requests.Timeout) as exc:
                if not repeatable or wait is None:
                    raise
                print(f"connection problem ({type(exc).__name__}); retrying in {wait}s")
                time.sleep(wait)
                continue
            finally:
                if method == "POST":
                    self.last_write = time.monotonic()
            if r.status_code != 429 or wait is None:
                break
            # A 429 means the request was refused, so sending it again cannot duplicate anything.
            asked = r.headers.get("Retry-After", "")
            wait = min(max(wait, int(asked)), 300) if asked.isdigit() else wait
            print(f"rate limited; retrying in {wait}s")
            time.sleep(wait)
        if r.status_code >= 300:
            raise WordPressError(f"{method} {path}: HTTP {r.status_code} {r.text[:300]}", r)
        return r

    def get_all(self, path, **params):
        page, items = 1, []
        while True:
            r = self.request("GET", path, params={**params, "per_page": 100, "page": page})
            items += r.json()
            if page >= int(r.headers.get("X-WP-TotalPages", 1)):
                return items
            page += 1

    def missing_fields(self, names):
        """WordPress silently drops unknown fields, so confirm they all exist before writing."""
        schema = self.request("OPTIONS", POST_TYPE).json()["schema"]["properties"]
        known = (schema.get("acf") or {}).get("properties", {})
        return [n for n in names if n not in known]

    def posts(self):
        """Posts created by this sync, keyed by source ID. Posts without one are never touched."""
        found = {}
        for post in self.get_all(POST_TYPE, status=STATUSES, context="edit"):
            source_id = (post.get("acf") or {}).get("source_id")
            if not source_id:
                continue
            if source_id in found:
                print(f"warning: posts {found[source_id]['id']} and {post['id']} share source ID {source_id}")
                if post["status"] != "publish":
                    continue
            found[source_id] = post
        return found

    def terms(self, taxonomy):
        return {html.unescape(t["name"]).casefold(): t["id"] for t in self.get_all(taxonomy)}

    def create_term(self, taxonomy, name, parent=0):
        body = {"name": name, "parent": parent} if parent else {"name": name}
        # Repeating this is safe: WordPress refuses a duplicate name and returns the existing ID.
        try:
            return self.request("POST", taxonomy, repeatable=True, json=body).json()["id"]
        except WordPressError as exc:
            if exc.response.status_code == 400 and exc.response.json().get("code") == "term_exists":
                return exc.response.json()["data"]["term_id"]
            raise

    def ungrouped_levels(self):
        """Existing education levels that belong in a group but have no parent yet."""
        found = []
        for term in self.get_all(LEVEL_TAX):
            group = level_group(html.unescape(term["name"]))
            if group and not term["parent"]:
                found.append((term["id"], group))
        return found

    def group_levels(self, loose, term_ids):
        ids = term_ids[LEVEL_TAX]
        for term_id, group in loose:
            if group.casefold() not in ids:
                ids[group.casefold()] = self.create_term(LEVEL_TAX, group)
            self.request("POST", f"{LEVEL_TAX}/{term_id}", json={"parent": ids[group.casefold()]})

    def save(self, payload, post_id=None):
        path = f"{POST_TYPE}/{post_id}" if post_id else POST_TYPE
        saved = self.request("POST", path, json=payload).json()
        if not isinstance(saved, dict) or "id" not in saved:
            raise RuntimeError(f"unexpected reply when saving to {path}")
        return saved


# ---------------------------------------------------------------- Compare

def plain(text):
    return " ".join(html.unescape(text or "").split())


def differences(item, post, term_ids):
    changed = []
    for field in ("title", "content"):
        if plain(post[field]["raw"]) != plain(item[field]):
            changed.append(field)
    current = post.get("acf") or {}
    for key, wanted in item["acf"].items():
        have = str(current.get(key) or "")
        if key in DATE_FIELDS:
            have, wanted = have.replace("-", ""), wanted.replace("-", "")
        if plain(have) != plain(wanted):
            changed.append(key)
    for taxonomy, names in item["terms"].items():
        ids = [term_ids[taxonomy].get(n.casefold()) for n in names]
        if None in ids or set(ids) != set(post.get(taxonomy, [])):
            changed.append(taxonomy)
    return changed


def build_plan(items, posts, term_ids):
    plan = []
    for item in items:
        post = posts.get(item["source_id"])
        if post is None:
            plan.append(("create", item, None, []))
        elif post["status"] == "trash":
            continue  # someone removed it on purpose
        else:
            changed = differences(item, post, term_ids)
            if changed:
                plan.append(("update", item, post, changed))
    listed = {i["source_id"] for i in items}
    for source_id, post in posts.items():
        if source_id not in listed and post["status"] in ("publish", "future", "pending"):
            plan.append(("close", None, post, ["status"]))
    return plan


def safety_problem(items, posts):
    """Return a reason to abort if the NASA result looks wrong."""
    if len(items) < MIN_RECORDS:
        return f"NASA returned only {len(items)} listings"
    today = dt.date.today().strftime("%Y%m%d")
    expected = [sid for sid, post in posts.items() if post["status"] != "trash"
                and str((post.get("acf") or {}).get("close_date") or "").replace("-", "") > today]
    listed = {i["source_id"] for i in items}
    missing = [sid for sid in expected if sid not in listed]
    if len(expected) >= 10 and len(missing) > 0.3 * len(expected):
        return f"{len(missing)} of {len(expected)} posts with a future deadline are no longer listed"
    return None


def payload_for(item, wp, term_ids):
    for taxonomy, names in item["terms"].items():
        for name in names:
            if name.casefold() not in term_ids[taxonomy]:
                group = level_group(name) if taxonomy == LEVEL_TAX else None
                parent = term_ids[taxonomy][group.casefold()] if group else 0
                term_ids[taxonomy][name.casefold()] = wp.create_term(taxonomy, name, parent)
                print(f"added {taxonomy} term: {name}")
    acf = dict(item["acf"])
    for key in DATE_FIELDS:
        acf[key] = acf[key].replace("-", "") or None
    acf["image_url"] = acf["image_url"] or None
    acf["last_synced"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return {"title": item["title"], "content": item["content"], "acf": acf,
            **{tax: [term_ids[tax][n.casefold()] for n in names] for tax, names in item["terms"].items()}}


def apply(plan, wp, term_ids, new_status):
    failures = streak = 0
    for action, item, post, _ in plan:
        try:
            if action == "close":
                wp.save({"status": "draft"}, post["id"])
            elif action == "update":
                wp.save(payload_for(item, wp, term_ids), post["id"])
            else:
                saved = wp.save({**payload_for(item, wp, term_ids), "slug": item["slug"], "status": new_status})
                print(f"created post {saved['id']} ({saved['status']}): {item['title']}")
            streak = 0
        except (requests.RequestException, RuntimeError, ValueError) as exc:
            print(f"FAILED {action} {item['title'] if item else post['id']}: {exc}")
            failures += 1
            streak += 1
            if isinstance(exc, requests.ConnectionError):
                time.sleep(RETRY_WAITS[1])  # give the site a pause before the next post
            if streak >= 5:
                print("stopping after 5 failures in a row")
                break
    return failures


# ---------------------------------------------------------------- Main

def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="write changes to WordPress")
    parser.add_argument("--csv-only", action="store_true", help="fetch from NASA only; no WordPress access")
    parser.add_argument("--limit", type=int, help="act on at most N creates/updates, and close nothing")
    parser.add_argument("--new-status", choices=["draft", "publish"], default="draft")
    parser.add_argument("--delay", type=float, default=3.0, help="seconds between WordPress writes")
    parser.add_argument("--force", action="store_true", help="skip the safety stop")
    args = parser.parse_args()
    if args.csv_only and args.apply:
        parser.error("--csv-only cannot be combined with --apply")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be 1 or more")

    items = [normalize(r) for r in fetch_records()]
    items.sort(key=lambda i: (i["acf"]["close_date"] or "9999", i["title"]))
    print(f"NASA: {len(items)} open listings")
    if not items:
        sys.exit("No listings returned; nothing changed.")
    export(items)
    print("wrote out/opportunities.csv")
    if args.csv_only:
        return

    missing = [v for v in ("WP_URL", "WP_USER", "WP_APP_PASSWORD") if not os.environ.get(v)]
    if missing:
        sys.exit(f"Missing environment variables: {', '.join(missing)}")
    wp = WordPress(os.environ["WP_URL"], os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"], args.delay)
    absent = wp.missing_fields([*items[0]["acf"], "last_synced"])
    if absent:
        sys.exit(f"WordPress is missing these fields: {', '.join(absent)}. "
                 "Add them or re-import config/acf-opportunity.json.")
    posts = wp.posts()
    term_ids = {tax: wp.terms(tax) for tax in (TYPE_TAX, LEVEL_TAX)}
    print(f"WordPress: {len(posts)} synced posts")

    problem = safety_problem(items, posts)
    if problem and not args.force:
        sys.exit(f"SAFETY STOP, nothing changed: {problem}")

    loose = wp.ungrouped_levels()
    if loose:
        print(f"{len(loose)} existing education level terms need a parent group")
    plan = build_plan(items, posts, term_ids)
    if args.limit:
        plan = [step for step in plan if step[0] != "close"][:args.limit]
    write_csv("plan.csv", ["action", "post_id", "title", "changed"],
              [[a, p["id"] if p else "", i["title"] if i else p["title"]["raw"], " ".join(c)]
               for a, i, p, c in plan])
    counts = {a: sum(step[0] == a for step in plan) for a in ("create", "update", "close")}
    print(f"plan: {counts}  (details in out/plan.csv)")

    if not args.apply:
        print("dry run: WordPress was not changed")
        return
    wp.group_levels(loose, term_ids)
    failures = apply(plan, wp, term_ids, args.new_status)
    if failures:
        sys.exit(f"{failures} change(s) failed")
    print("done")


if __name__ == "__main__":
    main()
