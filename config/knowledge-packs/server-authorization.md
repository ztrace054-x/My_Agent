# Server-side authorization

Authentication establishes identity; authorization determines which actions that identity may perform. For a suspected missing authorization check, trace the policy decision to the server-side handler for the relevant action, object and workspace. A hidden UI action is not enforcement. Do not assign CWE-862 without evidence that the check is missing.
