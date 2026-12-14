# WASI distribution notices

Python 3.11 or newer is sufficient. Julia's WASI installer uses the host's
pinned copy of this repository. During installation, collect.py reads the
link command, validates staged sources, SDK and LLVM receipts and installed
files, and saves the component records in share/wasi-licenses/link.json.
Each distinct licence is stored beside the receipt under its SHA-256.
JULIA_SOURCE points to the matching Julia checkout for this step.

To publish notices from a relocated installation, run

```sh
python3 -B generate.py /path/to/installation/share
```

The host's distribution target runs this command. It verifies every text
digest before writing share/julia/THIRD-PARTY-NOTICES.{json,txt,html}.
The HTML is self-contained. JSON file references resolve relative to the
manifest. Copy share/wasi-licenses as well when shipping the manifest.

[Schema version 1](schema.json) records the WASI target and one record
per component. `license` carries an SPDX expression or a LicenseRef for
bundled terms. Read the original terms and full texts for exceptions and
attributions. `files` includes link inputs and installed files. `binaries`
lists the command for linked components and is empty for accompanying
files. The source identifies a commit or archive digest. Artifact trees
use their Git tree hash. Source snapshots without Git metadata use a
revision label. Pin release builds to Git checkouts.

An external component in WASI_NOTICE_MANIFEST should provide an SPDX
expression in `license`, a source URL, and a full `commit` or `sha256`
when the revision is absent from the version and URL. The Julia build
guide documents the remaining fields.

Run a single check with JULIA_SOURCE set using
`python3 -B -m unittest test.NoticeTests.test_copied_builtins_require_provenance`.
The software is MIT-licensed. Bundled licence texts retain their own terms.

Use `--julia-url` and `--host-url` for the canonical source repositories,
independent of fetch mirrors. The collector marks both revisions as
`local` by default. Supply `--julia-published` or `--host-published`
only after verifying that the corresponding repository contains that
exact commit. The collector makes no network requests to check publication.
