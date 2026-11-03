import csv
import json
import os
import sys
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal

import typer
from dotenv import find_dotenv, load_dotenv
from rich.console import Console
from rich.table import Table

from dartfx.dataverse.dataverse import (
    DataverseServer,
    SearchParameters,
    ServerInstallation,
    fetch_dataverse_installations,
)
from dartfx.dataverse.harvester import harvest as _harvest_cmd

load_dotenv(find_dotenv(usecwd=True))


def _normalize_smart_dashes() -> None:
    """Sanitize macOS smart dashes (en-dash, em-dash) and bare -o flag in sys.argv."""
    normalized: list[str] = []
    i = 0
    argv = sys.argv
    while i < len(argv):
        arg = argv[i]
        if any(arg.startswith(prefix) for prefix in ("-–", "—", "–", "−")):
            clean = arg.replace("-–", "--").replace("—", "--").replace("−", "-")
            if clean.startswith("–"):
                clean = "--" + clean[1:] if len(clean) > 2 else "-" + clean[1:]
            arg = clean

        # Check for bare -o or --output without an argument or followed by another flag
        if arg in ("-o", "--output"):
            if i + 1 >= len(argv) or argv[i + 1].startswith("-"):
                normalized.append("--output=AUTO")
                i += 1
                continue

        normalized.append(arg)
        i += 1
    sys.argv[:] = normalized


_normalize_smart_dashes()

app = typer.Typer(
    name="dartfx-dataverse",
    help="CLI for discovering and interacting with Dataverse repositories.",
    add_completion=False,
)
console = Console()


class OutputFormat(StrEnum):
    TABLE = "table"
    JSON = "json"
    CSV = "csv"
    MARKDOWN = "markdown"
    MD = "md"


def get_server(hostname: str | None = None, api_key: str | None = None) -> DataverseServer:
    """Helper to create a DataverseServer instance."""
    resolved_host = hostname or os.environ.get("DATAVERSE_SERVER") or "dataverse.harvard.edu"
    installation = ServerInstallation(hostname=resolved_host)
    return DataverseServer(server=installation, api_key=api_key)


