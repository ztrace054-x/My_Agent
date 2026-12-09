"""Reviewed skill discovery. Catalog metadata never grants executable authority."""
import json
import logging
import re
from pathlib import Path
from copy import deepcopy

from .tokenizer import contains_phrase
from .vulnerability_records import IDENTIFIERS
from .workspace_tools import INSPECTION_PROFILES, PROFILES, READ_PERMISSION, metadata

MAX_GROUNDED_REFERENCE_BYTES = 2000
GROUNDED_BUDGET = {"sources": 4, "evidence_bytes": 3200, "model_calls": 1, "output_tokens": 768,
                   "output_bytes": 6144, "max_passages": 4, "max_quote_chars": 300}
ROOT = Path(__file__).resolve().parents[2] / "config" / "skills"


class Registry:
    def __init__(self, root=ROOT):
        self.root = root.resolve()
        self.entries = {}
        triggers = set()
        self.identifiers = {}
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
            if "execution" in entry and (not isinstance(entry["execution"], list)
                                         or tuple(entry["execution"]) != PROFILES.get(name)):
                raise ValueError("invalid skill execution profile")
            grounded = entry.get("grounded", False)
            identifiers = entry.get("identifiers", [])
            if (type(grounded) is not bool or type(identifiers) is not list
                    or any(type(key) is not str or key not in IDENTIFIERS for key in identifiers)
                    or len(set(identifiers)) != len(identifiers)
                    or any(key in self.identifiers for key in identifiers)
                    or (identifiers and not grounded)
                    or (grounded and (("execution" in entry and name not in INSPECTION_PROFILES) or entry["dependencies"]
                                      or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,3}", entry["version"])
                                      or len(entry["version"]) > 20))):
                raise ValueError("invalid grounded skill manifest")
            if grounded and path.stat().st_size > MAX_GROUNDED_REFERENCE_BYTES:
                raise ValueError("grounded skill reference exceeds budget")
            self.identifiers.update(dict.fromkeys(identifiers, name))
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

    def trigger_matches(self, query):
        folded = query.casefold()
        return [(trigger, name) for name, entry in self.entries.items()
                for trigger in entry["triggers"]
                if contains_phrase(folded, trigger.casefold())]

    def identifier_skill(self, query):
        return next((name for key, name in self.identifiers.items()
                     if IDENTIFIERS[key].search(query)), None)

    def select(self, query):
        matches = self.trigger_matches(query)
        if matches:
            return max((len(trigger), name) for trigger, name in matches)[1]
        return self.identifier_skill(query)

    def discover(self, query=None):
        selected = self.select(query) if query is not None else None
        names = self.dependencies(selected) if selected else [] if query is not None else self.entries
        results = []
        for name in names:
            entry = self.entries[name]
            tools = [metadata(tool) for tool in entry.get("execution", ())]
            profile = {"tools": tools, "required_permissions": [READ_PERMISSION] if tools else []}
            if tools:
                profile.update(input_schema=tools[0]["input_schema"], output_schema={
                    "type": "object", "required": ["operation", "skill", "status", "steps"],
                    "properties": {"operation": {"type": "string"}, "skill": {"const": name},
                                   "status": {"enum": ["completed", "failed", "cancelled"]},
                                   "steps": {"type": "array", "maxItems": len(tools)}},
                })
            if entry.get("grounded"):
                profile.update(mode="grounded-advisory", evidence="shared Knowledge Base and optional public vulnerability cache"
                               + (" and explicitly requested local summary" if tools else ""),
                               budget=GROUNDED_BUDGET)
            results.append(deepcopy(entry | profile))
        return results

    def resource(self, name, limit=24000):
        path = (self.root / name / "SKILL.md").resolve()
        if not path.is_relative_to(self.root) or not path.is_file():
            raise ValueError("invalid skill resource")
        with path.open("rb") as stream:
            content = stream.read(limit + 1)
        if len(content) > limit:
            raise ValueError("invalid skill resource")
        return content.decode("utf-8")

    def references(self, query):
        return self.references_for(self.select(query))

    def references_for(self, selected):
        if selected is None:
            return []
        references = []
        for name in self.dependencies(selected):
            if self.entries[name].get("grounded"):
                continue
            references.append(self.resource(name))
            logging.getLogger(__name__).info("Loaded reference %s version %s", name, self.entries[name]["version"])
        return references
