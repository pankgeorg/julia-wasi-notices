#!/usr/bin/env python3
# This file is a part of Julia. License is MIT: https://julialang.org/license

"""Install licence files and a link receipt for a WASI command and its installed data."""

import argparse
import os
import json
import hashlib
from collections import defaultdict
from filecmp import cmp
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile
import tomllib

from receipt import digest, read_receipt

HERE = Path(__file__).resolve().parent
SOURCE = Path(os.environ["JULIA_SOURCE"]).resolve()
LLVM_LICENSE = "Apache-2.0 WITH LLVM-exception; legacy terms as stated in the upstream text"
LIBRARIES = {
    # archive stem: dependency receipt, display name, license, source, notices in the source tree
    "uv": ("libuv", "libuv", "MIT and bundled notices", "https://github.com/JuliaLang/libuv",
           "LICENSE LICENSE-extra"),
    "utf8proc": ("utf8proc", "utf8proc", "MIT and Unicode data terms",
                 "https://github.com/JuliaStrings/utf8proc", "LICENSE.md"),
    "gmp": ("gmp", "GMP", "LGPL-3.0-or-later OR GPL-2.0-or-later", "https://gmplib.org/download/gmp/",
            "COPYING COPYING.LESSERv3 COPYINGv2 COPYINGv3"),
    "mpfr": ("mpfr", "MPFR", "LGPL-3.0-or-later", "https://www.mpfr.org/mpfr-current/",
             "COPYING COPYING.LESSER"),
    "pcre2-8": ("pcre", "PCRE2", "BSD-3-Clause and PCRE2 exceptions", "https://github.com/PCRE2Project/pcre2",
                "LICENCE.md"),
    "dSFMT": ("dsfmt", "dSFMT", "BSD-3-Clause", "https://github.com/MersenneTwister-Lab/dSFMT", "LICENSE.txt"),
    "curl": ("curl", "curl", "curl", "https://curl.se/download/", "COPYING"),
    "nghttp2": ("nghttp2", "nghttp2", "MIT", "https://github.com/nghttp2/nghttp2", "COPYING"),
    "z": ("zlib", "zlib", "Zlib", "https://github.com/madler/zlib", "LICENSE"),
    "zstd": ("zstd", "Zstandard", "BSD-3-Clause OR GPL-2.0-only", "https://github.com/facebook/zstd", "LICENSE COPYING"),
    "picosat": ("libpicosat", "PicoSAT", "MIT", "https://github.com/JuliaLang/PicoSAT", "LICENSE"),
    "target_parsing": ("cpufeatures", "cpufeatures", "MIT and Apache-2.0 WITH LLVM-exception",
                       "https://github.com/JuliaLang/cpufeatures", "LICENSE NOTICE"),
    "git2": ("libgit2", "libgit2", "GPL-2.0-only WITH Libgit2-exception and bundled notices",
             "https://github.com/libgit2/libgit2", "AUTHORS COPYING deps/llhttp/LICENSE-MIT"),
    "blastrampoline": ("blastrampoline", "libblastrampoline static adapters", "MIT",
                       "https://github.com/JuliaLinearAlgebra/libblastrampoline", "LICENSE.md"),
    "openblas": ("openblas", "OpenBLAS", "BSD-3-Clause",
                 "https://github.com/OpenMathLib/OpenBLAS", "LICENSE GotoBLAS_00License.txt"),
}
OPENSSL = ("openssl", "OpenSSL", "Apache-2.0", "https://github.com/openssl/openssl", "LICENSE.txt")
LIBRARIES.update(ssl=OPENSSL, crypto=OPENSSL)
SUITESPARSE = {
    "suitesparseconfig": ("SuiteSparse_config", "BSD-3-Clause", "SuiteSparse_config/README.txt"),
    "amd": ("AMD", "BSD-3-Clause", "AMD/Doc/License.txt"),
    "btf": ("BTF", "LGPL-2.1-or-later", "BTF/Doc/License.txt"),
    "camd": ("CAMD", "BSD-3-Clause", "CAMD/Doc/License.txt"),
    "ccolamd": ("CCOLAMD", "BSD-3-Clause", "CCOLAMD/Doc/License.txt"),
    "colamd": ("COLAMD", "BSD-3-Clause", "COLAMD/Doc/License.txt"),
    "klu": ("KLU", "LGPL-2.1-or-later", "KLU/Doc/License.txt"),
    "ldl": ("LDL", "LGPL-2.1-or-later", "LDL/Doc/License.txt"),
    "cholmod": ("CHOLMOD and bundled METIS", "LGPL-2.1-or-later AND GPL-2.0-or-later AND Apache-2.0",
                "CHOLMOD/Doc/License.txt CHOLMOD/SuiteSparse_metis/LICENSE.txt"),
    "umfpack": ("UMFPACK", "GPL-2.0-or-later", "UMFPACK/Doc/License.txt UMFPACK/Doc/gpl.txt"),
    "rbio": ("RBio", "GPL-2.0-or-later", "RBio/Doc/License.txt RBio/Doc/gpl.txt"),
    "spqr": ("SPQR", "GPL-2.0-or-later", "SPQR/Doc/License.txt SPQR/Doc/gpl.txt"),
}
WASI_LIBC = set("""
    crt1.o crt1-command.o crt1-reactor.o libc.a libm.a libdl.a libsetjmp.a
    libc-printscan-long-double.a libwasi-emulated-signal.a libwasi-emulated-mman.a
    libwasi-emulated-process-clocks.a libwasi-emulated-getpid.a libwasi-emulated-pthread.a
    libpthread.a librt.a libutil.a libcrypt.a libresolv.a libxnet.a
""".split())
LICENSE_FILE = re.compile(r"(?:li[cs]en[cs]e|copying|copyright|notice)(?:[._ -].*)?$", re.I)
BASE_GENERATED = set("""
    pcre_h.jl errno_h.jl build_h.jl features_h.jl file_constants.jl
    uv_constants.jl version_git.jl
""".split())


