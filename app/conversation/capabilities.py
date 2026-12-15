"""Authenticated descriptions only. No probes, grants, destinations or private values."""
import shutil

from . import mcp_readonly, public_intelligence, workspace_tools


PUBLIC_EXAMPLES = {
    "npm": "Latest npm version of PACKAGE", "crossref": "Look up DOI 10.1038/nature14539",
    "open-meteo": "Weather at LATITUDE, LONGITUDE", "frankfurter": "Convert 10 EUR to USD",
}


def catalog(engine, *, local):
    rows = []

    def add(key, name, purpose, state, configuration, inputs, outputs, permission, limits,
            seconds, verify, action):
        rows.append(dict(id=key, name=name, purpose=purpose, state=state, configuration=configuration,
                         inputs=inputs, outputs=outputs, permission=permission, limits=limits,
                         timeout_seconds=seconds, verification=verify, action=action,
                         failure="Stop and report the error. No automatic retry."))

    add("knowledge", "Knowledge Base", "Search locally indexed documents and reports.",
        "ready", "built in", ["query"], ["source", "chunk", "verbatim text"], "Signed-in owner",
        "Local chat search returns up to four excerpts. No model.", 8,
        "Check the document and chunk against the original.", "Search my knowledge base for …, /local-compare topic | topic, or /local-check")
    missing = [name for name in ("pdftotext", "prlimit") if not shutil.which(name)]
    add("pdf", "PDF import", "Extract local text for indexing.",
        "not installed" if missing else "available",
        "Missing dependencies: " + ", ".join(missing) if missing else "Local dependencies present",
        ["PDF"], ["indexed document"], "Approve indexing and separately opt into sharing",
        "512 KB maximum. No OCR.", 8, "Verify the filename and search for a known passage.",
        "Use a text export in Knowledge Base." if missing else "Open Knowledge Base to upload.")
    add("memory", "Private memory", "Recall eligible records.",
        "available" if local else "disabled", "Loopback only", ["project or topic"], ["current records"],
        "Local owner session", "Three records within the retrieval budget", None,
        "Check scope and revision in Memory.", "Ask what I remember about a project.")
    add("inspection", "Project inspection", "Inspect a single approved project file.",
        "available" if engine.skill_journal is not None else "not configured",
        "Approval journal configured" if engine.skill_journal is not None else "No approval journal",
        ["exact plan", "file"], ["bounded inspection result"], "Exact operation grant bound to the conversation",
        "Read only. No directory-wide permission.", workspace_tools.TOOL_SECONDS,
        "Check operation status and file identity.",
        "Use /skill with the granted operation ID in its approved conversation." if engine.skill_journal is not None
        else "Set SORA_SKILL_STATE_DIR to the private approval journal used by the granting CLI and restart SORA.")
    add("mcp", "MCP resources", "Discover or read approved workspace resources.",
        "available" if engine.mcp_servers else "not configured" if engine.mcp_enabled else "disabled",
        "Workspace destinations configured. Check the last operation for results" if engine.mcp_servers
        else "No approved workspace destinations" if engine.mcp_enabled else "Disabled by server policy",
        ["workspace", "snapshot", "approved URI"], ["listing or resource text"],
        "Workspace allowlist and explicit approval per request", f"Stateless HTTPS, MCP {mcp_readonly.VERSION}. No tool invocation.",
        mcp_readonly.TIMEOUT, "Check the returned URI and snapshot.", "Open Workspaces for scoped approvals."
        if engine.mcp_servers else "Operator setup requires SORA_MCP_ENABLED=yes and approved SORA_MCP_SERVERS entries.")
    for source in engine.public_intelligence.status()["sources"]:
        enabled = source["status"] == "enabled_unprobed"
        if source["source"] == "github-repo":
            add("github-repo", "GitHub repository", "Read public repository metadata.",
                "available" if enabled else "disabled", "api.github.com enabled" if enabled else "Disabled by server policy",
                source["parameters"], ["default branch", "language", "archive status"], "Approve the repository name",
                "Public metadata only", public_intelligence.TIMEOUT, "Check the canonical repository link.",
                "Show GitHub repository OWNER/REPO" if enabled else "Add github-repo to SORA_PUBLIC_API_SOURCES.")
            continue
        if source["source"] == "github":
            add("github", "GitHub", "Read one public file at an exact commit.",
                "available" if enabled else "disabled", "api.github.com enabled" if enabled else "Disabled by server policy",
                source["parameters"], ["untrusted text", "blob ID", "citation"], "Approve the repository, path and commit",
                "32 KiB UTF-8. No credentials or execution.", public_intelligence.TIMEOUT,
                "Check the pinned source link and Git blob ID.",
                "Read GitHub file OWNER/REPO PATH at FULL_COMMIT_SHA" if enabled else
                "Add github to SORA_PUBLIC_API_SOURCES or import an approved file in Knowledge Base.")
            continue
        key = source["source"]
        add(key, source["host"], "Look up one public record.",
            "available" if enabled else "disabled", "Enabled, unprobed" if enabled else "Disabled by server policy",
            source["parameters"], ["validated record"], "Approve the exact destination and values",
            "Fixed host and bounded response", public_intelligence.TIMEOUT,
            "Check the returned source and values.", PUBLIC_EXAMPLES[key] if enabled else
            f"Add {key} to SORA_PUBLIC_API_SOURCES and restart SORA.")
    profile = engine.router.status()
    return {"capabilities": rows, "provider_state": profile["state"], "provider": profile["provider"]}
