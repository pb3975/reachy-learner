# Security policy

## Supported versions

Security fixes are considered for the current `main` branch. This experimental project is not a hosted service; local deployments remain the operator's responsibility.

## Reporting a vulnerability

Do not open a public issue for a suspected vulnerability or for exposed credentials, learner data, device identifiers, or network details. If GitHub private vulnerability reporting is enabled for this repository, use it. Otherwise, contact the repository owner through a private channel and include only the minimum information needed to reproduce the issue.

Please avoid sending real learner data, audio, transcripts, API keys, tokens, certificates, Wi-Fi credentials, SSH material, or device serial numbers. A minimal synthetic reproduction is preferred.

## Deployment note

The default application binds to loopback. Hardware and cloud integrations are opt-in. Operators should keep environment files and mutable learner data outside the checkout with restrictive filesystem permissions, as documented in `deploy/pi/README.md`.
