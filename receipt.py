# This file is a part of Julia. License is MIT: https://julialang.org/license

"""Read the source revision and hashes of staged WASI archives."""

import hashlib
import json


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_receipt(path, root):
    if not path.is_file():
        return {}
    record = json.loads(path.read_text())
    return {(root / name).resolve(): (record["revision"], checksum)
            for name, checksum in record["files"].items()}
