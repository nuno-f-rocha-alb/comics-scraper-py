import re
import time
import requests
from bs4 import BeautifulSoup

from config import *
from util import extract_year_from_comic_title, strip_year_suffix, fold_search_term
from comic_search.search_cache import load_cache, save_cache


_RETRIES = 2            # extra attempts for a page that came back empty without saying "No Results Found"
_MIN_INTERVAL = 1.0     # seconds between getcomics requests, across series too
_last_request = 0.0


def _pause(seconds):
    time.sleep(seconds)  # a function so tests can skip the waiting


def _fetch_results(search_url, term, page):
    """Post links of one search page: [] when getcomics says there are none (404 / "No Results Found").

    A 200/429/403 page with neither posts nor "No Results Found" is a rate limit, a Cloudflare challenge or an outage:
    it used to be read as "no results" (a series then looked like it had no comics at all, cached or not).
    Retry with a back-off and log what came back; still empty after the retries -> [] plus a WARNING."""
    global _last_request
    for attempt in range(_RETRIES + 1):
        wait = _MIN_INTERVAL - (time.monotonic() - _last_request)
        if wait > 0:
            _pause(wait)
        response = requests.get(search_url, headers=HEADERS, timeout=15)
        _last_request = time.monotonic()

        if response.status_code == 404 or "No Results Found" in response.text:
            return []
        posts = BeautifulSoup(response.text, 'html.parser').select("div.post-info h1.post-title a")
        if posts:
            return posts
        logging.warning("getcomics search '%s' page %d: HTTP %s, %d bytes, no posts and no 'No Results Found' (attempt %d/%d)",
                        term, page, response.status_code, len(response.text), attempt + 1, _RETRIES + 1)
        if attempt < _RETRIES:
            _pause(30 if response.status_code == 429 else 5 * (attempt + 1))
    return []


def search_comics(entry):
    """Iterates through pages of search results for a series and returns a list of available comics ordered by issue.

    Uses a cache to stop early once a page is fully known — since getcomics.org
    returns results newest-first, a fully-cached page means all further pages
    are already known too.

    seen_urls tracks every URL encountered (including year-filtered ones) so the
    early-stop check works even for broad searches like "The Darkness" where most
    results are filtered out and never added to the comics list.
    """
    # entry[6] is getcomics_search_name — overrides entry[1] (series_name) for search/cache
    search_term = entry[6] if len(entry) > 6 and entry[6] else strip_year_suffix(entry[1])
    search_term = fold_search_term(search_term)  # curly apostrophe → straight; getcomics returns 0 for %E2%80%99

    seen_urls, cached_comics = load_cache(search_term)
    cached_comic_urls = {url for _, url in cached_comics}

    page = 1
    new_comics = []  # (title, url, issue_number, year) — only entries not in cache
    new_seen_urls = set()

    while True:
        search_url = f"{BASE_SEARCH_URL.format(page)}{search_term.replace(' ', '+')}"
        page_comics = _fetch_results(search_url, search_term, page)
        if not page_comics:  # end of results, or still blocked after the retries (already logged)
            break

        page_urls = {link['href'] for link in page_comics}

        # If every URL on this page was seen before, stop — all further pages are also known
        if page_urls and page_urls.issubset(seen_urls):
            logging.info(f"Page {page} fully cached, stopping early.")
            break

        for link in page_comics:
            comic_title = link.get_text(strip=True)
            comic_url = link['href']

            new_seen_urls.add(comic_url)

            if comic_url in cached_comic_urls:
                continue  # already in results, skip

            issue_match = re.search(r"#(\d+(?:\.\d+)?)", comic_title)
            issue_number = float(issue_match.group(1)) if issue_match else float('inf')

            year = extract_year_from_comic_title(comic_title)
            if year is None or year < entry[2]:
                continue

            new_comics.append((comic_title, comic_url, issue_number, year))

        logging.info(f"Page {page} searched, {len(page_comics)} comics found.")
        page += 1

    # Persist updated seen_urls and comics list
    all_seen_urls = seen_urls | new_seen_urls
    all_comics = cached_comics + [(t, u) for t, u, _, _ in new_comics]
    save_cache(search_term, all_seen_urls, all_comics)

    # Sort by year then issue number
    def parse_sort_key(title):
        issue_match = re.search(r"#(\d+(?:\.\d+)?)", title)
        issue_number = float(issue_match.group(1)) if issue_match else float('inf')
        year = extract_year_from_comic_title(title) or 0
        return (year, issue_number)

    all_comics.sort(key=lambda x: parse_sort_key(x[0]))
    return all_comics
