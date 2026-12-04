"""Command-line interface.

Commands:
    archiver version          Print the package version.
    archiver config           Show the resolved configuration (secrets masked).
    archiver doctor           Validate that configuration loads and is consistent.
    archiver ingest-*         Pull from one of the live sources into the archive.
    archiver score-sentiment  Run FinBERT over archived articles.
    archiver serve            Browse the archive in the web UI.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import typer
from rich.console import Console
from rich.table import Table

from archiver import __version__
from archiver.analysis import (
    DEFAULT_SOURCES,
    FINBERT_MODEL,
    SUMMARY_MODEL,
    ModelUnavailableError,
    ScoreReport,
    SummaryReport,
    score_statuses,
    summarize_statuses,
)
from archiver.analysis.classify import ClassifyReport, classify_statuses
from archiver.analysis.stocks import (
    DEFAULT_MENTION_SOURCES,
    MentionReport,
    detect_mentions,
)
from archiver.clients import BlockedError, ClientError
from archiver.config.logging import configure_logging, mask_url
from archiver.config.settings import get_settings
from archiver.sources.federal_register import (
    BackfillReport,
    backfill_full_text,
    ingest_federal_register,
)
from archiver.sources.nasdaq import refresh_market
from archiver.sources.presidential_documents import ingest_presidential_documents
from archiver.sources.publishers import ingest_publishers
from archiver.sources.trump_news import ingest_news
from archiver.sources.white_house import ingest_white_house
from archiver.storage.db import Database

app = typer.Typer(
    help="Trump news archiver — ingest official documents and news coverage, then browse them.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()


@app.command()
def version() -> None:
    """Print the package version."""
    console.print(f"archiver {__version__}")


@app.command()
def config() -> None:
    """Show the resolved configuration with secrets and URL credentials masked."""
    settings = get_settings()
    table = Table(title=f"Resolved configuration (profile: {settings.env})")
    table.add_column("Setting", style="cyan", no_wrap=True)
    table.add_column("Value", style="white")
    for key, value in settings.masked_dict().items():
        table.add_row(key, str(value))
    console.print(table)


@app.command()
def doctor() -> None:
    """Validate configuration loads and is internally consistent."""
    try:
        settings = get_settings()
        configure_logging(settings)
    except Exception as exc:  # noqa: BLE001 - surface any config error to the user
        console.print(f"[bold red]✗ Configuration invalid:[/] {exc}")
        raise typer.Exit(code=1) from exc

    console.print("[bold green]✓ Configuration valid.[/]")
    console.print(f"  profile           : {settings.env}")
    console.print(f"  database_url      : {mask_url(settings.database_url)}")
    console.print(f"  respect_robots    : {settings.respect_robots}")
    console.print(f"  rate_limit_rps    : {settings.rate_limit_rps}")
    console.print(f"  sentiment_model   : {settings.sentiment_model}")


@app.command(name="ingest-federal-register")
def ingest_federal_register_cmd(
    since: str = typer.Option(
        None, help="Only ingest documents published on/after this ISO date (YYYY-MM-DD)."
    ),
    max_pages: int = typer.Option(None, help="Cap the number of API pages (for a quick run)."),
    president: str = typer.Option("donald-trump", help="Federal Register president slug."),
    incremental: bool = typer.Option(
        False, "--incremental", help="Only fetch documents newer than the last run (checkpointed)."
    ),
) -> None:
    """Ingest Trump's official presidential documents from the Federal Register API.

    A free, open, public-domain government source — the compliant live feed of
    what Trump issues officially. Writes into the archive; safe to re-run (idempotent).
    Use --incremental on a schedule (cron/systemd) to pull only what's new.
    """
    settings = get_settings()
    configure_logging(settings)

    async def _run() -> int:
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            return await ingest_federal_register(
                database,
                settings=settings,
                since=since,
                max_pages=max_pages,
                president=president,
                incremental=incremental,
            )
        finally:
            await database.dispose()

    count = asyncio.run(_run())
    console.print(f"[green]✓[/] ingested {count} presidential document(s) into the archive")


@app.command(name="ingest-white-house")
def ingest_white_house_cmd() -> None:
    """Ingest official statements/releases/messages from whitehouse.gov RSS.

    A robots-permitted, structured RSS source (no anti-bot barrier). Captures the
    latest ~30 items per feed, so run it on a schedule to accumulate history.
    Safe to re-run (idempotent).
    """
    settings = get_settings()
    configure_logging(settings)

    async def _run() -> int:
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            return await ingest_white_house(database, settings=settings)
        finally:
            await database.dispose()

    try:
        count = asyncio.run(_run())
    except BlockedError as exc:
        console.print(f"[bold red]✗ Access blocked:[/] {exc}")
        raise typer.Exit(code=2) from exc
    except ClientError as exc:
        console.print(f"[bold red]✗ Request failed:[/] {exc}")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]✓[/] ingested {count} White House item(s) into the archive")


@app.command(name="ingest-presidential-documents")
def ingest_presidential_documents_cmd(
    since: str = typer.Option(
        None, help="Only ingest documents issued on/after this ISO date (default: 120 days ago)."
    ),
    max_pages: int = typer.Option(None, help="Cap the number of API pages."),
) -> None:
    """Ingest Trump's remarks, statements, and messages from the Compilation of
    Presidential Documents (GovInfo API) — the official record of his own words.

    Uses GOVINFO_API_KEY (free from api.data.gov; DEMO_KEY works but is rate-limited).
    Safe to re-run (idempotent).
    """
    settings = get_settings()
    configure_logging(settings)
    start = since or (datetime.now(UTC) - timedelta(days=120)).date().isoformat()

    async def _run() -> int:
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            return await ingest_presidential_documents(
                database, settings=settings, since=start, max_pages=max_pages
            )
        finally:
            await database.dispose()

    try:
        count = asyncio.run(_run())
    except BlockedError as exc:
        console.print(f"[bold red]✗ Access blocked:[/] {exc}")
        raise typer.Exit(code=2) from exc
    except ClientError as exc:
        console.print(f"[bold red]✗ Request failed:[/] {exc}")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]✓[/] ingested {count} presidential document(s) since {start}")


@app.command(name="ingest-news")
def ingest_news_cmd(
    query: str = typer.Option("Donald Trump", help="Google News search query."),
    keyword: list[str] = typer.Option(
        None, "--keyword", help="Keep only items mentioning these (repeatable; default: trump)."
    ),
) -> None:
    """Ingest news coverage ABOUT Donald Trump from Google News RSS.

    Queries Google News for the given phrase, then keeps only items whose title or
    summary mentions the keyword(s) — a strict Donald-Trump guard. Stored under
    source 'news' with the publisher as the badge. Safe to re-run (idempotent).
    """
    settings = get_settings()
    configure_logging(settings)
    keywords = keyword or ["trump"]

    async def _run() -> int:
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            return await ingest_news(database, settings=settings, query=query, keywords=keywords)
        finally:
            await database.dispose()

    try:
        count = asyncio.run(_run())
    except BlockedError as exc:
        console.print(f"[bold red]✗ Access blocked:[/] {exc}")
        raise typer.Exit(code=2) from exc
    except ClientError as exc:
        console.print(f"[bold red]✗ Request failed:[/] {exc}")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]✓[/] ingested {count} Trump news item(s) matching {keywords}")


@app.command(name="ingest-publishers")
def ingest_publishers_cmd(
    keyword: list[str] = typer.Option(
        None, "--keyword", help="Keep only items mentioning these (repeatable; default: trump)."
    ),
    allow_duplicates: bool = typer.Option(
        False,
        "--allow-duplicates",
        help="Keep items whose headline already exists in the archive.",
    ),
) -> None:
    """Ingest Trump coverage from publishers' own RSS feeds, WITH summaries.

    Unlike Google News (whose RSS carries only a headline and an unresolvable
    redirect), outlets' own feeds include a publisher-written summary and a direct
    article link. Stored under source 'news' alongside the Google News items, with
    near-identical headlines skipped so the two sources don't double up.
    Safe to re-run (idempotent).
    """
    settings = get_settings()
    configure_logging(settings)
    keywords = keyword or ["trump"]

    async def _run() -> int:
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            return await ingest_publishers(
                database,
                settings=settings,
                keywords=keywords,
                skip_duplicate_titles=not allow_duplicates,
            )
        finally:
            await database.dispose()

    try:
        count = asyncio.run(_run())
    except BlockedError as exc:
        console.print(f"[bold red]✗ Access blocked:[/] {exc}")
        raise typer.Exit(code=2) from exc
    except ClientError as exc:
        console.print(f"[bold red]✗ Request failed:[/] {exc}")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]✓[/] ingested {count} publisher article(s) matching {keywords}")


@app.command()
def summarize(
    source: list[str] = typer.Option(
        None, "--source", help="Sources to summarize (repeatable; default: news)."
    ),
    model: str = typer.Option(SUMMARY_MODEL, help="HuggingFace summarization model id."),
    batch_size: int = typer.Option(4, min=1, help="Articles per forward pass."),
    limit: int = typer.Option(None, help="Cap how many items to summarize this run."),
    min_chars: int = typer.Option(
        400, help="Skip articles whose body is shorter than this (nothing to condense)."
    ),
    regenerate: bool = typer.Option(
        False, "--regenerate", help="Redo everything, not just new/changed items."
    ),
    device: str = typer.Option(None, help="Torch device, e.g. 'mps' or 'cuda' (default: CPU)."),
) -> None:
    """Generate short abstractive summaries of archived articles.

    Offline enrichment — reads what's already archived, fetches nothing. The
    generated text is stored separately from the publisher's own summary and is
    labelled as machine-generated in the UI, because an abstractive paraphrase of
    political reporting is an interpretation, not a record.
    Needs the ML extra: pip install -e ".[sentiment]".
    """
    settings = get_settings()
    configure_logging(settings)
    sources = source or list(DEFAULT_SOURCES)

    async def _run() -> SummaryReport:
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            return await summarize_statuses(
                database,
                sources=sources,
                model_name=model,
                batch_size=batch_size,
                limit=limit,
                min_chars=min_chars,
                regenerate=regenerate,
                device=device,
            )
        finally:
            await database.dispose()

    try:
        report = asyncio.run(_run())
    except ModelUnavailableError as exc:
        console.print(f"[bold red]✗ {exc}[/]")
        raise typer.Exit(code=1) from exc

    if report.summarized:
        console.print(f"[green]✓[/] summarized {report.summarized} article(s) with {model}")
    else:
        console.print("[green]✓[/] nothing to summarize — every article is already up to date")
    if report.skipped_short:
        console.print(
            f"[dim]skipped {report.skipped_short} item(s) with too little body text "
            f"(< {min_chars} chars) — nothing to condense[/]"
        )


@app.command(name="score-sentiment")
def score_sentiment_cmd(
    source: list[str] = typer.Option(
        None, "--source", help="Sources to score (repeatable; default: news)."
    ),
    model: str = typer.Option(FINBERT_MODEL, help="HuggingFace model id."),
    batch_size: int = typer.Option(16, min=1, help="Texts per forward pass."),
    limit: int = typer.Option(None, help="Cap how many items to score this run."),
    rescore: bool = typer.Option(
        False, "--rescore", help="Re-score everything, not just new/changed items."
    ),
    device: str = typer.Option(None, help="Torch device, e.g. 'mps' or 'cuda' (default: CPU)."),
) -> None:
    """Score archived articles with FinBERT and store the sentiment readings.

    Offline enrichment — reads what's already archived, fetches nothing. Only new
    or edited items are scored unless --rescore is passed, so running this after
    each ingest is cheap. Needs the ML extra: pip install -e ".[sentiment]".
    """
    settings = get_settings()
    configure_logging(settings)
    sources = source or list(DEFAULT_SOURCES)

    async def _run() -> ScoreReport:
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            return await score_statuses(
                database,
                sources=sources,
                model_name=model,
                batch_size=batch_size,
                limit=limit,
                rescore=rescore,
                device=device,
            )
        finally:
            await database.dispose()

    try:
        report = asyncio.run(_run())
    except ModelUnavailableError as exc:
        console.print(f"[bold red]✗ {exc}[/]")
        raise typer.Exit(code=1) from exc

    if not report.scored:
        console.print("[green]✓[/] nothing to score — every item is already up to date")
    else:
        console.print(f"[green]✓[/] scored {report.scored} item(s) with {model}")
        table = Table(title="Sentiment")
        table.add_column("label", style="cyan")
        table.add_column("count", justify="right")
        for label in ("positive", "neutral", "negative"):
            table.add_row(label, str(report.label_counts.get(label, 0)))
        console.print(table)
    if report.skipped_empty:
        console.print(f"[dim]skipped {report.skipped_empty} item(s) with no text[/]")


@app.command(name="detect-stocks")
def detect_stocks_cmd(
    source: list[str] = typer.Option(
        None,
        "--source",
        help="Sources to scan (repeatable; default: his words + coverage).",
    ),
) -> None:
    """Detect publicly-traded companies Trump named, forming the watchlist.

    Scans archived text with a curated ticker dictionary (word-boundary matched,
    so 'Intel' never fires on 'intelligence'). The distinct companies found drive
    the market refresh and the Upcoming Reports tab. Offline; safe to re-run.
    """
    settings = get_settings()
    configure_logging(settings)
    sources = source or list(DEFAULT_MENTION_SOURCES)

    async def _run() -> MentionReport:
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            return await detect_mentions(database, sources=sources)
        finally:
            await database.dispose()

    report = asyncio.run(_run())
    console.print(
        f"[green]✓[/] scanned {report.scanned} item(s); "
        f"found {report.mentions} mention(s) of {len(report.ticker_counts)} company(ies) "
        f"(+{report.added} / −{report.removed} stored)"
    )
    if report.ticker_counts:
        table = Table(title="Watchlist (companies Trump mentioned)")
        table.add_column("ticker", style="cyan")
        table.add_column("mentions", justify="right")
        for ticker, count in sorted(
            report.ticker_counts.items(), key=lambda kv: kv[1], reverse=True
        ):
            table.add_row(ticker, str(count))
        console.print(table)


@app.command(name="backfill-federal-register-text")
def backfill_fr_text_cmd(
    limit: int = typer.Option(None, help="Cap how many documents to fetch this run."),
) -> None:
    """Fill in Federal Register bodies, which the list endpoint does not return.

    An archived executive order is ~90 characters of headline, so it names no
    company and carries none of the policy vocabulary that says which sector it
    touches. Every row already stores a link to its own full text — free, public
    domain, no key — and this fetches it. Resumable; safe to re-run.
    """
    settings = get_settings()
    configure_logging(settings)

    async def _run() -> BackfillReport:
        database = Database(settings.database_url)
        try:
            return await backfill_full_text(database, settings=settings, limit=limit)
        finally:
            await database.dispose()

    report = asyncio.run(_run())
    console.print(
        f"[green]✓[/] filled {report.fetched} of {report.scanned} document(s); "
        f"+{report.chars_added:,} characters"
        + (f"; {report.failed} failed" if report.failed else "")
    )


@app.command(name="write-analyses")
def write_analyses_cmd(
    limit: int = typer.Option(6, min=1, help="Most analyses to write this run."),
    max_minutes: float = typer.Option(45.0, help="Stop starting new stories after this long."),
    days: int = typer.Option(7, min=1, help="Only consider stories from the last N days."),
    model: str = typer.Option(None, help="Ollama model tag (default from settings)."),
) -> None:
    """Write detailed analyses for the newest stories with an open model (free).

    Needs an Ollama server running locally (the analyze workflow starts one).
    Picks the highest-impact recent stories that have no analysis yet and real
    text to read: stored full text, or a direct publisher link it may fetch.
    Google News redirect links are skipped rather than analysed from a headline.
    """
    from archiver.briefings.local import LocalBriefingGenerator
    from archiver.briefings.offline import WriteReport, write_analyses

    settings = get_settings()
    configure_logging(settings)
    generator = LocalBriefingGenerator(
        model=model or settings.local_analysis_model, base_url=settings.ollama_url
    )

    async def _run() -> WriteReport:
        database = Database(settings.database_url)
        try:
            return await write_analyses(
                database,
                generator,
                limit=limit,
                max_minutes=max_minutes,
                days=days,
                user_agent=settings.user_agent,
                respect_robots=settings.respect_robots,
            )
        finally:
            await database.dispose()

    report = asyncio.run(_run())
    if report.unavailable:
        console.print(f"[red]✗[/] {report.unavailable}. Is `ollama serve` running?")
        raise typer.Exit(code=1)
    mark = "[green]✓[/]" if report.written or not report.failed else "[red]✗[/]"
    console.print(
        f"{mark} wrote {report.written} analysis(es) in {report.seconds / 60:.1f} min"
        f" with {generator.label}; failed {report.failed}; skipped {report.skipped_no_text} "
        f"without readable text and {report.skipped_google_news} Google News links"
        + (" (stopped at the time limit)" if report.stopped_for_time else "")
    )
    for title in report.titles:
        console.print(f"  · {title}")
    if report.failed and not report.written:
        raise typer.Exit(code=1)


@app.command(name="classify")
def classify_cmd(
    source: list[str] = typer.Option(
        None, "--source", help="Sources to classify (repeatable; default: all)."
    ),
    reclassify: bool = typer.Option(
        False, "--reclassify", help="Redo every item, not just new or edited ones."
    ),
    limit: int = typer.Option(None, help="Cap how many items to visit (for a quick run)."),
) -> None:
    """Detect topics and entities, then score each item for real-world impact.

    Offline and deterministic — curated lexicons plus regex, no model downloads,
    so this belongs in the ingest schedule rather than the enrichment one. Impact
    combines how authoritative the source is, what the item is about, and how
    committed its language is. Safe to re-run; use --reclassify after editing a
    lexicon or the weights.
    """
    settings = get_settings()
    configure_logging(settings)
    sources = source or []

    async def _run() -> ClassifyReport:
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            return await classify_statuses(
                database, sources=sources, limit=limit, reclassify=reclassify
            )
        finally:
            await database.dispose()

    report = asyncio.run(_run())
    console.print(
        f"[green]✓[/] classified {report.scanned} item(s); "
        f"{len(report.topic_counts)} topic(s), {len(report.entity_counts)} entity(ies)"
    )
    if report.tier_counts:
        table = Table(title="Impact tiers")
        table.add_column("tier", style="cyan")
        table.add_column("items", justify="right")
        for tier in ("critical", "high", "notable", "routine"):
            if tier in report.tier_counts:
                table.add_row(tier, str(report.tier_counts[tier]))
        console.print(table)
    if report.topic_counts:
        table = Table(title="Topics found")
        table.add_column("topic", style="cyan")
        table.add_column("items", justify="right")
        for topic, count in sorted(report.topic_counts.items(), key=lambda kv: kv[1], reverse=True):
            table.add_row(topic, str(count))
        console.print(table)


@app.command(name="refresh-market")
def refresh_market_cmd(
    horizon_days: int = typer.Option(
        75, help="How many days ahead to scan for the next earnings date."
    ),
) -> None:
    """Refresh live quotes and next-earnings dates for the watchlist (Nasdaq).

    Reads the watchlist produced by `detect-stocks`, fetches a quote and the next
    quarterly report date for each company from Nasdaq's public API (no key), and
    caches them so the dashboard never blocks on the network. Run `detect-stocks`
    first. Safe to re-run; overwrites the cache in place.
    """
    settings = get_settings()
    configure_logging(settings)

    async def _run() -> int:
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            return await refresh_market(database, settings=settings, horizon_days=horizon_days)
        finally:
            await database.dispose()

    try:
        count = asyncio.run(_run())
    except BlockedError as exc:
        console.print(f"[bold red]✗ Access blocked:[/] {exc}")
        raise typer.Exit(code=2) from exc
    except ClientError as exc:
        console.print(f"[bold red]✗ Request failed:[/] {exc}")
        raise typer.Exit(code=1) from exc

    if count:
        console.print(f"[green]✓[/] refreshed market data for {count} company(ies)")
    else:
        console.print(
            "[yellow]No watchlist yet.[/] Run [bold]archiver detect-stocks[/] first "
            "to find companies Trump mentioned."
        )


@app.command(name="set-admin")
def set_admin_cmd(
    email: str = typer.Argument(..., help="Email of the account."),
    remove: bool = typer.Option(False, "--remove", help="Take admin away instead."),
) -> None:
    """Let an account list and delete other accounts on the site's /admin page."""
    from sqlalchemy import select

    from archiver.storage.models import User

    settings = get_settings()
    configure_logging(settings)

    async def _run() -> None:
        database = Database(settings.database_url)
        try:
            async with database.session() as session, session.begin():
                user = await session.scalar(select(User).where(User.email == email.lower()))
                if user is None:
                    console.print(
                        f"[bold red]✗[/] no account with email {email}. Sign up on the site first."
                    )
                    raise typer.Exit(code=1)
                user.is_admin = not remove
        finally:
            await database.dispose()

    asyncio.run(_run())
    console.print(f"[green]✓[/] {email} is {'no longer' if remove else 'now'} an admin")


