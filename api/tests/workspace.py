"""What a test's accounts need beyond a row in `users`: nothing in OpenPing itself, where every
account shares the one workspace. A plugin that separates tenants replaces these to run the same tests."""

second_signup = 403  # signup is bootstrap-only: the workspace already has an owner


async def own(engine, user_id: int, *wabas: str) -> None:
    """The user owns the workspace these WABAs belong to."""


async def join(engine, user_id: int, owner_id: int) -> None:
    """The user is a teammate of the owner."""
