"""Search a folder for listed words (case-insensitive plain text). Used by make_public_copy.py.

  python tools/leak_check.py FOLDER WORDS_FILE [ALLOW_FILE]

ALLOW_FILE lines are "path-glob<TAB>word": a known harmless match (for example a calendar date that appears as an ordinary
row in the made-up demo data). Keep it short; every line is a judgement call.
"""
import fnmatch
import os
import sys

TEXT_EXT = {".py", ".md", ".txt", ".csv", ".json", ".toml", ".html", ".js", ".mjs", ".css", ".jsonc", ".yml", ".yaml", ".cfg", ".ini", ""}


def load_words(path):
    with open(path) as f:
        return [w.strip() for w in f if w.strip() and not w.startswith("#")]


def load_allow(path):
    if not path or not os.path.exists(path):
        return []
    out = []
    with open(path) as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                g, w = line.rstrip("\n").split("\t", 1)
                out.append((g.strip(), w.strip().lower()))
    return out


def scan(folder, words, allow=()):
    hits = []
    low = [(w, w.lower()) for w in words]
    for d, _, files in os.walk(folder):
        if "/.git" in d or "__pycache__" in d:
            continue
        for n in files:
            p = os.path.join(d, n)
            if os.path.splitext(n)[1].lower() not in TEXT_EXT:
                hits.append(f"{os.path.relpath(p, folder)}: not a text file, check by hand")
                continue
            with open(p, errors="replace") as f:
                for i, line in enumerate(f, 1):
                    ll = line.lower()
                    for w, wl in low:
                        if wl in ll:
                            rel = os.path.relpath(p, folder)
                            if any(wl == aw and fnmatch.fnmatch(rel, g) for g, aw in allow):
                                continue
                            hits.append(f"{os.path.relpath(p, folder)}:{i}: '{w}'")
    return hits


if __name__ == "__main__":
    hits = scan(sys.argv[1], load_words(sys.argv[2]), load_allow(sys.argv[3] if len(sys.argv) > 3 else None))
    print("\n".join(hits) or "no matches")
    sys.exit(1 if hits else 0)