def license_text(path):
    if not path.is_file() or not (value := path.read_text(encoding="utf-8-sig")).strip():
        raise ValueError(f"missing licence text: {path}")
    return value


def add(notices, name, version, license_id, source, files, texts):
    if not all((name, version, license_id, source, texts)):
        raise ValueError(f"incomplete notice for {name}")
    key = (name, version, license_id, source)
    targets, licenses = notices[key]
    targets.update(files)
    for label, content in texts:
        if not content.strip():
            raise ValueError(f"empty licence text for {name}: {label}")
        licenses[label] = content


def text_files(root, paths):
    return [(str(path), license_text(root / path)) for path in paths]


def embedded_notice(path, code, pattern):
    match = re.search(pattern, code)
    if not match:
        raise ValueError(f"missing embedded licence in {path}")
    return match.group()


def read_make(path):
    return dict(re.findall(r"^([A-Z][A-Z_0-9]*)\s*:?=\s*([^#\n]+)", path.read_text(), re.M))


def pinned(file, key):
    return read_make(SOURCE / "deps" / (file + ".version"))[key].strip()


def notice_pin(file, key, expected):
    value = pinned(file, key)
    if value != expected:
        raise ValueError(f"{key} changed to {value}; update the pinned licence texts")
    return value


def llvm_pin():
    return notice_pin("llvm", "LLVM_WASI_SHA1", "8990a1c271e718af201e266f831151fe16be0df9")


LLVM = pinned("llvm", "LLVM_WASI_GIT_URL").removesuffix(".git")


def license_files(root):
    return sorted(path.relative_to(root) for path in root.rglob("*")
                  if LICENSE_FILE.fullmatch(path.name) and not path.is_dir()
                  and path.suffix.lower() not in (".pdf", ".png"))


def read_source_notices(args, receipt, names):
    stamp = args.build_prefix / "manifest" / receipt
    if not stamp.is_file():
        raise ValueError(f"missing source receipt for {receipt}: {stamp}")
    version = stamp.read_text().split()[0]
    for root in (args.work.parent.parent / "deps" / version, args.cache / version):
        if all((root / name).is_file() for name in names):
            return version, text_files(root, names)
    raise ValueError(f"missing source notice for {receipt} ({version}): {', '.join(names)}")


def expand_response(arguments, cwd, stack=()):
    for arg in arguments:
        if arg.startswith("@"):
            path = (cwd / arg[1:]).resolve()
            if path in stack:
                raise ValueError(f"recursive linker response file: {path}")
            yield from expand_response(shlex.split(path.read_text()), cwd, (*stack, path))
        else:
            yield arg


