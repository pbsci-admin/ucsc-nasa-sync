"""Step 1: record the data requests the NASA explore page makes. Output goes to out/."""
import json
import pathlib

from playwright.sync_api import sync_playwright

URL = "https://stemgateway.nasa.gov/public/s/explore-opportunities"
out = pathlib.Path("out")
out.mkdir(exist_ok=True)
seen = []


def save(response):
    if "/sfsites/aura" not in response.url:
        return
    try:
        body = response.text()
    except Exception as exc:  # body can be unavailable for aborted requests
        print("skipped:", exc)
        return
    n = len(seen)
    (out / f"aura-{n:02}.txt").write_text(body, encoding="utf-8")
    seen.append({"n": n, "url": response.url, "status": response.status,
                 "bytes": len(body), "post_data": response.request.post_data})


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    page.on("response", save)
    page.goto(URL, wait_until="domcontentloaded", timeout=90_000)
    page.wait_for_timeout(30_000)  # the app keeps loading after the DOM is ready
    page.screenshot(path=out / "page.png", full_page=True)
    browser.close()

(out / "requests.json").write_text(json.dumps(seen, indent=2), encoding="utf-8")
for r in sorted(seen, key=lambda r: -r["bytes"]):
    print(r["n"], r["status"], r["bytes"])
