"""The project's own icon (application/config/icon) and version (application/config/version) in a build: the Windows
program's icon and version resource, the macOS .icns, the Linux .desktop file and icon, the web page's favicon.

The picture is drawn at each size by Godot itself, so every format Godot reads works (PNG, SVG, WebP, JPG). The rest is
written here, with the standard library: ICO and ICNS files, and the resource section of a Windows program, which is
rebuilt the way Godot's own exporter does it, with no rcedit."""

import re
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

from .platform import ModotError, find_importer

SIZES = (16, 32, 48, 64, 128, 256, 512)

# Godot draws the icon at every size: square, centred, transparent around it. SVG is drawn at each size, not scaled.
RENDER = """extends SceneTree

func _init() -> void:
	var args := OS.get_cmdline_user_args()
	var source := args[0]
	var folder := args[1]
	var data := FileAccess.get_file_as_bytes(source)
	if data.is_empty():
		push_error("cannot read " + source)
		quit(2)
		return
	var svg := source.get_extension().to_lower() == "svg"
	var base := Image.new()
	var error: int = OK
	if svg:
		error = base.load_svg_from_buffer(data, 1.0)
	else:
		base = Image.load_from_file(source)
	if error != OK or base == null or base.is_empty():
		push_error("cannot read the picture " + source)
		quit(3)
		return
	for size_text in args.slice(2):
		var size := int(size_text)
		var picture := Image.new()
		var longest := maxf(base.get_width(), base.get_height())
		if svg:
			picture.load_svg_from_buffer(data, size / longest)
		else:
			picture.copy_from(base)
			picture.resize(maxi(1, roundi(base.get_width() * size / longest)), maxi(1, roundi(base.get_height() * size / longest)), Image.INTERPOLATE_LANCZOS)
		picture.convert(Image.FORMAT_RGBA8)
		var square := Image.create(size, size, false, Image.FORMAT_RGBA8)
		square.blit_rect(picture, Rect2i(Vector2i.ZERO, picture.get_size()), Vector2i((size - picture.get_width()) / 2, (size - picture.get_height()) / 2))
		var raw := FileAccess.open(folder.path_join("%d.rgba" % size), FileAccess.WRITE)
		raw.store_buffer(square.get_data())
		raw.close()
	quit(0)
"""


def icon_file(project, setting):
    """The icon file the project names, or None (nothing named, or not a file of the project)."""
    named = re.sub(r"^res://", "", setting or "")
    if not named:
        return None
    path = (project / named).resolve()
    if not path.is_file() or not path.is_relative_to(project.resolve()):
        return None
    return path


def render(project, source, sizes=SIZES):
    """{size: RGBA bytes} drawn by Godot. Raises ModotError when it can't be drawn."""
    with tempfile.TemporaryDirectory(prefix="modot-icon-") as temp:
        script, log = Path(temp) / "icon.gd", Path(temp) / "log"
        script.write_text(RENDER, encoding="utf-8")
        with open(log, "w") as out:
            try:
                subprocess.run([find_importer(), "--headless", "--path", temp, "--script", str(script), "--",
                                str(source), temp, *map(str, sizes)], stdin=subprocess.DEVNULL, stdout=out,
                               stderr=subprocess.STDOUT, timeout=120)
            except subprocess.TimeoutExpired:
                raise ModotError("Godot spent two minutes drawing the icon and was stopped.") from None
        pictures = {}
        for size in sizes:
            raw = Path(temp) / f"{size}.rgba"
            if not raw.is_file() or raw.stat().st_size != size * size * 4:
                raise ModotError(f"Godot could not draw the icon {source.name}.", log=log.read_text(errors="replace")[-400:])
            pictures[size] = raw.read_bytes()
    return pictures


