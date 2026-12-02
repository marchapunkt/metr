# Security policy

## Reporting a vulnerability

Please do not open a public issue for a security problem.

Use the private reporting function of GitHub instead:

1. Open the **Security** tab of this repository.
2. Click **Report a vulnerability**.
3. Describe the problem, the version (`latest` or a number such as `0.1.0`) and the steps to reproduce it.

Only the maintainers can see your report. We answer as soon as we can. We will tell you when a fix is released.
If you want, we name you in the release notes.

## Supported versions

Only the latest release gets security fixes. Please update first (Settings › System, or `docker compose pull && docker compose up -d`).

## What is in scope

- The web interface, the HTTP input, the MCP interface and the update service in this repository.
- The install script and the Docker Compose file in `package/`.
- The Home Assistant add-on in `homeassistant/`.

## Good to know

- On the first sign-in the user `admin` has the password `admin`. The interface forces a new password at once.
  An installation that is open to the internet before this change is not safe. Do not expose the port before you change it.
- MCP is off by default. Turn it on only when you need it, and keep the access key secret.
- The update service has access to the Docker socket. This is by design and is limited as described in the README.
