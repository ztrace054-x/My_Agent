# Project overview

MY_AGENT is a Python project for consistent local defensive review of user-supplied inventory observations. It aims to make scope checks, human decisions and reporting understandable and transferable across developers and AI assistants.

The current foundation consists of a local JSON CLI, exact scope allowlist, LangGraph approval workflow and plain-text report renderer. Python 3.13.5 is the target, with pytest for tests and VSCodium on Parrot Security Linux as the intended development setup. The provider namespace is reserved.

The long-term vision is modular defensive inventory review, prioritization of supplied findings, evidence handling and reporting. Keep rules in small testable Python modules, preserve human control and base each phase on observed execution. See [Roadmap](ROADMAP.md) and [Current status](CURRENT_STATUS.md).
