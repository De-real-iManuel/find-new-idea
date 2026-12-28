"""Deterministic rule-based provider. Needs no API key and makes the app runnable and testable offline.

It is a heuristic extractor, not a language model: it only reports text present in the source
(verbatim quotes) and never invents features, founders or metrics. Expect low recall.
"""
import re

_STOP = {"Track", "Bittensor", "Build", "Subnet", "Global", "Hackathon", "My", "Our", "The", "This", "That", "Hi", "Hello",
         "Python", "Github", "GitHub", "Typeform", "HackQuest", "Telegram", "Discord", "Checkpoint", "AI", "TAO", "Testnet"}
_NAME = re.compile(
    r"\b(?:building|built|developing|launched|submitted|created|made)\s+(?:the\s+|a\s+|an\s+)?"
    r"([A-Z][A-Za-z0-9_-]{2,}(?:\s[A-Z][A-Za-z0-9_-]{2,})?)")
_SENT = re.compile(r"(?<=[.!?])\s+|\n+")
_LIMIT = re.compile(r"\b(can't|cannot|unable|blocker|bottleneck|not yet|rate-limit\w*|limited|missing|no way|doesn't|don't)\b", re.I)
_DEP = re.compile(r"\b(requires?|needs?|depends? on|relies on|need)\b", re.I)
_PROBLEM = re.compile(r"\b(problem|solves?|so that|prevents?|detects?|catch(?:es)?|before any)\b", re.I)
_CAP = re.compile(r"\b(miners?|validators?|forecasts?|predicts?|scores?|verif\w+|detect\w*|measures?|ranks?)\b", re.I)


def _clean_name(n: str) -> str | None:
    words = [w for w in n.split() if w not in _STOP]
    return " ".join(words) if words else None


def _classify(sentence: str) -> str | None:
    s = sentence.strip()
    if len(s) < 25:
        return None
    if s.endswith("?"):
        return "open_question"
    if _LIMIT.search(s):
        return "limitation"
    if _DEP.search(s):
        return "dependency"
    if _PROBLEM.search(s):
        return "problem_claimed"
    if _CAP.search(s):
        return "capability"
    return None


class MockProvider:
    name = "mock"
    model = "heuristic-v1"

    def complete_json(self, task: str, system: str, prompt: str, context: dict | None = None) -> dict:
        if task != "extract_projects":
            raise NotImplementedError(f"mock provider does not implement task '{task}'")
        ctx = context or {}
        text, kind, meta = ctx.get("text", ""), ctx.get("kind", ""), ctx.get("metadata", {})
        projects: dict[str, dict] = {}

        if kind == "github" and meta.get("full_name"):
            name = meta["full_name"].split("/")[-1]
            readme = text.split("## README", 1)[-1]
            claims = []
            for sent in _SENT.split(readme):
                k = _classify(sent.strip(" #*-`"))
                if k and len(claims) < 12:
                    claims.append({"kind": k, "text": sent.strip(" #*-`"), "quote": sent.strip(" #*-`")})
            projects[name] = {"name": name, "summary": meta.get("description") or "", "founders": [],
                              "approaches": [], "subnet_tracks": [], "urls": [f"https://github.com/{meta['full_name']}"],
                              "claims": claims}
        else:
            for line in text.split("\n"):
                for m in _NAME.finditer(line):
                    name = _clean_name(m.group(1))
                    if not name:
                        continue
                    proj = projects.setdefault(name, {"name": name, "summary": "", "founders": [], "approaches": [],
                                                      "subnet_tracks": [], "urls": [], "claims": []})
                    tr = re.search(r"Track\s*(\d)", line)
                    if tr and f"Track {tr.group(1)}" not in proj["subnet_tracks"]:
                        proj["subnet_tracks"].append(f"Track {tr.group(1)}")
                    for sent in _SENT.split(line):
                        sent = sent.strip()
                        k = _classify(re.sub(r"^#\d+ \S+ \S+ .*?: ", "", sent))
                        if k and len(proj["claims"]) < 12 and all(c["text"] != sent for c in proj["claims"]):
                            body = re.sub(r"^#\d+ \S+ \S+ .*?: ", "", sent)
                            proj["claims"].append({"kind": k, "text": body, "quote": body})
        return {"projects": list(projects.values())}