@app.command(name="list")
@app.command(name="installations", help="Alias for 'list'. List worldwide Dataverse installations.")
def installations(
    country: Annotated[
        str | None,
        typer.Option(
            "--country",
            "-c",
            help="Filter installations by 2-letter ISO country code (e.g. NL, US, FR, DE, CA, GB) or country name.",
        ),
    ] = None,
    server: Annotated[
        str | None,
        typer.Option(
            "--server",
            "-s",
            help="Filter or search for a specific Dataverse server hostname.",
        ),
    ] = None,
    format: Annotated[OutputFormat, typer.Option("--format", "-f", help="Output format")] = OutputFormat.TABLE,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Output results as JSON (shorthand for --format json).",
        ),
    ] = False,
    markdown_output: Annotated[
        bool,
        typer.Option(
            "--markdown",
            "--md",
            help="Output results as Markdown table (shorthand for --format markdown).",
        ),
    ] = False,
    output: Annotated[
        str | None,
        typer.Option(
            "--output",
            "-o",
            help="Write output to a file instead of console (default: dartfx-dataverse.installations.txt|json|md|csv).",
        ),
    ] = None,
    limit: Annotated[int | None, typer.Option("--limit", "-l", help="Limit the number of results")] = None,
) -> None:
    """List worldwide Dataverse installations."""
    all_installations = fetch_dataverse_installations(target_server=server, country=country)

    if limit:
        all_installations = all_installations[:limit]

    if json_output:
        effective_format = OutputFormat.JSON
    elif markdown_output:
        effective_format = OutputFormat.MARKDOWN
    else:
        effective_format = format

    serialized_installations: list[dict[str, Any]] = []
    for inst in all_installations:
        data = inst.model_dump(exclude_none=True)
        data["platform"] = "dataverse"
        data["hostname"] = inst.clean_hostname or inst.hostname
        data["url"] = inst.url
        serialized_installations.append(data)

    out_path: Path | None = None
    if output:
        out_str = str(output).strip()
        if out_str.lower() in ("auto", "__auto__", "-"):
            ext_map = {
                OutputFormat.JSON: "json",
                OutputFormat.MARKDOWN: "md",
                OutputFormat.MD: "md",
                OutputFormat.CSV: "csv",
                OutputFormat.TABLE: "txt",
            }
            ext = ext_map.get(effective_format, "txt")
            out_path = Path(f"dartfx-dataverse.installations.{ext}")
        else:
            out_path = Path(out_str)
        out_path.parent.mkdir(parents=True, exist_ok=True)

    if effective_format == OutputFormat.JSON:
        json_str = json.dumps(serialized_installations, indent=2, default=str)
        if out_path:
            out_path.write_text(json_str + "\n", encoding="utf-8")
            console.print(f"[bold green]✓ Installations saved to:[/] {out_path}")
        else:
            console.print_json(json_str)
        return

    if effective_format == OutputFormat.CSV:
        from io import StringIO

        buf = StringIO()
        writer = csv.DictWriter(
            buf,
            fieldnames=["name", "hostname", "country", "country_code", "launch_year"],
        )
        writer.writeheader()
        for inst in all_installations:
            writer.writerow(
                {
                    "name": inst.name or "",
                    "hostname": inst.clean_hostname or "",
                    "country": inst.country or "",
                    "country_code": inst.country_code or "",
                    "launch_year": inst.launch_year or "",
                }
            )
        csv_text = buf.getvalue()
        if out_path:
            out_path.write_text(csv_text, encoding="utf-8")
            console.print(f"[bold green]✓ Installations saved to:[/] {out_path}")
        else:
            sys.stdout.write(csv_text)
        return

    if effective_format in (OutputFormat.MARKDOWN, OutputFormat.MD):
        md_lines = [
            "| Name | Hostname | Country | Code | Launch Year |",
            "|:---|:---|:---:|:---:|:---:|",
        ]
        for inst in all_installations:
            host = inst.clean_hostname or "N/A"
            link = f"[{host}]({inst.url})" if inst.url else host
            md_lines.append(
                f"| {inst.name or 'N/A'} | {link} | {inst.country or 'N/A'} | "
                f"{inst.country_code or '-'} | {inst.launch_year or 'N/A'} |"
            )
        md_text = "\n".join(md_lines) + "\n"
        if out_path:
            out_path.write_text(md_text, encoding="utf-8")
            console.print(f"[bold green]✓ Installations saved to:[/] {out_path}")
        else:
            print(md_text, end="")
        return

    table = Table(title=f"Worldwide Dataverse Installations ({len(all_installations)} found)")
    table.add_column("Name", style="cyan")
    table.add_column("Hostname", style="magenta")
    table.add_column("Country", style="green")
    table.add_column("Code", style="yellow", justify="center")
    table.add_column("Launch Year", style="yellow", justify="center")

    for inst in all_installations:
        host = inst.clean_hostname or "N/A"
        clickable_host = f"[link={inst.url}]{host}[/link]" if inst.url else host
        table.add_row(
            inst.name or "N/A",
            clickable_host,
            inst.country or "N/A",
            inst.country_code or "-",
            inst.launch_year or "N/A",
        )

    if out_path:
        from rich.console import Console as FileConsole

        fc = FileConsole(record=True, width=120)
        fc.print(table)
        out_path.write_text(fc.export_text(), encoding="utf-8")
        console.print(f"[bold green]✓ Installations saved to:[/] {out_path}")
    else:
        console.print(table)


