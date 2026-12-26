# Rebuild a local replica of the real library: same folders, file names, zip entry names and ComicInfo.xml
# bytes; page images are empty (nothing measured here decodes a page).
import base64, gzip, json, os, shutil, sys, zipfile

def build(data_dir, root):
    lib = os.path.join(root, "comics")
    os.makedirs(lib, exist_ok=True)
    for line in gzip.open(os.path.join(data_dir, "zips.jsonl.gz"), "rt", encoding="utf-8"):
        r = json.loads(line)
        path = os.path.join(lib, r["p"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        xml = r.get("xml", {})
        with zipfile.ZipFile(path, "w") as z:
            for n in r.get("names", []):
                z.writestr(n, base64.b64decode(xml[n]) if n in xml else b"")
    shutil.copy(os.path.join(data_dir, "comics.db"), os.path.join(root, "comics.db"))
