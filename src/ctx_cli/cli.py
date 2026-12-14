"""`ctx` — token-lean context retrieval over explainer, decision, and shared
corpora.

\b
ctx init [--dir PATH] [--preset P]  scaffold .ctx/ (config, ROUTING.md,
                                 checkpoints/); --preset explainers|hugo|work|
                                 mayor writes a config shaped for that corpus
ctx index                       rebuild index.db from frontmatter
ctx get "<query>" [...]         search, budgeted, deterministic output
ctx history <id>                a decision's supersession chain, oldest to newest
ctx lint                        frontmatter + supersession graph integrity
ctx checkpoint [--bead ID] "<note>"  append session state to checkpoints/current.md
ctx checkpoint-rotate --days N  move entries older than N days to checkpoints/archive.md
ctx map [--dir PATH ...]        read-only browser map of the index and one query's reads
"""

from __future__ import annotations

import os
import sqlite3
import webbrowser
from pathlib import Path

import click

from . import checkpoint as checkpoint_mod
from .corpus import (
    CHECKPOINTS_DIRNAME,
    CONFIG_FILENAME,
    CTX_DIRNAME,
    ROUTING_FILENAME,
    VALID_INIT_PRESETS,
    CtxNotFoundError,
    default_config_yaml,
    find_ctx_dir,
    load_config,
)
from .ctxdb.db import log_query
from .history import history_view
from .indexer import DuplicateIdError, build_index, ensure_fresh_index
from .lint import decisions_structural_errors
from .lint import lint as run_lint
from .mapview import make_server, open_rigs
from .query import DEFAULT_BUDGET, DEFAULT_LIMIT, apply_budget, render, render_weak, retrieve
from .templates import ROUTING_TEMPLATE

# Errors that mean "the index/corpus is broken in a known way" — reported as a
# clean one-line, non-zero-exit message, never a raw traceback.
INDEX_ERRORS = (DuplicateIdError, sqlite3.Error, OSError)

# A `shared` corpus (notes shared across several repos) is written only when
# asked for: `ctx init --shared PATH`, or CTX_SHARED_DIR in the environment.
# There is no default location. The path is written in `~` form, so a committed
# config reads the same on any machine; `~` is expanded at load time
# (corpus.py), not at `ctx init` time.
SHARED_ENV = "CTX_SHARED_DIR"


def portable_path(path: str) -> str:
    """`~/x` for a path under the home directory. A shell expands `~` in
    `--shared ~/notes` and in an unquoted `export CTX_SHARED_DIR=~/notes`
    before ctx sees it; writing that absolute path into a committed config
    would tie the config to this user."""
    home = str(Path.home())
    if home == "/":  # no real home directory (some containers): leave paths alone
        return path
    if path == home or path.startswith(home + "/"):
        return "~" + path[len(home):]
    return path


@click.group(help=__doc__)
def main():
    pass


# `.ctx/config.yaml` and `.ctx/ROUTING.md` are tracked (hq-synj): they're the
# routing surface a rig's CLAUDE.md points at and must exist in a fresh
# clone with no `ctx init` run. Only the generated/durable state underneath
# is gitignored — README "What to commit" has the full rationale.
GITIGNORE_LINES = (
    f"{CTX_DIRNAME}/index.db*",
    f"{CTX_DIRNAME}/ctx.db*",
    f"{CTX_DIRNAME}/{CHECKPOINTS_DIRNAME}/",
)