@app.command(name="claim-portfolio")
def claim_portfolio_cmd(
    email: str = typer.Argument(..., help="Email of the account that should own them."),
) -> None:
    """Give the single-user watchlist and holdings to an account.

    Rows from before sign-in accounts existed belong to nobody, and no signed-in
    user sees them. Sign up on the site first, then run this once with your email.
    Tickers already on that account's watchlist are kept as they are.
    """
    from sqlalchemy import delete, func, select, update

    from archiver.storage.models import Holding, User, WatchlistItem

    settings = get_settings()
    configure_logging(settings)

    async def _run() -> tuple[int, int]:
        database = Database(settings.database_url)
        try:
            async with database.session() as session, session.begin():
                user = await session.scalar(select(User).where(User.email == email.lower()))
                if user is None:
                    console.print(
                        f"[bold red]✗[/] no account with email {email}. Sign up on the site first."
                    )
                    raise typer.Exit(code=1)
                theirs = select(WatchlistItem.ticker).where(WatchlistItem.user_id == user.id)
                # A ticker they already watch would break (user_id, ticker) uniqueness.
                await session.execute(
                    delete(WatchlistItem).where(
                        WatchlistItem.user_id.is_(None), WatchlistItem.ticker.in_(theirs)
                    )
                )
                unowned_watch = WatchlistItem.user_id.is_(None)
                unowned_lots = Holding.user_id.is_(None)
                watched = await session.scalar(
                    select(func.count()).select_from(WatchlistItem).where(unowned_watch)
                )
                held = await session.scalar(
                    select(func.count()).select_from(Holding).where(unowned_lots)
                )
                await session.execute(
                    update(WatchlistItem).where(unowned_watch).values(user_id=user.id)
                )
                await session.execute(update(Holding).where(unowned_lots).values(user_id=user.id))
                return watched or 0, held or 0
        finally:
            await database.dispose()

    watched, held = asyncio.run(_run())
    console.print(
        f"[green]✓[/] gave {watched} watchlist item(s) and {held} holding lot(s) to {email}"
    )