def png(size, rgba):
    """A PNG file of a square RGBA picture."""
    rows = b"".join(b"\0" + rgba[row * size * 4:(row + 1) * size * 4] for row in range(size))

    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def dib(size, rgba):
    """The picture as the bitmap inside an .ico: 32 bits a pixel, bottom row first, and an empty mask."""
    pixels = bytearray()
    for row in range(size - 1, -1, -1):
        line = rgba[row * size * 4:(row + 1) * size * 4]
        pixels += bytes(b for i in range(0, len(line), 4) for b in (line[i + 2], line[i + 1], line[i], line[i + 3]))
    mask = b"\0" * (((size + 31) // 32) * 4 * size)
    return struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(pixels) + len(mask), 0, 0, 0, 0) + bytes(pixels) + mask


def ico_images(pictures):
    """[(size, bytes)] as an icon holds them: PNG at 256, bitmaps below it (older Windows reads those)."""
    return [(size, png(size, rgba) if size >= 256 else dib(size, rgba)) for size, rgba in sorted(pictures.items()) if size <= 256]


def ico(pictures):
    """The contents of an .ico file."""
    images = ico_images(pictures)
    head, body, at = struct.pack("<HHH", 0, 1, len(images)), b"", 6 + 16 * len(images)
    entries = b""
    for size, data in images:
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), at + len(body))
        body += data
    return head + entries + body


ICNS_TYPES = {16: b"icp4", 32: b"icp5", 64: b"icp6", 128: b"ic07", 256: b"ic08", 512: b"ic09"}


def icns(pictures):
    """The contents of a macOS .icns file (PNG pictures, which every macOS that runs Godot reads)."""
    body = b"".join(kind + struct.pack(">I", 8 + len(data)) + data
                    for size, kind in ICNS_TYPES.items() if size in pictures for data in [png(size, pictures[size])])
    return b"icns" + struct.pack(">I", 8 + len(body)) + body


def desktop_file(name, description, icon=True):
    """A .desktop entry for the Linux folder. It finds the program beside itself, wherever the folder is. The icon, which
    launchers look up by name, is the .png beside it: put that in an icon folder (see the reference)."""
    return ("[Desktop Entry]\nType=Application\nName={n}\nComment={c}\nCategories=Game;\n{i}"
            "Exec=sh -c 'cd \"$(dirname \"$1\")\" && exec \"./{n}\"' sh %k\nTerminal=false\n"
            ).format(n=name, c=description or name, i=f"Icon={name}\n" if icon else "")


# ---- the resource section of a Windows program ----

RT_ICON, RT_GROUP_ICON, RT_VERSION = 3, 14, 16
ENGLISH = 0x409


def _pad(data, to=4):
    return data + b"\0" * (-len(data) % to)


def _block(key, value=b"", children=b"", text=False, words=None):
    """One node of a version resource: length, value length, type, key, value, children."""
    inner = _pad(struct.pack("<HHH", 0, 0, 0) + key.encode("utf-16-le") + b"\0\0") + value
    inner = _pad(inner) + children if children else inner
    length = len(inner)
    value_length = words if words is not None else len(value)
    return struct.pack("<HHH", length, value_length, 1 if text else 0) + inner[6:]


def version_numbers(version):
    """(a, b, c, d) from the numbers a version string starts with: '1.2' is 1, 2, 0, 0."""
    numbers = [int(n) for n in re.findall(r"\d+", version)[:4]]
    return tuple(min(n, 65535) for n in numbers + [0] * (4 - len(numbers)))


def version_resource(name, version, description, program):
    """The VERSIONINFO resource: numbers and the strings Windows shows in the file's properties."""
    a, b, c, d = version_numbers(version)
    fixed = struct.pack("<IIIIIIIIIIIII", 0xFEEF04BD, 0x10000, (a << 16) | b, (c << 16) | d, (a << 16) | b, (c << 16) | d,
                        0x3F, 0, 0x40004, 0x1, 0, 0, 0)
    strings = [("FileDescription", description or name), ("FileVersion", version), ("InternalName", name),
               ("OriginalFilename", program), ("ProductName", name), ("ProductVersion", version)]
    table = b"".join(_pad(_block(key, (value + "\0").encode("utf-16-le"), text=True, words=len(value) + 1)) for key, value in strings)
    string_info = _block("StringFileInfo", children=_block("040904B0", children=table))
    var_info = _block("VarFileInfo", children=_block("Translation", struct.pack("<HH", ENGLISH, 0x4B0)))
    return _block("VS_VERSION_INFO", fixed, _pad(string_info) + var_info)