def driver_inputs(work):
    cxx, flags, inputs = [shlex.split(line) for line in (work / "config").read_text().splitlines()[:3]]
    cwd = work.parent
    args = [*cxx, "-###", *flags, f"-Wl,@{work / 'roots.rsp'}", *inputs,
            str(work / "adapters.o"), str(work / "libraries.o"), "-o", str(work / "julia.wasm")]
    run = subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True)
    commands = [shlex.split(line) for line in run.stderr.splitlines() if line.startswith(' "')]
    link = [cmd for cmd in commands if Path(cmd[0]).name in ("wasm-ld", "ld.lld", "lld")]
    if len(link) != 1:
        raise ValueError(f"could not identify the WASI linker command in {work / 'config'}")
    words = list(expand_response(link[0][1:], cwd))
    search = []
    positionals = []
    i = 0
    while i < len(words):
        word = words[i]
        # LLD accepts both the joined and separated spellings of these options.
        if word in ("-L", "-l", "-o", "-m", "-u", "-z", "--undefined", "--allow-undefined-file",
                    "--export", "--export-if-defined", "--wrap", "--Map"):
            i += 1
            if word == "-L":
                search.append(cwd / words[i])
            elif word == "-l":
                positionals.append("-l" + words[i])
        elif word.startswith("-L"):
            search.append(cwd / word[2:])
        elif word.startswith("-l") or not word.startswith("-"):
            positionals.append(word)
        i += 1

    paths = set()
    for word in positionals:
        if word.startswith("-l"):
            lib = word[2:]
            name = lib[1:] if lib.startswith(":") else f"lib{lib}.a"
            path = next((folder / name for folder in search if (folder / name).is_file()), None)
            if path is None:
                raise ValueError(f"link library {word} cannot be resolved")
        else:
            path = cwd / word
        if not path.is_file():
            raise ValueError(f"missing link input: {path}")
        paths.add(path.absolute())
    return paths


def pinned_sdk(notices, name, paths, triple, revision):
    width = triple.removeprefix("wasm").split("-")[0]
    pins = {"32": "2e6fb9d8ee0cdf9e431fbcabe8af3115de000a13",
            "64": "780598b75222357be58b5a192195fc3adcec64c4"}
    if name in WASI_LIBC:
        key = "WASI_LIBC32_REV" if width == "32" else "WASI_LIBC64_WASI_SHA1"
        pin = notice_pin("wasi-sdk", key, pins[width])
        if revision != pin:
            raise ValueError(f"unrecognised wasi-libc source revision {revision}; set WASI_NOTICE_MANIFEST")
        repo = ("https://github.com/WebAssembly/wasi-libc" if width == "32"
                else pinned("wasi-sdk", "WASI_LIBC64_WASI_GIT_URL").removesuffix(".git"))
        files = ["wasi-libc-" + n + ".txt" for n in
                 ("LICENSE", "LICENSE-APACHE", "LICENSE-APACHE-LLVM", "LICENSE-MIT",
                  "fts_musl-fts_COPYING", "libc-bottom-half_cloudlibc_LICENSE")]
        files += [f"musl-wasm{width}.txt", "dlmalloc.txt", "CC0-1.0.txt"]
        location = f"{repo}/tree/{pin}"
        if width == "64":
            location += f" (setjmp runtime from WebAssembly/wasi-libc at {notice_pin('wasi-sdk', 'WASI_LIBC32_REV', pins['32'])})"
        add(notices, "wasi-libc", pin, "Apache-2.0, LLVM exception, MIT, BSD-2-Clause, BSD-3-Clause and CC0-1.0",
            location, paths, text_files(HERE / "licenses", files))
    else:
        components = {"libc++.a": ("libcxx",), "libc++abi.a": ("libcxxabi", "libunwind"),
                      "libunwind.a": ("libunwind",), "libclang_rt.builtins.a": ("compiler-rt",)}
        names = {"libcxx": "libc++", "libcxxabi": "libc++abi", "libunwind": "LLVM libunwind",
                 "compiler-rt": "compiler-rt builtins"}
        if revision != llvm_pin():
            raise ValueError(f"unrecognised LLVM runtime source revision {revision}; set WASI_NOTICE_MANIFEST")
        for part in components[name]:
            add(notices, names[part], revision, LLVM_LICENSE, f"{LLVM}/tree/{revision}/{part}",
                paths, text_files(HERE / "licenses", [part + ".txt"]))


