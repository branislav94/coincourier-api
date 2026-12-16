# Featured-image rescue

## Emergency stock phase

V2 hybrid/stock routing first searches for fresh stock at the configured
provider thresholds. If strict selection cannot supply usable featured media,
the publisher tries stock already collected by search. The existing V1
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

The emergency pool includes strict-safe unattempted deliveries and soft
score/reuse rejections, in this order:

| Tier | Eligible candidate |
|---|---|
| 0 | Fresh delivery meeting its threshold, observed but not attempted by strict selection |
| 1 | Fresh below-threshold candidate |
| 2 | Above-threshold candidate blocked by local identity/WordPress recent use |
| 3 | Below-threshold candidate also blocked by recent identity/WordPress use |
| 4 | Exact SHA/difference-hash local content-history candidate |

Strict selection records each `(provider, usable_url)` in
`strict_attempted_transports` immediately before starting its download. Tier 0
requires no strict attempt and no score/history rejection, and passes the same
independent hard checks as every other rescue candidate. It preserves
`emergency_rescue_tier=0` and
`emergency_original_rejection_reason=strict_unattempted`; it is never labeled
below threshold. Thus a fresh safe candidate left behind by the strict global
budget is tried before lower rescue tiers or final generation, within the
separate emergency attempt budget. Existing URL-wide failure exclusions prevent
a failed URL from returning through another provider, while a different valid
delivery of the same asset remains eligible.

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

The emergency attempt limit bounds stock downloads. When a download matches
recent content, rescue can defer it to try a fresh candidate. After the limit
is reached, rescue may finish validating the cached bytes of deliveries it
already charged and deferred. Each can be finished once, with affirmative
relevance, byte, crop, enabled vision and WordPress attribution checks still
in effect. No new search or stock download can run in this step. A zero limit
disables these attempts. Fresh candidates and existing reuse tiers retain
their priority while download attempts remain.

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
Compare `final_image_source` and failures with the prior run, inspect
published photos tagged `stock_relevance=thematic`, and check
`emergency_cached_finishes` for completions after the attempt cap. These
counts describe completed article routes. Paid provider retries have separate
accounting.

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
positive rescue limit. After strict and emergency stock fail, the publisher
checks up to 400 recent published rows with WordPress post and media IDs.

Only enabled Pexels and Pixabay sources qualify. Original featured-media
metadata must support the license, attribution and relevance to the new
article. Conflicting descriptions and known subject mismatches remain
disqualifying. Direct matches rank ahead of thematic illustrations. Each
class favors the least recently used photo.

The publisher verifies up to three attachments with read-only requests to
the exact configured WordPress origin. Eligible Vision checks log
`route=library`. On success the new post uses the existing media ID. The
publisher leaves the original attachment, credits and media publication key
intact. Look for `[IMG-LIBRARY]` and `stock_library_reused=True`.

Older rows record the provider download hash only. For these, the first
reuse checks the WordPress attachment, description, credit and actual JPEG
dimensions, then saves the crop hash. Newly prepared images and subsequent
reuses require the recorded crop hash to match when available.

## Final generated-image phase

`IMAGE_REQUIRE_FEATURED_IMAGE=true` defaults on. For V2 hybrid/stock routing, once
all enabled stock stages finish without featured media, the final chain
tries Grok and then the existing OpenAI image helper. Both existing image models
and preparation paths remain unchanged. This final requirement selects that
chain even when normal optional-generation settings would disable it; explicit
source/generated-only modes and V1 retain their existing routes.

The strict selector's `generation_allowed` and the meaning of
`IMAGE_GENERATION_ON_PROVIDER_ERROR=false` are unchanged: a provider failure still
blocks normal generation. The separate `final_generation_rescue_allowed` flag
can become true only after emergency completion, including an empty safe pool,
a configured zero attempt limit, or an explicitly disabled emergency phase.
Setting `IMAGE_REQUIRE_FEATURED_IMAGE=false` restores the normal generation gate
after the enabled stock stages. The publisher skips invalid stock metadata
and tries the remaining candidates before considering generation.

A V2 stock-route image can still be absent if safe stock fails and both generated
providers fail/unavailable, or WordPress media upload fails. This produces an
ERROR `image_terminal reason=final_image_failure`, with `final_image_failure=true`.
Final source and strict/emergency/final-generation counters accompany success
and failure. Publishing semantics remain unchanged; this change does not add a
post-publication veto or alter Yoast handling. V1 rollback retains its existing
fail-closed metadata behavior, including possible publication without media.

## Next DEV verification

Verify the DEV API uses these settings.

```dotenv
IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED=true
IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE=true
IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT=10
IMAGE_STOCK_LIBRARY_REUSE_ENABLED=true
IMAGE_REQUIRE_FEATURED_IMAGE=true
```

Retain `IMAGE_SEARCH_ENGINE=v2`, provider order
`pexels,pixabay,openverse,wikimedia`,
`IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED=true`, and
`IMAGE_GENERATION_ON_PROVIDER_ERROR=false`, with all current thresholds, models,
dimensions, license rules and reuse settings. Restart through the existing DEV
release process after the approved code/config update. Capture the correlated
strict provider summaries, `[IMG-RESCUE]`, `[IMG-LIBRARY]` and
`[IMG-V2] image_terminal` for each article. For reused media, compare the
new post's `featured_media` with the original media ID and verify unchanged
credits and publication key. Require `generation_attempts=none` whenever
stock succeeds. Grok is the last resort after all enabled stock stages fail.

Openverse identification and Bearer checks remain unverified from the same DEV
egress. Use the opt-in procedure in
[provider connectivity](GETNEWSAPI_IMAGE_PROVIDER_CONNECTIVITY.md); no runtime
header change or third Openverse fix commit is justified by offline fixtures.
