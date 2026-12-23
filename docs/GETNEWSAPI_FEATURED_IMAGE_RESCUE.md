# Featured-image rescue

## Emergency stock phase

V2 hybrid/stock routing first searches for fresh stock at the configured
provider thresholds. On a strict miss, the publisher checks eligible WordPress
attachments when reuse is enabled. If none passes, emergency rescue tries
fresh stock already collected by search. The existing V1
subject mode also checks for a conflicting foreground asset. Explicit
source-only and generated-only routes retain their existing behavior.

```dotenv
IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED=true
IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE=true
IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT=10
```

With these settings, a crypto story can use either a direct depiction or a
recognizable crypto illustration. The headline and opening text establish the
story topic. The provider's description establishes what the image depicts.
For example, an XRP price story can use a neutral cryptocurrency illustration.
A Bitcoin coin or chart would identify a different asset. The foreground
description and public alt text can each rule out a photo even if a later tag
names XRP. Explicit comparisons can use either subject. ETH imagery can
illustrate a liquid staking token, but the chart must identify the correct
instrument. Credits, search queries and photographer URLs supply no evidence.

Taproot transactions, addresses and wallets identify Bitcoin. A report about
Ledger and Taproot users can therefore reuse a Bitcoin coin photo. A ledger
alone or a botanical taproot supplies no crypto evidence.

Charts and trading screens require market coverage in the headline, or in
the lead when the headline is absent. A plain secondary chart behind a
foreground coin can qualify. The base instrument in a pair such as
`BTCUSDT` must match, even when the quote currency is the subject of the
article. A Bitcoin ATM needs ATM or adoption context. For AI research at
ETH Zurich, the institution's name supplies no Ethereum evidence. University
or research illustrations qualify. Wallet incidents can use security imagery
that depicts a wallet. The generated prompt uses fixed event descriptions
before article tags. These checks rely on provider descriptions. Review
the actual crops for unmentioned tickers, logos and other contradictions.

A single-asset story rejects competing coins, unnamed coin collections and
assorted tokens, even when a tag names the target. A competing coin listed
after the main subject also disqualifies an ambiguous photo. A stack of identified ETH
coins can illustrate an Ethereum wallet transfer. A trading app cannot.
Trading displays need a market story and a matching instrument for a named
asset. Stock screens described as displaying market quotes may show stale
prices and are excluded. Check both the provider description and public alt.
A competing asset in the Pexels or Pixabay photo slug also rules out the
photo. A matching slug alone provides no evidence of relevance.
A story about tokenized stocks needs the named project or an illustration
of the instrument. A generic blockchain globe is insufficient. The final
search for these stories uses `tokenized stocks`.

The relevance flag defaults to false. When enabled, every strict V2 selection
and emergency rescue needs a direct or thematic match, including for stories
without a recognized crypto topic. Published stock is always rechecked.
The separate subject checker can remain in shadow. Direct matches take
priority over general illustrations within strict selection. The original
provider ordering applies within each class.

If initial results lack usable evidence, each healthy provider can receive
one final query. Broad crypto stories use `cryptocurrency coins`. Wallet
software, technical updates and corporate events use targeted searches for a
hardware wallet, blockchain diagram or company logo. These stories require
evidence specific to the event, named subject or reported asset. Generic
handshakes and office scenes alone are insufficient. V2 skips the extra
round when it lacks a suitable query or already sent it. Look for
`[IMG-V2] thematic_stock_query` to identify the round.
A result still needs a usable description of its depicted subject. A
contradictory description disqualifies all known deliveries of that asset.
An empty description disqualifies only that delivery, leaving an accurately
described alias eligible.

The emergency phase works from full candidates collected during search.
Every candidate independently passes all legal,
attribution, public/provider-specific URL, metadata, MIME, size, dimensions and
orientation checks, even if strict relevance scoring rejected it before those
checks. Required attribution remains complete and bounded, including applicable
CC BY modification notices. Unsupported or uncertain licenses are not relaxed.

Emergency rescue accepts only fresh stock. It can relax the score threshold
for a relevant candidate. It cannot override a recent use, a conflicting
subject, a failed credit check or the configured download limit.

| Tier | Eligible candidate |
|---|---|
| 0 | Fresh delivery meeting its threshold, observed but never attempted by strict selection |
| 1 | Fresh below-threshold candidate |

Strict selection records each provider and URL before starting a download.
A fresh candidate left over after the strict download limit receives
`emergency_rescue_tier=0` and the reason `strict_unattempted`.
If the initial results contain only known identities, healthy providers
can use the remaining thematic query to find fresh alternatives.

Within each tier, eligible direct matches come before thematic illustrations
when the relevance flag is enabled for a crypto story. For candidates in the
same class, raw final score sorts descending, followed by configured
provider precedence and the existing deterministic candidate tie-break fields.
The original score, threshold, source, license, attribution and rejection reasons
are retained. Emergency selection is marked separately; it is not ordinary
threshold acceptance and does not change the configured thresholds/reuse window.

