"""Alpaca News, append-only document/inference observations, point-in-time evidence."""

import hashlib
import json
import os
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, field_validator, model_validator

from ztrade.contracts import Model, NewsEvidence, Status
from ztrade.sentiment.finbert import Classifier, Probabilities


def _utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("aware news timestamp required")
    return value.astimezone(UTC)


def _stamp(value: datetime) -> str:
    return _utc(value).isoformat(timespec="microseconds")


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class NewsDocument(Model):
    provider_id: str = Field(min_length=1)
    source: str = Field(min_length=1)
    url: str | None = None
    symbols: tuple[str, ...]
    published_at: datetime
    updated_at: datetime
    headline: str = Field(min_length=1)
    summary: str = ""

    @field_validator("published_at", "updated_at")
    @classmethod
    def aware_time(cls, v):
        return _utc(v)

    @field_validator("symbols", mode="before")
    @classmethod
    def normalize_symbols(cls, values):
        if isinstance(values, str):
            values = values.split(",")
        if not isinstance(values, (list, tuple)) or not all(isinstance(s, str) for s in values):
            raise ValueError("symbols must be ticker strings")
        return tuple(sorted({s.upper().strip() for s in values if s.strip()}))

    @field_validator("headline", "summary", "source", "provider_id", mode="before")
    @classmethod
    def whitespace(cls, value):
        if isinstance(value, str):
            return " ".join(value.split())
        return value

    @field_validator("url")
    @classmethod
    def valid_url(cls, url):
        if url is not None:
            parts = urlsplit(url)
            if parts.scheme.lower() not in {"https", "http"} or not parts.netloc:
                raise ValueError("article URL must identify an HTTP source")
        return url

    @model_validator(mode="after")
    def valid_version(self):
        if self.updated_at < self.published_at:
            raise ValueError("article update precedes publication")
        return self

    @property
    def text(self):
        return f"{self.headline}\n{self.summary}".strip()

    @property
    def version_id(self):
        return _hash(self.model_dump_json())


class DocumentSentiment(Model):
    version_id: str
    model_revision: str
    tokenizer_revision: str
    policy: str
    status: Status
    probabilities: Probabilities | None = None
    error_type: str | None = None

    @model_validator(mode="after")
    def check_result(self):
        if (self.status == Status.OBSERVED) != (self.probabilities is not None):
            raise ValueError("observed sentiment requires probabilities")
        return self


