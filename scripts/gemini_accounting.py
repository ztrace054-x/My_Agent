"""Sequential, offline accounting rehearsal. No transport or real model is registered."""
import hashlib
import json

from scripts.live_evaluation import INPUT_LIMIT, OUTPUT_LIMIT, PROVIDER_LIMIT, TOTAL_INPUT_LIMIT, TOTAL_OUTPUT_LIMIT

# Deliberately nonexistent model. A count alone cannot establish model identity
# or a thinking cap. These are assumptions of the synthetic contract only.
MODEL = "models/offline-fixture-001"
BASE = "https://generativelanguage.googleapis.com/v1beta/" + MODEL


def serialize(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def representation(system, turns, output, thinking):
    if (type(system) is not str or not system.strip() or type(turns) is not list or not turns
            or type(output) is not int or type(thinking) is not int
            or not 0 <= thinking < output <= OUTPUT_LIMIT):
        raise ValueError("unsupported request")
    contents = []
    for row in turns:
        if (type(row) is not dict or row.keys() != {"role", "content"}
                or row["role"] not in ("user", "assistant")
                or type(row["content"]) is not str or not row["content"].strip()):
            raise ValueError("unsupported turn")
        role = "model" if row["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": row["content"]}]})
    if contents[-1]["role"] != "user":
        raise ValueError("missing request")
    request = {"model": MODEL, "systemInstruction": {"parts": [{"text": system}]},
               "contents": contents, "generationConfig": {"candidateCount": 1, "maxOutputTokens": output,
               "thinkingConfig": {"thinkingBudget": thinking}}}
    return serialize({"generateContentRequest": request}), serialize(request)


class Rehearsal:
    """In-memory test ledger. Reserve caps before mock generation, stop on any uncertainty."""

    def __init__(self):
        self.used = set()
        self.inputs = self.outputs = 0
        self.stopped = False

    def simulate(self, mock, control, system, turns, output=OUTPUT_LIMIT, thinking=0):
        if self.stopped:
            raise ValueError("stopped")
        self.stopped = True
        control.check()
        count_body, body = representation(system, turns, output, thinking)
        identity = hashlib.sha256(body).digest()
        if (identity in self.used or len(self.used) >= PROVIDER_LIMIT
                or self.outputs + output > TOTAL_OUTPUT_LIMIT):
            raise ValueError("duplicate or exhausted")
        response = mock.count(BASE + ":countTokens", count_body)
        control.check()
        if (type(response) is not dict or response.keys() != {"totalTokens"}
                or type(response["totalTokens"]) is not int):
            raise ValueError("unsupported count")
        amount = response["totalTokens"]
        if not 1 <= amount <= INPUT_LIMIT or self.inputs + amount > TOTAL_INPUT_LIMIT:
            raise ValueError("input budget")
        self.used.add(identity)
        self.inputs += amount
        self.outputs += output
        receipt = mock.generate(BASE + ":generateContent", body)
        control.check()
        if type(receipt) is not dict or receipt.get("modelVersion") != MODEL.removeprefix("models/"):
            raise ValueError("identity")
        usage = receipt.get("usageMetadata")
        keys = ("promptTokenCount", "candidatesTokenCount", "thoughtsTokenCount", "totalTokenCount")
        if (type(usage) is not dict or usage.keys() != set(keys)
                or any(type(n) is not int or n < 0 for n in usage.values())):
            raise ValueError("missing usage")
        prompt, visible, thoughts, total = (usage[k] for k in keys)
        if (prompt != amount or not visible or thoughts > thinking or visible + thoughts > output
                or total != prompt + visible + thoughts):
            raise ValueError("inconsistent usage")
        self.stopped = False
        return total
