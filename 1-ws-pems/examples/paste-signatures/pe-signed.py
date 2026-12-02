#!/usr/bin/env python3
"""Say whether each Windows binary named on stdin carries a signature.

    find . -iname '*.dll' | pe-signed.py      ->  "signed PATH" or "unsigned PATH"

A nonempty Certificate Table in the PE header means an embedded Authenticode
signature. This checks only that a signature is there. It does not check the
certificate, the signature or the timestamp. Python standard library only.
"""

import struct
import sys

PE32_MAGIC = 0x10B
PE32_PLUS_MAGIC = 0x20B
CERTIFICATE_TABLE_INDEX = 4


def has_signature(path: str) -> bool:
    with open(path, "rb") as binary:
        def read_at(offset: int, size: int) -> bytes:
            binary.seek(offset)
            data = binary.read(size)
            if len(data) != size:
                raise ValueError(f"{path}: incomplete PE header")
            return data

        if read_at(0, 2) != b"MZ":
            raise ValueError(f"{path}: missing DOS header")
        pe_offset = struct.unpack("<I", read_at(0x3C, 4))[0]
        if read_at(pe_offset, 4) != b"PE\0\0":
            raise ValueError(f"{path}: missing PE header")

        # The optional header follows the 4-byte PE signature and the 20-byte COFF header.
        optional_header_offset = pe_offset + 24
        magic = struct.unpack("<H", read_at(optional_header_offset, 2))[0]
        if magic == PE32_PLUS_MAGIC:
            directory_offset = optional_header_offset + 112
        elif magic == PE32_MAGIC:
            directory_offset = optional_header_offset + 96
        else:
            raise ValueError(f"{path}: unsupported optional header format")

        certificate_entry = directory_offset + CERTIFICATE_TABLE_INDEX * 8
        _, certificate_size = struct.unpack("<II", read_at(certificate_entry, 8))
        return certificate_size > 0


def main() -> None:
    for line in sys.stdin:
        path = line.rstrip("\n")
        if path:
            print("signed" if has_signature(path) else "unsigned", path)


if __name__ == "__main__":
    main()
