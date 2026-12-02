# Examples for your own release

Three small tools from the fixes in experiment 1, written so that they can be
read and adapted for another project. They are examples, not libraries: they
are not versioned or maintained here. The versions that WS.PEMS runs are in
its own repository, which is not public; these copies leave out everything
specific to WS.PEMS and to Weel-Sandvig.

| Folder | What it does | Fixes |
| --- | --- | --- |
| [build-record/](build-record/) | Writes a build record: what a verifier needs to rebuild a release and check every file and image by hash | [E1-S1-02](../results/findings.md#e1-s1-02), [E1-S2-04](../results/findings.md#e1-s2-04) and the other causes fixed "by the verifier" |
| [sort-webpack-inputs/](sort-webpack-inputs/) | A webpack 5 plugin for Next.js that sorts pages, modules and their links before webpack makes chunks, so build timing cannot change the output | [E1-S3-09](../results/findings.md#e1-s3-09), [E1-S3-10](../results/findings.md#e1-s3-10) |
| [paste-signatures/](paste-signatures/) | Checks an unsigned rebuild against a signed Windows release by copying the release's signatures onto the rebuild | [E1-S5-05](../results/findings.md#e1-s5-05) |

## build-record

```bash
python3 build-record.py \
  --repository https://github.com/OWNER/REPO --commit v1.2.3 --tag v1.2.3 \
  --assets release-assets/ --images images/ --registry ghcr.io/OWNER \
  --pins build-pins.json --env APP_VERSION=v1.2.3 \
  --workflow .github/workflows/release.yml --output build-record.json
```

Publish `build-record.json` with the release. A verifier checks out the
commit, installs each pinned tool and checks its digest, sets the `env`
values, runs the workflow's build commands, and compares each output with
its `subject` digest. If all match, running the script again on the rebuild
gives the same record.

`--pins` names a file in your repository. It is read at the commit, so the
record always shows the pins that the commit used. Example:

```json
[
  {"uri": "<the SDK archive URL from Microsoft's release metadata>",
   "digest": {"sha512": "<the archive's SHA-512>"},
   "annotations": {"sdk": "10.0.401", "runtime": "<the runtime it carries>"}},
  {"uri": "https://nodejs.org/dist/vX.Y.Z/node-vX.Y.Z-linux-x64.tar.gz",
   "digest": {"sha256": "<from the release's SHASUMS256.txt>"}}
]
```

Take the digests from the publisher's own checksum files, not from a hash
you compute after the download. The SDK's version number does not identify
the compiler (E1-S1-02); the archive's digest does.

## sort-webpack-inputs

Copy `sort-webpack-inputs.js` next to `next.config.js` and add it to the
client build, as the comment at the top of the file shows. Also give Next.js
a fixed build ID (`generateBuildId`), or it draws a random one for every
build ([E1-S3-01](../results/findings.md#e1-s3-01)). The plugin uses webpack
5 internals; it throws rather than build unsorted if they change. Test it by
building twice with random delays on file reads and comparing the outputs.

## paste-signatures

```bash
VERIFY_CAFILE=root.pem ./paste-signatures.sh release-unpacked/ rebuild-unpacked/ [pasted/]
```

Needs `osslsigncode`, `python3` and GNU coreutils, so run it on Linux or in a
container. `VERIFY_CAFILE` is the root that the signing certificate and the
timestamp chain to. `pe-signed.py` is its helper: it only says whether a PE
file carries a signature. With the third folder, the signed rebuild is kept,
so you can pack it again and compare the archives with the release's.

To test the script without your real certificate, sign a build with a
throwaway CA and certificate, run the script on it, and check that it fails
when you change one byte of a rebuilt file or paste another file's signature.