def linked_notices(notices, args, extra):
    paths = driver_inputs(args.work)
    matched = set()
    julia_inputs = set()
    runtime = r"libjulia-(?:internal|codegen)(?:-debug)?\.a"
    by_libdir = args.build_libdir.resolve()
    llvm = read_receipt(by_libdir / ".wasi-llvm-notices.json", by_libdir) if args.built_llvm else {}
    sdk = {}
    if args.sdk_root:
        for component in ("wasi-libc", "cxx", "compiler-rt"):
            sdk.update(read_receipt(args.sdk_root / f".{component}-notices.json", args.sdk_root))
    for path in sorted(paths):
        name = path.name
        directory = path.parent.resolve()
        display = f"link/{name}"
        resolved = path.resolve()
        if resolved in extra:
            for entry in extra[resolved]:
                add(notices, *entry[:4], [display], entry[4])
            matched.add(path)
        elif directory == by_libdir and re.fullmatch(runtime, name):
            matched.add(path)
            julia_inputs.add(display)
        elif resolved in llvm and llvm[resolved] == (pinned("llvm", "LLVM_SHA1") + " " + llvm_pin(), digest(path)):
            pin = llvm[resolved][0].split()[1]
            add(notices, "LLVM", pin, LLVM_LICENSE, f"{LLVM}/tree/{pin}/llvm",
                [display], text_files(HERE / "licenses", ["llvm.txt"]))
            matched.add(path)
        elif directory == by_libdir and name.startswith("lib") and name.endswith(".a"):
            stem = name[3:-2]
            if stem in LIBRARIES:
                receipt, component, terms, source, files = LIBRARIES[stem]
                version, texts = read_source_notices(args, receipt, files.split())
                if stem == "uv":
                    source = pinned("libuv", "LIBUV_WASI_GIT_URL").removesuffix(".git")
                if stem == "git2":
                    texts += text_files(HERE / "licenses", ["sha1dc.txt"])
                    xdiff = ["deps/xdiff/xdiffi.c", "deps/xdiff/xmerge.c"]
                    _, headers = read_source_notices(args, receipt, xdiff)
                    attribution = [(label, embedded_notice(label, code, r"(?s)^/\*.*?\*/"))
                                   for label, code in headers]
                    add(notices, "LibXDiff in libgit2", version, "LGPL-2.1-or-later",
                        f"{source}/tree/{version.removeprefix('libgit2-')}/deps/xdiff", [display],
                        attribution + text_files(HERE / "licenses", ["LGPL-2.1.txt"]))
                if stem == "target_parsing":
                    texts += text_files(HERE / "licenses", ["llvm.txt"])
                if stem == "openblas":
                    _, lapack = read_source_notices(args, receipt,
                                                   ["lapack-netlib/LICENSE", "lapack-netlib/CMakeLists.txt"])
                    fields = dict(re.findall(r"^set\(LAPACK_(MAJOR|MINOR|PATCH)_VERSION\s+(\d+)\)", lapack[1][1], re.M))
                    release = ".".join(fields[part] for part in ("MAJOR", "MINOR", "PATCH"))
                    revision = version.removeprefix("openblas-")
                    add(notices, "LAPACK bundled with OpenBLAS", release, "BSD-3-Clause",
                        f"{source}/tree/{revision}/lapack-netlib", [display], lapack[:1])
                add(notices, component, version, terms, source, [display], texts)
                matched.add(path)
            elif stem in SUITESPARSE:
                component, terms, files = SUITESPARSE[stem]
                version, texts = read_source_notices(args, "libsuitesparse", files.split())
                if stem == "suitesparseconfig":
                    texts += text_files(HERE / "licenses", ["BSD-3-Clause.txt"])
                if "LGPL" in terms or "GPL" in terms:
                    texts += text_files(HERE / "licenses", ["LGPL-2.1.txt", "GPL-2.txt"])
                add(notices, "SuiteSparse " + component, version,
                    terms, "https://github.com/DrTimothyAldenDavis/SuiteSparse", [display], texts)
                matched.add(path)
        elif (name in WASI_LIBC | {"libc++.a", "libc++abi.a", "libunwind.a", "libclang_rt.builtins.a"}
              and resolved in sdk and sdk[resolved][1] == digest(path)):
            pinned_sdk(notices, name, [display], args.triple, sdk[resolved][0])
            matched.add(path)
        elif (directory == args.work.resolve() and name in {"adapters.o", "libraries.o", "image.o"}) or (
                directory == args.work.parent.resolve() and name in {"loader_exe.o", "loader_exe.dbg.obj"}):
            matched.add(path)
            julia_inputs.add(display)
        elif args.image and path.resolve() == args.image.resolve():
            matched.add(path)
            julia_inputs.add(display)
    if unknown := paths - matched:
        raise ValueError("no notice for link input(s): " + ", ".join(map(str, sorted(unknown)))
                         + "; check provenance or set WASI_NOTICE_MANIFEST")
    return julia_inputs


