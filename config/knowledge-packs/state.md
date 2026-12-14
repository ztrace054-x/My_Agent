# Dataclass mutable defaults and independent component state

A dataclass field using default_factory=list receives a fresh list when no argument is supplied. Mutating one instance should leave another untouched. Test two instances and verify their collections have distinct identities.

Original study note with local checks. Adapted from Python Software Foundation, 3.12, PSF-2.0. Reviewed 2026-12-14.
https://docs.python.org/3.12/library/dataclasses.html