@app.command()
def info(
    hostname: Annotated[
        str | None,
        typer.Argument(
            help="Dataverse server hostname",
            envvar="DATAVERSE_SERVER",
        ),
    ] = None,
    api_key: Annotated[
        str | None,
        typer.Option(
            "--api-key",
            "-k",
            envvar=["DARTFX_DATAVERSE_API_KEY", "DATAVERSE_API_KEY"],
            help="API Key",
        ),
    ] = None,
) -> None:
    resolved_host = hostname or os.environ.get("DATAVERSE_SERVER") or "dataverse.harvard.edu"
    """Get information about a specific Dataverse server."""
    server = get_server(hostname, api_key)
    with console.status(f"[bold green]Fetching info from {resolved_host}..."):
        try:
            version_info = server.get_info_version()
            server_info = server.get_info_server()
            export_formats = server.get_info_export_formats()
        except Exception as e:
            console.print(f"[bold red]Error:[/] {e}")
            raise typer.Exit(code=1) from e

    console.print(f"\n[bold cyan]Server:[/] {server_info.get('data', {}).get('message', 'N/A')}")
    console.print(f"[bold cyan]Version:[/] {version_info.get('data', {}).get('version', 'N/A')}")
    console.print(f"[bold cyan]Build:[/] {version_info.get('data', {}).get('build', 'N/A')}")
    if isinstance(server.ssl_verify, str) and "ca_bundles" in server.ssl_verify:
        console.print(
            "[bold cyan]TLS/SSL:[/] [green]Repaired via AIA Intermediate CA bundle[/green] "
            f"([dim]{server.ssl_verify}[/dim])"
        )

    formats_data = export_formats.get("data", {})
    if formats_data:
        table = Table(title=f"\nExport Formats for {hostname}", show_header=True, header_style="bold magenta")
        table.add_column("ID", style="dim")
        table.add_column("Display Name", style="white")
        table.add_column("Media Type", style="yellow")
        table.add_column("Harvest", justify="center")
        table.add_column("Visible", justify="center")

        # Sort formats by ID for consistent output
        sorted_formats = sorted(formats_data.items())

        for fid, finfo in sorted_formats:
            table.add_row(
                fid,
                finfo.get("displayName", "N/A"),
                finfo.get("mediaType", "N/A"),
                "[green]Yes[/]" if finfo.get("isHarvestable") else "[red]No[/]",
                "[green]Yes[/]" if finfo.get("isVisibleInUserInterface") else "[red]No[/]",
            )

        console.print(table)


@app.command()
def search(
    query: Annotated[str, typer.Argument(help="Search query")],
    hostname: Annotated[
        str,
        typer.Option(
            "--hostname",
            "-H",
            envvar="DATAVERSE_SERVER",
            help="Dataverse server hostname",
        ),
    ] = "dataverse.harvard.edu",
    type: Annotated[
        Literal["dataverse", "dataset", "file"] | None,
        typer.Option("--type", "-t", help="Type of object (dataverse, dataset, file)"),
    ] = None,
    limit: Annotated[
        int, typer.Option("--per-page", "--limit", "-p", "-l", help="Limit the number of results per page")
    ] = 25,
    sort: Annotated[
        Literal["name", "date"] | None, typer.Option("--sort", "-s", help="Sort field (name, date)")
    ] = None,
    order: Annotated[
        Literal["asc", "desc"] | None, typer.Option("--order", "-o", help="Sort order (asc, desc)")
    ] = None,
    format: Annotated[OutputFormat, typer.Option("--format", "-f", help="Output format")] = OutputFormat.TABLE,
    api_key: Annotated[
        str | None,
        typer.Option("--api-key", "-k", envvar=["DARTFX_DATAVERSE_API_KEY", "DATAVERSE_API_KEY"], help="API Key"),
    ] = None,
) -> None:
    """Search for dataverses, datasets, and files."""
    server = get_server(hostname, api_key)
    params = SearchParameters(q=query, type=type, per_page=limit, sort=sort, order=order)

    with console.status(f"[bold green]Searching {hostname} for '{query}'..."):
        try:
            results = server.search(params)
        except Exception as e:
            console.print(f"[bold red]Error:[/] {e}")
            raise typer.Exit(code=1) from e

    if format == OutputFormat.JSON:
        console.print_json(data=results)
        return

    items = results.get("data", {}).get("items", [])

    if format == OutputFormat.CSV:
        writer = csv.DictWriter(sys.stdout, fieldnames=["type", "name", "identifier", "published_at", "url"])
        writer.writeheader()
        for item in items:
            url = item.get("url") or ""
            if not url:
                global_id = item.get("global_id")
                if global_id and global_id.startswith("doi:"):
                    url = f"https://doi.org/{global_id[4:]}"
                elif global_id and global_id.startswith("hdl:"):
                    url = f"https://hdl.handle.net/{global_id[4:]}"
            writer.writerow(
                {
                    "type": item.get("type", ""),
                    "name": item.get("name") or item.get("title") or "",
                    "identifier": item.get("global_id") or item.get("identifier") or "",
                    "published_at": item.get("published_at") or "",
                    "url": url,
                }
            )
        return

    items = results.get("data", {}).get("items", [])
    total = results.get("data", {}).get("total_count", 0)

    table = Table(title=f"Search Results for '{query}' (Total: {total})")
    table.add_column("Type", style="dim")
    table.add_column("Name/Title", style="cyan")
    table.add_column("Identifier", style="magenta")
    table.add_column("Published", style="green")

    for item in items:
        item_type = item.get("type", "unknown")
        name = item.get("name") or item.get("title") or "N/A"
        identifier = item.get("global_id") or item.get("identifier") or "N/A"
        published = item.get("published_at") or "N/A"
        url = item.get("url")
        if not url:
            global_id = item.get("global_id")
            if global_id and global_id.startswith("doi:"):
                url = f"https://doi.org/{global_id[4:]}"
            elif global_id and global_id.startswith("hdl:"):
                url = f"https://hdl.handle.net/{global_id[4:]}"
            elif item.get("identifier") and item_type == "dataverse":
                clean_host = server.installation.clean_hostname
                url = f"https://{clean_host}/dataverse/{item.get('identifier')}"

        name_display = f"[link={url}]{name}[/link]" if url and name != "N/A" else name
        identifier_display = f"[link={url}]{identifier}[/link]" if url and identifier != "N/A" else identifier

        table.add_row(item_type, name_display, identifier_display, published)

    console.print(table)