def source_paths(root):
    if (SOURCE / ".git").exists():
        tracked = subprocess.check_output(["git", "ls-files", "-z", "--", "."], cwd=root)
        return {Path(path.decode()) for path in tracked.split(b"\0") if path}
    return {path.relative_to(root) for path in root.rglob("*") if path.is_file()}


def archive_paths(archive, subtree=None):
    paths = set()
    with tarfile.open(archive, "r:*") as stream:
        for member in stream:
            parts = Path(member.name).parts[1:]
            if not parts or member.isdir() or (subtree and parts[0] != subtree):
                continue
            paths.add(Path(*parts[bool(subtree):]))
    return paths


def verify_files(root, reference, paths, julia_dir, covered):
    for rel in paths:
        path = root / rel
        expected = reference / rel
        if (path.is_file() and not path.is_symlink()
                and expected.is_file() and cmp(path, expected, shallow=False)):
            covered.add(path.relative_to(julia_dir))


def stdlib_paths(args, path, pin, wasi=False):
    stamp = args.build_prefix / "manifest" / path.parent.name / path.name
    installed = stamp.read_text().split()[0]
    reference = (args.build_prefix / "share/julia" / path).resolve()
    if reference.name != installed:
        raise ValueError(f"standard-library receipt for {path} does not match {reference}")
    base = f"{path.name}-{pin}"
    if installed == base and wasi:
        locations = (SOURCE / "stdlib/srccache", args.cache)
        repo = next((root / (base + ".git") for root in locations if (root / (base + ".git")).is_dir()), None)
        if repo is None:
            raise ValueError(f"missing repository for bundled standard library: {base}")
        listing = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", "-z", pin], cwd=repo)
        allowed = {Path(p.decode()) for p in listing.split(b"\0") if p}
    elif installed == base:
        filename = base + ".tar.gz"
        locations = (SOURCE / "stdlib/srccache", args.cache)
        archive = next((root / filename for root in locations if (root / filename).is_file()), None)
        if archive is None:
            raise ValueError(f"missing source archive for bundled standard library: {filename}")
        allowed = archive_paths(archive)
    elif installed == path.name:
        listing = subprocess.check_output(
            ["git", "ls-tree", "-r", "--name-only", "-z", pin], cwd=reference.with_name(path.name))
        allowed = {Path(p.decode()) for p in listing.split(b"\0") if p}
    else:
        raise ValueError(f"unknown source for bundled standard library: {installed}")
    allowed.update((Path("source-extracted"), Path("build-compiled")))
    return reference, allowed


def julia_origin(args):
    if args.julia_published:
        return f"{args.julia_url}/tree/{args.revision}"
    return f"{args.julia_url} (local revision {args.revision})"


def project_notice(notices, args, package, covered):
    julia_dir, revision = args.julia_dir, args.revision
    name = package.name
    path = package.relative_to(julia_dir)
    metadata = package / "Project.toml"
    if not metadata.is_file():
        raise ValueError(f"no package metadata for bundled directory: {path}")
    project = tomllib.loads(metadata.read_text())
    version = project.get("version", revision)
    pin = SOURCE / "stdlib" / (name + ".version")
    texts = license_files(package)
    if pin.is_file() and path.parts[0] == "stdlib":
        variables = read_make(pin)
        prefix = name.upper()
        wasi = prefix + "_WASI_SHA1" in variables
        if wasi:
            prefix += "_WASI"
        source = variables[prefix + "_GIT_URL"].strip()
        commit = variables[prefix + "_SHA1"].strip()
        version = project["version"] + " (" + commit + ")" if "version" in project else commit
        root, allowed = stdlib_paths(args, path, commit, wasi)
        if not any(len(f.parts) == 1 for f in texts):
            raise ValueError(f"no licence for external standard library: {path}")
    elif (root := SOURCE / ("stdlib" if path.parts[0] == "stdlib" else "") / name).joinpath("Project.toml").is_file():
        source = f"{julia_origin(args)}/{root.relative_to(SOURCE)}"
        allowed = source_paths(root)
        if name.endswith("_jll"):
            allowed.add(Path("StdlibArtifacts.toml"))
    else:
        raise ValueError(f"no notice for bundled package: {path}")
    verify_files(package, root, allowed, julia_dir, covered)
    if texts:
        terms = project.get("license", project.get("licence", "MIT"))
        add(notices, name, version, terms, source, [f"share/julia/{path}/"], text_files(package, texts))


