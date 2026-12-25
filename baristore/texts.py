"""What the store says outside its page in Simplified Chinese: a
command's one line, which a Shortcut gets as its result and can show as a
notification. The page's catalog (lang/zh.json), read as the page reads
it: the whole text, else a key with {0}…, else sentence by sentence;
what has no key stays English. `code="en"` is the English source text
itself (no catalog); every other code is Simplified Chinese, the only
language BariStore speaks (owner, 2026-12-23)."""
import functools
import json
import os
import re


FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lang")


def language():
    """Simplified Chinese always (owner, 2026-12-23), as the page speaks."""
    return "zh"


@functools.lru_cache(maxsize=None)
def _catalog():
    try:
        with open(os.path.join(FOLDER, "zh.json"), encoding="utf-8") as f:
            catalog = json.load(f)
    except (OSError, ValueError):
        return {}, []
    patterns = []
    for key in catalog:
        if not re.search(r"\{\d\}", key):
            continue
        order, parts = [], []
        for part in re.split(r"(\{\d\})", key):
            if re.fullmatch(r"\{\d\}", part):
                order.append(int(part[1]))
                parts.append(r"([\s\S]+?)")
            else:
                parts.append(re.escape(part))
        patterns.append((re.compile("".join(parts) + r"\Z"), order, key, len(re.sub(r"\{\d\}", "", key))))
    patterns.sort(key=lambda p: -p[3])      # the most particular first
    return catalog, patterns


def _text_of(value):
    """A catalog entry as text: Chinese has one form, `other`."""
    if isinstance(value, dict):
        value = value.get("other")
    return value if isinstance(value, str) and value else None


def _one(text):
    catalog, patterns = _catalog()
    v = _text_of(catalog.get(text))
    if v:
        return v
    for regex, order, key, _ in patterns:
        m = regex.match(text)
        # What stands for {0}… is a name or a number, never a sentence.
        if not m or any(re.search(r'[.!?]\s+[A-Z"(]', a) for a in m.groups()):
            continue
        args = {n: m.group(i + 1) for i, n in enumerate(order)}
        to = _text_of(catalog[key])
        if to:
            return re.sub(r"\{(\d)\}", lambda h: args.get(int(h.group(1)), h.group(0)), to)
    return None


def tr(text, code=None):
    """`text` in Simplified Chinese (the English itself for code="en")."""
    code = code or language()
    text = str(text or "")
    if code == "en" or not text:
        return text
    whole = _one(text)
    if whole is not None:
        return whole
    # From each sentence the longest run of sentences that is a key, else the sentence alone.
    bits = re.split(r'(?<=[.!?])(\s+)(?=[A-Z"(])', text)
    out, i = [], 0
    while i < len(bits):
        end = len(bits) - 1 - (len(bits) - 1 - i) % 2
        found = None
        while end >= i and found is None:
            found = _one("".join(bits[i:end + 1]))
            end -= 2
        end += 2
        out.append(found or bits[i])
        if end + 1 < len(bits):
            out.append(bits[end + 1])
        i = end + 2
    # Chinese puts no space after its 。
    return "".join("" if i % 2 and p == " " and re.search(r"[。！？]$", out[i - 1]) else p for i, p in enumerate(out))


def sentences(*texts, code=None):
    """Sentences in one line, each ended as its language ends one."""
    code = code or language()
    out = []
    for text in texts:
        text = tr(text, code).strip()
        if text and text[-1] not in ".!?。！？":
            text += "." if code == "en" else "。"
        out.append(text)
    return (" " if code == "en" else "").join(out)


def say(key, *args, code=None):
    """The catalog's sentence `key` with `args` (already in the language)
    for its {0}…; for a line put together of parts that are each
    translated (a refresh's: S31), where matching the whole could not
    tell a reason from a name."""
    code = code or language()
    to = key if code == "en" else _text_of(_catalog()[0].get(key)) or key
    return re.sub(r"\{(\d)\}", lambda h: str(args[int(h.group(1))]) if int(h.group(1)) < len(args) else h.group(0), to)


def clauses(first, second, code=None):
    """Two sentences as one, joined by the language's comma (S31: "3 apps
    refreshed, valid for 6 days."): the first's end mark left off, the
    second's first letter small where letters have a case."""
    code = code or language()
    first = re.sub(r"[.!?。！？]+$", "", first.strip())
    second = second.strip()
    if code == "en":
        if second[:1].isupper():
            second = second[0].lower() + second[1:]
        return first + ", " + second
    return first + "，" + second


def listed(groups, code=None):
    """Names with why, in the language's marks: [(names, why)] as
    "A, B (why); C (why)"; `why` already in the language, its end mark
    left off (a sentence in brackets)."""
    code = code or language()
    comma, semi = (", ", "; ") if code == "en" else ("、", "；")
    out = []
    for names, why in groups:
        why = re.sub(r"[.!?。！？]+$", "", why.strip())
        names = comma.join(names)
        out.append(("%s (%s)" if code == "en" else "%s（%s）") % (names, why) if why else names)
    return semi.join(out)
