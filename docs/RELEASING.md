# Releasing

How a version gets to PyPI and the official MCP Registry. Per CLAUDE.md, publishing
to either is Scott's call. Pushing a `vX.Y.Z` tag publishes to both, so pushing the
tag is that call.

| Name | Value |
|---|---|
| PyPI distribution | `rodecaster-mcp` (`uvx rodecaster-mcp`) |
| Import package | `rodecaster_mcp` |
| MCP server name | `rodecaster` |
| Registry name | `io.github.scottdsauer/rodecaster-mcp` |

## 1. Prepare

1. Bump `__version__` in `src/rodecaster_mcp/__init__.py`, and **both** `version`
   fields in `server.json`, to the same value.
   In the same commit, regenerate the website preview's exports:
   `uv run python scripts/web_golden.py`. They embed the version
   (`hello.server_version` in `web/data/demo.json`), so `tests/test_web_golden.py`
   and `scripts/build_web.py` fail on a bump without it.
2. Add a STATUS.md entry.
3. Check: `uv run pytest` (`tests/test_registry_metadata.py` checks that the
   versions match, that the README has the `mcp-name` marker, and that the
   description is 100 characters or fewer), `ruff check`, `ruff format --check`
   and `mypy src`.
4. Merge to `main`, then tag: `git tag vX.Y.Z && git push origin vX.Y.Z`.

## 2. PyPI (first, because the registry only points at it)

Pushing the tag publishes it. `.github/workflows/release.yml` checks that the tag
matches `__version__`, runs the tests, builds, runs `twine check`, and publishes
with **PyPI Trusted Publishing** (OIDC). No API token exists: PyPI trusts only
`scottdsauer/rodecaster-mcp`, workflow `release.yml`, environment `pypi` (set up
under the project's Publishing settings on pypi.org, 2026-11-29).

Manual fallback, if the workflow can't be used:

```sh
rm -rf dist && uv build
uvx --from twine twine check dist/*
uv publish                       # asks for a PyPI API token
```

Check from a clean shell: `uvx rodecaster-mcp@X.Y.Z` should start and wait on
stdio (press Ctrl-C to stop it). The PyPI page must show the README, which carries
the hidden `<!-- mcp-name: io.github.scottdsauer/rodecaster-mcp -->` line the
registry uses to prove ownership.

## 3. MCP Registry

Automatic too: after the PyPI job, the `registry` job in `release.yml` does five things:
1. Waits until the PyPI JSON API shows the new version (up to about 5 minutes).
2. Downloads `mcp-publisher` at a pinned version (`MCP_PUBLISHER_VERSION`) and verifies its sigstore signature with cosign.
3. Checks that both `server.json` versions match the tag.
4. Runs `validate`.
5. Signs in with `mcp-publisher login github-oidc` and runs `publish`.

There's no secret; the repo's GitHub OIDC identity proves it owns `io.github.scottdsauer/*`. Bump `MCP_PUBLISHER_VERSION` deliberately, never `releases/latest`.

Check afterwards:

```sh
curl "https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.scottdsauer/rodecaster-mcp"
```

Manual fallback (the publish step can be re-run from a Mac):

```sh
brew install mcp-publisher       # or a release binary from github.com/modelcontextprotocol/registry
mcp-publisher validate
mcp-publisher login github && mcp-publisher publish   # device flow; the login expires within minutes
```

A "PyPI package not found" error almost always means that PyPI doesn't have
that exact version yet, or that its README is missing the marker.

## 4. Directories (optional)

- [awesome-mcp-servers](https://github.com/punkpeye/awesome-mcp-servers): open a
  PR adding one line under the audio/media section. Link the
  [health-check example](examples/duo-health-check/README.md) as the demo.
- Glama, PulseMCP, Smithery and mcp.so index GitHub and the registry on their
  own. Claim each listing once it appears.

Sources: [registry quickstart](https://modelcontextprotocol.io/registry/quickstart),
[package types](https://modelcontextprotocol.io/registry/package-types).