def artifacts_notices(notices, args, covered, extra):
    julia_dir = args.julia_dir
    records = defaultdict(list)
    for path in sorted(covered):
        if path.name not in ("Artifacts.toml", "JuliaArtifacts.toml", "StdlibArtifacts.toml"):
            continue
        metadata = julia_dir / path
        values = tomllib.loads(metadata.read_text())
        for name, entries in values.items():
            for record in entries if isinstance(entries, list) else [entries]:
                if isinstance(record, dict) and (digest := record.get("git-tree-sha1")):
                    for download in record.get("download", []):
                        records[digest].append((name, download["url"]))
    for artifact in sorted((julia_dir / "artifacts").iterdir()):
        if not artifact.is_dir() or artifact.name not in records:
            relative = artifact.relative_to(julia_dir)
            if any(path.is_relative_to(relative) for path in extra):
                continue
            raise ValueError(f"no source metadata for bundled artifact: {artifact.name}")
        staged = args.build_prefix / "share/julia/artifacts" / artifact.name
        subprocess.run([sys.executable, SOURCE / "deps/tools/verify-git-tree.py",
                        staged, artifact.name, "bundled artifact"], check=True, capture_output=True, text=True)
        verify_files(artifact, staged, {p.relative_to(artifact) for p in artifact.rglob("*")},
                     julia_dir, covered)
        names = records[artifact.name]
        names_with_url = "; ".join(sorted(set(url for _, url in names)))
        add(notices, "Artifact " + ", ".join(sorted(set(name for name, _ in names))),
            artifact.name, "See the upstream licence texts below", names_with_url,
            [f"share/julia/artifacts/{artifact.name}/"], text_files(artifact, license_files(artifact)))


def bundled_notices(notices, args, link_paths, extra):
    julia_dir = args.julia_dir
    revision = args.revision
    covered = set()
    runtime_paths = set(link_paths)
    if args.host_dir:
        host_source = args.host_source
        tracked = {Path(f.name) for f in host_source.glob("*.mjs")}
        host_paths = set()
        verify_files(args.host_dir, host_source, tracked, args.host_dir, host_paths)
        for path in args.host_dir.iterdir():
            if Path(path.name) not in host_paths:
                raise ValueError(f"no notice for bundled file: share/wasi-host/{path.name}")
        if host_paths != tracked:
            raise ValueError("incomplete host installation")
        add(notices, "JavaScript host", args.host_revision, "MIT", args.host_url,
            [str(args.binary.with_suffix("")), *(f"share/wasi-host/{path}" for path in host_paths)],
            text_files(host_source, ["LICENSE.md"]))
    runtime_paths.update((f"{args.binary} and its split data", "etc/julia/startup.jl",
                          "share/julia/base/", "share/julia/test/", "share/julia/julia-config.jl",
                          "share/julia/stdlib/* (in-tree packages)"))
    add(notices, "Julia", (SOURCE / "VERSION").read_text().strip() + " (" + revision + ")",
        "MIT with the bundled notices below", f"{julia_origin(args)}", runtime_paths,
        text_files(SOURCE, ["LICENSE.md", "src/flisp/LICENSE"]))
    terms_from_source = [
        ("FDLIBM in Base", "Sun notice", "https://www.netlib.org/fdlibm/",
         ["base/special/rem_pio2.jl", "base/special/hyperbolic.jl"], r"(?m)^#+ Copyright \(C\) 1993.*(?:\n#+.*){5}"),
        ("CRC-32C in Julia", "Zlib", f"{julia_origin(args)}/src/crc32c.c",
         ["src/crc32c.c"], r"(?s)^/\*.*?\*/\s*/\*.*?\*/"),
    ]
    if "link/libjulia-codegen.a" in link_paths or "link/libjulia-codegen-debug.a" in link_paths:
        terms_from_source.append(("LLVM disassembler code in Julia", "NCSA", f"{julia_origin(args)}/src/disasm.cpp",
                                  ["src/disasm.cpp"], r"(?ms)^// University of Illinois/NCSA.*?^// SOFTWARE\."))
        terms_from_source.append(("LDC target ABI code in Julia", "BSD-3-Clause",
                                  f"{julia_origin(args)}/src/abi_llvm.cpp",
                                  ["src/abi_llvm.cpp"], r"(?ms)^// Copyright \(c\) 2007-2012 LDC Team\..*?^// SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE\."))
    for name, terms, source, paths, pattern in terms_from_source:
        texts = []
        for path in paths:
            texts.append((path, embedded_notice(path, (SOURCE / path).read_text(), pattern)))
        add(notices, name, revision, terms, source, paths, texts)
    base = julia_dir / "base"
    verify_files(base, SOURCE / "base", source_paths(SOURCE / "base"), julia_dir, covered)
    staging = args.build_prefix / "share/julia"
    verify_files(base, staging / "base", set(map(Path, BASE_GENERATED)), julia_dir, covered)
    verify_files(julia_dir / "test", SOURCE / "test", source_paths(SOURCE / "test"), julia_dir, covered)
    verify_files(julia_dir, SOURCE / "contrib", {Path("julia-config.jl")}, julia_dir, covered)
    for path in license_files(base):
        if path == Path("ryu/LICENSE.md"):
            add(notices, "Ryu in Base", revision, "Boost Software License 1.0",
                "https://github.com/ulfjack/ryu", ["share/julia/base/ryu/"], text_files(base, [path]))
        else:
            add(notices, "Base bundled notice", revision, "See the upstream licence text below",
                f"{julia_origin(args)}/base", [f"share/julia/base/{path.parent}/"], text_files(base, [path]))
    for path in sorted(julia_dir.iterdir()):
        if path.name in ("base", "test", "julia-config.jl", "THIRD-PARTY-NOTICES.txt", "artifacts"):
            continue
        if path.name in ("Compiler", "JuliaLowering", "JuliaSyntax"):
            project_notice(notices, args, path, covered)
        elif path.name == "stdlib":
            for version in sorted(path.iterdir()):
                if not version.is_dir():
                    raise ValueError(f"no notice for bundled file: stdlib/{version.name}")
                for package in sorted(version.iterdir()):
                    project_notice(notices, args, package, covered)
        elif path.name == "terminfo":
            version, texts = read_source_notices(args, "terminfo", ["licenses/TermInfoDB/COPYING"])
            allowed = archive_paths(args.cache / (version + ".any.tar.gz"), "terminfo")
            verify_files(path, staging / "terminfo", allowed, julia_dir, covered)
            add(notices, "TermInfoDB", version, "ncurses (MIT-style)", "https://github.com/JuliaPackaging/Yggdrasil/tree/master/T/TermInfoDB",
                ["share/julia/terminfo/"], texts)
        elif path.name == "cert.pem":
            version = pinned("libgit2", "MOZILLA_CACERT_VERSION")
            verify_files(julia_dir, staging, {Path("cert.pem")}, julia_dir, covered)
            add(notices, "Mozilla CA certificates", version, "MPL-2.0",
                f"https://curl.se/ca/cacert-{version}.pem", ["share/julia/cert.pem"],
                text_files(HERE / "licenses", ["MPL-2.0.txt"]))
    if (julia_dir / "artifacts").is_dir():
        artifacts_notices(notices, args, covered, extra)
    for path in julia_dir.rglob("*"):
        relative = path.relative_to(julia_dir)
        if relative == Path("THIRD-PARTY-NOTICES.txt") or (path.is_dir() and not path.is_symlink()):
            continue
        if relative in extra and path.is_file() and not path.is_symlink():
            for entry in extra[relative]:
                add(notices, *entry[:4], [f"share/julia/{relative}"], entry[4])
        elif relative not in covered:
            raise ValueError(f"no notice for bundled file: {relative}")


