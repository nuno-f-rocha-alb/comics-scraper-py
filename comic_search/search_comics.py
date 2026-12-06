import re
import time
import requests
from bs4 import BeautifulSoup

from config import *
from util import extract_year_from_comic_title, strip_year_suffix, fold_search_term
from comic_search.search_cache import load_cache, save_cache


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
        response = requests.get(search_url, headers=HEADERS, timeout=15)

        if response.status_code == 404 or "No Results Found" in response.text:
            break

        soup = BeautifulSoup(response.text, 'html.parser')
        page_comics = soup.select("div.post-info h1.post-title a")
        if not page_comics:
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
        time.sleep(1)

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