def group_icon(images):
    """The GRPICONDIR that names the icon pictures, whose ids follow 1, 2, ..."""
    body = b"".join(struct.pack("<BBBBHHIH", size % 256, size % 256, 0, 0, 1, 32, len(data), at)
                    for at, (size, data) in enumerate(images, 1))
    return struct.pack("<HHH", 0, 1, len(images)) + body


class _Resources:
    """A resource tree: type -> name -> language -> bytes. A name is a number, or text."""

    def __init__(self):
        self.tree = {}

    def put(self, kind, name, lang, data):
        self.tree.setdefault(kind, {}).setdefault(name, {})[lang] = data

    def read(self, section, base_rva):
        """Takes in the resources of an existing section (its bytes, and where it sits in memory)."""
        def key(raw):
            if raw & 0x80000000:
                at = raw & 0x7FFFFFFF
                length, = struct.unpack_from("<H", section, at)
                return section[at + 2:at + 2 + 2 * length].decode("utf-16-le")
            return raw

        def directory(at):
            named, numbered = struct.unpack_from("<HH", section, at + 12)
            return [(key(struct.unpack_from("<I", section, at + 16 + 8 * i)[0]),
                     struct.unpack_from("<I", section, at + 20 + 8 * i)[0]) for i in range(named + numbered)]
        for kind, to_kind in directory(0):
            for name, to_name in directory(to_kind & 0x7FFFFFFF):
                for lang, to_data in directory(to_name & 0x7FFFFFFF):
                    rva, size = struct.unpack_from("<II", section, to_data)
                    self.put(kind, name, lang, section[rva - base_rva:rva - base_rva + size])

    def build(self, base_rva):
        """The section's bytes, for a section that will sit at `base_rva` in memory. Names that are text come first in each
        directory, as Windows wants, and their text follows the data entries."""
        def ordered(keys):
            return sorted(keys, key=lambda k: (isinstance(k, int), k if isinstance(k, int) else k.upper()))
        kinds = ordered(self.tree)
        pairs = [(k, n) for k in kinds for n in ordered(self.tree[k])]
        leaves = [(k, n, lang) for k, n in pairs for lang in ordered(self.tree[k][n])]
        at = 16 + 8 * len(kinds)
        kind_dir = {}
        for k in kinds:
            kind_dir[k] = at
            at += 16 + 8 * len(self.tree[k])
        name_dir = {}
        for k, n in pairs:
            name_dir[k, n] = at
            at += 16 + 8 * len(self.tree[k][n])
        entry_at = {leaf: at + 16 * i for i, leaf in enumerate(leaves)}
        at += 16 * len(leaves)
        texts, text_at = bytearray(), {}
        for word in sorted({w for w in [*kinds, *(n for _, n in pairs)] if isinstance(w, str)}):
            text_at[word] = at + len(texts)
            texts += struct.pack("<H", len(word)) + word.encode("utf-16-le")
        texts = _pad(bytes(texts))
        blob_at, blobs = at + len(texts), {}
        for leaf in leaves:
            blobs[leaf] = blob_at
            blob_at += len(_pad(self.tree[leaf[0]][leaf[1]][leaf[2]]))

        def header(keys):
            return struct.pack("<IIHHHH", 0, 0, 0, 0, sum(isinstance(k, str) for k in keys), sum(isinstance(k, int) for k in keys))

        def name(k):
            return 0x80000000 | text_at[k] if isinstance(k, str) else k
        out = bytearray(header(kinds))
        for k in kinds:
            out += struct.pack("<II", name(k), 0x80000000 | kind_dir[k])
        for k in kinds:
            out += header(self.tree[k])
            for n in ordered(self.tree[k]):
                out += struct.pack("<II", name(n), 0x80000000 | name_dir[k, n])
        for k, n in pairs:
            out += header(self.tree[k][n])
            for lang in ordered(self.tree[k][n]):
                out += struct.pack("<II", name(lang), entry_at[k, n, lang])
        for leaf in leaves:
            out += struct.pack("<IIII", base_rva + blobs[leaf], len(self.tree[leaf[0]][leaf[1]][leaf[2]]), 0, 0)
        out += texts
        for leaf in leaves:
            out += _pad(self.tree[leaf[0]][leaf[1]][leaf[2]])
        return bytes(out)