SPDX = {
    "MIT with the bundled notices below": "MIT AND BSD-3-Clause",
    "MIT and bundled notices": "MIT AND BSD-2-Clause AND ISC",
    "MIT and Unicode data terms": "MIT AND Unicode-DFS-2015",
    "BSD-3-Clause and PCRE2 exceptions": "BSD-3-Clause WITH PCRE2-exception",
    "MIT and Apache-2.0 WITH LLVM-exception": "MIT AND Apache-2.0 WITH LLVM-exception",
    "GPL-2.0-only WITH Libgit2-exception and bundled notices": "GPL-2.0-only WITH Libgit2-exception AND MIT",
    "Apache-2.0, LLVM exception, MIT, BSD-2-Clause, BSD-3-Clause and CC0-1.0":
        "Apache-2.0 WITH LLVM-exception AND MIT AND BSD-2-Clause AND BSD-3-Clause AND CC0-1.0",
    LLVM_LICENSE: "Apache-2.0 WITH LLVM-exception",
    "Sun notice": "SunPro",
    "See the upstream licence texts below": "LicenseRef-Bundled",
    "See the upstream licence text below": "LicenseRef-Base",
    "Boost Software License 1.0": "BSL-1.0",
    "ncurses (MIT-style)": "MIT",
}


def repository_id(url, revision, published):
    if re.fullmatch(r"[0-9a-f]{40}", revision):
        return {"url": url, "commit": revision, "publication": "published" if published else "local"}
    if published:
        raise ValueError(f"published source requires a full commit for {url}")
    return {"url": url, "revision": revision, "publication": "local"}


