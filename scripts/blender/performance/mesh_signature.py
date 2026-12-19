"""Compare the serialized base Mesh and its owned data in a Blender 5.x snapshot.

The UI writes an uncompressed copy, so unrelated blocks can be skipped by seeking.
Use that copy's DNA layout, not RNA's evaluated geometry or hardcoded Mesh offsets.
"""

from collections import defaultdict
from functools import lru_cache
import hashlib
import math
import re
import struct


HEADER = struct.Struct("<4sIQQII")
U64 = struct.Struct("<Q")


def read_schema(data):
    # Each SDNA section is aligned to four bytes.
    pos = 4

    def section(tag):
        nonlocal pos
        pos = (pos + 3) & ~3
        if data[pos:pos + 4] != tag:
            raise ValueError("无法解析 Blender 网格结构 " + tag.decode())
        pos += 4

    def count():
        nonlocal pos
        result, = struct.unpack_from("<I", data, pos)
        pos += 4
        return result

    def strings(tag):
        nonlocal pos
        section(tag)
        result = []
        for _ in range(count()):
            end = data.index(b"\0", pos)
            result.append(data[pos:end].decode())
            pos = end + 1
        return result

    names = strings(b"NAME")
    types = strings(b"TYPE")
    section(b"TLEN")
    sizes = struct.unpack_from(f"<{len(types)}H", data, pos)
    pos += 2 * len(types)
    section(b"STRC")
    layouts = {}
    for _ in range(count()):
        typ, fields = struct.unpack_from("<HH", data, pos)
        pos += 4
        layout = {}
        offset = 0
        for _ in range(fields):
            child, field = struct.unpack_from("<HH", data, pos)
            pos += 4
            name = names[field]
            length = math.prod(map(int, re.findall(r"\[(\d+)\]", name)))
            stride = 8 if "*" in name else sizes[child]
            layout[name] = (offset, types[child], length, stride)
            offset += length * stride
        layouts[types[typ]] = (sizes[typ], layout)
    return layouts


def mesh_signatures(path, wanted):
    if not wanted:
        return {}
    with path.open("rb") as stream:
        if not re.fullmatch(rb"BLENDER17-01v05\d\d", stream.read(17)):
            raise ValueError("网格比对需要 Blender 5.x 的未压缩快照")
        # Locate the schema first. The Mesh ID name offset also comes from DNA.
        while True:
            code, _, _, size, _, _ = HEADER.unpack(stream.read(HEADER.size))
            if code == b"DNA1":
                layouts = read_schema(stream.read(size))
                break
            stream.seek(size, 1)
        types = list(layouts)
        id_size, id_fields = layouts["ID"]
        name_offset = next(value[0] for key, value in id_fields.items() if key.startswith("name["))

        @lru_cache(None)
        def pointers(typ):
            result = []
            for name, (offset, child, count, stride) in layouts[typ][1].items():
                if "*" in name:
                    result.extend(offset + i * stride for i in range(count))
                elif child in layouts:
                    result.extend(offset + i * stride + sub
                                  for i in range(count) for sub in pointers(child))
            return result

        stream.seek(17)
        by_name = defaultdict(list)
        group = None
        while True:
            code, sdna, address, size, count, _ = HEADER.unpack(stream.read(HEADER.size))
            start = stream.tell()
            if code == b"ENDB":
                break
            if code != b"DATA":
                group = None
            if code == b"ME\0\0":
                stream.seek(start + name_offset + 2)
                name = stream.read(256).split(b"\0", 1)[0].decode("utf8")
                if name in wanted:
                    group = []
                    by_name[name].append(group)
            if group is not None and types[sdna] != "LibraryWeakReference":
                group.append((types[sdna], address, start, size, count))
            stream.seek(start + size)

        def signature(blocks):
            local = {block[1]: i for i, block in enumerate(blocks)}
            digest = hashlib.sha256()
            for typ, _, start, size, count in blocks:
                digest.update(typ.encode() + b"\0" + struct.pack("<QQ", size, count))
                stream.seek(start)
                if typ == "raw_data":
                    remaining = size
                    while remaining:
                        chunk = stream.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            raise ValueError("工程快照不完整")
                        digest.update(chunk)
                        remaining -= len(chunk)
                    continue
                stride, fields = layouts[typ]
                if size != stride * count or size > 16 * 1024 * 1024:
                    return None  # Unknown representation: keep this mesh independent.
                payload = bytearray(stream.read(size))
                for index in range(count):
                    for offset in pointers(typ):
                        if typ == "Mesh" and offset < id_size:
                            continue  # ID ownership/metadata is checked in Blender.
                        pos = index * stride + offset
                        value, = U64.unpack_from(payload, pos)
                        if typ in {"AttributeArray", "AttributeSingle"} and offset == fields["*sharing_info"][0]:
                            U64.pack_into(payload, pos, 0)  # runtime reference count handle
                        elif value in local:
                            digest.update(struct.pack("<QQ", pos, local[value]))
                            U64.pack_into(payload, pos, 0)
                digest.update(b"\xff" + (payload[id_size:] if typ == "Mesh" else payload))
            return digest.digest()

        return {name: signature(groups[0]) for name, groups in by_name.items() if len(groups) == 1}
