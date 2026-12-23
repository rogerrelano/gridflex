# Security policy

GridFlex is a personal project that publishes a public dashboard and a small read-only API built on public grid data. It holds no personal or customer data.

## Reporting a vulnerability

Please report security problems privately through **GitHub's private vulnerability reporting**: open the [Security tab](https://github.com/rogerrelano/gridflex/security/advisories/new) and choose "Report a vulnerability". Please do not open a public issue for a security problem.

I'll answer as soon as I can and credit you if you wish.

## Scope

- The dashboard and the `/api/v1` endpoint at https://gridflex-spain.vercel.app
- The code in this repository, including the HMAC signing of the dispatch feed and the example agent in `scripts/gridflex_agent.py`

The agent can control real load. It is meant to be run against a test partition first and with `--require-signature` outside demos.

## Secrets

Tokens (`ESIOS_TOKEN`, `ENTSOE_TOKEN`) and the `GRIDFLEX_HMAC_KEY` live only in GitHub Actions secrets, Vercel and local `.env` files. If you find one in this repository or its history, please report it so it can be rotated.
