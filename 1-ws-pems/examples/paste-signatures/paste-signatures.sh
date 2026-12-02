#!/usr/bin/env bash
# paste-signatures.sh: check an unsigned rebuild against a signed release by
# copying the release's Authenticode signatures onto the rebuild.
# An example, adapted from the fix for E1-S5-05 in ../../results/findings.md.
#
#   VERIFY_CAFILE=<root.pem> paste-signatures.sh SIGNED REBUILT [OUTPUT]
#
# Why: a signature holds its own timestamp, so two signings of the same file
# differ, and a rebuild that signs again never matches the release. Instead,
# rebuild without signing, then copy each signature from the release onto
# the rebuilt file. If the rebuild is the same, the copied signature is valid
# and the file equals the release byte for byte.
#
# SIGNED and REBUILT are two folders laid out the same way, for example the
# unpacked release and the unpacked rebuild. For each .exe and .dll that is
# signed in SIGNED and unsigned in REBUILT, the script copies the signature,
# keeps the rebuilt file's mode, and verifies the signature and its
# timestamp against VERIFY_CAFILE. Then it compares the two trees: paths,
# modes and SHA-256 of files, symlink targets and folder names. Files that
# are signed in both (signed by their vendor) are compared as they are.
#
# With OUTPUT, the rebuild with the pasted signatures is kept there, for
# example to pack it again and compare the archives. Without OUTPUT, nothing
# is written outside a temporary folder.
#
# VERIFY_CAFILE holds the root certificate(s) that the signing certificate
# and the timestamp chain to. For a test, use a throwaway CA.
#
# Needs bash, python3, osslsigncode, and GNU coreutils (stat -c, chmod
# --reference): run it on Linux or in a container.
set -euo pipefail
umask 077

usage="Usage: VERIFY_CAFILE=<root.pem> paste-signatures.sh SIGNED REBUILT [OUTPUT]"
signed_directory=${1:?$usage}
rebuilt_directory=${2:?$usage}
output_directory=${3:-}
certificate_authority=${VERIFY_CAFILE:?$usage}
script_directory=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
work_directory=$(mktemp -d)
trap 'rm -rf -- "$work_directory"' EXIT

for directory in "$signed_directory" "$rebuilt_directory"; do
  if [[ ! -d "$directory" ]]; then
    echo "Directory does not exist: $directory" >&2
    exit 1
  fi
done
if [[ -n "$output_directory" ]]; then
  if [[ -e "$output_directory" ]]; then
    echo "Output directory already exists: $output_directory" >&2
    exit 1
  fi
  cp -a -- "$rebuilt_directory" "$output_directory"
  find "$output_directory" -type d -exec chmod u+w -- {} +
fi

# One line per entry, in byte order: "MODE SHA256 PATH" for files,
# "link TARGET PATH" for symlinks, "folder - PATH/" for folders. Lines in
# the optional overrides file replace the entry for their path.
list_files() {
  python3 - "$@" <<'PYTHON'
import hashlib, os, stat, sys

def refuse(error):
    raise error

root = sys.argv[1]
overrides = {}
if len(sys.argv) > 2:
    with open(sys.argv[2], encoding="utf-8") as listing:
        for line in listing:
            mode, digest, path = line.rstrip("\n").split(" ", 2)
            overrides[path] = f"{mode} {digest} {path}"
entries = []
for directory, subdirectories, files in os.walk(root, onerror=refuse):
    for name in subdirectories + files:
        full = os.path.join(directory, name)
        path = "./" + os.path.relpath(full, root)
        if "\n" in path:
            sys.exit(f"a name contains a newline: {path!r}")
        info = os.lstat(full)
        if path in overrides:
            entries.append((path, overrides[path]))
        elif stat.S_ISLNK(info.st_mode):
            entries.append((path, f"link {os.readlink(full)} {path}"))
        elif stat.S_ISDIR(info.st_mode):
            entries.append((path, f"folder - {path}/"))
        else:
            digest = hashlib.sha256()
            with open(full, "rb") as content:
                for block in iter(lambda: content.read(1 << 20), b""):
                    digest.update(block)
            entries.append((path, f"{stat.S_IMODE(info.st_mode):o} {digest.hexdigest()} {path}"))
for path, line in sorted(entries, key=lambda entry: os.fsencode(entry[0])):
    print(line)
PYTHON
}

