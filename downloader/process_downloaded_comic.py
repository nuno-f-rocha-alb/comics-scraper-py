import os
from config import *
from metadata.get_comic_metadata import get_comic_metadata
from metadata.tag_cbz_file import tag_cbz_file
from util import convert_cbr_to_cbz, unwrap_download


def process_downloaded_comic(entry, file_path, issue_number):
    # getcomics serves ".zip" that wraps a single .cbr/.cbz (or, rarely, the pages):
    # unwrap to a real .cbz/.cbr so the library scan and tagging see actual pages.
    file_path = unwrap_download(file_path)

    # Convert .cbr to .cbz if necessary. A partial conversion keeps the source
    # .cbr — fail rather than install a .cbz with missing pages.
    if file_path.lower().endswith(".cbr"):
        cbz_path = convert_cbr_to_cbz(file_path)
        if os.path.exists(file_path):
            if os.path.exists(cbz_path):
                os.remove(cbz_path)
            raise IOError(f"cbr→cbz conversion incomplete for {os.path.basename(file_path)}")
        file_path = cbz_path

    # Fetch metadata from ComicVine
    metadata = get_comic_metadata(entry, issue_number)
    if metadata:
        # Tag the .cbz file
        tag_cbz_file(file_path, metadata)
    else:
        logging.warning(f"Metadata for {entry[1]} #{issue_number} not found.")

    # Ownership is set on the final file after install_to_library moves it into
    # the library — the caller owns that step.
    return file_path