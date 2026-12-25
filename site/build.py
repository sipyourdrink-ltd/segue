"""Build Segue's static page from this checkout; no network or model calls."""
import argparse
import datetime
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
CANONICAL = "https://sipyourdrink-ltd.github.io/segue/"
CONTENT_DATE = "2026-12-25"
DEMO_TESTS = (
    "pre-compact writes the card and names it",
    "session start after a compaction points at the card",
)


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.targets = []
        self.labels = []
        self.headings = 0
        self.canonicals = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            if attrs["id"] in self.ids:
                raise ValueError("Duplicate page id: " + attrs["id"])
            self.ids.add(attrs["id"])
        if tag == "h1":
            self.headings += 1
        if tag == "a" and attrs.get("href", "").startswith("#"):
            self.targets.append(attrs["href"][1:])
        if "aria-labelledby" in attrs:
            self.labels.extend(attrs["aria-labelledby"].split())
        if tag == "link" and attrs.get("rel") == "canonical":
            self.canonicals.append(attrs.get("href"))
        if tag == "script" and attrs.get("type") != "application/ld+json":
            raise ValueError("The page must not run application scripts")
        if any(name.startswith("on") for name in attrs):
            raise ValueError("Inline event handlers are not allowed")


def build(output):
    versions = [
        json.loads((ROOT / path).read_text())["version"]
        for path in (".claude-plugin/plugin.json", "plugin.json")
    ]
    if len(set(versions)) != 1 or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", versions[0]):
        raise ValueError("Both plugin manifests must agree on a semantic version")
    version = versions[0]
    source_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT,
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", source_sha):
        raise ValueError("Expected a full source commit")
    tests = (ROOT / "codex/segue.test.mjs").read_text()
    if any('test("' + name + '"' not in tests for name in DEMO_TESTS):
        raise ValueError("The documented offline checks must exist")
    date = datetime.date.fromisoformat(CONTENT_DATE)
    fields = {
        "VERSION": version,
        "SOURCE_SHA": source_sha,
        "SOURCE_SHORT": source_sha[:7],
        "CONTENT_DATE": CONTENT_DATE,
        "DISPLAY_DATE": date.strftime("%d %B %Y").lstrip("0"),
    }
    html = (ROOT / "site/index.html").read_text()
    for name, value in fields.items():
        html = html.replace("{{" + name + "}}", value)
    if "{{" in html:
        raise ValueError("Unresolved template field")
    page = Page()
    page.feed(html)
    if page.headings != 1 or page.canonicals != [CANONICAL]:
        raise ValueError("Invalid heading or canonical URL")
    if not set(page.targets + page.labels) <= page.ids:
        raise ValueError("Broken section link or accessible label")
    graph = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    if not graph or json.loads(graph.group(1))["version"] != version:
        raise ValueError("Structured metadata must match the plugin version")
    output.mkdir(parents=True, exist_ok=True)
    (output / "index.html").write_text(html)
    shutil.copyfile(ROOT / "site/styles.css", output / "styles.css")
    (output / ".nojekyll").write_text("")
    (output / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f'<url><loc>{CANONICAL}</loc><lastmod>{CONTENT_DATE}</lastmod></url></urlset>\n')
    source = f"https://github.com/sipyourdrink-ltd/segue/blob/{source_sha}"
    (output / "llms.txt").write_text(
        "# Segue\n\nExperimental handoff cards for Claude Code and Codex.\n\n"
        f"- [Product page]({CANONICAL})\n"
        f"- [Source, installation and client differences]({source}/README.md)\n"
        f"- [Deterministic offline checks]({source}/codex/segue.test.mjs)\n"
        f"- [License]({source}/LICENSE)\n\n"
        "Claude Code uses Haiku by default; the session model stays unchanged. "
        "Codex keeps its own summary and uses its configured model for the card. "
        "Model calls may cost money. Native Codex hook invocation remains unobserved.\n")
    (output / "build.json").write_text(json.dumps({
        "version": version,
        "source_commit": source_sha,
        "content_date": CONTENT_DATE,
        "canonical": CANONICAL,
    }, sort_keys=True) + "\n")
    print(f"Built Segue {version} from {source_sha}: {output} (local inputs only)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    build(parser.parse_args().output.resolve())