Hard rejections never enter rescue: malformed/invalid required fields, untrusted
URLs or Commons identities, unsupported formats, oversize/undersize/portrait
images, unsafe/incomplete/oversize attribution and license failures. Download,
conversion or attribution-persistence failures permanently exclude that exact
delivery from rescue. Another valid delivery of the same identity can remain
eligible. Known failed URLs are not retried through another provider in rescue.

The emergency attempt limit bounds stock downloads. A zero limit disables
rescue. Local history and recent WordPress credits exclude used identities
and aliases. A matching SHA-256 or a 64-bit difference hash within five bits
excludes the asset group even under a different provider ID. The publisher
also compares the final JPEG with recorded publication hashes before upload.
No cached duplicate can return after the attempt limit.

The publisher validates upload and required attribution inside candidate
selection. An attribution update failure can therefore advance to another stock
candidate, without selecting uncredited media or immediately generating an image.
Successful rescue uses the ordinary WordPress media and post-success usage
recording paths, with emergency provenance preserved in metadata.

The image terminal record includes strict selection, rescue availability,
download attempts, selected provider/original rejection, final source and final
failure. Strict provider summaries remain separate from rescue counters. No
response bodies, article bodies, credentials or image bytes are logged.

For a DEV rollout, count one `[IMG-V2] image_terminal` per article.
Compare `final_image_source` and failures with the prior run. Inspect
published photos tagged `stock_relevance=thematic`. The compatibility field
`emergency_cached_finishes` should stay at zero. Use `generation_attempts`
and `generation_succeeded` to distinguish explicit provider attempts from
a successful image response.

For pixel checks on strict and rescue crops, follow the
[DEV Vision review](GETNEWSAPI_STOCK_IMAGE_VISION.md).

Local fixture verification reproduces Pexels below-threshold safe candidates,
Pixabay image HTTP 429 failures, Openverse edge denial and no usable Wikimedia
result. The safe Pexels rescue supplies featured media and prevents generation.
This is offline evidence, not a new DEV publication or deployment.
Additional fixtures cover a strict budget of zero and a consumed strict budget:
observed fresh stock meeting its threshold is rescued as Tier 0, uploaded and recorded
through the normal publication path, with no generated-image calls.

## Reuse published WordPress stock

DEV opts in with `IMAGE_STOCK_LIBRARY_REUSE_ENABLED=true` (default `false`).
This step requires V2 hybrid/stock routing, enabled emergency rescue and a
positive rescue limit. Before strict search, the publisher reads the entire
configured reuse window plus up to 400 older published media references.
Only the configured WordPress origin qualifies. Missing dates count as recent.
If the history read fails, selection stops with `stock_library_unavailable`
before uploading stock or attempting paid generation.

Recent IDs, aliases, and matching files remain excluded from the library.
The most recent use of a shared attachment resets the cooldown, including
when the latest row has lost its credit metadata. A provider rediscovering
a known older photo cannot create a second attachment. Before using a saved
shared ID, a pending post rechecks current relevance, published history,
local usage and recent WordPress attachments. A failed eligibility check
logs `retry_ineligible` and triggers a new selection.

Only enabled Pexels and Pixabay sources qualify. Original featured-media
metadata must support the license, attribution and relevance to the new
article. Conflicting descriptions and known subject mismatches remain
disqualifying. Direct matches rank ahead of thematic illustrations. Each
class favors the least recently used photo.

The publisher verifies up to three attachments with read-only requests to
the exact configured WordPress origin. Eligible Vision checks log
`route=library`. On success the new post uses the existing media ID. The
publisher leaves the original attachment, credits and media publication key
intact. Check the `[IMG-LIBRARY]` selection’s `source_post_id` (when known),
`media_id` and `cooldown_days`. Count reuse only when the original and new
posts share the same media ID and credit and `stock_library_reused=True`.

Older rows record the provider download hash only. For these, the first
reuse checks the WordPress attachment, description, credit and actual JPEG
dimensions, then saves the crop hash. Newly prepared images and subsequent
reuses require the recorded crop hash to match when available.

## Final generated-image phase

V2 automatic hybrid and stock modes require all three results before paid
generation, including when the image is optional.

1. `stock_search_exhausted=True` confirms that providers completed search
   and the strict download budget left no untried candidates.
2. `stock_library_status=exhausted` confirms that the bounded WordPress
   history check found no usable attachment. Unverified attachments, an
   incomplete check, a disabled library or a database failure block generation.
3. `emergency_exhausted=True` confirms rescue was enabled with a positive
   limit and exhausted the eligible pool. Completion alone is insufficient.

