"""
Mock context creator.

Made a separate module to break circular imports.
"""

import click


def collect_clean_context_params(cmd: click.Command) -> dict:
    """
    Returns a set of CLI options and arguments
    declared via @click decorator as {"name": default_value, ...}.
    """
    ctx = click.Context(cmd)
    params = {}
    value: bool | None
    for p in cmd.params:
        match p.name:
            case "help" | "version":
                continue
            case "context":
                value = False
            case "src" | "dst_dir":
                value = None
            case _:
                value = p.get_default(ctx)
        params[p.name] = value
    return params


def collect_clean_context_params_recursively(
    cmd: click.Command,
    parent_ctx: click.Context | None = None,
    _seen: set[tuple[int, int]] | None = None,
) -> dict:
    """
    Recursively collects CLI options/arguments declared via @click decorators
    as {"name": default_value, ...}, with context chain preserved.
    """
    if _seen is None:
        _seen = set()
    key = (id(parent_ctx), id(cmd))
    if key in _seen:
        return {}
    _seen.add(key)

    # Key point: build a context with parent, not a bare Context(cmd)
    ctx = click.Context(cmd, parent=parent_ctx)
    params = {}
    value: bool | None
    for p in cmd.params:
        match p.name:
            case "help" | "version":
                continue
            case "context":
                value = False
            case "src" | "dst_dir":
                value = None
            case _:
                value = p.get_default(ctx, call=True)  # ...or False
        params[p.name] = value

    # If it's a Group, recurse into subcommands
    # (alternative: if isinstance(cmd, click.Group): ...)
    match cmd:
        case click.Group():
            for sub_name in cmd.list_commands(ctx):
                sub_cmd = cmd.get_command(ctx, sub_name)
                if sub_cmd is not None:
                    params.update(
                        collect_clean_context_params_recursively(
                            sub_cmd, parent_ctx=ctx, _seen=_seen
                        )
                    )

    return params
