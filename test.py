# This file is a part of Julia. License is MIT: https://julialang.org/license

from argparse import Namespace
from collections import defaultdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import collect as generate
from receipt import digest


class NoticeTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.args = Namespace(julia_dir=root / "share/julia", host_dir=None, binary=Path("tools/bin/julia.wasm"),
                              revision="fixture", julia_url="https://example.org/fork",
                              julia_published=False, work=root / "cli/wasm-release",
                              build_prefix=root, build_libdir=root / "lib",
                              built_llvm=False, sdk_root=root / "sdk",
                              image=None, triple="wasm64-wasip1")
        self.notices = defaultdict(lambda: (set(), {}))

    def test_repository_identity(self):
        args = self.args
        args.revision = "a" * 40
        args.host_revision = "b" * 40
        args.host_url = "https://example.org/host"
        args.host_published = False
        for published in (False, True):
            args.host_published = args.julia_published = published
            root = generate.julia_origin(args)
            self.assertEqual("/tree/" in root, published)
            status = "published" if published else "local"
            for name, origin in [("Compiler", root + "/Compiler"), ("Julia", root),
                                 ("Ryu in Base", "https://github.com/ulfjack/ryu")]:
                self.assertEqual(generate.source_id(args, name, "1", origin, None),
                                 dict(url=args.julia_url, commit=args.revision, publication=status))
            self.assertEqual(generate.source_id(args, "JavaScript host", args.host_revision, args.host_url, None),
                             dict(url=args.host_url, commit=args.host_revision, publication=status))
        with self.assertRaisesRegex(ValueError, "full commit"):
            generate.repository_id(args.host_url, "local", True)

    def test_external_text_labels(self):
        self.args.julia_dir.mkdir(parents=True)
        key = ("Package", "1", "MIT", "https://example.org/")
        paths = [self.args.build_prefix / "first/LICENSE", Path("../second/LICENSE")]
        generate.add(self.notices, *key, ["link/lib.a"], list(zip(map(str, paths), ["one", "two"])))
        generate.install(self.args, self.notices, {key: {"commit": "a" * 40}})
        directory = self.args.julia_dir.parent / "wasi-licenses"
        receipt = json.loads((directory / "link.json").read_text())
        texts = receipt["components"][0]["texts"]
        self.assertEqual(receipt["components"][0]["binaries"], ["tools/bin/julia.wasm"])
        self.assertEqual([text["name"] for text in texts], ["LICENSE", "LICENSE"])
        self.assertEqual({(directory / text["file"]).read_text() for text in texts}, {"one", "two"})

    def test_uncovered_base_payload(self):
        base = self.args.julia_dir / "base"
        base.mkdir(parents=True)
        generate.bundled_notices(self.notices, self.args, set(), {})
        (base / "review-uncovered-widget.js").write_text("/* fixture */\n")
        with self.assertRaisesRegex(ValueError, "no notice for bundled file: base/review-uncovered-widget.js"):
            generate.bundled_notices(self.notices, self.args, set(), {})

    def test_copied_builtins_require_provenance(self):
        archive = self.args.sdk_root / "libclang_rt.builtins.a"
        archive.parent.mkdir()
        archive.write_bytes(b"fixture builtins")
        receipt = self.args.sdk_root / ".compiler-rt-notices.json"
        with patch.object(generate, "driver_inputs", return_value={archive}):
            with self.assertRaisesRegex(ValueError, "no notice for link input"):
                generate.linked_notices(self.notices, self.args, {})
            receipt.write_text(json.dumps({"revision": generate.llvm_pin(),
                                           "files": {archive.name: digest(archive)}}))
            generate.linked_notices(self.notices, self.args, {})
            self.assertTrue(any(key[0] == "compiler-rt builtins" for key in self.notices))
            archive.write_bytes(b"replacement builtins")
            with self.assertRaisesRegex(ValueError, "no notice for link input"):
                generate.linked_notices(self.notices, self.args, {})

    def test_external_llvm_requires_explicit_notice(self):
        archive = self.args.build_libdir / "libLLVMCore.a"
        archive.parent.mkdir()
        archive.write_bytes(b"fixture llvm")
        receipt = archive.parent / ".wasi-llvm-notices.json"
        revision = generate.pinned("llvm", "LLVM_SHA1") + " " + generate.llvm_pin()
        receipt.write_text(json.dumps({"revision": revision, "files": {archive.name: digest(archive)}}))
        with patch.object(generate, "driver_inputs", return_value={archive}):
            with self.assertRaisesRegex(ValueError, "no notice for link input"):
                generate.linked_notices(self.notices, self.args, {})
            self.args.built_llvm = True
            generate.linked_notices(self.notices, self.args, {})
            self.assertTrue(any(key[0] == "LLVM" for key in self.notices))


if __name__ == "__main__":
    unittest.main()
