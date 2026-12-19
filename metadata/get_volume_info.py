"""ComicVine volume lookups (thin wrappers over metadata.comicvine_client, i.e. Simyan)."""
from metadata import comicvine_client


def get_volume_info(series_name, target_year=None):
    """(volume_id, publisher, issue_count) for the volume with this exact name, or None."""
    return comicvine_client.find_volume(series_name, target_year)


def get_volume_info_by_id(volume_id):
    """(publisher, issue_count) of the volume, or None."""
    return comicvine_client.volume_details(volume_id)
