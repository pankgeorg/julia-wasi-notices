#!/usr/bin/env python3
"""Render an installed WASI link receipt without access to the build tree."""

import argparse
from html import escape
import json
from pathlib import Path
import re
import sys

from receipt import digest


def render(directory):
    root = directory / "wasi-licenses"
    receipt = json.loads((root / "link.json").read_text())
    if receipt["schemaVersion"] != 1 or not receipt["components"]:
        raise ValueError("unsupported or empty WASI link receipt")
    lines = ["WASI distribution notices"]
    page = ['<!doctype html><html lang="en"><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<title>WASI distribution notices</title>',
            '<style>body{max-width:76ch;margin:auto;padding:1em;font:1rem/1.5 system-ui;'
            'overflow-wrap:anywhere}pre{white-space:pre-wrap}summary{cursor:pointer}</style>',
            '<main><h1>WASI distribution notices</h1>']
    index = []
    for i, record in enumerate(receipt["components"], 1):
        name = record["name"]
        source = record["source"]
        if not any(re.fullmatch(r"[a-f0-9]{%d}" % n, source.get(field, ""))
                   for field, n in (("commit", 40), ("sha256", 64), ("gitTree", 40))) and not source.get("revision"):
            raise ValueError(f"missing source identity for {name}")
        fields = {"Version": record["version"], "SPDX": record["license"], "Licence": record["terms"],
                  "Source": record["origin"], **{k: v for k, v in source.items() if k != "url"},
                  "Linked into": ", ".join(record["binaries"]) or "distributed files",
                  "Files": ", ".join(record["files"])}
        if source["url"] not in record["origin"]:
            fields["Repository"] = source["url"]
        if not all(fields.values()) or not record["texts"]:
            raise ValueError(f"incomplete record for {name}")
        index.append(f'<a href="#c{i}">{escape(name)}</a>')
        page.append(f'<section id="c{i}"><h2>{escape(name)}</h2><dl>')
        lines.extend(["", "=" * 70, name])
        for key, value in fields.items():
            lines.append(f"{key}: {value}")
            page.append(f"<dt>{escape(key)}</dt><dd>{escape(value)}</dd>")
        page.append("</dl>")
        for text in record["texts"]:
            sha = text["sha256"]
            if not re.fullmatch("[a-f0-9]{64}", sha) or text["file"] != sha + ".txt":
                raise ValueError(f"invalid licence path for {name}")
            path = root / text["file"]
            if digest(path) != sha:
                raise ValueError(f"licence digest mismatch for {name}")
            content = path.read_text(encoding="utf-8")
            label = text["name"]
            lines.extend(["", f"--- {label} ---", content.rstrip("\n")])
            page.append(f"<details open><summary>{escape(label)}</summary><pre>{escape(content)}</pre></details>")
            text["file"] = "../wasi-licenses/" + text["file"]
        page.append("</section>")
    page.insert(5, "<nav>" + " · ".join(index) + "</nav>")
    page.append("</main></html>")
    for ext, data in [("html", "\n".join(page)), ("json", json.dumps(receipt, indent=2, sort_keys=True)),
                      ("txt", "\n".join(lines))]:
        dest = directory / "julia" / ("THIRD-PARTY-NOTICES." + ext)
        tmp = dest.with_suffix("." + ext + ".tmp")
        tmp.write_text(data + "\n", encoding="utf-8")
        tmp.replace(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("share", type=Path)
    try:
        render(parser.parse_args().share)
    except (ValueError, KeyError, OSError) as exc:
        sys.exit(f"WASI notices: {exc}")
