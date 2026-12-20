"""
Build a plain-dict snapshot of a Click command's parameters.

Used to populate ``damastes.shoot.CLEAN_CONTEXT_PARAMS`` without a
running Click context, so the dict is usable when ``shoot`` is imported
as a library.
"""

import click


def collect_clean_context_params(cmd: click.Command) -> dict:
    """Introspect *cmd* into a kwargs-style dict of default values."""
    ctx = click.Context(cmd)
    params = {}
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