def set_resources(program, name, version, description, images):
    """Puts the icon and the version into a Windows program (a file written by Godot's own build, or modot's).
    The old resources other than icon and version, such as the manifest, are kept. The new resource section is added after
    the last one and the old is left unused, which is how the program stays valid wherever its sections lie."""
    data = bytearray(Path(program).read_bytes())
    if data[:2] != b"MZ":
        raise ModotError(f"{Path(program).name} is not a Windows program.")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise ModotError(f"{Path(program).name} is not a Windows program.")
    count, = struct.unpack_from("<H", data, pe + 6)
    optional_size, = struct.unpack_from("<H", data, pe + 20)
    opt = pe + 24
    magic, = struct.unpack_from("<H", data, opt)
    if magic not in (0x10B, 0x20B):
        raise ModotError(f"{Path(program).name} is not a Windows program.")
    directories = opt + (112 if magic == 0x20B else 96)
    section_alignment, file_alignment = struct.unpack_from("<II", data, opt + 32)
    table = opt + optional_size
    sections = [struct.unpack_from("<8sIIIIIIHHI", data, table + 40 * i) for i in range(count)]
    resource_rva, _ = struct.unpack_from("<II", data, directories + 16)
    resources = _Resources()
    for _, virtual_size, rva, raw_size, raw_at, *_rest in sections:
        if rva <= resource_rva < rva + max(virtual_size, raw_size) and resource_rva:
            resources.read(bytes(data[raw_at:raw_at + raw_size]), rva)
    resources.tree.pop(RT_VERSION, None)
    if images:  # without a picture, the program keeps the icon it has
        for kind in (RT_ICON, RT_GROUP_ICON):
            resources.tree.pop(kind, None)
        for number, (_, image) in enumerate(images, 1):
            resources.put(RT_ICON, number, ENGLISH, image)
        resources.put(RT_GROUP_ICON, 1, ENGLISH, group_icon(images))
    resources.put(RT_VERSION, 1, ENGLISH, version_resource(name, version, description, Path(program).name))
    first_raw = min(s[4] for s in sections if s[3])
    if table + 40 * (count + 1) > first_raw:
        raise ModotError(f"{Path(program).name} has no room for another section.")
    last = max(sections, key=lambda s: s[2])
    new_rva = -(-(last[2] + max(last[1], last[3])) // section_alignment) * section_alignment
    body = resources.build(new_rva)
    new_raw = -(-len(data) // file_alignment) * file_alignment
    data += b"\0" * (new_raw - len(data))
    padded = body + b"\0" * (-len(body) % file_alignment)
    data += padded
    # 0x40000040: initialized data that can be read.
    struct.pack_into("<8sIIIIIIHHI", data, table + 40 * count, b".rsrc2\0\0", len(body), new_rva, len(padded), new_raw, 0, 0, 0, 0, 0x40000040)
    struct.pack_into("<H", data, pe + 6, count + 1)
    struct.pack_into("<I", data, opt + 56, -(-(new_rva + len(body)) // section_alignment) * section_alignment)  # SizeOfImage
    initialized, = struct.unpack_from("<I", data, opt + 8)
    struct.pack_into("<I", data, opt + 8, initialized + len(padded))
    struct.pack_into("<II", data, directories + 16, new_rva, len(body))
    struct.pack_into("<I", data, opt + 64, 0)  # the checksum, which Windows doesn't ask of programs
    Path(program).write_bytes(data)
