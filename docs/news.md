# News and sentiment

The paper collector requests Alpaca News for one symbol over an explicit UTC interval and follows every continuation token. Backfill records the time of acquisition. A historical download today becomes visible today in a replay of recorded observations. The SDK's authenticated NewsClient sends each page request with a limit of 50 and sort by update time. [Alpaca News API](https://docs.alpaca.markets/us/reference/news-3)

The ledger retains provider ID, original URL when supplied, publisher, normalized symbol tags, UTC publication and update times, first observation time, acquisition status, normalized headline hash and input text hash. It stores hashes in place of the article body. Classifier input uses whitespace-normalized headline, a newline, then whitespace-normalized summary. CPU FinBERT uses the first 512 WordPiece tokens including special tokens. The weights and tokenizer both use revision `0bc2ac10dda6929bcb1f77ccc43c7ec5c424f031`. Paper installations need the paper dependency extra and access to these files on first inference. The demo uses fixture labels. [FinBERT checkpoint](https://huggingface.co/ProsusAI/finbert/tree/0bc2ac10dda6929bcb1f77ccc43c7ec5c424f031)

At each decision, the query selects the latest observed version per Alpaca article ID. Publication, update, observation, and inference must all be at or before the decision. Corrections can remove a symbol's tag. A document must have the requested issuer tag. The earliest copy in the lookback window wins when normalized headlines match exactly or URL paths and identity-bearing query parameters match. Tracking parameters and fragments are discarded for duplicate detection. Rewritten stories with different headlines and URLs can survive this policy.

Usable news must be within both `news_lookback_hours` and `news_max_age_hours` of **publication**. A correction keeps the original publication time. The score is the unweighted mean of positive minus negative label probability. Each version stores all three probabilities, inference status, timestamp, and the model, tokenizer and extraction policy. Classifier errors produce unavailable evidence. A successful retry creates a later classification. Aggregation blocks on a failed latest acquisition, invalid responses, a missing or failed required inference, a stale newest item, or fewer than `min_news_count` fresh documents.

`ztrade coverage` returns each stock's unique usable count, newest classified publication time and age in hours, distinct publishers, latest-batch rejected and unrelated counts, provider failure count within the lookback, fresh inference failures, and mean classification uncertainty (one minus the largest label probability). A successful neutral classification contributes a valid score. These quantities describe inputs and model behavior. Evaluating trading returns requires a separate experiment.

To check the actual model installation independently of market data or the broker, run:

```sh
uv run --locked --extra paper python -c 'from ztrade.sentiment import FinBERTAnalyzer; print(FinBERTAnalyzer().analyze("The company reported a significant increase in quarterly profit."))'
```

The pinned CPU model classified this example with positive 0.9539, negative 0.0211 and neutral 0.0250 during implementation verification.
