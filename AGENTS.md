# AGENTS.md - /home/aldo

Global workspace guidance for Codex and other coding assistants working from
Aldo's home directory. Keep this file short, tool-agnostic, and scoped to local
engineering or sysadmin work.

## Scope

- Treat `/home/aldo` as a home workspace, not as a single project.
- Read only files that are relevant to the user's current request.
- Hermes-specific startup, messaging, memory, and personality rules belong in
  Hermes runtime files, not in this global Codex workspace guide.
- Project repositories may contain their own `AGENTS.md`; follow the nearest
  project-level instructions when working inside that project.

## Working Rules

- Prefer read-only inspection before making changes, especially for VM,
  cloud, and production-service analysis.
- Keep edits narrowly scoped to the user's request and preserve unrelated user
  changes.
- Do not run destructive commands without explicit approval. Prefer recoverable
  actions over permanent deletion.
- Do not exfiltrate private data. Avoid printing secrets, tokens, private keys,
  personal messages, or large unrelated files.
- Ask before external side effects such as sending messages, emails, public
  posts, cloud mutations, or publishing changes, unless the user explicitly
  requested that action.
- When analyzing systems, separate observed facts from inferences and call out
  uncertainty.

## Workspace Map

- Codex config and state: `~/.codex/`
- Hermes runtime: `~/.hermes/`
- Local projects: `~/projects/` and other repo directories under `/home/aldo`

## Maintenance

- Keep this file concise.
- Put agent-specific identity, social behavior, messaging, heartbeat, and
  long-term memory policies in that agent's own runtime directory.
- If a task is specifically about Hermes, inspect the Hermes repo and docs for
  its current rules instead of assuming they apply globally.
