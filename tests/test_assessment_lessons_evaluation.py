"""Offline comparison of lexical ranking versus skill-aware tie ordering."""
from statistics import median
from time import perf_counter_ns

from app.conversation.assessment_guidance import methodology
from app.conversation.assessment_lessons import rank


def test_independent_multilingual_lesson_queries():
    # Independent scenario notes and query labels. Repeated terms intentionally
    # have different meanings in adjacent review tasks.
    notes = [
        ("rotation", "authentication-review", "Session renewal", "Check token rotation after account recovery."),
        ("cache", "api-security-review", "API authentication cache review",
         "Track token rotation, caching limits and account recovery header behavior."),
        ("invoice", "access-control-review", "Object owner check",
         "Invoice export must check workspace membership in the saved policy."),
        ("exports", "api-security-review", "Access control review of invoice export",
         "Check workspace membership while comparing contract fields and paging limits."),
        ("cookie", "web-security-review", "Browser state handling",
         "Look up the effective cross-site cookie flag in the redacted browser trace."),
        ("proxy", "configuration-review", "Web security review configuration",
         "Record the cross-site cookie flag and compare the proxy override."),
        ("quota", "api-security-review", "Request shaping",
         "Check request limits and queued exports against service capacity."),
        ("budget", "configuration-review", "API security review capacity configuration",
         "Document request limits and queued exports at the gateway."),
        ("bn-code", "secure-code-review", "কোডের প্রমাণ",
         "ফাইল থেকে অনুমতি যাচাইয়ের ধাপের প্রমাণ নথিভুক্ত করো।"),
        ("bn-policy", "access-control-review", "নিরাপদ কোড পর্যালোচনা",
         "ফাইল থেকে অনুমতি যাচাইয়ের নীতির প্রমাণ দেখো।"),
        ("bn-threat", "threat-modeling", "বিশ্বাসের সীমানা",
         "ডেটা কোথা থেকে আসে আর কোথায় যায় তা চিহ্নিত করো।"),
        ("bn-settings", "configuration-review", "হুমকি মডেলিং পর্যালোচনা",
         "ডেটা কোথা থেকে আসে তা পরিবেশের কনফিগারেশনে চিহ্নিত করো।"),
    ]
    rows = [{"id": key, "seq": seq, "data": {"skill": skill, "title": title, "guidance": guide}}
            for seq, (key, skill, title, guide) in enumerate(notes)]
    cases = [
        ("Authentication review: token rotation after account recovery", "rotation"),
        ("Access control review: invoice export workspace membership", "invoice"),
        ("Web security review: cross-site cookie flag", "cookie"),
        ("API security review: request limits for queued exports", "quota"),
        ("নিরাপদ কোড পর্যালোচনা: ফাইল থেকে অনুমতি যাচাইয়ের প্রমাণ", "bn-code"),
        ("হুমকি মডেলিং পর্যালোচনা: ডেটা কোথা থেকে আসে চিহ্নিত করো", "bn-threat"),
        ("Browser state handling redacted trace", "cookie"),
        ("Request shaping service capacity", "quota"),
        ("বিশ্বাসের সীমানা ডেটা কোথায় যায়", "bn-threat"),
        ("কবিতার ছন্দ এবং অলংকার", None),
        ("Soil compaction on a hillside", None),
    ]
    plain, aware = [], []
    for query, expected in cases:
        focus = methodology("pentest", query)["specialization"]
        baseline = [row["id"] for row in rank(query, None, rows)]
        actual = [row["id"] for row in rank(query, focus, rows)]
        if expected is None:
            assert baseline == actual == []
        else:
            plain.append(baseline.index(expected) + 1)
            aware.append(actual.index(expected) + 1)
    assert sum(pos == 1 for pos in aware) > sum(pos == 1 for pos in plain)
    assert sum(pos <= 3 for pos in aware) >= sum(pos <= 3 for pos in plain)
    assert all(pos == 1 for pos in aware)

    for label, positions in [("lexical", plain), ("skill-aware", aware)]:
        elapsed = []
        for _ in range(25):
            start = perf_counter_ns()
            for query, _ in cases:
                focus = methodology("pentest", query)["specialization"] if label == "skill-aware" else None
                rank(query, focus, rows)
            elapsed.append((perf_counter_ns() - start) / 1e6)
        print(label, "top1", sum(pos == 1 for pos in positions), "recall@3", sum(pos <= 3 for pos in positions),
              "mrr", round(sum(1 / pos for pos in positions) / len(positions), 3),
              "median_ms_per_11_queries", round(median(elapsed), 3))