def source_id(args, name, version, url, explicit):
    if explicit:
        return explicit.copy()
    if name.startswith("Artifact "):
        return {"gitTree": version}
    if name == "JavaScript host":
        return repository_id(args.host_url, args.host_revision, args.host_published)
    if url == julia_origin(args) or url.startswith(julia_origin(args) + "/") or name in ("FDLIBM in Base", "Ryu in Base"):
        return repository_id(args.julia_url, args.revision, args.julia_published)
    if match := re.search(r"\b[0-9a-f]{40}\b", version + " " + url):
        return {"commit": match[0]}
    if name == "Mozilla CA certificates":
        return {"sha256": digest(args.julia_dir / "cert.pem")}
    for suffix in (".tar.gz", ".tar.bz2", ".any.tar.gz", ".tar.xz"):
        archive = args.cache / (version + suffix)
        if archive.is_file():
            return {"sha256": digest(archive)}
    raise ValueError(f"{name}: specify commit or sha256 in WASI_NOTICE_MANIFEST")


def install(args, notices, provenance):
    dest = args.julia_dir.parent / "wasi-licenses"
    dest.mkdir(exist_ok=True)
    records = []
    for key, (files, texts) in sorted(notices.items()):
        name, version, terms, source = key
        identity = source_id(args, name, version, source, provenance.get(key))
        identity.setdefault("url", source.split(" ")[0].rstrip(";"))
        linked = any(f.startswith(("link/", "src/", "base/")) for f in files) or name == "Ryu in Base"
        record = dict(name=name, version=version, license=SPDX.get(terms, terms), terms=terms,
                      source=identity,
                      origin=source, files=sorted(files), binaries=[str(args.binary)] if linked else [],
                      texts=[])
        if name.startswith("Artifact "):
            record["license"] = "LicenseRef-Artifact-" + version
        for label, content in sorted(texts.items()):
            if key in provenance:
                label = Path(label).name
            data = content.encode()
            sha = hashlib.sha256(data).hexdigest()
            path = dest / (sha + ".txt")
            path.write_bytes(data)
            record["texts"].append(dict(name=label, file=path.name, sha256=sha))
        records.append(record)
    receipt = dest / "link.json"
    tmp = receipt.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(schemaVersion=1, target=args.triple, components=records),
                              sort_keys=True, separators=(",", ":")) + "\n")
    tmp.replace(receipt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--julia-dir", type=Path, required=True)
    parser.add_argument("--host-dir", type=Path, required=True)
    parser.add_argument("--host-source", type=Path, required=True)
    parser.add_argument("--host-revision", required=True)
    parser.add_argument("--host-url", required=True)
    parser.add_argument("--julia-url", default="https://github.com/JuliaLang/julia")
    parser.add_argument("--julia-published", action="store_true")
    parser.add_argument("--host-published", action="store_true")
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--build-libdir", type=Path, required=True)
    parser.add_argument("--build-prefix", type=Path, required=True)
    parser.add_argument("--built-llvm", action="store_true")
    parser.add_argument("--sdk-root", type=Path)
    parser.add_argument("--triple", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--image", type=Path)
    parser.add_argument("--extra", type=Path)
    args = parser.parse_args()
    if args.binary.is_absolute() or args.binary.name != "julia.wasm":
        parser.error("--binary must be a prefix-relative path to julia.wasm")
    notices = defaultdict(lambda: (set(), {}))
    extra = defaultdict(list)
    bundled = defaultdict(list)
    provenance = {}
    if args.extra:
        for record in tomllib.loads(args.extra.read_text())["component"]:
            entry = tuple(record[key] for key in ("name", "version", "license", "source"))
            texts = text_files(args.extra.parent, record["texts"])
            provenance[entry] = {k: record[k] for k in ("commit", "sha256") if k in record}
            for archive in record.get("inputs", []):
                extra[(args.extra.parent / archive).resolve()].append((*entry, texts))
            for name in record.get("bundled", []):
                path = Path(name)
                if path.is_absolute() or ".." in path.parts:
                    raise ValueError(f"invalid bundled notice path: {name}")
                bundled[path].append((*entry, texts))
    link_paths = linked_notices(notices, args, extra)
    bundled_notices(notices, args, link_paths, bundled)
    install(args, notices, provenance)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"WASI notices: {error.stderr or error}")
    except (OSError, ValueError, KeyError, tarfile.TarError) as error:
        sys.exit(f"WASI notices: {error}")
