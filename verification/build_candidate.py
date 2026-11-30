"""Rebuild the verified candidate from an extracted tree using its sealed manifest."""
import hashlib
import json
import sys
from pathlib import Path
from zipfile import ZipFile, ZipInfo

root = Path(__file__).resolve().parents[1]
manifest = json.loads((root / "MANIFEST.json").read_bytes())
expected = dict(manifest["payload_sha256"])
expected["MANIFEST.json"] = hashlib.sha256((root / "MANIFEST.json").read_bytes()).hexdigest()
sums = "".join(f"{expected[name]}  {name}\n" for name in sorted(expected)).encode()
if (root / "SHA256SUMS.txt").read_bytes() != sums:
    raise ValueError("Checksum index differs from manifest")
expected["SHA256SUMS.txt"] = hashlib.sha256(sums).hexdigest()
with ZipFile(Path(sys.argv[1]), "x") as archive:
    for name in sorted(expected):
        path = root / name
        if path.resolve() != path or not path.is_relative_to(root):
            raise ValueError("Unsafe archive path")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected[name]:
            raise ValueError("Payload checksum mismatch")
        entry = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
        entry.create_system = 3
        mode = 0o100755 if name in manifest["executables"] else 0o100644
        entry.external_attr = mode << 16
        archive.writestr(entry, data)
