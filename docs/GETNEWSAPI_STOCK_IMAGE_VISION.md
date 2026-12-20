# DEV stock-image Vision review

CoinCourier evaluates the headline and lead locally. For an eligible V2 stock candidate the Google request contains one metadata-free JPEG of the prepared crop, with a long edge of at most 768 px, and one Label Detection feature. Provider eligibility, license checks and required credits apply to both routes. [Featured image rescue](GETNEWSAPI_FEATURED_IMAGE_RESCUE.md) · [Google Label Detection](https://docs.cloud.google.com/vision/docs/labels)

| `STOCK_IMAGE_VISION_SCOPE` | Crops eligible for review |
| --- | --- |
| `rescue` (default) | The original two checks on emergency stock. A hardware-wallet or recovery-seed story can conflict with a dandelion photo. A financial-record or record ETF-flow story can conflict with a vinyl record. |
| `stock` | Eligible strict, emergency and reused library stock crops for crypto stories and the original pilot topics. |

With stock scope, a single explicit asset label at or above `0.90` can flag a different single-asset story. For example, a Bitcoin label on an XRP story produces `asset_mismatch`. Generic coin or finance labels cannot cancel that conflict. A second named asset at or above `0.70` makes the evidence ambiguous. Related ETH staking tokens count as one family for this check. Provider checks still apply independently.

The stock rule looks for contradictions. An abstention leaves the candidate eligible. Inspect `evidence` on `[IMG-VISION]` to distinguish matching or mixed assets, ambiguous stories, missing labels, counterevidence, weak confidence and unsupported label combinations. Use `status` and `reason` for skipped checks or provider errors. Shadow mode only records what enforcement would reject.

For a crypto story, specific bird, fox, produce-market, botanical or vinyl-record labels at `0.90` or above can flag a conflict. Plausible on-topic evidence such as a coin, chart or device label at `0.70` or above can veto it. The original two checks use the same thresholds with topic-specific labels. Ambiguous editorial subjects or inconclusive labels yield no rejection.

## Deploy in shadow mode

1. Choose a billing-enabled Google Cloud project and enable the Cloud Vision API. Create a server-side API key with an API restriction for Cloud Vision (`vision.googleapis.com`). Add the server's outbound IP to the key's application restrictions when its IP is stable. Store the key as the Dokploy secret `GOOGLE_CLOUD_VISION_API_KEY`. [Cloud Vision setup](https://docs.cloud.google.com/vision/docs/setup) · [API key restrictions](https://docs.cloud.google.com/docs/authentication/api-keys-best-practices)
2. Set the following in the existing DEV resource. Retain its V2 stock configuration and existing `/data` mount. [Dokploy DEV handoff](GETNEWSAPI_DOKPLOY_DEV_HANDOFF.md)

   ```dotenv
   STOCK_IMAGE_VISION_MODE=shadow
   STOCK_IMAGE_VISION_SCOPE=stock
   STOCK_IMAGE_VISION_MONTHLY_UNIT_LIMIT=100
   ```

   The 100-unit monthly ceiling applies only to this DEV trial. After that limit, uncached crops skip submission. Count skips separately from abstentions and completed reviews. Neither a skip nor an abstention establishes visual approval. The V2 terminal field `generation_attempts` lists image helpers attempted in order, or `none` when the pipeline skipped generation.

3. After the approved DEV rollout, record the deployed SHA, image digest, container ID and healthy UTC start time. The merge audit uses scheduled runs only. Keep `/data/stock_image_vision.sqlite3` on the persistent volume across restarts and stock-cache cleanups. The separate manual probe below shares the publisher's accounting store and is outside the merge audit.

In shadow mode a flagged crop stays eligible. Keep DEV in shadow until a reviewer has evaluated the images and approved enforcement. To return to the original two rescue checks, set `STOCK_IMAGE_VISION_SCOPE=rescue` and restart. To disable Vision, set `STOCK_IMAGE_VISION_MODE=off` and restart.

## Probe the three published JPEGs

In the DEV service's terminal, download the JPEGs to `/tmp` and run the probes from `/app`.

```bash
cd /app
python -B - <<'PY'
from pathlib import Path
from urllib.request import urlopen

base = 'https://dev.coincourier.io/wp-content/uploads/2026/11/'
for post_id, filename in (
    (6423, 'pixabay-search-image-80.jpg'),
    (6435, 'pixabay-search-image-81.jpg'),
    (6420, 'pexels-search-image-120.jpg'),
):
    with urlopen(base + filename, timeout=20) as image:
        Path(f'/tmp/cc-{post_id}.jpg').write_bytes(image.read())
PY

python -B vision_label_probe.py --image /tmp/cc-6423.jpg --title 'Coinkite Details Coldcard Seed Flaw Missed in Reviews' --live
python -B vision_label_probe.py --image /tmp/cc-6435.jpg --title 'Coinkite Details Coldcard Seed Generation Flaw in November 2026 Postmortem' --live
python -B vision_label_probe.py --image /tmp/cc-6420.jpg --title 'Coinkite Details Coldcard Firmware RNG Configuration Error' --live
```

Omit `--live` to verify local image preparation without a Google request or accounting-store access. The probe runs outside the publishing pipeline and writes one JSON record with the verdict, reason and up to ten normalized labels and scores. `status=submitted` uses one reserved unit, including on a timeout. `status=cache_hit` reuses evidence and reserves zero units. Repeat a successful probe with the same JPEG to verify a cache hit. The cache key uses the exact preview, so the published JPEG and the original stock download can produce different keys. An `in_flight` result means another worker already reserved the same preview. Use the `reason` field when an enabled probe returns without usable labels.

| DEV post | Stock asset | Human judgment |
| --- | --- | --- |
| 6423 | Pixabay 1346727 | Dandelion seed image mismatches the Coldcard seed-flaw story. |
| 6435 | Pixabay 1514032 | Dandelion image mismatches the Coldcard postmortem. |
| 6420 | Pexels 3631991 | Bitcoin-themed USB device is an acceptable illustration. The exact hardware model is unverified. |

Record the actual Google labels and verdict beside each human judgment. If Vision misses either dandelion or flags the USB control, report the result before changing the matching rule. Automated tests use generated images and mocked labels.

## Review 50 consecutive DEV articles

The three JPEGs exercise the original pilot. To evaluate the broader scope, collect 50 consecutive distinct DEV articles reaching V2 stock selection after deployment. Use `article` in `[IMG-V2] image` to define the cohort, including zero-result searches. Join `[IMG-VISION]` decisions, `[IMG-RESCUE]` outcomes, `[IMG-V2] image_terminal` and the final WordPress `featured_media`.

Report each of the following separately.

- Articles with an eligible strict or rescue crop. Count distinct articles overall, then report checks by `route=strict` and `route=rescue`. An article may appear on both routes.
- Actual Google submissions and cache hits. Count candidate decisions by `status`, and record reserved units and unavailable checks separately from label evidence.
- Would-rejects, confirmed misses and false rejections. Review the actual image with its headline and lead, including accepted images, and identify acceptable thematic substitutions. Count clear mismatches the labels missed and acceptable photos flagged in shadow. Record checks with unavailable evidence separately.
- Vision latency, recording `latency_ms` separately for submissions and cache hits. Include median and 95th percentile with their sample sizes.
- Missing featured images and generation use. Record Grok and OpenAI generation separately, including attempts when available and the final image source. If enforcement is later enabled, track additional generation and its cost separately from Vision.

Record the human decision with the reviewed deployment and cohort.

## Usage and cost

Each outbound submission reserves one CoinCourier unit atomically before its request. Publisher attempts share a two-submission limit per article, including retries. The probe shares the monthly ceiling and evidence cache. The monthly ceiling accepts `0` to `2000` and uses midnight Pacific time on the first of the month. The ceiling applies to CoinCourier submissions, while Google prices usage across the billing account by SKU. At standard USD rates, 2,000 Label Detection units cost about $1.50 with the full 1,000 free units available, or about $3.00 if the billing account has already consumed that free tier. A Cloud Billing alert monitors spending and the CoinCourier ceiling limits submissions. [Cloud Vision pricing](https://cloud.google.com/vision/pricing) · [Cloud Billing pricing tiers](https://docs.cloud.google.com/billing/docs/how-to/pricing-table) · [Pacific time reset](https://docs.cloud.google.com/billing/docs/how-to/export-data-bigquery-tables/pricing-data)
