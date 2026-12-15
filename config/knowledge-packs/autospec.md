# Checking call signatures

With autospec enabled, a patched function checks calls against the original signature. A missing required argument raises TypeError during the test. This can reveal outdated mocks after a method change. Attributes created only during initialization may require separate handling.