# The binaries that are signed in the release and unsigned in the rebuild.
# A binary missing from the rebuild is caught by the final comparison.
(cd "$signed_directory" && find . -type f \( -iname '*.exe' -o -iname '*.dll' \) | LC_ALL=C sort) |
  while IFS= read -r file; do [[ -f "$rebuilt_directory/$file" ]] && printf '%s\n' "$file"; done \
  > "$work_directory/binaries" || true
(cd "$signed_directory" && python3 "$script_directory/pe-signed.py" < "$work_directory/binaries") > "$work_directory/release-status"
(cd "$rebuilt_directory" && python3 "$script_directory/pe-signed.py" < "$work_directory/binaries") > "$work_directory/rebuild-status"
paste -d '\t' "$work_directory/release-status" "$work_directory/rebuild-status" |
  awk -F '\t' '$1 ~ /^signed / && $2 ~ /^unsigned / { sub(/^signed /, "", $1); print $1 }' \
  > "$work_directory/to-paste"

failed_count=0
pasted_count=0
: > "$work_directory/pasted-files"
while IFS= read -r file; do
  rm -f -- "$work_directory/signature" "$work_directory/pasted"
  if ! osslsigncode extract-signature -in "$signed_directory/$file" -out "$work_directory/signature" \
         > "$work_directory/paste.log" 2>&1 ||
     ! osslsigncode attach-signature -CAfile "$certificate_authority" -TSA-CAfile "$certificate_authority" \
         -sigin "$work_directory/signature" -in "$rebuilt_directory/$file" -out "$work_directory/pasted" \
         >> "$work_directory/paste.log" 2>&1; then
    echo "SIGNATURE DOES NOT FIT: $file" >&2
    tail -n 5 "$work_directory/paste.log" >&2
    failed_count=$((failed_count + 1))
    continue
  fi
  # Keep the rebuilt file's mode: a packer may use the execute bit.
  chmod --reference="$rebuilt_directory/$file" "$work_directory/pasted"
  if ! osslsigncode verify -CAfile "$certificate_authority" -TSA-CAfile "$certificate_authority" \
         -ignore-crl -in "$work_directory/pasted" > "$work_directory/verification.log" 2>&1 ||
     ! grep -q 'Timestamp Server Signature verification: ok' "$work_directory/verification.log"; then
    echo "NOT VALID: $file" >&2
    failed_count=$((failed_count + 1))
    continue
  fi
  printf '%s %s %s\n' "$(stat -c '%a' "$work_directory/pasted")" \
    "$(sha256sum "$work_directory/pasted" | cut -d ' ' -f 1)" "$file" >> "$work_directory/pasted-files"
  if [[ -n "$output_directory" ]]; then
    mv -- "$work_directory/pasted" "$output_directory/$file"
  fi
  pasted_count=$((pasted_count + 1))
done < "$work_directory/to-paste"
echo "Pasted $pasted_count signature(s); $failed_count failed"

# Compare the whole tree: the output copy, or the rebuild with the pasted
# files' hashes put in place of the unsigned ones.
list_files "$signed_directory" > "$work_directory/release-list"
if [[ -n "$output_directory" ]]; then
  list_files "$output_directory" > "$work_directory/rebuild-list"
else
  list_files "$rebuilt_directory" "$work_directory/pasted-files" > "$work_directory/rebuild-list"
fi
if ! diff "$work_directory/release-list" "$work_directory/rebuild-list" > "$work_directory/differences"; then
  echo "Files differ from the release (<: release, >: rebuild with the signatures pasted):" >&2
  head -n 20 "$work_directory/differences" >&2
  failed_count=$((failed_count + 1))
fi
if [[ "$failed_count" -gt 0 ]]; then
  exit 1
fi
echo "The rebuild with the release's signatures equals the release: $(grep -vc '^folder ' "$work_directory/release-list") file(s), $(grep -c '^folder ' "$work_directory/release-list") folder(s)"