@app.command()
def dataset(
    identifier: Annotated[str, typer.Argument(help="Dataset persistent identifier (e.g., DOI)")],
    hostname: Annotated[
        str,
        typer.Option(
            "--hostname",
            "-H",
            envvar="DATAVERSE_SERVER",
            help="Dataverse server hostname",
        ),
    ] = "dataverse.harvard.edu",
    export: Annotated[
        str | None, typer.Option("--export", "-e", help="Export format name (e.g., ddi, oai_dc, schema.org)")
    ] = None,
    api_key: Annotated[
        str | None,
        typer.Option("--api-key", "-k", envvar=["DARTFX_DATAVERSE_API_KEY", "DATAVERSE_API_KEY"], help="API Key"),
    ] = None,
) -> None:
    """Get metadata or a specific export format for a dataset."""
    server = get_server(hostname, api_key)

    with console.status(f"[bold green]Fetching dataset '{identifier}' from {hostname}..."):
        try:
            if export:
                result = server.get_dataset_export(identifier, export)
                # Export results are usually raw strings (XML, JSON, or text)
                console.print(result)
            else:
                result = server.get_dataset(identifier)
                console.print_json(data=result)
        except Exception as e:
            console.print(f"[bold red]Error:[/] {e}")
            raise typer.Exit(code=1) from e


@app.command()
def metadatablocks(
    hostname: Annotated[
        str | None,
        typer.Argument(
            help="Dataverse server hostname",
            envvar="DATAVERSE_SERVER",
        ),
    ] = None,
    format: Annotated[OutputFormat, typer.Option("--format", "-f", help="Output format")] = OutputFormat.TABLE,
    api_key: Annotated[
        str | None,
        typer.Option(
            "--api-key",
            "-k",
            envvar=["DARTFX_DATAVERSE_API_KEY", "DATAVERSE_API_KEY"],
            help="API Key",
        ),
    ] = None,
) -> None:
    resolved_host = hostname or os.environ.get("DATAVERSE_SERVER") or "dataverse.harvard.edu"
    """List metadata blocks for a specific Dataverse server."""
    server = get_server(hostname, api_key)
    with console.status(f"[bold green]Fetching metadata blocks from {hostname}..."):
        try:
            blocks = server.get_metadatablocks()
        except Exception as e:
            console.print(f"[bold red]Error:[/] {e}")
            raise typer.Exit(code=1) from e

    data = blocks.get("data", [])

    if format == OutputFormat.CSV:
        writer = csv.DictWriter(sys.stdout, fieldnames=["name", "displayName"])
        writer.writeheader()
        for block in data:
            writer.writerow(
                {
                    "name": block.get("name", ""),
                    "displayName": block.get("displayName", ""),
                }
            )
        return

    table = Table(title=f"Metadata Blocks for {resolved_host}")
    table.add_column("Name", style="cyan")
    table.add_column("Display Name", style="magenta")

    for block in blocks.get("data", []):
        table.add_row(block.get("name", "N/A"), block.get("displayName", "N/A"))

    console.print(table)


