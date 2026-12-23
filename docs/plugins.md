# Extending OpenPing

A separate package can add to OpenPing, or change how it behaves, without editing or copying it.
The package depends on a pinned OpenPing version; OpenPing knows nothing about the package.

## API

[`api/app/plugins.py`](../api/app/plugins.py) is the whole contract, and lists every hook. A plugin is
an installed package with an entry point:

```toml
[project]
name = "acme"
dependencies = ["openping-server"]

[project.entry-points."openping.plugins"]
acme = "acme.plugin:plugin"

[tool.uv.sources]
openping-server = { path = "../oss/api", editable = true }
```

```python
# acme/plugin.py. No `app` imports at the top: Settings loads this module.
class Plugin:
    env_keys = {"acme_url"}

    def setup(self):
        from app.plugins import hooks
        from acme.quota import check

        hooks.before_send = check  # before every message to Meta

    def setup_app(self, app):
        from acme.routes import router

        app.include_router(router)


plugin = Plugin()
```

Run OpenPing as usual, from the package's environment. Every route, worker and flow is OpenPing's own,
with the plugin's hooks in them:

```bash
uv run uvicorn app.main:app
uv run python -m app.temporal.workers.flow_worker
```

A hook that OpenPing no longer has stops startup, so an update can't drop a plugin's behavior silently.

`openping` on PyPI is the client SDK, which calls a running server. The server is `openping-server`.

## Frontend

The frontend is extended when it's built: copy [`frontend/`](../frontend/), then the package's own
files over it. New routes and components are new files. [`src/ext/`](../frontend/src/ext/README.md)
holds the parts of existing pages made to be replaced.
