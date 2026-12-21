# Image-provider live compatibility

## Authenticated search and provider evidence (after PR #26)

The December 21 Openverse OAuth diagnostic returned HTTP 403 with an HTML
body and `cf-mitigated: challenge`. The header identifies a
[Cloudflare challenge](https://developers.cloudflare.com/cloudflare-challenges/challenge-types/challenge-pages/detect-response/).
No bearer token was returned and the image endpoint was never called.
Credential validity remains unknown. Send the UTC timestamp and Ray ID
privately to Openverse support for review. Never send secrets or raw responses.

The application follows the [Openverse token contract](https://api.openverse.org/v1/).
It submits a form with the client credentials, then uses the token for search.
Articles on one worker share an in-memory grant only for identical credentials,
token endpoint, search endpoint and proxy. The worker renews before expiry.
An HTTP 401 on a reused grant permits one renewal. A challenge ends the attempt
immediately, including on a normally retryable status. Neither a challenge
nor cooldown proves that a search ran or that stock was exhausted.

After the provider resolves access, this optional DEV diagnostic checks
the complete OAuth and search sequence without downloading an image.

```sh
python -B openverse_probe.py --path direct --mode authenticated --identify --query ethereum
```

It makes one token request and, only on success, one uncached search with
that token. There are no automatic retries. Check `phase`, `token_received`,
`http_status`, `cf_challenge` and the result counts. A token alone verifies
only the first phase. The three independent checks in `--mode all` are unchanged.

Wikimedia now uses normalized full-text searches in the File namespace,
omitting unused snippets. Temporary CirrusSearch errors and timeout warnings
share the HTTP retry limit. Unknown or mixed errors remain failures.
The original `payload_rejected=api_error` record lacked a specific upstream
code. Verify the new bounded categories before attributing that failure
to any particular cause.

For either provider, require a fresh `search_complete=true` record for that
provider before claiming a successful search. Wikimedia marks a validated
response after an API retry with `search_recovered=True`. Cached pages do
not produce either marker. A complete response can still have zero usable
images after validation.

## Provider recovery and verification (2026-12-21)

The December 20 DEV audit recorded HTML 403 from Openverse and repeated
Wikimedia `invalid_response` failures. Those logs did not contain the rejected
Wikimedia payload shape. The following changes have offline fixture coverage.
Live recovery still requires evidence from the DEV network.

- Openverse OAuth and image search use the product identification described
  below. Searches respect the configured result limit and a ceiling of 20
  anonymous or 50 authenticated results. An HTML 403 starts a 120-second
  cooldown on the runtime worker. During cooldown, `edge_cooldown=true`
  indicates that the worker skipped a request. It records a provider failure
  and keeps generation blocked. The next search after expiry can try again.
  A persistent 403 requires infrastructure review.
- Wikimedia requests [search totals](https://www.mediawiki.org/wiki/API:Search)
  and [structured errors](https://www.mediawiki.org/wiki/API:Errors_and_warnings).
  A complete empty generator or confirmed zero hits permits the next query.
  A deleted file is individually excluded. Unexpected warnings, positive hit
  counts without pages, malformed records and incomplete empty batches keep
  generation blocked. Check `payload_rejected` for a sanitized category and
  the terminal provider status to distinguish a recovered retry from failure.
- The shared stock client honors numeric and HTTP-date Retry-After values.
  A delay over 30 seconds stops that attempt as unavailable so the client
  cannot retry early or wait indefinitely. No error response is cached.

For the next authorized DEV audit, verify the actual search responses from
both providers. A publication from Pixabay or Pexels cannot establish either
provider's recovery. Keep licenses, relevance and paid generation safeguards
enabled.

## Openverse blocked-egress handling (2026-10-28)

The operator's DEV evidence at `77f4df90fd78ab1d4fd1371e94e3d234563e448f`
shows HTTP 403 HTML responses from both the official OAuth endpoint and an
anonymous image search, with Cloudflare server/ray headers. This is an edge
access denial before normal API handling, not proof of invalid credentials.
Six DEV publications succeeded with Pexels and `publish_failed=0`; that evidence
does not establish Openverse availability. Openverse documents both anonymous
access and OAuth client credentials in its [official API documentation](https://api.openverse.org/v1/).

There is no demonstrated code-only way to remove this egress block. The
infrastructure owner must arrange either:

- Openverse/WordPress approval or allowlisting for the fixed public DEV and
  production outbound IPs, including the OAuth and image-search endpoints; or
- a trusted outbound proxy, NAT or relay under CoinCourier's control, with
  reachable egress and permission to use the Openverse API from that egress.

Do not use challenge bypasses, browser cookies, public proxies, fake browser
identities, rate-limit circumvention or automatic proxy rotation. No approved
alternate route was provisioned or tested by this code change.

### Configuration

Defaults continue to use the official endpoints directly:

```dotenv
OPENVERSE_API_BASE_URL=https://api.openverse.org/v1/
OPENVERSE_TOKEN_URL=https://api.openverse.org/v1/auth_tokens/token/
OPENVERSE_HTTPS_PROXY=
OPENVERSE_ACCESS_TOKEN=
```

The base URL is the API prefix; the provider appends `images/`. Set the token
URL separately when an approved relay exposes a different endpoint. API/token
URLs require HTTPS. Endpoints and proxy URLs reject embedded credentials, query
strings and fragments. An approved proxy may use HTTP CONNECT or HTTPS, but must
not require credentials embedded in its URL; use an approved network-authenticated
route instead. For example, `OPENVERSE_HTTPS_PROXY=http://approved-egress.example:8080`
illustrates the format only; the operator must supply their approved host.

The explicit proxy applies only to Openverse OAuth/search calls, not other
providers, downloaded source images, WordPress or unrelated HTTP. Direct
Openverse calls explicitly ignore ambient `HTTP_PROXY`, `HTTPS_PROXY` and
`ALL_PROXY`; migrate an intentionally approved ambient route to this explicit
setting. Shared sessions and other providers' proxy/cache behavior are preserved.
Requests use ordinary verified HTTPS and do not follow API redirects.

Normal OAuth continues to use `OPENVERSE_CLIENT_ID` and `OPENVERSE_CLIENT_SECRET`.
With neither configured, anonymous search remains supported. Partial credentials,
OAuth rejection or malformed token responses remain provider failures; configured
OAuth no longer silently falls back to anonymous search. HTML 403 responses are
reported as `edge_access_denied`, with only status, allowlisted content type and
Cloudflare/ray-presence booleans. JSON OAuth 401 remains `authentication_failed`.
No response body, cookie, client identifier, secret, token or proxy credentials
are logged by these diagnostics.

`OPENVERSE_ACCESS_TOKEN` is an optional controlled diagnostic override. When
present, application searches use it as Bearer authentication and skip OAuth.
It is not written to the response cache or logs. Tokens expire; this is not a
permanent replacement for supported OAuth/approved network access. A token
obtained elsewhere may still be denied by the blocked DEV edge route. That
specific experiment must be run from DEV before claiming success; it was not
testable from this checkout.

Keep provider order, thresholds, reuse protection and generation policy unchanged.
An unavailable Openverse remains `provider_failed`, not confirmed exhaustion.
An unresolved provider error blocks automatic V2 generation even when an
image is required. Continue checking emergency and published stock. See
[featured-image rescue](GETNEWSAPI_FEATURED_IMAGE_RESCUE.md). Restart runtime processes after an approved
environment change; configuration is read at import time.

### Explicit safe DEV probes

Run these separately from offline unit tests, in the DEV container with its
runtime secrets supplied through the existing secret-management mechanism:

```sh
cd /app
python -B openverse_probe.py --path direct --mode oauth
python -B openverse_probe.py --path direct --mode anonymous
python -B openverse_probe.py --path direct --mode bearer
python -B openverse_probe.py --path configured --mode all
```

The [official Openverse API client usage documentation](https://docs.openverse.org/packages/js/api_client/index.html#usage)
supports ordinary request headers and optional authentication. It does not state
that a particular User-Agent is required or demonstrate a cure for edge denial.
Its [terms](https://docs.openverse.org/terms_of_service.html#licensed-uses-and-restrictions)
do not authorize circumventing access controls. The probe supports one opt-in,
truthful product-identification variant, applied consistently to OAuth,
anonymous search and Bearer search:

```sh
python -B openverse_probe.py --path direct --mode all --identify
```

That variant sends `User-Agent: CoinCourierGetNewsAPI/1.0 (+https://github.com/branislav94/coincourier-api)`
and `Accept: application/json`. The runtime now uses this identification by
default. The diagnostic baseline omits it unless `--identify` is supplied.
Run the baseline and this single variant on the SAME
DEV egress. If a pre-issued token is available through existing secret handling,
the Bearer operation uses it only for the intended API request. Never print it.
After an approved endpoint/proxy is provisioned, use `--path configured` for its
explicit diagnostic, without automatic failover or rotation.

Neither the identified request nor Bearer-from-blocked-DEV-egress was testable
from this checkout: there is no DEV execution path or pre-issued DEV token here.
Offline tests verify headers, routing isolation and sanitized results. Live
reachability remains unverified. If the same DEV egress still returns Cloudflare HTML 403,
application code cannot remove that block; the approved allowlisting/proxy/NAT/
relay or explicitly approved API route described above is still required.

Do not pass credentials or tokens as command-line arguments. The bearer probe
is skipped unless `OPENVERSE_ACCESS_TOKEN` is supplied. The explicit OAuth probe
tests token acquisition even if that diagnostic override exists; the acquired
token is never printed, persisted or reused by other probe operations. The
anonymous probe deliberately tests reachability without authentication; it does
not change application fallback behavior.

`--path direct` ignores custom endpoints/proxy settings. `--path configured`
uses them. `--path both` compares both paths without automatic failover. Each
phase makes at most one uncached request with the common bounded timeout.
OAuth/bearer operations lacking credentials are skipped. The query defaults to
`bitcoin` and search requests only one result. No image generation, image download,
database or WordPress operation is performed.

Output is one sanitized JSON record per operation: path/action, outcome, HTTP
status, content-type category, Cloudflare/ray-presence flags, and result count or
token-received boolean. It never dumps API bodies, headers, endpoints or secrets.
Exit status is 0 for successful attempted operations, 1 if any operation fails,
and 2 if every operation is skipped. Return sanitized results plus the approved
route/IP information through the normal infrastructure review process.

No DEV environment or production configuration is changed by this document.
Stop after the requested local verification; deployment remains with DevOps.

## Wikimedia public metadata verification (2026-10-28)

Separate, public read-only Commons probes used the existing MediaWiki contract:
File-namespace search, ten results, imageinfo URL/size/MIME/canonicaltitle and the
current filtered extmetadata, with `maxlag=5`. TLS verification remained enabled.
No complete live payload, creator HTML or image bytes were saved in the repository.
These probes ran from the checkout environment, not from the DEV container.

The proven false-negative was the original-URL predicate
`not image_parts.query`. Real raster originals carry the three tracking keys
`utm_source`, `utm_campaign`, and `utm_content`. All other original URL predicates
passed on the sampled images. The fix permits only these observed keys on the
same validated `upload.wikimedia.org/wikipedia/commons/...` original path;
unknown query keys, transformations, malformed queries and fragments still fail.
The API-provided original URL is preserved.

| Exact query | Raw | Normalized before | Normalized after | Remaining rejections |
|---|---:|---:|---:|---|
| bitcoin cryptocurrency | 10 | 0 | 4 | 6 license rejections |
| bitcoin inflation | 7 | 0 | 1 | 6 unsupported formats |
| bitcoin dominance | 3 | 0 | 0 | 2 unsupported formats, 1 BY-SA license rejection |

Sanitized observed structures, with no attribution HTML:

| Field | Accepted JPEG | Rejected PNG |
|---|---|---|
| pageid / namespace | 92021811 / 6 | 103634264 / 6 |
| page title and canonicaltitle | `File:Bitcoin and cryptocurrency (38688311185).jpg` | `File:Bitcoin dominans grafigi.png` |
| imageinfo present | true | true |
| MIME | image/jpeg | image/png |
| width / height | 2000 / 1300 | 1400 / 825 |
| byte size | 3886027 | 61927 |
| original hostname | upload.wikimedia.org | upload.wikimedia.org |
| description hostname | commons.wikimedia.org | commons.wikimedia.org |
| numeric identity | wikimedia:92021811 | wikimedia:103634264 |
| file alias | `wikimedia:file:Bitcoin and cryptocurrency (38688311185).jpg` | `wikimedia:file:Bitcoin dominans grafigi.png` |
| identity conflict | false | false |
| before | required_fields: nonempty original query | required_fields: nonempty original query |
| after | normalized, CC BY 2.0 | license_rejected, CC BY-SA 4.0 |

Both samples contained Artist, AttributionRequired, Copyrighted, Credit,
ImageDescription, LicenseShortName, LicenseUrl, ObjectName, Restrictions and
UsageTerms in the filtered metadata. Their three URL query keys were the tracking
keys above. The JPEG's recognized license path was `/licenses/by/2.0/`; the PNG's
`/licenses/by-sa/4.0/` remains unsupported.

A WebP was also observed: page 156272632, `File:Bitcoin Price.webp`, 4827x1644,
105024 bytes, the same original/description hosts and tracking keys, with numeric
and File-title identities. Its URL now passes, but unchanged licensing checks
still reject it. Its complete metadata-key list and precise licensing predicate
were not retained, so no more specific licensing conclusion is asserted. The
inflation JPEG normalizes but remains 869x947 and fails unchanged downstream
dimensions/orientation safeguards.

No sampled result had conflicting numeric/File identities. The proposed broad
identity-conflict relaxation was therefore unnecessary and was not implemented.
The page's valid File title is retained, with a valid equivalent canonical title
added as an alias; the shared identity helper is unchanged. Contradictory numeric
IDs, unrelated hosts and genuinely conflicting titles still fail. Filenames are
not lowercased, and conservative percent/underscore handling is preserved.

Normalizer summaries now distinguish missing_page_id, invalid_namespace,
invalid_file_title, missing_imageinfo, invalid_canonical_title,
invalid_original_url, unrecognized_commons_identity and commons_identity_conflict,
alongside existing licensing/format/size/dimension rejections. No raw payloads
are logged. Strict licenses, formats, thresholds and attribution safeguards are
unchanged.

Sanitized structure-based offline fixtures also verify Wikimedia selection after
earlier providers return no usable result, including zero generated-provider
calls. This proves selection integration in tests, not a live image download or
WordPress publication. Next DEV verification needs this code update and process
restart, with the existing V2 provider list and all policies unchanged; no new
Wikimedia environment setting is required. Capture the correlated provider and
publication outcomes before claiming DEV provider acceptance.