@app.command(name="watch")
def watch_cmd(
    tickers: list[str] = typer.Argument(..., help="Tickers to add, e.g. AAPL MSFT."),
    remove: bool = typer.Option(False, "--remove", help="Remove them instead."),
    email: str = typer.Option(
        None, "--email", help="The account whose watchlist to change (default: single-user)."
    ),
) -> None:
    """Add tickers to (or remove them from) the investment hub watchlist."""
    from sqlalchemy import select

    from archiver.hub.service import normalize_ticker
    from archiver.storage.models import User, WatchlistItem

    settings = get_settings()
    configure_logging(settings)
    try:
        symbols = [normalize_ticker(t) for t in tickers]
    except ValueError as exc:
        console.print(f"[bold red]✗[/] {exc}")
        raise typer.Exit(code=1) from exc

    async def _run() -> None:
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            async with database.session() as session, session.begin():
                user_id = None
                if email:
                    user = await session.scalar(select(User).where(User.email == email.lower()))
                    if user is None:
                        console.print(f"[bold red]✗[/] no account with email {email}")
                        raise typer.Exit(code=1)
                    user_id = user.id
                mine = (
                    WatchlistItem.user_id.is_(None)
                    if user_id is None
                    else WatchlistItem.user_id == user_id
                )
                for symbol in symbols:
                    item = await session.scalar(
                        select(WatchlistItem).where(mine, WatchlistItem.ticker == symbol)
                    )
                    if remove and item is not None:
                        await session.delete(item)
                    elif not remove and item is None:
                        session.add(WatchlistItem(user_id=user_id, ticker=symbol))
        finally:
            await database.dispose()

    asyncio.run(_run())
    verb = "removed from" if remove else "added to"
    console.print(f"[green]✓[/] {', '.join(symbols)} {verb} the watchlist")


