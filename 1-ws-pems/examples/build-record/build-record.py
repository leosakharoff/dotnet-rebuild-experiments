#!/usr/bin/env python3
"""Write a build record for a release: an in-toto Statement v1 in JSON.

    build-record.py --repository URL --commit SHA --tag TAG --assets DIR
                    [--images DIR] [--image NAME=sha256:HEX ...] [--registry HOST/OWNER]
                    [--pins PATH] [--env KEY=VALUE ...] [--workflow PATH]
                    [--repo-dir DIR] [--type URL] [--output FILE]

An example, adapted from the build record of WS.PEMS (build-manifest.json,
from release v0.0.0-thesis.7). Not a library: read it, then adapt it. See
../README.md.

The record answers what a verifier needs to rebuild the release and check it:

  subject               every published file and image, by SHA-256
  externalParameters    the source (repository, tag, commit), the values a
                        rebuild must set by hand (the version, and
                        SOURCE_DATE_EPOCH = the commit time), the platform and
                        the workflow that built it
  resolvedDependencies  the pinned build tools, by URL and digest, read from
                        the commit itself (--pins)

It holds nothing about the run that made it: no build time, run id, runner
name or path. So a rebuild that reproduces every subject also reproduces the
record byte for byte.

  --assets DIR   The published files. Subfolders are allowed; basenames must
                 be unique. The record itself and *.provenance.json are
                 skipped.
  --images DIR   For each image, NAME.json (the output of
                 `docker buildx imagetools inspect --raw`) or NAME.oci.tar.
                 *.spdx.json and *.provenance.json are skipped.
  --image        NAME=sha256:HEX, the image manifest digest for PLATFORM.
  --pins PATH    A JSON file in the repository, read at --commit: a list of
                 {"uri": ..., "digest": {ALG: HEX}, "annotations": {...}}, one
                 per pinned tool (SDK archive, Node, npm, builder image, ...).
                 If the commit has global.json, one pin must carry
                 "annotations": {"sdk": <its version>}.
  --env KEY=VALUE  A value the release sets by hand, such as APP_VERSION=TAG.

Output: UTF-8 JSON, sorted keys, two-space indent, one final newline, and the
subjects sorted by name in byte order. Python standard library only.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile

DEFAULT_TYPE = ("https://github.com/leosakharoff/dotnet-rebuild-experiments/blob/main/"
                "1-ws-pems/examples/README.md#build-record")
# The platform the release builds on and the images are compared for.
PLATFORM = "linux/amd64"
RECORD_NAME = "build-record.json"
# Run provenance holds build times and run ids, so it is not a subject.
NOT_SUBJECTS = (".provenance.json",)
INDEX_TYPES = ("application/vnd.oci.image.index.v1+json",
               "application/vnd.docker.distribution.manifest.list.v2+json")
IMAGE_TYPES = ("application/vnd.oci.image.manifest.v1+json",
               "application/vnd.docker.distribution.manifest.v2+json")
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def fail(message):
    sys.exit(f"build-record.py: {message}")


def git(repo, *args, check=True):
    run = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    if run.returncode != 0:
        if not check:
            return None
        fail(f"git {' '.join(args)}: {run.stderr.decode(errors='replace').strip()}")
    return run.stdout.decode("utf-8")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def c_sorted(items, key):
    """Sorted as LC_ALL=C sorts: by the UTF-8 bytes, whatever the locale."""
    return sorted(items, key=lambda x: key(x).encode("utf-8"))


def read_assets(folder):
    found = {}
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames.sort()
        for name in filenames:
            if name == RECORD_NAME or name.endswith(NOT_SUBJECTS):
                continue
            if name in found:
                fail(f"two assets named {name} under {folder}")
            found[name] = sha256_file(os.path.join(dirpath, name))
    if not found:
        fail(f"no assets under {folder}")
    return found


def pick_platform(index, read_blob=None):
    """The digest of the PLATFORM image manifest that an index names. Nested
    indexes are followed when read_blob can read them (an OCI layout).
    Attestation manifests are skipped: they hold build times."""
    want_os, want_arch = PLATFORM.split("/")
    found = []
    for entry in index.get("manifests", []):
        annotations = entry.get("annotations") or {}
        if annotations.get("vnd.docker.reference.type") == "attestation-manifest":
            continue
        media = entry.get("mediaType")
        platform = entry.get("platform") or {}
        if media in INDEX_TYPES:
            if read_blob is None:
                fail("an index inside the index; give the image as an OCI layout")
            found.append(pick_platform(json.loads(read_blob(entry["digest"])), read_blob))
        elif media in IMAGE_TYPES:
            if not platform and read_blob is not None:
                config = json.loads(read_blob(json.loads(read_blob(entry["digest"]))["config"]["digest"]))
                platform = {"os": config.get("os"), "architecture": config.get("architecture")}
            if (platform.get("os") == want_os and platform.get("architecture") == want_arch
                    and not platform.get("variant")):
                found.append(entry["digest"])
    if len(found) != 1:
        fail(f"expected one {PLATFORM} image manifest, found {len(found)}")
    return found[0]


def image_from_file(path):
    if path.endswith(".oci.tar"):
        with tarfile.open(path) as t:
            def read_blob(digest):
                algorithm, hexdigest = digest.split(":", 1)
                return t.extractfile(f"blobs/{algorithm}/{hexdigest}").read()
            return pick_platform(json.loads(t.extractfile("index.json").read()), read_blob)
    with open(path, "rb") as f:
        raw = f.read()
    document = json.loads(raw)
    if document.get("mediaType") in IMAGE_TYPES or "config" in document:
        return "sha256:" + hashlib.sha256(raw).hexdigest()
    return pick_platform(document)


def read_images(folder, pairs):
    images = {}
    if folder:
        for name in sorted(os.listdir(folder)):
            if name.endswith((".spdx.json",) + NOT_SUBJECTS):
                continue
            for suffix in (".oci.tar", ".json"):
                if name.endswith(suffix):
                    images[name[:-len(suffix)]] = image_from_file(os.path.join(folder, name))
                    break
    for pair in pairs:
        name, _, digest = pair.partition("=")
        if not name or not digest:
            fail(f"--image {pair}: expected NAME=sha256:HEX")
        images[name] = digest
    for name, digest in images.items():
        if not digest.startswith("sha256:") or not SHA256.match(digest[7:]):
            fail(f"image {name}: {digest} is not a sha256 digest")
    return images


def read_pins(repo, commit, path):
    """The pinned tools, read from the commit, not from the working tree."""
    pins = json.loads(git(repo, "show", f"{commit}:{path}"))
    if not isinstance(pins, list) or not pins:
        fail(f"{path}: expected a nonempty JSON list")
    for pin in pins:
        if not isinstance(pin, dict) or "uri" not in pin or not pin.get("digest"):
            fail(f"{path}: every pin needs a uri and a digest ({pin!r})")
    global_json = git(repo, "show", f"{commit}:global.json", check=False)
    if global_json is not None:
        sdk = json.loads(global_json).get("sdk", {}).get("version")
        if sdk and not any((p.get("annotations") or {}).get("sdk") == sdk for p in pins):
            fail(f"global.json names SDK {sdk}, but no pin in {path} has annotations.sdk = {sdk}")
    return pins


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--repository", required=True, help="the source repository's URL")
    p.add_argument("--commit", required=True)
    p.add_argument("--tag", required=True)
    p.add_argument("--assets", required=True)
    p.add_argument("--images")
    p.add_argument("--image", action="append", default=[])
    p.add_argument("--registry", help="HOST/OWNER of the images, for example ghcr.io/OWNER")
    p.add_argument("--pins")
    p.add_argument("--env", action="append", default=[])
    p.add_argument("--workflow", help="the path of the release workflow in the repository")
    p.add_argument("--repo-dir", default=".")
    p.add_argument("--type", default=DEFAULT_TYPE, help="the URL that defines this record's format")
    p.add_argument("--output")
    a = p.parse_args()

    commit = git(a.repo_dir, "rev-parse", "--verify", f"{a.commit}^{{commit}}").strip()
    epoch = git(a.repo_dir, "show", "-s", "--format=%ct", commit).strip()

    subjects = [{"name": name, "digest": {"sha256": digest}}
                for name, digest in read_assets(a.assets).items()]
    images = read_images(a.images, a.image)
    if images and not a.registry:
        fail("images given without --registry")
    for name, digest in images.items():
        subjects.append({"name": f"pkg:docker/{a.registry}/{name}@{a.tag}?platform={PLATFORM.replace('/', '%2F')}",
                         "digest": {"sha256": digest[7:]}})

    env = {"SOURCE_DATE_EPOCH": epoch}
    for pair in a.env:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            fail(f"--env {pair}: expected KEY=VALUE")
        env[key] = value

    external = {
        "source": {"uri": f"git+{a.repository}@refs/tags/{a.tag}",
                   "digest": {"gitCommit": commit}, "path": "."},
        "env": env,
        "platform": PLATFORM,
    }
    if a.workflow:
        external["workflow"] = {"path": a.workflow}

    statement = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": c_sorted(subjects, lambda s: s["name"]),
        "predicateType": a.type,
        "predicate": {
            "buildDefinition": {
                "buildType": a.type,
                "externalParameters": external,
                "resolvedDependencies": read_pins(a.repo_dir, commit, a.pins) if a.pins else [],
            },
        },
    }
    text = json.dumps(statement, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    if a.output:
        with open(a.output, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