# ---------------------------------------------------------------------------
# Harvester & Sync Commands
# ---------------------------------------------------------------------------
app.command(
    name="harvest",
    help="Harvest and incrementally sync Dataverse metadata records into local storage.",
)(_harvest_cmd)


@app.command(name="stats")
def stats(
    server: Annotated[
        str,
        typer.Option(
            "--server",
            "-s",
            envvar="DATAVERSE_SERVER",
            help="Target Dataverse server hostname (e.g. dataverse.nl, dataverse.harvard.edu) or ALL.",
        ),
    ] = "ALL",
    country: Annotated[
        str | None,
        typer.Option(
            "--country",
            "-c",
            help="Filter servers by 2-letter ISO code (e.g. NL, US, FR, DE, CA, GB) via ISO crosswalk.",
        ),
    ] = None,
    query: Annotated[
        str | None,
        typer.Option(
            "--query",
            "-q",
            help="Filter datasets by keyword search query (e.g. climate, archaeology).",
        ),
    ] = None,
    api_token: Annotated[
        str | None,
        typer.Option(
            "--api-token",
            "--key",
            "-k",
            envvar=["DARTFX_DATAVERSE_API_KEY", "DATAVERSE_API_KEY"],
            help="Dataverse API Token (or set DATAVERSE_API_KEY env var) for repositories requiring authentication.",
        ),
    ] = None,
    refresh: Annotated[
        bool,
        typer.Option(
            "--refresh",
            "--refresh-catalog",
            "-r",
            help="Force a live statistics refresh from servers, bypassing local 24-hour cache.",
        ),
    ] = False,
    cache_ttl: Annotated[
        int,
        typer.Option(
            "--cache-ttl",
            help="Statistics cache expiration time in hours (default: 24).",
        ),
    ] = 24,
    timeout: Annotated[
        int,
        typer.Option(
            "--timeout",
            "-t",
            help="HTTP request timeout in seconds per server query (default: 10).",
        ),
    ] = 10,
    workers: Annotated[
        int,
        typer.Option(
            "--workers",
            "--threads",
            "-w",
            help="Number of concurrent worker threads for querying servers (default: 8).",
        ),
    ] = 8,
    repo_dir: Annotated[
        str | None,
        typer.Option(
            "--repo-dir",
            "-d",
            envvar=[
                "DARTFX_DATAVERSE_REPOSITORY_ROOT",
                "DARTFX_DATAVERSE_REPOSITORY",
                "DATAVERSE_REPOSITORY",
            ],
            help=(
                "Repository storage root directory "
                "(defaults to DARTFX_DATAVERSE_REPOSITORY_ROOT, DARTFX_DATAVERSE_REPOSITORY, or .cache)."
            ),
        ),
    ] = None,
    sort: Annotated[
        str,
        typer.Option(
            "--sort",
            help="Sort results by column: name, datasets, files, tabular, country, latency, status.",
        ),
    ] = "name",
    desc: Annotated[
        bool,
        typer.Option(
            "--desc",
            help="Force descending sort order.",
        ),
    ] = False,
    asc: Annotated[
        bool,
        typer.Option(
            "--asc",
            help="Force ascending sort order.",
        ),
    ] = False,
    format: Annotated[
        OutputFormat,
        typer.Option(
            "--format",
            "-f",
            help="Output format: table (default), json, markdown, or csv.",
        ),
    ] = OutputFormat.TABLE,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Output results as JSON (shorthand for --format json).",
        ),
    ] = False,
    markdown_output: Annotated[
        bool,
        typer.Option(
            "--markdown",
            "--md",
            help="Output results as Markdown table (shorthand for --format markdown).",
        ),
    ] = False,
    output: Annotated[
        str | None,
        typer.Option(
            "--output",
            "-o",
            help="Write output to a file instead of console (default: dartfx-dataverse.stats.txt|json|md|csv).",
        ),
    ] = None,
) -> None:
    """Display live dataset, total file, and tabular data file counts for Dataverse servers."""
    from pathlib import Path

    from dartfx.dataverse.harvester import display_server_stats

    descending: bool | None = None
    if asc:
        descending = False
    elif desc:
        descending = True

    if json_output:
        effective_format = OutputFormat.JSON
    elif markdown_output:
        effective_format = OutputFormat.MARKDOWN
    else:
        effective_format = format

    display_server_stats(
        server=server,
        country=country,
        query=query,
        api_token=api_token,
        refresh_cache=refresh,
        cache_ttl_hours=float(cache_ttl),
        timeout=timeout,
        repo_root=Path(repo_dir) if repo_dir else None,
        workers=workers,
        sort_by=sort,
        descending=descending,
        format=effective_format.value,
        output=output,
    )


