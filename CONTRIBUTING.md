# Contributing

Thank you for your interest. Bug reports, ideas and pull requests are welcome.

## Bug reports and ideas

Open an issue and choose a template. For a bug, please give the version, how you installed it, what you did, what you
expected and what happened. Remove passwords and tokens from logs before you paste them.
For security problems do not open an issue: see `SECURITY.md`.

## Pull requests

1. Fork the repository and make a branch.
2. Keep the change small and focused. One topic per pull request.
3. Run the tests that match your change (they need Docker):
   ```
   bash tests/run.sh collector      # collector and HTTP input
   bash tests/run.sh mcp            # MCP interface
   bash tests/run.sh paket          # install, login, update, backup
   bash tests/run.sh oberflaeche    # web interface in a browser (needs npm ci and Playwright in web/)
   ```
4. Add or change a test when you change behavior.
5. Do not put private data in the repository: no real addresses, names, passwords or tokens.

By contributing you agree that your work is released under the MIT license of this project.

## Development

- Backend: Python 3.13 (FastAPI), in `app/`. Dependencies: `requirements.txt`.
- Web interface: React and TypeScript, in `web/` (`npm ci`, `npm run build`).
- Texts exist in German and English (`web/src/texte/`). Change both.
