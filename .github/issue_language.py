"""Check new issues locally. Never send issue text to a language service."""
import json
import os
import re
import subprocess

from lingua import Language, LanguageDetectorBuilder

MESSAGE = """Thanks for opening this issue. BariStore requires an English title and description.
Please edit both in English and reopen this issue. Machine translations are welcome.
Logs, screenshots and quoted errors can stay in their original language.

If this check was mistaken or you cannot reopen the issue, please leave a comment in English for a maintainer."""


def prose(title, body):
    title = re.sub(r"^\[(Bug|Feature Request)\]\s*", "", title, flags=re.I)
    # GitHub form fields and the app's prefilled report have different boundaries.
    if body.startswith("### Issue type") and "### Description" in body:
        body = body.partition("### Description")[2].partition("### Diagnostics")[0].partition("### Language")[0]
    body = re.split(r"(?im)^(?:BariStore \d+\.\d+.* · |<details><summary>Log</summary>)", body, 1)[0]
    body = re.sub(r"(?m)^\(Paste the (?:photo|picture) BariStore copied here.*$", "", body)
    body = re.sub(r"(?s)```.*?(?:```|$)|~~~.*?(?:~~~|$)|<!--.*?-->", " ", body)
    body = re.sub(r"(?m)^\s*>.*$|!\[.*?\]\(.*?\)|<[^>\n]+>|`[^`\n]*`|https?://\S+", " ", body)
    return title.strip(), body.strip()[:4000]


def non_english(detector, text):
    if sum(c.isalpha() for c in text) < 3:
        return False
    scores = detector.compute_language_confidence_values(text)
    if len(scores) < 2:
        return False
    first, second = scores[:2]
    # Leave ambiguous short app names and technical phrases for human review.
    return first.language != Language.ENGLISH and first.value >= 0.40 and first.value - second.value >= 0.25


def main():
    number = str(int(os.environ["NUMBER"]))
    command = ["gh", "issue", "view", number, "--json", "title,body,state,updatedAt"]
    issue = json.loads(subprocess.check_output(command))
    if issue["state"] != "OPEN":
        return
    detector = LanguageDetectorBuilder.from_all_languages().build()
    if any(non_english(detector, part) for part in prose(issue["title"], issue["body"] or "")):
        # A correction or maintainer action while the model loaded takes precedence.
        if issue == json.loads(subprocess.check_output(command)):
            subprocess.run(["gh", "issue", "close", number, "--reason", "not planned",
                            "--comment", MESSAGE], check=True)


if __name__ == "__main__":
    main()
