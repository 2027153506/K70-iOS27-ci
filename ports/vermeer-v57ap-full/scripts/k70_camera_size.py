"""Size control for private RAM camera builds. No feed edits or prelink changes."""
import difflib, hashlib, json, re
from pathlib import Path

SCRIPT = "a5cce6891902caaf9894f711d3b9560778cf456842f669dd3b4411559a1c36cd"
MEASURE = "e76b48c0bceecdddbd9696a6557a31960bfaa731805c12715d0157dd1d0b4a4d"
ENTRY = "    command = [clang, '-c', *extra, *flags, '-MD', '-MF', str(dependencies), str(src), '-o', str(raw_obj)]"

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def plan(record, requested):
    if not __debug__ or record.is_symlink() or sha(record) != MEASURE:
        raise ValueError("no matching size measurement")
    if type(requested) != int or not 0 < requested <= 88000:
        raise ValueError("bad target")
    data = json.loads(record.read_bytes())
    chosen = []
    total = 0
    for row in sorted(data, key=lambda r: -r["saved"]):
        if not row["exports"] or row["saved"] < 1 or row["old"] - row["new"] != row["saved"]:
            continue
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", row["name"]):
            raise ValueError("unexpected unit")
        chosen.append(row["name"])
        total += row["saved"]
        if total >= requested:
            return tuple(chosen), total
    raise ValueError("not enough measured space")

def stage(tree, patch, record, requested):
    path = tree / "scripts/build_k70_ath12k_wifi.py"
    if tree.is_symlink() or path.is_symlink() or path.parent.is_symlink() or not re.fullmatch(
            r"src-r2-20261216-1149-cm[0-9]+-k3", tree.name):
        raise ValueError("not an isolated camera snapshot")
    if patch.exists() or patch.is_symlink() or patch.parent.resolve() != tree.parent.resolve():
        raise ValueError("unexpected size patch location")
    if sha(path) != SCRIPT or path.stat().st_nlink != 1:
        raise ValueError("base script drift or shared file")
    selected, saved = plan(record, requested)
    text = path.read_text()
    if text.count(ENTRY) != 1 or text.count("'-Os'") != 1:
        raise ValueError("unsupported compiler flags")
    new = text.replace(ENTRY, ENTRY + "\n    if obj.stem in " + repr(selected) + ":\n"
                       "        assert command.count('-Os') == 1\n"
                       "        command[command.index('-Os')] = '-Oz'")
    compile(new, str(path), "exec")
    with patch.open("x") as out:
        out.writelines(difflib.unified_diff(text.splitlines(True), new.splitlines(True),
                       "a/scripts/" + path.name, "b/scripts/" + path.name))
    path.write_text(new)
    return dict(script=sha(path), selected=list(selected), measured=saved)

def verify(compiled, record, target):
    selected, saved = plan(record, target)
    data = {row["name"]:row for row in json.loads(record.read_bytes())}
    if set(p.stem for p in (compiled / "raw").glob("*.o")) != set(data):
        raise ValueError("object set drift")
    for name, row in data.items():
        meta = json.loads((compiled / (name + ".command.json")).read_bytes())
        want = "-Oz" if name in selected else "-Os"
        if [f for f in meta if f.startswith("-O")] != [want] or sha(Path(meta[-3])) != row["source"]:
            raise ValueError("compile command or source drift " + name)
        obj = compiled / "raw" / (name + ".o")
        if sha(obj) != row["after" if name in selected else "before"]:
            raise ValueError("different binary " + name)
    return dict(objects=len(data), selected=list(selected), measured=saved)