@app.command(name="hub-refresh")
def hub_refresh_cmd(
    ticker: list[str] = typer.Option(
        None, "--ticker", help="Only these tickers (repeatable; default: watchlist + holdings)."
    ),
    news_days: int = typer.Option(None, help="Days of company news (default MARKET_NEWS_DAYS)."),
    no_prices: bool = typer.Option(False, "--no-prices", help="Skip daily price history."),
    no_news: bool = typer.Option(False, "--no-news", help="Skip company news."),
) -> None:
    """Refresh the investment hub: quotes, fundamentals, prices, company news.

    Quotes, profiles, fundamentals and news come from Finnhub (FINNHUB_API_KEY);
    daily price history from Yahoo. Prices backfill five years on first run and
    are incremental after. News lands as source="market_news", so run
    `score-sentiment` and `classify` afterwards to score it. Safe to re-run.
    """
    from archiver.clients.market import FinnhubClient, YahooChartClient
    from archiver.hub.service import HubReport, normalize_ticker, refresh_all

    settings = get_settings()
    configure_logging(settings)
    if not settings.finnhub_api_key:
        console.print("[bold red]✗ FINNHUB_API_KEY is not set.[/] Get a free key at finnhub.io.")
        raise typer.Exit(code=1)
    symbols = [normalize_ticker(t) for t in ticker] if ticker else None

    async def _run() -> HubReport:
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            async with (
                FinnhubClient.from_settings(settings) as finnhub,
                YahooChartClient.from_settings(settings) as yahoo,
            ):
                return await refresh_all(
                    database,
                    finnhub,
                    yahoo,
                    tickers=symbols,
                    news_days=news_days or settings.market_news_days,
                    prices=not no_prices,
                    news=not no_news,
                )
        finally:
            await database.dispose()

    report = asyncio.run(_run())
    if not report.tickers:
        console.print(
            "[yellow]Nothing tracked yet.[/] Add tickers with [bold]archiver watch AAPL[/]."
        )
        return
    console.print(
        f"[green]✓[/] {report.tickers} ticker(s): {report.quotes} quote(s), "
        f"{report.bars} price bar(s), {report.news} news item(s)"
    )
    for key, err in report.errors.items():
        console.print(f"  [yellow]![/] {key}: {err}")


