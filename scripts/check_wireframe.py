"""Open every wireframe screen in a real browser and use its controls. Screenshots go to screenshots/."""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor

from playwright.sync_api import Page, sync_playwright

from corpus import ROOT

VIEWS = ("overview plan ask claude-code dataset scorecard failures experiments review knowledge "
         "monitoring impact").split()


def go(page: Page, view: str) -> None:
    page.evaluate(f"location.hash='{view}'")
    page.wait_for_selector(f"section[data-v='{view}'].on")


def check_layout(page: Page, name: str) -> list[str]:
    problems = []
    for view in VIEWS:
        go(page, view)
        if page.evaluate("document.documentElement.scrollWidth > innerWidth"):
            problems.append(f"{view} is wider than the screen")
        page.screenshot(path=ROOT / f"screenshots/{name}-{view}.png", full_page=True)
    return problems


def check_controls(page: Page, name: str) -> list[str]:
    problems = []

    def expect(what: str, actual: object, wanted: object) -> None:
        if actual != wanted:
            problems.append(f"{what}: expected {wanted!r}, got {actual!r}")

    go(page, "ask")
    outcomes = ["Answer", "Answer", "Answer", "Decline: restricted", "Not found", "Clarify", "Refer to a person",
                "Service error"]
    for i, outcome in enumerate(outcomes):
        page.click(f"[data-e='{i}']")
        expect(f"example {i}", page.inner_text("#chat .tag"), outcome)
    page.click("[data-r]")
    expect("try again", page.inner_text("#chat .tag"), "Answer")
    page.fill("#askq", "best pizza in columbus")
    page.click("#askf button")
    expect("unknown question", page.inner_text("#chat .tag"), "Not found")

    go(page, "dataset")
    page.select_option("#dd", "edge")
    expect("domain filter", page.inner_text("#dc"), "35 of 300 queries")
    page.click("#dt tr >> nth=0")
    expect("open a query", page.locator("#dt .box").count(), 1)

    go(page, "review")
    page.click("#rs")
    expect("incomplete review", page.inner_text("#rm"), "Choose pass or fail for all four first.")

    go(page, "impact")
    page.fill("#i-emp", "0")
    expect("impact with no employees", page.inner_text("#iout .num"), "-$50")
    page.click("#ireset")
    expect("impact reset", page.inner_text("#iout .num"), "$2,968")

    go(page, "scorecard")
    page.click("[data-run='0']")
    expect("first version", page.inner_text("#sh"), "Sample run: blocked, 6 of 7 gates fail")
    return problems


CHECKS = {
    "wide": (check_layout, 1280, "light"),
    "phone": (check_layout, 375, "dark"),
    "controls": (check_controls, 1280, "light"),
}


def run(name: str) -> list[str]:
    check, width, scheme = CHECKS[name]
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": 850}, color_scheme=scheme)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(f"script error: {e}"))
        page.goto((ROOT / "docs/wireframe/index.html").as_uri())
        page.evaluate("document.fonts.ready.then(() => 1)")
        problems = check(page, name) + errors
        browser.close()
    return problems


def main() -> int:
    (ROOT / "screenshots").mkdir(exist_ok=True)
    with ProcessPoolExecutor(len(CHECKS)) as pool:
        results = dict(zip(CHECKS, pool.map(run, CHECKS)))
    for name, problems in results.items():
        print(f"{'FAIL' if problems else 'ok  '}  {name}", *problems, sep="\n        " if problems else "")
    return int(any(results.values()))


if __name__ == "__main__":
    sys.exit(main())
