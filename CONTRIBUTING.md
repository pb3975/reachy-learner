# Contributing

Thanks for taking an interest in Reachy Learning Buddy. This is an experimental, local-first project; changes should preserve its safety and privacy boundaries.

## Before opening a change

- Do not commit learner data, audio, transcripts, photos, device identifiers, local network details, `.env` files, credentials, generated model assets, or build output.
- Keep the default application runnable without Reachy hardware, the Reachy SDK, or MuJoCo.
- Keep curriculum generation and scoring deterministic. Speech recognition and language models may assist with transcription or interpretation, but must not grade a learner.
- Keep new hardware and cloud integrations opt-in, documented, and covered by focused tests.

## Local checks

```bash
uv sync --group dev
uv run pytest -q
uv run python -m compileall -q src scripts tests
```

If you change browser JavaScript, also run `node --check` on the changed files. If you change a Pi deployment shell script, run `shellcheck deploy/pi/*.sh`.

## Scope and review

Describe the user-visible change, any hardware or service needed to exercise it, and how you tested it. Keep pull requests focused. For safety, privacy, authentication, deployment, or physical-robot changes, explain the failure mode the change prevents as well as the happy path.

Please use GitHub's private vulnerability reporting rather than a public issue for security-sensitive findings; see [SECURITY.md](SECURITY.md).
