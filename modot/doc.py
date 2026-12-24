"""`modot doc`: Godot's class reference, for the version modot is made for, without a network."""

import difflib
import json
import lzma
import re
from pathlib import Path

from .platform import ModotError, engine_folder

SMALL = {"a", "an", "and", "the", "of", "to", "in", "on", "for", "between", "with", "how", "do", "i", "is", "from", "at", "by", "when", "it"}
KINDS = ("properties", "methods", "signals", "constants", "theme", "annotations", "constructors", "operators")


def load():
    return json.loads(lzma.decompress(Path(__file__).with_name("godot_docs.json.xz").read_bytes()))


def _line(docs, name):
    """A class and everything it inherits."""
    while name in docs:
        yield name
        name = docs[name].get("inherits")


def _named(docs, name):
    lower = {c.lower(): c for c in docs}
    return lower.get(name.lower())


def _class(docs, name, everything):
    entry = docs[name]
    result = {"class": name, "inherits": list(_line(docs, name))[1:], "about": entry["text"] or entry["brief"]}
    if entry.get("deprecated"):
        result["deprecated"] = entry["deprecated"]
    if entry.get("not_in_standalone") and engine_folder():
        result["note"] = "The trimmed Godot in standalone modot doesn't have this."
    known_as = sorted(c for c, e in docs.items() if e.get("inherits") == name)
    if known_as:
        result["inherited_by"] = known_as if len(known_as) <= 30 else f"{len(known_as)} classes"
    for kind in KINDS:
        if kind in entry:
            result[kind] = [signature for versions in entry[kind].values() for signature, _ in versions]
    if everything:
        for above in result["inherits"]:
            members = {k: [s for v in docs[above][k].values() for s, _ in v] for k in KINDS if k in docs[above]}
            if members:
                result[f"from {above}"] = members
    elif result["inherits"]:
        result["more"] = f"modot doc {name} --all also lists what it inherits. modot doc {name}.<member> explains one."
    return result


def _member(docs, name, member):
    found = []
    for owner in _line(docs, name):
        for kind in KINDS:
            for known, versions in docs[owner].get(kind, {}).items():
                if known.lower() == member.lower() or kind == "annotations" and known.lower() == "@" + member.lower():
                    found += [{"in": owner, "kind": kind.rstrip("s") if kind != "properties" else "property", "is": s, "about": t}
                              for s, t in versions]
        values = [signature for versions in docs[owner].get("constants", {}).values() for signature, _ in versions
                  if signature.lower().endswith(f"({member.lower()})")]
        if values:
            found.append({"in": owner, "kind": "enum", "values": values})
        if found:
            return found
    return found


def search(docs, words, limit=15):
    """Best matches first: names count most, then short descriptions, then the full text."""
    words = [w.lower() for w in re.findall(r"\w+", words)]
    words = [w for w in words if w not in SMALL] or words
    hits = []

    def score(name, *texts):
        total, missing, name = 0, 0, name.lower()
        for word in words:
            stem = re.sub(r"(?:ing|ions?|ed|es|s)$", "", word) if len(word) > 5 else word
            if stem in name:
                total += 12 + (6 if re.search(rf"(?:^|_|\.){re.escape(stem)}", name) else 0)
            elif any(re.search(rf"\b{re.escape(stem)}", t.lower()) for t in texts[:1]):
                total += 5
            elif any(stem in t.lower() for t in texts[1:]):
                total += 1
            else:
                missing += 1
                if missing * 3 > len(words):
                    return 0
                total -= 6
        return total - len(name) / 50

    for owner, entry in docs.items():
        # Rarely what someone making a game is after.
        inner = 8 if re.match("Editor|.*(Server|Extension)", owner) else 0
        points = score(owner, entry["brief"], entry["text"]) - inner
        if points > 0:
            hits.append((points + 3, owner, entry["brief"]))
        for kind in KINDS:
            for known, versions in entry.get(kind, {}).items():
                points = score(known, versions[0][1].split("\n")[0], versions[0][1]) - inner
                if points > 0:
                    hits.append((points, f"{owner}.{known}", versions[0][1].split("\n")[0][:160]))
    hits.sort(key=lambda h: (-h[0], h[1]))
    return [{"name": name, "about": about} for _, name, about in hits[:limit]]


def doc(words, everything=False):
    docs, asked = load(), " ".join(words).strip()
    owner, _, member = asked.partition(".")
    name = _named(docs, owner)
    if name and not member:
        return _class(docs, name, everything)
    if name:
        found = _member(docs, name, member.removesuffix("()"))
        if found:
            return {"found": found}
        names = [m for o in _line(docs, name) for k in KINDS for m in docs[o].get(k, {})]
        raise ModotError(f"{name} has nothing called '{member}'.", alike=difflib.get_close_matches(member, names, 8, 0.5))
    for scope in ("@GlobalScope", "@GDScript"):  # lerp, preload, @export
        found = _member(docs, scope, asked.removesuffix("()"))
        if found:
            return {"found": found}
    found = search(docs, asked)
    if found:
        return {"search": found}
    raise ModotError(f"Nothing about '{asked}'.", alike=difflib.get_close_matches(asked, list(docs), 8, 0.5))