@main.command("init")
@click.option("--dir", "target_dir", type=click.Path(path_type=Path), default=None)
@click.option(
    "--preset",
    type=click.Choice(VALID_INIT_PRESETS),
    default="explainers",
    help="starter config.yaml shaped for a known corpus type, instead of the "
    "generic explainers guess (explainers/hugo/work/mayor).",
)
@click.option(
    "--shared",
    "shared",
    default=None,
    help=f"also add a `shared` corpus at this path (notes shared across repos). "
    f"Default: ${SHARED_ENV} if set, else no shared corpus.",
)
def init_cmd(target_dir: Path | None, preset: str, shared: str | None):
    """Scaffold `.ctx/` at TARGET_DIR (default: cwd)."""
    rig_root = (target_dir or Path.cwd()).resolve()
    ctx_dir = rig_root / CTX_DIRNAME
    ctx_dir.mkdir(parents=True, exist_ok=True)
    (ctx_dir / CHECKPOINTS_DIRNAME).mkdir(exist_ok=True)

    config_path = ctx_dir / CONFIG_FILENAME
    if preset == "mayor" and shared:
        click.echo(
            "--shared ignored: the mayor preset's shared corpus is its own docs/shared", err=True
        )
    if not config_path.exists():
        config_path.write_text(
            default_config_yaml(
                portable_path(shared) if (shared := shared or os.environ.get(SHARED_ENV)) else None,
                preset=preset,
            ),
            encoding="utf-8",
        )
        click.echo(f"wrote {config_path}")
    else:
        click.echo(f"{config_path} exists, left alone")

    routing_path = ctx_dir / ROUTING_FILENAME
    if not routing_path.exists():
        routing_path.write_text(ROUTING_TEMPLATE, encoding="utf-8")
        click.echo(f"wrote {routing_path}")
    else:
        click.echo(f"{routing_path} exists, left alone")

    gitignore_path = rig_root / ".gitignore"
    existing = gitignore_path.read_text(encoding="utf-8") if gitignore_path.exists() else ""
    existing_lines = existing.splitlines()
    to_add = [line for line in GITIGNORE_LINES if line not in existing_lines]
    if to_add:
        with gitignore_path.open("a", encoding="utf-8") as f:
            if existing and not existing.endswith("\n"):
                f.write("\n")
            for line in to_add:
                f.write(f"{line}\n")
        click.echo(f"added {', '.join(to_add)} to {gitignore_path}")

    click.echo(f"ctx initialized at {ctx_dir}. Edit {config_path} to point at real corpora.")


@main.command("index")
@click.option("--dir", "start_dir", type=click.Path(path_type=Path), default=None)
@click.option(
    "--strict",
    is_flag=True,
    default=False,
    help="refuse to publish (exit 1, index.db left as it was) if the decisions "
    "corpus fails its structural checks (reciprocity, cycles, accepted-but-superseded)",
)
def index_cmd(start_dir: Path | None, strict: bool):
    """Rebuild index.db from frontmatter (full rebuild, not incremental)."""
    try:
        ctx_dir = find_ctx_dir(start_dir)
        config = load_config(ctx_dir)
    except (CtxNotFoundError, ValueError) as e:
        raise click.ClickException(str(e)) from e

    # Read straight from frontmatter, not the index — this must be knowable
    # before deciding whether to build at all. `--strict` never publishes: the
    # atomic build in indexer.py already writes to a temp file and renames
    # only on success, so simply not calling build_index() here achieves
    # "without publishing" with no change to that machinery.
    decisions_errors = decisions_structural_errors(config)
    if strict and decisions_errors:
        for err in decisions_errors:
            click.echo(f"ERROR: {err}", err=True)
        click.echo(
            f"{len(decisions_errors)} decisions lint error(s) — refusing to publish "
            f"(--strict); index.db left unchanged",
            err=True,
        )
        raise click.exceptions.Exit(1)

    try:
        count = build_index(config)
    except INDEX_ERRORS as e:
        raise click.ClickException(str(e)) from e
    click.echo(f"indexed {count} documents into {config.index_db_path}")
    if decisions_errors:
        click.echo(f"{len(decisions_errors)} decisions lint errors — run ctx lint", err=True)


