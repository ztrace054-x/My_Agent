"""Validate extractive answers before publishing them to the chat stream."""
import json
import re

INSUFFICIENT = "The approved knowledge base has insufficient verified evidence to answer this question."
FORMATTING = str.maketrans({ord(c): None for c in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"})


def evidence_answer(raw, knowledge):
    try:
        result = json.loads(raw)
        passages = result["passages"]
        status = result["status"]
        if status == "insufficient":
            return INSUFFICIENT
        if status not in {"supported", "partial", "conflict"} or not isinstance(passages, list) or not 1 <= len(passages) <= 8:
            return INSUFFICIENT
        sources = {row["citation"]: row for row in json.loads(knowledge)}
        lines = []
        documents = set()
        for item in passages:
            source = sources[item["citation"]]
            quote = item["quote"].strip()
            if not quote or quote not in source["body"]:
                return INSUFFICIENT
            documents.add(source["document"])
            name = source["name"]
            section = f" · {source['heading']}" if source["heading"] else ""
            version = f" · {source['version']}" if source["version"] else ""
            provenance = f"{name}{section}{version} · document {source['document']} · chunk {source['chunk_id']}"
            if source["url"]:
                provenance += f" · {source['url']}"
            # Keep model-selected evidence visibly quoted, including embedded line breaks.
            safe_quote = re.sub(r"\s+", " ", quote.translate(FORMATTING))
            provenance = re.sub(r"\s+", " ", provenance.translate(FORMATTING))
            line = f"> {safe_quote}\n\n[{item['citation']}] {provenance}"
            if line not in lines:
                lines.append(line)
        if status == "conflict" and len(documents) < 2:
            return INSUFFICIENT
        header = {"supported": "Relevant excerpts from the approved knowledge base.",
                  "partial": "The sources address part of the question. The remaining details lack verified evidence.",
                  "conflict": "The sources report differing information. Verify which source applies before relying on either. Both excerpts are shown below."}[status]
        return "\n\n".join([header, *lines])
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return INSUFFICIENT
