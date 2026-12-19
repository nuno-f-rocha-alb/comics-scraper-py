import logging
from metadata import comicvine_client
from metadata.get_volume_info import get_volume_info, get_volume_info_by_id
from metadata.get_comic_metadata_metron import get_comic_metadata_metron


def _get_metadata_comicvine(entry, issue_number) -> dict | None:
    """Fetch metadata from ComicVine and return in normalised format."""
    if not entry[3]:
        result = get_volume_info(entry[1], entry[2])
        if not result:
            return None
        volume_id, publisher, issue_count = result
    else:
        volume_id = entry[3]
        result = get_volume_info_by_id(volume_id)
        if not result:
            return None
        publisher, issue_count = result

    issue = comicvine_client.find_issue(volume_id, issue_number)
    if not issue:
        logging.warning(f"ComicVine: no issue found for {entry[1]} #{issue_number}")
        return None

    logging.info(f"ComicVine: found metadata for {entry[1]} #{issue_number}")
    return {
        "series_name": issue["volume_name"],
        "issue_number": issue["issue_number"],
        "title": issue["name"],
        "publisher": publisher,
        "description": issue["description"],
        "issue_count": issue_count,
        "store_date": issue["store_date"],
        "cover_date": issue["cover_date"],
        "comicvine_issue_id": issue["comicvine_issue_id"],
    }


def get_comic_metadata(entry, issue_number) -> dict | None:
    """Retrieve metadata for a specific issue. Tries Metron first, falls back to ComicVine."""
    try:
        metadata = get_comic_metadata_metron(entry, issue_number)
        if metadata:
            return metadata
    except Exception as e:
        logging.warning(f"Metron lookup failed for {entry[1]} #{issue_number}: {e}")

    logging.info(f"Falling back to ComicVine for {entry[1]} #{issue_number}")
    return _get_metadata_comicvine(entry, issue_number)