@app.command(name="universe-sync")
def universe_sync_cmd() -> None:
    """Load every US-listed stock/ETF and mark the core set (S&P 500, large
    Nasdaq names, major ETFs). One Finnhub call plus the public S&P 500 list.
    Run weekly; it is idempotent."""
    from archiver.clients.market import FinnhubClient
    from archiver.hub.universe import sync_universe

    settings = get_settings()
    configure_logging(settings)
    if not settings.finnhub_api_key:
        console.print("[bold red]✗ FINNHUB_API_KEY is not set.[/]")
        raise typer.Exit(code=1)

    async def _run():  # type: ignore[no-untyped-def]
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            async with FinnhubClient.from_settings(settings) as finnhub:
                return await sync_universe(database, finnhub)
        finally:
            await database.dispose()

    report = asyncio.run(_run())
    console.print(
        f"[green]✓[/] {report.symbols} symbol(s) listed; {report.core} core "
        f"({report.sp500} from the S&P 500)"
    )
    for key, err in report.errors.items():
        console.print(f"  [yellow]![/] {key}: {err}")


@app.command(name="universe-prices")
def universe_prices_cmd(
    backfill: int = typer.Option(
        100, help="Core symbols to backfill 5y history for this run (Yahoo, ~1/s). 0 skips."
    ),
    max_days: int = typer.Option(10, help="Most trading days to catch up via Polygon."),
) -> None:
    """Keep core symbols' daily prices current.

    Backfills 5 years of history for core symbols that lack it (a batch per run,
    resumable), then adds each new trading day for all of them from Polygon's
    grouped-daily endpoint (one call per day, needs POLYGON_API_KEY).
    """
    from archiver.clients.market import PolygonClient, YahooChartClient
    from archiver.hub.universe import backfill_core_prices, sync_core_eod, update_core_quotes

    settings = get_settings()
    configure_logging(settings)

    async def _run():  # type: ignore[no-untyped-def]
        database = Database(settings.database_url)
        try:
            await database.ensure_dev_schema()
            filled = None
            if backfill:
                async with YahooChartClient.from_settings(settings) as yahoo:
                    filled = await backfill_core_prices(database, yahoo, limit=backfill)
            eod = None
            if settings.polygon_api_key:
                async with PolygonClient.from_settings(settings) as polygon:
                    eod = await sync_core_eod(database, polygon, max_days=max_days)
            else:
                await update_core_quotes(database)
            return filled, eod
        finally:
            await database.dispose()

    filled, eod = asyncio.run(_run())
    if filled is not None:
        console.print(f"[green]✓[/] backfilled {filled.backfilled} symbol(s), {filled.bars} bar(s)")
        for key, err in list(filled.errors.items())[:10]:
            console.print(f"  [yellow]![/] {key}: {err}")
    if eod is None:
        console.print("[yellow]POLYGON_API_KEY not set:[/] skipped the daily catch-up.")
    else:
        days = ", ".join(eod.days) or "none new"
        console.print(f"[green]✓[/] end-of-day: {eod.bars} bar(s) for {days}")
        for key, err in eod.errors.items():
            console.print(f"  [yellow]![/] {key}: {err}")


@app.command()
def serve(
    host: str = typer.Option(None, help="Bind host (default from config: web_host)."),
    port: int = typer.Option(None, help="Bind port (default from config: web_port)."),
    live: bool = typer.Option(
        True, "--live/--no-live", help="Keep quotes live from Finnhub during market hours."
    ),
) -> None:
    """Launch the read-only web UI for browsing the archive.

    Defaults to 127.0.0.1:8137 (not :8000, which commonly collides with other dev
    servers/SSH tunnels). If the chosen port is busy, the next free one is used.
    """
    import uvicorn

    from archiver.web import create_app, find_free_port

    settings = get_settings()
    configure_logging(settings)

    bind_host = host or settings.web_host
    requested = port or settings.web_port
    bind_port = find_free_port(bind_host, requested)
    if bind_port != requested:
        console.print(f"[yellow]Port {requested} is busy — using {bind_port} instead.[/]")

    application = create_app(Database(settings.database_url), live_quotes=live)
    console.print(
        f"[green]Trump News Archive[/] → [bold]http://{bind_host}:{bind_port}[/]  (Ctrl+C to stop)"
    )
    uvicorn.run(application, host=bind_host, port=bind_port, log_level="warning")
