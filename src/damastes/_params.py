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
