#!/usr/bin/env python3
"""Packs Godot's class reference into modot/godot_docs.json.xz, which `modot doc` reads.

Usage: tools/make_docs.py <folder with Godot's source> [<file listing the classes of the trimmed 3D player>]
Only the XML files are needed. To get them:
  git clone --depth 1 --branch 4.8-stable --filter=blob:none --no-checkout https://github.com/godotengine/godot
  cd godot && git sparse-checkout set --no-cone '/doc/classes/*.xml' '/modules/*/doc_classes/*.xml' && git checkout
"""

import json
import lzma
import re
import sys
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path


def plain(node):
    """Godot's markup as short plain text. Only the GDScript examples are kept."""
    text = textwrap.dedent((node.text or "") if node is not None else "").strip()
    text = re.sub(r"\[/?codeblocks\]", "", text)
    text = re.sub(r"\[csharp.*?\[/csharp\]", "", text, flags=re.S)
    code = []

    def keep(match):
        code.append(match[1].strip("\n"))
        return f"\0{len(code) - 1}\0"
    text = re.sub(r"\[(?:codeblock|gdscript)[^\]]*\](.*?)\[/(?:codeblock|gdscript)\]", keep, text, flags=re.S)
    text = re.sub(r"\[code[^\]]*\](.*?)\[/code\]", r"`\1`", text)
    text = re.sub(r"\[(?:param|method|member|signal|constant|enum|theme_item|annotation|constructor|operator) ([^\]]+)\]", r"\1", text)
    text = re.sub(r"\[url=([^\]]+)\](.*?)\[/url\]", r"\2 (\1)", text)
    text = re.sub(r"\[/?(?:b|i|u|s|kbd|center)\]", "", text)
    text = re.sub(r"\[([A-Z@]\w*|int|float|bool)\]", r"\1", text).replace("[lb]", "[").replace("[rb]", "]").replace("[br]", "\n")
    text = text.replace("$DOCS_URL", "https://docs.godotengine.org/en/4.8")
    text = "\n".join(line.strip() for line in text.split("\n") if line.strip())
    return re.sub(r"\0(\d+)\0", lambda m: textwrap.indent(textwrap.dedent(code[int(m[1])]), "    "), text)


def signature(node, name):
    given = node.find("return")
    takes = ", ".join(f"{p.get('name')}: {p.get('type')}" + (f" = {p.get('default')}" if p.get("default") is not None else "")
                      for p in sorted(node.findall("param"), key=lambda p: int(p.get("index"))))
    if "vararg" in (node.get("qualifiers") or ""):
        takes += ", ..." if takes else "..."
    gives = f" -> {given.get('enum') or given.get('type')}" if given is not None else ""
    marks = [q for q in (node.get("qualifiers") or "").split() if q in ("static", "virtual")]
    return " ".join([*marks, f"{name}({takes}){gives}"])


def read(file):
    top = ET.parse(file).getroot()
    entry = {"brief": plain(top.find("brief_description")), "text": plain(top.find("description"))}
    if top.get("inherits"):
        entry["inherits"] = top.get("inherits")
    if top.get("deprecated") is not None:
        entry["deprecated"] = top.get("deprecated") or True
    for kind, path in (("methods", "methods/method"), ("signals", "signals/signal"), ("annotations", "annotations/annotation"),
                       ("constructors", "constructors/constructor"), ("operators", "operators/operator")):
        for node in top.findall(path):
            text = plain(node.find("description"))
            if node.get("deprecated") is not None:
                text = f"DEPRECATED. {node.get('deprecated')}\n{text}"
            entry.setdefault(kind, {}).setdefault(node.get("name"), []).append([signature(node, node.get("name")), text])
    for node in top.findall("members/member"):
        shown = f"{node.get('name')}: {node.get('enum') or node.get('type')}"
        if node.get("default") is not None:
            shown += f" = {node.get('default')}"
        entry.setdefault("properties", {})[node.get("name")] = [[shown, plain(node)]]
    for node in top.findall("constants/constant"):
        of = f" ({node.get('enum')})" if node.get("enum") else ""
        entry.setdefault("constants", {})[node.get("name")] = [[f"{node.get('name')} = {node.get('value')}{of}", plain(node)]]
    for node in top.findall("theme_items/theme_item"):
        default = f" = {node.get('default')}" if node.get("default") else ""
        entry.setdefault("theme", {})[node.get("name")] = [[f"{node.get('name')}: {node.get('type')}{default}", plain(node)]]
    return top.get("name"), entry


source = Path(sys.argv[1])
found = dict(read(f) for f in sorted([*source.glob("doc/classes/*.xml"), *source.glob("modules/*/doc_classes/*.xml"),
                                      *source.glob("platform/*/doc_classes/*.xml")]))
if len(sys.argv) > 2:
    trimmed = set(Path(sys.argv[2]).read_text().split())
    for name, entry in found.items():
        if "inherits" in entry and name not in trimmed:
            entry["not_in_standalone"] = True
out = Path(__file__).parent.parent / "modot/godot_docs.json.xz"
out.write_bytes(lzma.compress(json.dumps(found, ensure_ascii=False, separators=(",", ":")).encode(), preset=9 | lzma.PRESET_EXTREME))
print(f"{len(found)} classes, {out.stat().st_size // 1024} KB")