@main.command("get")
@click.argument("query")
@click.option(
    "--corpus", default=None, help="Limit to one corpus (explainers|decisions|shared|work)."
)
@click.option(
    "--budget", default=DEFAULT_BUDGET, show_default=True, help="Budget in tokens (chars/4)."
)
@click.option(
    "--limit",
    default=DEFAULT_LIMIT,
    show_default=True,
    help="Max entries returned, regardless of budget.",
)
@click.option(
    "--history",
    is_flag=True,
    default=False,
    help="Include superseded/non-accepted decisions (annotated with what "
    "replaced them; '(cycle)' if the supersession graph loops) and closed "
    "work-corpus docs (no annotation — a closed bead has no successor).",
)
@click.option(
    "--loose",
    is_flag=True,
    default=False,
    help="Return any hit matching any one query word (no relevance floor). By "
    "default a hit must match at least two of the query's content words, or "
    "the only one; a query with no such hit prints up to 3 'weak:' leads "
    "(one-word matches, labelled) and logs a miss.",
)
@click.option("--dir", "start_dir", type=click.Path(path_type=Path), default=None)
def get_cmd(
    query: str,
    corpus: str | None,
    budget: int,
    limit: int,
    history: bool,
    loose: bool,
    start_dir: Path | None,
):
    """Search the index; print a budgeted, deterministic result set. Warns
    once on stderr (exit 0) if the supersession graph has a cycle."""
    try:
        ctx_dir = find_ctx_dir(start_dir)
        config = load_config(ctx_dir)
    except (CtxNotFoundError, ValueError) as e:
        raise click.ClickException(str(e)) from e
    decisions_corpora = [c.name for c in config.corpora if c.type == "decisions"]
    work_corpora = [c.name for c in config.corpora if c.type == "work"]
    try:
        ensure_fresh_index(config)
        hits, weak = retrieve(
            config.index_db_path,
            query,
            corpus=corpus,
            history=history,
            decisions_corpora=decisions_corpora,
            work_corpora=work_corpora,
            loose=loose,
        )
    except INDEX_ERRORS as e:
        raise click.ClickException(str(e)) from e

    kept, dropped = apply_budget(hits, budget, limit=limit)
    click.echo(render(kept, dropped), nl=False)
    click.echo(render_weak(weak), nl=False)
    if any(h.cycle for h in kept):
        click.echo(
            "warning: supersession graph has a cycle — index is corrupt, run ctx lint", err=True
        )

    # A failure to log is never a reason to fail a query that already
    # succeeded — log_query() degrades to a stderr warning on its own.
    log_query(config.ctx_db_path, query=query, budget=budget, returned=len(kept), corpus=corpus)


@main.command("history")
@click.argument("doc_id")
@click.option("--dir", "start_dir", type=click.Path(path_type=Path), default=None)
def history_cmd(doc_id: str, start_dir: Path | None):
    """Print DOC_ID's supersession chain, oldest to newest, indenting a fork
    and marking every current head. If the graph loops, prints what it found,
    then exits 2 with a 'cycle detected' message on stderr."""
    try:
        ctx_dir = find_ctx_dir(start_dir)
        config = load_config(ctx_dir)
    except (CtxNotFoundError, ValueError) as e:
        raise click.ClickException(str(e)) from e
    try:
        ensure_fresh_index(config)
        uri = config.index_db_path.resolve().as_uri() + "?mode=ro&immutable=1"
        conn = sqlite3.connect(uri, uri=True)
        try:
            lines, cycle_path = history_view(conn, doc_id)
        finally:
            conn.close()
    except INDEX_ERRORS as e:
        raise click.ClickException(str(e)) from e

    if not lines:
        raise click.ClickException(f"no document {doc_id!r} in the index")

    for ln in lines:
        indent = "  " * ln.depth
        marker = "  <- current" if ln.is_head else ""
        click.echo(f"{indent}{ln.id} — {ln.status or ''} — {ln.date or ''} — {ln.title}{marker}")

    if cycle_path is not None:
        click.echo(f"cycle detected: {cycle_path} — index is corrupt, run ctx lint", err=True)
        raise click.exceptions.Exit(2)