The publisher can still select safe stock after a provider error. It cannot
authorize paid generation on that error, even if a legacy override is set.
Check `generation_blocked_reason` when no eligible image was found. Provider
outages may reduce publishing throughput. Resolve the failed dependency
before interpreting the results as an image-quality improvement.

With `IMAGE_REQUIRE_FEATURED_IMAGE=true` (default), a nonempty `BFL_API_KEY`
puts FLUX 3 Image Klein first in the V2 stock and hybrid generation chain.
Keep the key in the service environment. Leave `PRIMARY_IMAGE_PROVIDER=grok`
and `IMAGE_FALLBACK_PROVIDER=openai` unchanged. Missing credentials or
`BFL_IMAGE_ENABLED=false` restore the previous Grok then OpenAI chain.

Each selection submits one 1536×1024 JPEG request at most to FLUX. The client
polls the assigned job with a 90-second budget. A transient read failure
allows one more GET for the same job or download. The client never replays
the POST. An ordinary failure can still lead to a Grok or OpenAI request.
Explicit moderation stops the chain with `generation_blocked_reason=flux_moderated`.
A WordPress upload failure after generation also stops the chain. A later
publication retry can start a new selection and incur a separate charge.

Use `reported_credits` from the FLUX ready event for cost tracking when
available, even if the subsequent download fails. Treat missing cost as
unknown and reconcile actual charges with the provider. `generation_attempts` counts
image helper calls. `generation_succeeded` identifies the provider returning
image bytes. Neither proves a billable request or successful WordPress
publication. Use `final_image_source`, `final_image_failure` and the published
post and media IDs to establish the outcome. Text-generation warnings are
separate. Explicit source-only, generation-only and V1 routing are unchanged.

A required V2 failure stops a new post before WordPress creation. Durable
publication allows one retry on a later claim only after a verified fresh
attempt stopped at image preparation. The retry preserves identity,
reconciliation, duplicate and capacity checks. A second failure goes to
manual review. Existing capacity reservations follow the normal policy.
Legacy publication records a failed item and continues the batch without a
persistent retry counter. Optional images may still be absent.

## Next DEV verification

Verify the DEV API uses these settings.

```dotenv
IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED=true
IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE=true
IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT=10
IMAGE_STOCK_LIBRARY_REUSE_ENABLED=true
IMAGE_REQUIRE_FEATURED_IMAGE=true
```

Retain `IMAGE_SEARCH_ENGINE=v2`, `IMAGE_SEARCH_PROVIDERS=pexels,pixabay`,
`IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED=true`, and
`IMAGE_GENERATION_ON_PROVIDER_ERROR=false`, with all current thresholds, models,
dimensions, license rules and reuse settings. Restart through the existing DEV
release process after the approved code/config update. Capture the correlated
strict provider summaries, `[IMG-LIBRARY]`, `[IMG-RESCUE]` and
`[IMG-V2] image_terminal` for each article. For reused media, compare the
new post's `featured_media` with the original media ID and verify unchanged
credits and publication key. Require `generation_attempts=none` whenever
stock succeeds.

Start a fresh audit for the deployed revision. Record the DEV commit, built
image digest, active container, healthy startup time and branch comparison.
Retire the old PR #24 evidence for this decision. Follow every scheduled
pipeline starting after healthy startup at minutes 05 and 35. Capture the
first four consecutive slots in UTC and Europe/Budapest, then extend until
four completed runs have published a meaningful sample of distinct posts.
Keep empty and failed slots in the timeline. Save the evidence before the
ten-entry history rotates. Exclude manual runs and every other container.

For each slot verify the execution target, final pipeline counts, publication
IDs, retries, Fetch, Embedding Ingest and Embedding Worker health. Review each
DEV listing and post against the headline, lead, displayed image, alt and
credit. Count direct, thematic, weak and misleading results separately.
Check strict, library, rescue and generation paths against the terminal logs.
Keep Vision in stock shadow mode with a 100-unit limit on DEV only. Record
decisions, evidence, status, errors, units, abstentions and budget skips.
Only a completed check can provide visual evidence.

Withhold a merge recommendation on any missing evidence, changed revision,
failed job, blank required grade, missing media or credit, contradictory
alt, weak or misleading subject, or premature generation. Do not infer live
fallback coverage from zero attempts. The prior read-only Ledger replay
(media 6659 on post 6660) does not establish live library selection. Recheck
both branch tips and the deployment before the decision. DevOps must verify
production V2, required relevance, positive rescue budget, required media
and library settings independently. Do not carry DEV Vision settings over.

Openverse identification and Bearer checks remain unverified from the same DEV
egress. Use the opt-in procedure in
[provider connectivity](GETNEWSAPI_IMAGE_PROVIDER_CONNECTIVITY.md); no runtime
header change or third Openverse fix commit is justified by offline fixtures.
