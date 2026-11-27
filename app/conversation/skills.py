"""Reviewed text skills only. Registry metadata never registers executable tools."""
import json
import logging
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "config" / "skills"


class Registry:
    def __init__(self, root=ROOT):
        self.root = root.resolve()
        self.entries = {}
        triggers = set()
        for entry in json.loads((self.root / "catalog.json").read_text()):
            name = entry["name"]
            if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) or len(name) > 64 or name in self.entries:
                raise ValueError("invalid skill name")
            if entry["compatibility"] != "text-only-v1" or not all(
                isinstance(entry.get(key), str) and entry[key].strip()
                for key in ("source", "version", "license", "description")
            ):
                raise ValueError("incomplete or incompatible skill metadata")
            phrases = entry["triggers"]
            if not isinstance(phrases, list) or not phrases or not isinstance(entry["dependencies"], list):
                raise ValueError("invalid skill manifest")
            for phrase in phrases:
                if not isinstance(phrase, str) or not phrase.strip() or phrase.casefold() in triggers:
                    raise ValueError("ambiguous activation trigger")
                triggers.add(phrase.casefold())
            path = (self.root / name / "SKILL.md").resolve()
            if not path.is_relative_to(self.root) or not path.is_file():
                raise ValueError("invalid skill resource")
            self.entries[name] = entry
        for name in self.entries:
            self.dependencies(name)

    def dependencies(self, name, parents=()):
        if name not in self.entries or name in parents:
            raise ValueError("missing or cyclic skill dependency")
        ordered = []
        for dependency in self.entries[name]["dependencies"]:
            ordered.extend(self.dependencies(dependency, parents + (name,)))
        return list(dict.fromkeys([*ordered, name]))

    def references(self, query):
        matches = [(len(trigger), name) for name, entry in self.entries.items()
                   for trigger in entry["triggers"] if trigger.casefold() in query.casefold()]
        if not matches:
            return []
        _, selected = max(matches)
        references = []
        for name in self.dependencies(selected):
            path = (self.root / name / "SKILL.md").resolve()
            if not path.is_relative_to(self.root) or path.stat().st_size > 24000:
                raise ValueError("invalid skill resource")
            references.append(path.read_text(encoding="utf-8"))
            logging.getLogger(__name__).info("Loaded reference %s version %s", name, self.entries[name]["version"])
        return references