@app.command(name="errors")
def errors(
    repo_dir: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Path to repository storage root directory "
                "(defaults to DARTFX_DATAVERSE_REPOSITORY_ROOT, DARTFX_DATAVERSE_REPOSITORY, or ./)."
            ),
        ),
    ] = None,
    server: Annotated[
        str,
        typer.Option(
            "--server",
            "-s",
            envvar="DATAVERSE_SERVER",
            help="Filter error report by target server hostname (or ALL).",
        ),
    ] = "ALL",
    format: Annotated[
        OutputFormat,
        typer.Option(
            "--format",
            "-f",
            help="Output format: table (default), json, or csv.",
        ),
    ] = OutputFormat.TABLE,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Output results as JSON (shorthand for --format json).",
        ),
    ] = False,
    by_format: Annotated[
        bool,
        typer.Option(
            "--by-format",
            help="Breakdown error counts in a matrix by metadata format.",
        ),
    ] = False,
    by_server: Annotated[
        bool,
        typer.Option(
            "--by-server",
            help="Breakdown error counts by server repository.",
        ),
    ] = False,
    details: Annotated[
        bool,
        typer.Option(
            "--details",
            "-d",
            help="Show individual failed dataset PIDs and reasons.",
        ),
    ] = False,
) -> None:
    """Analyze and report counts per harvest error type from repository manifests."""
    from dartfx.dataverse.harvester import analyze_harvest_errors, render_harvest_errors

    analysis = analyze_harvest_errors(repo_dir=repo_dir, server=server)

    effective_format = OutputFormat.JSON if json_output else format

    if effective_format == OutputFormat.JSON:
        console.print_json(json.dumps(analysis, indent=2))
        return

    if format == OutputFormat.CSV:
        writer = csv.writer(sys.stdout)
        if details:
            writer.writerow(["server", "pid", "url", "format", "error_type", "failed_at", "reason"])
            for rec in analysis.get("records", []):
                writer.writerow(
                    [
                        rec.get("server", ""),
                        rec.get("pid", ""),
                        rec.get("url", ""),
                        rec.get("format", ""),
                        rec.get("error_type", ""),
                        rec.get("failed_at", ""),
                        rec.get("reason", ""),
                    ]
                )
        elif by_server:
            writer.writerow(["server", "error_count", "percentage"])
            tot = analysis.get("total_errors", 1)
            for srv, cnt in analysis.get("by_server", {}).items():
                writer.writerow([srv, cnt, f"{(cnt / tot) * 100:.1f}%"])
        else:
            writer.writerow(["error_type", "count", "percentage"])
            tot = analysis.get("total_errors", 1)
            for etype, cnt in analysis.get("by_type", {}).items():
                writer.writerow([etype, cnt, f"{(cnt / tot) * 100:.1f}%"])
        return

    render_harvest_errors(
        analysis=analysis,
        by_format=by_format,
        by_server=by_server,
        details=details,
        console_out=console,
    )


if __name__ == "__main__":
    app()
