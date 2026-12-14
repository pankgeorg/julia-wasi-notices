from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import unittest

from generate import render


class Distribution(unittest.TestCase):
    def test_installed_text(self):
        with TemporaryDirectory() as tmp:
            share = Path(tmp)
            julia = share / "julia"
            julia.mkdir()
            licenses = share / "wasi-licenses"
            licenses.mkdir()
            data = b"<script> & text\n"
            sha = hashlib.sha256(data).hexdigest()
            path = licenses / (sha + ".txt")
            path.write_bytes(data)
            component = dict(name="A&B", version="1", terms="MIT", license="MIT",
                             source=dict(url="https://example.org/", commit="a" * 40),
                             origin="https://example.org/", files=["link/liba.a"],
                             binaries=["bin/julia.wasm"],
                             texts=[dict(name="LICENSE", file=path.name, sha256=sha)])
            receipt = dict(schemaVersion=1, target="wasm32-wasip1", components=[component])
            (licenses / "link.json").write_text(json.dumps(receipt))
            render(share)
            output = julia / "THIRD-PARTY-NOTICES"
            self.assertIn(data, output.with_suffix(".txt").read_bytes())
            self.assertIn("&lt;script&gt; &amp; text", output.with_suffix(".html").read_text())
            manifest = json.loads(output.with_suffix(".json").read_text())
            ref = manifest["components"][0]["texts"][0]["file"]
            self.assertEqual((julia / ref).read_bytes(), data)
            path.write_bytes(b"edited")
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                render(share)