def migrate_news(conn: sqlite3.Connection):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS news_versions (
            version_id TEXT PRIMARY KEY, provider_id TEXT NOT NULL,
            source TEXT NOT NULL, url TEXT, symbols TEXT NOT NULL,
            published_at TEXT NOT NULL, updated_at TEXT NOT NULL, first_seen TEXT NOT NULL,
            text_hash TEXT NOT NULL, headline_hash TEXT NOT NULL, status TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS news_version_time ON news_versions(published_at, first_seen);
        CREATE TABLE IF NOT EXISTS news_classifications (
            version_id TEXT NOT NULL REFERENCES news_versions(version_id),
            model TEXT NOT NULL, tokenizer TEXT NOT NULL, policy TEXT NOT NULL,
            observed_at TEXT NOT NULL, status TEXT NOT NULL,
            positive REAL, negative REAL, neutral REAL, error_type TEXT,
            PRIMARY KEY(version_id, model, tokenizer, policy, observed_at)
        );
        CREATE TABLE IF NOT EXISTS news_acquisitions (
            id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, observed_at TEXT NOT NULL,
            status TEXT NOT NULL, rejected INTEGER NOT NULL, unrelated INTEGER NOT NULL,
            error_type TEXT
        );
        CREATE INDEX IF NOT EXISTS news_acquisition_time ON news_acquisitions(symbol,observed_at);
    """)


def _record_batch(conn, symbol, at, status, rejected=0, unrelated=0, error_type=None):
    with conn:
        conn.execute(
            "INSERT INTO news_acquisitions(symbol, observed_at, status, rejected, unrelated, "
            "error_type) VALUES (?,?,?,?,?,?)",
            (symbol, _stamp(at), status.value, rejected, unrelated, error_type),
        )


def _classifier_key(classifier):
    return classifier.model_revision, classifier.tokenizer_revision, classifier.policy


def _classify(conn, doc, classifier, observed_at):
    key = (doc.version_id, *_classifier_key(classifier))
    if conn.execute(
        "SELECT 1 FROM news_classifications WHERE version_id=? AND model=? AND tokenizer=? "
        "AND policy=? AND status='observed'",
        key,
    ).fetchone():
        return
    try:
        probabilities = Probabilities.model_validate(classifier.analyze(doc.text))
        status, error = Status.OBSERVED, None
    except Exception as exc:  # noqa: BLE001 - boundary errors become explicit status records
        # Keep errors visible without recording secrets, full text or exception payloads.
        probabilities, status, error = None, Status.UNAVAILABLE, type(exc).__name__
    result = DocumentSentiment(
        version_id=key[0],
        model_revision=key[1],
        tokenizer_revision=key[2],
        policy=key[3],
        status=status,
        probabilities=probabilities,
        error_type=error,
    )
    at = observed_at or datetime.now(UTC)
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO news_classifications VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                *key,
                _stamp(at),
                result.status.value,
                probabilities.positive if probabilities else None,
                probabilities.negative if probabilities else None,
                probabilities.neutral if probabilities else None,
                error,
            ),
        )


def _ingest(conn, symbol, documents, observed_at, classifier, rejected):
    symbol = symbol.strip().upper()
    seen_at = observed_at or datetime.now(UTC)
    related = []
    unrelated = 0
    with conn:
        for doc in documents:
            if doc.updated_at > seen_at:
                rejected += 1
                continue
            conn.execute(
                "INSERT OR IGNORE INTO news_versions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    doc.version_id,
                    doc.provider_id,
                    doc.source,
                    doc.url,
                    json.dumps(doc.symbols),
                    _stamp(doc.published_at),
                    _stamp(doc.updated_at),
                    _stamp(seen_at),
                    _hash(doc.text),
                    _hash(doc.headline.casefold()),
                    Status.OBSERVED.value,
                ),
            )
            if symbol in doc.symbols:
                related.append(doc)
            else:
                unrelated += 1
    # Commit source metadata before potentially expensive, fallible inference.
    for doc in related:
        _classify(conn, doc, classifier, observed_at)
    status = Status.INVALID if rejected else Status.OBSERVED
    _record_batch(
        conn,
        symbol,
        observed_at or datetime.now(UTC),
        status,
        rejected,
        unrelated,
    )
    return status


def ingest_news(
    conn,
    symbol: str,
    documents: Iterable[NewsDocument],
    observed_at: datetime,
    classifier: Classifier,
) -> Status:
    """Record fixture documents at a controlled observation and inference time."""
    return _ingest(conn, symbol, documents, _utc(observed_at), classifier, rejected=0)


def acquire_news(
    conn,
    symbol: str,
    start: datetime,
    end: datetime,
    classifier: Classifier,
    *,
    client=None,
    observed_at: datetime | None = None,
) -> Status:
    """Read every page of a bounded inclusive Alpaca interval. Record failures by type."""
    symbol = symbol.strip().upper()
    start, end = _utc(start), _utc(end)
    if start > end or end - start > timedelta(days=366):
        raise ValueError("news interval must be ordered and at most 366 days")
    docs = []
    rejected = 0
    try:
        from alpaca.data.requests import NewsRequest

        from ztrade.alpaca_clients import EquityNewsClient

        if client is None:
            client = EquityNewsClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"])
        token = None
        tokens = set()
        while True:
            req = NewsRequest(
                symbols=symbol,
                start=start,
                end=end,
                limit=50,
                sort="asc",
                include_content=False,
                page_token=token,
            )
            # NewsClient.get gives access to the provider's per-page continuation token.
            response = client.get("/news", data=req.to_request_fields())
            if not isinstance(response["news"], list):
                raise TypeError("invalid news page")
            for raw in response["news"]:
                try:
                    docs.append(
                        NewsDocument(
                            provider_id=str(int(raw["id"])),
                            source=raw["source"],
                            url=raw.get("url"),
                            symbols=raw["symbols"],
                            published_at=raw["created_at"],
                            updated_at=raw["updated_at"],
                            headline=raw["headline"],
                            summary=raw.get("summary") or "",
                        )
                    )
                except (ValueError, KeyError, TypeError):
                    rejected += 1
            token = response.get("next_page_token")
            if not token:
                break
            if token in tokens:
                raise ValueError("repeated news continuation token")
            tokens.add(token)
    except Exception as exc:  # noqa: BLE001 - boundary errors become explicit status records
        _record_batch(
            conn,
            symbol,
            observed_at or datetime.now(UTC),
            Status.UNAVAILABLE,
            rejected,
            error_type=type(exc).__name__,
        )
        return Status.UNAVAILABLE
    return _ingest(conn, symbol, docs, observed_at, classifier, rejected)


def _canonical_url(url: str | None):
    if not url:
        return None
    parts = urlsplit(url)
    # Preserve identity-bearing query keys while ignoring common tracking parameters.
    params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k not in {"gclid", "fbclid"}
    ]
    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path.rstrip("/"),
            urlencode(sorted(params)),
            "",
        )
    )


def news_evidence(
    conn,
    symbol: str,
    as_of: datetime,
    *,
    classifier: Classifier,
    lookback_hours: float = 72,
    max_age_hours: float = 24,
    min_documents: int = 1,
) -> NewsEvidence:
    """Select latest known document and inference per provider ID before measuring relevance."""
    if min_documents < 1 or min(lookback_hours, max_age_hours) <= 0:
        raise ValueError("news count, lookback and age must be positive")
    as_of = _utc(as_of)
    start, end = _stamp(as_of - timedelta(hours=lookback_hours)), _stamp(as_of)
    symbol = symbol.strip().upper()
    cur = conn.cursor()
    cur.row_factory = sqlite3.Row
    batches = cur.execute(
        "SELECT * FROM news_acquisitions WHERE symbol=? AND observed_at BETWEEN ? AND ? "
        "ORDER BY observed_at DESC,id DESC",
        (symbol, start, end),
    ).fetchall()
    rejected = batches[0]["rejected"] if batches else 0
    unrelated = batches[0]["unrelated"] if batches else 0
    acquisition_failures = sum(batch["status"] == Status.UNAVAILABLE.value for batch in batches)

    # Apply symbol membership AFTER ranking. A correction can remove the issuer from a story.
    rows = cur.execute(
        """
        WITH versions AS (
            SELECT v.*, ROW_NUMBER() OVER (PARTITION BY provider_id
                ORDER BY updated_at DESC,first_seen DESC,rowid DESC) AS rn
            FROM news_versions v WHERE first_seen<=? AND updated_at<=? AND published_at<=?
        ), inferences AS (
            SELECT c.*, ROW_NUMBER() OVER (PARTITION BY version_id
                ORDER BY observed_at DESC) AS rn FROM news_classifications c
            WHERE model=? AND tokenizer=? AND policy=? AND observed_at<=?
        )
        SELECT v.*, c.status AS inference_status, c.positive,c.neutral,c.negative
        FROM versions v LEFT JOIN inferences c ON c.version_id=v.version_id AND c.rn=1
        WHERE v.rn=1 AND v.published_at>=?
          AND EXISTS (SELECT 1 FROM json_each(v.symbols) WHERE value=?)
        ORDER BY v.published_at,v.provider_id
    """,
        (end, end, end, *_classifier_key(classifier), end, start, symbol),
    ).fetchall()

    urls, headlines, sources = set(), set(), set()
    ids, scores, uncertainties = [], [], []
    failed = 0
    newest = None
    for row in rows:
        url, headline = _canonical_url(row["url"]), row["headline_hash"]
        duplicate = headline in headlines or (url and url in urls)
        headlines.add(headline)
        if url:
            urls.add(url)
        if duplicate:
            continue
        published = datetime.fromisoformat(row["published_at"])
        if row["inference_status"] != Status.OBSERVED.value:
            failed += as_of - published <= timedelta(hours=max_age_hours)
            continue
        newest = published if newest is None else max(newest, published)
        if as_of - published > timedelta(hours=max_age_hours):
            continue
        ids.append(row["version_id"])
        sources.add(row["source"])
        scores.append(row["positive"] - row["negative"])
        uncertainties.append(1 - max(row["positive"], row["negative"], row["neutral"]))

    if not batches or batches[0]["status"] == Status.UNAVAILABLE.value:
        status = Status.UNAVAILABLE
    elif batches[0]["status"] == Status.INVALID.value:
        status = Status.INVALID
    elif failed:
        status = Status.UNAVAILABLE
    elif newest is not None and as_of - newest > timedelta(hours=max_age_hours):
        status = Status.STALE
    elif len(ids) < min_documents:
        status = Status.INSUFFICIENT
    else:
        status = Status.OBSERVED
    return NewsEvidence(
        model_revision=classifier.model_revision,
        tokenizer_revision=classifier.tokenizer_revision,
        extraction_policy=classifier.policy,
        status=status,
        score=sum(scores) / len(scores) if status == Status.OBSERVED else None,
        unique_count=len(ids),
        newest_at=newest,
        newest_age_hours=(as_of - newest).total_seconds() / 3600 if newest else None,
        sources=tuple(sorted(sources)),
        document_ids=tuple(ids),
        rejected=rejected,
        unrelated=unrelated,
        acquisition_failures=acquisition_failures,
        inference_failures=failed,
        mean_uncertainty=sum(uncertainties) / len(uncertainties) if uncertainties else None,
    )
