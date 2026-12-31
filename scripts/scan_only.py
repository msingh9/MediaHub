"""Run only the scan stage, twice. Reads the media directory and writes to data/."""
import pathlib
import sys

from mediahub import scan as s

calls = 0
original = s._fingerprint


def counted(path):
    global calls
    calls += 1
    return original(path)


s._fingerprint = counted
data = pathlib.Path("data")
data.mkdir(exist_ok=True)
for run in (1, 2):
    calls = 0
    r = s.scan(pathlib.Path(sys.argv[1]).expanduser(), data / "mediahub.db")
    print(f"run {run}: {r.photos} photos, {r.videos} videos, {r.duplicates} duplicates, "
          f"{r.total_size / 1e9:.2f} GB, {calls} fingerprinted, {len(r.errors)} errors")
    for path, error in r.errors[:10]:
        print("  ", path, error)
