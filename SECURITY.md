# Security policy

## Reporting a vulnerability

Please report security issues privately through GitHub: **Security → Report a vulnerability** in this repository. Do not open a public issue for them.

Include the affected recipe or component, the language, steps to reproduce and, if you have one, a suggested fix. Expect a first answer within a week.

## Scope

This repository is a cookbook: example code that shows patterns, not a hardened product. Reports are especially welcome for

- the HTTP servers (`API_TOKEN`, rate limit, request limits, error handling),
- the prompt-injection and tool policies (`recipes/context/untrusted-content`, `recipes/agents`, the web research allowlist),
- anything that could leak API keys or let a recipe reach hosts or files it should not.

## Automated checks

CodeQL scans every language on each pull request, Dependabot keeps dependencies current, and the OpenSSF Scorecard reviews the supply chain weekly.
