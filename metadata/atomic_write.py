"""Atomic replacement of a library comic: the original stays intact until the new file is complete."""
import logging
import os
import shutil
import stat
import tempfile


def atomic_write(path: str, write) -> bool:
    """Call write(tmp) to build the new `path`. A truthy result installs tmp with the original's mode and owner;
    a falsy result or an exception leaves `path` as it was. Nothing else is left behind either way."""
    # a hidden folder, not just a temp file: comicapi makes its own temp files beside the one it edits
    work = tempfile.mkdtemp(prefix=".rewrite-", dir=os.path.dirname(os.path.abspath(path)))
    try:
        tmp = os.path.join(work, os.path.basename(path))
        if not write(tmp):
            return False
        with open(tmp, "rb+") as fp:
            os.fsync(fp.fileno())  # on disk before it takes the original's name
        if os.path.exists(path):
            old, new = os.stat(path), os.stat(tmp)
            try:
                os.chmod(tmp, stat.S_IMODE(old.st_mode))
                if (old.st_uid, old.st_gid) != (new.st_uid, new.st_gid):
                    os.chown(tmp, old.st_uid, old.st_gid)
            except OSError as exc:  # e.g. NFS root_squash: not worth failing the write for
                logging.warning("Could not keep owner/mode of %s: %s", path, exc)
        os.replace(tmp, path)
        return True
    finally:
        shutil.rmtree(work, ignore_errors=True)