@main.command("lint")
@click.option("--dir", "start_dir", type=click.Path(path_type=Path), default=None)
def lint_cmd(start_dir: Path | None):
    """Check frontmatter contract + supersession graph integrity."""
    try:
        ctx_dir = find_ctx_dir(start_dir)
        config = load_config(ctx_dir)
    except (CtxNotFoundError, ValueError) as e:
        raise click.ClickException(str(e)) from e
    report = run_lint(config)

    for name, pct in report.coverage.items():
        click.echo(f"{name}: covers coverage {pct:.1f}%")
    for name, n in report.skipped_drafts.items():
        if n:
            click.echo(f"{name}: {n} draft(s) skipped")
    for warn in report.warnings:
        click.echo(f"WARNING: {warn}")
    for err in report.errors:
        click.echo(f"ERROR: {err}")

    if not report.ok:
        raise click.exceptions.Exit(1)
    click.echo("ctx lint: clean")


@main.command("checkpoint")
@click.argument("note")
@click.option("--dir", "start_dir", type=click.Path(path_type=Path), default=None)
@click.option(
    "--bead",
    default=None,
    help="The bead this entry is about; written on its header line so the "
    "session-start tail can leave out entries whose bead is closed.",
)
def checkpoint_cmd(note: str, start_dir: Path | None, bead: str | None):
    """Append NOTE to .ctx/checkpoints/current.md."""
    try:
        ctx_dir = find_ctx_dir(start_dir)
        config = load_config(ctx_dir)
    except (CtxNotFoundError, ValueError) as e:
        raise click.ClickException(str(e)) from e
    try:
        path = checkpoint_mod.append_checkpoint(config, note, bead=bead)
    except ValueError as e:
        raise click.ClickException(str(e)) from e
    click.echo(f"appended to {path}")


@main.command("checkpoint-rotate")
@click.option("--days", type=int, required=True, help="Keep entries newer than this many days.")
@click.option("--dir", "start_dir", type=click.Path(path_type=Path), default=None)
def checkpoint_rotate_cmd(days: int, start_dir: Path | None):
    """Move entries older than --days from current.md to archive.md."""
    try:
        ctx_dir = find_ctx_dir(start_dir)
        config = load_config(ctx_dir)
        moved = checkpoint_mod.rotate_checkpoints(config, days)
    except (CtxNotFoundError, ValueError) as e:
        raise click.ClickException(str(e)) from e
    click.echo(f"moved {moved} entr{'y' if moved == 1 else 'ies'} to archive.md")


@main.command("map")
@click.option(
    "--dir",
    "dirs",
    type=click.Path(path_type=Path),
    multiple=True,
    help="A rig (or any directory under one); repeat for several rigs on one map. "
    "Default: the rig containing cwd.",
)
@click.option(
    "--port",
    default=8765,
    show_default=True,
    help="Port on 127.0.0.1; 0, or a busy port, picks a free one.",
)
@click.option("--open", "open_browser", is_flag=True, default=False, help="Open the page.")
def map_cmd(dirs: tuple[Path, ...], port: int, open_browser: bool):
    """Serve a read-only browser map of every rig's index: each document a dot,
    supersession chains as lines, a query box that runs the same search as
    `ctx get` and shows its tokens beside a keyword grep's, and the logged
    queries and misses. Writes nothing: no rebuild, no query log."""
    try:
        rigs = open_rigs(list(dirs) or [Path.cwd()])
    except (CtxNotFoundError, ValueError) as e:
        raise click.ClickException(str(e)) from e
    try:
        server = make_server(rigs, port)
    except OSError as e:
        raise click.ClickException(f"cannot listen on 127.0.0.1:{port}: {e}") from e
    bound = server.server_address[1]
    if port and bound != port:
        click.echo(f"ctx map: port {port} is busy, using {bound} instead")
    url = f"http://127.0.0.1:{bound}/"
    click.echo(f"ctx map: {len(rigs)} rig(s) at {url}  (ctrl-c to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
