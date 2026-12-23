# GetNewsAPI Deployment Runbook

## Authority And Scope

This is the authoritative procedural guide for deploying, validating, operating,
and disabling GetNewsAPI. The lower-level environment and packaging contract is
[GETNEWSAPI_PRODUCTION_ENVIRONMENT.md](GETNEWSAPI_PRODUCTION_ENVIRONMENT.md).
Use `.env.example` as the sanitized configuration inventory and the code in
`GetNewsAPI/tasks.py` as the command authority.

This runbook covers local validation, remote DEV, production preflight, migration,
staged activation, one-shot jobs, historical vector backfill, monitoring, and
recovery. It does not authorize a deployment, a database mutation, provider use,
or feature activation. The user reports that the working Dockerfile Application
DEV resource has passed live application/provider/vector acceptance. The current
repository task modernizes its deployment contract only; the parallel Compose
replacement is an operator action described in the handoff.

Record the Git commit, image tag, image digest, operator, environment, date, and
change approval in the deployment record before executing any mutating step.
Never substitute one environment's migration ledger or backup evidence for
another environment's evidence.

For parallel Dokploy DEV Compose cutover, use the focused
[GETNEWSAPI_DOKPLOY_DEV_HANDOFF.md](GETNEWSAPI_DOKPLOY_DEV_HANDOFF.md).

## Non-Negotiable Safety Rules

- Start every new environment with offline configuration validation and read-only
  migration inspection. Never start with `migration_apply`.
- Keep all rollout flags false until the corresponding schema and preceding stage
  have been verified.
- Never commit an environment file, bake secrets into an image, print a secret or
  full secret DSN, or pass secrets in command arguments that will be retained in
  shell history.
- Never manually create GetNewsAPI-managed application columns, indexes, ledgers,
  duplicate tables, vector tables, or vector indexes. The migration tooling owns
  those artifacts.
- The application migration chain is additive and assumes the existing legacy
  `cryptonewsapi` and `rich_crpytonews` base tables. If a new application database
  lacks them, stop and request a separately reviewed bootstrap procedure from the
  application team. Do not use the legacy SQL dump or fresh-start utilities.
- Treat `untracked_applied`, `ambiguous`, and `drift` as stop conditions. There is
  no automatic adoption, baseline, schema-down, or general rollback operation.
- Keep `ENABLE_APSCHEDULER=false` whenever an external scheduler can invoke jobs.
- Keep `IMAGE_SEARCH_ENGINE=v1` unless a separate reviewed test explicitly
  authorizes V2.

## Controlled stock-provider DEV trial (2026-10-27)

The stock-provider expansion does not activate V2 when code is merged. Source
defaults remain `IMAGE_SEARCH_ENGINE=v1` and
`IMAGE_SEARCH_PROVIDERS=pexels,pixabay,openverse`; Wikimedia participates only
when explicitly listed. No runtime environment, Compose topology, scheduler,
model, database schema, threshold, or reuse policy is changed by the code merge.

Deploying this code does change shared Pexels/Pixabay attribution handling even
when `IMAGE_SEARCH_ENGINE=v1` remains active. A required media-metadata update
failure now rejects the uploaded stock image as featured media; the post may
still publish without a featured image, and the failure does not invoke Grok.
Switching back to V1 rolls back search selection, but retains this shared
attribution safeguard.

After local mocked tests pass and a DEV trial is approved, the DEV operator must
set these explicit runtime values in the existing DEV resource:

```dotenv
IMAGE_SEARCH_ENGINE=v2
IMAGE_SEARCH_PROVIDERS=pexels,pixabay
IMAGE_SEARCH_RESULTS_PER_QUERY=20
PEXELS_PER_PAGE=20
PIXABAY_PER_PAGE=20
IMAGE_SOURCE_MODE=hybrid
IMAGE_SOURCE_PRIORITY=stock_first
IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED=true
IMAGE_GENERATION_ON_PROVIDER_ERROR=false
IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED=true
IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE=true
IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT=10
IMAGE_STOCK_LIBRARY_REUSE_ENABLED=true
IMAGE_REQUIRE_FEATURED_IMAGE=true
STOCK_IMAGE_REUSE_WINDOW_DAYS=20
STOCK_IMAGE_REUSE_CHECK_WP_HISTORY=true
PEXELS_MIN_SCORE=0.72
PIXABAY_MIN_SCORE=0.78
OPENAI_IMAGE_MODEL=gpt-image-2.6-flare
IMAGE_QUALITY=medium
```

Keep the existing candidate download budget, license allowlist, cooldown
and Pexels/Pixabay credentials. Openverse and Wikimedia are outside this trial.
For the DEV FLUX trial, provision `BFL_API_KEY` in the DEV service only.
After genuine stock exhaustion expect FLUX 3 Image Klein, then Grok, then
OpenAI on ordinary failures. Set `BFL_IMAGE_ENABLED=false` to roll back FLUX.
Restart through the usual release process after an environment change because
configuration is captured at import time.

V2 may fetch providers concurrently. Identity groups are ordered by their first
eligible variant in configured provider order and within-provider rank. After a
download or conversion failure, alternate deliveries of that asset are tried
before the next identity group. Each provider/URL attempt consumes the shared
budget, and a selected alternate retains its own source, license and attribution.
Provider failures and untried candidates remaining after the global
download-attempt budget prevent confirmed exhaustion and continue to block
normal generation.

With library reuse enabled and a positive emergency budget, verify that
the publisher reads history before fresh selection. After a strict miss,
it checks eligible shared attachments before emergency rescue. Verify the
original media ID and credit, the last use outside the cooldown window and
no new upload. A pending post must reselect if another post used its saved
attachment during the cooldown.

Emergency rescue uses fresh candidates that pass the same safety checks. Tier 0 covers
unattempted deliveries meeting their thresholds. Tier 1 covers qualifying
below-threshold stock. Recent identities and duplicate content stay blocked
in both tiers.
Automatic V2 generation requires confirmed exhaustion of all three stages.
A provider failure blocks generation. If no required image is available,
the publisher stops before creating the post.
Required-credit persistence failure rejects that delivery and advances to other
stock candidates before final generation. See the exact tiers, hard exclusions,
remaining failure conditions and V1 scope in
[featured-image rescue](GETNEWSAPI_FEATURED_IMAGE_RESCUE.md).

Capture the reviewed commit/image digest, trial window, article cohort and exact
non-secret settings. Retain correlated `provider_summary` and `terminal` logs,
including provider failures, rejection reasons, selected provider/asset,
`all_available_providers_exhausted` and `search_budget_exhausted`. In
`image_terminal` verify `stock_search_exhausted`, `emergency_exhausted`,
`stock_library_status`, `generation_blocked_reason`, `generation_attempts`
and `generation_succeeded`.
Join these with final upload/attribution and publication
outcomes; a selector success alone does not prove an image was published.

Require successful publication and `publish_failed=0`. Review final image
counts/share by provider, posts without featured media, attribution visibility
and completeness, reuse/duplicates, provider errors and budget exhaustion.
Compare generated-image share against the earlier **12/15 (80%)** generated-image
baseline, recording that it is a small historical sample. Do not assume improved
yield merely because a provider was called. Preserve fresh DEV comparison data
for the same measurement window where available.

Stop the DEV trial on publication failures, missing required credits, unsupported
licenses, reuse during cooldown, reuploaded duplicates or generation before
confirmed exhaustion of strict, library and emergency stock. The
DEV rollback is `IMAGE_SEARCH_ENGINE=v1` followed by a process restart; retain
the persistent image-usage history. Do not tune thresholds, reuse windows or
queries to conceal a failed acceptance result.

DEV verification must finish before any production consideration. **Stop after
DEV verification** and return the evidence for review. DevOps owns `dev -> main`
and production deployment; this procedure does not authorize either action.

## Stock-image subject validation in DEV

Luka deploys the reviewed `dev` revision to `getnewsapi-dev` with
`STOCK_IMAGE_SUBJECT_MODE=shadow` in its Dokploy runtime environment. Keep the
current stock engine, providers, limits, fallback settings and storage. Record the
deployed SHA, image digest and UTC start time. Shadow assesses already fetched
candidates and preserves the current selection and fallback behavior.

1. Collect 50 consecutive distinct articles that reach stock selection after
   restart. Count each once using the `article` correlation ID in `[IMG] stock`
   (V1) or `[IMG-V2] image` (V2). Keep zero-result searches, failures, rescue and
   generation outcomes in the cohort. Use the same existing jobs and schedules.
2. For each article, review `[IMG-SUBJECT]` `decision=would_reject` records.
   Group them by `article`, `provider`, `asset_id` and `route`. Compare the
   candidate image and its descriptive provider metadata with the headline and
   lead. Record false rejections, the reason for each, and whether the candidate
   would have been selected under the baseline. A rescue pool assessment can be
   logged before any actual rescue download. A candidate rejected by existing
   context, licensing or other checks does not represent an additional loss.
3. Join V1 `stock_terminal` or V2 `terminal` and `image_terminal` with rescue
   logs, final upload and publication outcomes. Capture the selected asset and
   source, images missing after upload/publication, provider failures, stock
   fallback, emergency rescue, and generated image use. Check remaining eligible
   stock candidates when a would-reject record matches the selected asset.
   Record uncertainty if logs cannot establish which alternative would succeed.
4. Review the 50-article counts and examples before setting `enforce`. Resolve
   false rejections and review any expected increase in missing images or
   generation with the application team. If approved, set
   `STOCK_IMAGE_SUBJECT_MODE=enforce`, restart DEV, and compare the same outcome
   fields. Roll back the new rule by setting `STOCK_IMAGE_SUBJECT_MODE=off` and
   restarting DEV. Existing context checks and persisted usage remain active.

```text
[IMG-SUBJECT] article=2740f81654ac provider=pexels asset_id=18659 route=strict mode=shadow decision=would_reject article_subject=xrp image_subject=bitcoin reason=asset_mismatch
```

WP IDs in offline fixtures refer to visual audit examples. The fixtures
reconstruct provider descriptions. Images with sparse or misleading metadata
can remain eligible, so review the actual image alongside the decision logs.

## Environment Types

| Environment | Execution | Services | Intended use |
|---|---|---|---|
| Local development | Source checkout, standalone `.devcontainer` helper, or local image | Local/test dependencies | Unit and disposable integration work; remote DEV Compose is not a source-edit helper |
| Local code against remote DEV | Latest source or immutable candidate image on a developer machine | Remote DEV app DB, vector DB, WordPress, and explicitly approved provider credentials | Primary rapid end-to-end validation topology |
| Remote DEV deployment | Root Dockerfile build via `docker-compose.dev.yml` | External DEV resources; Dokploy jobs | Parallel replacement of the accepted Application resource |
| Production | Same reviewed commit, Dockerfile, and dependency contract via `docker-compose.yml` | Independently inspected external production resources; Dokploy jobs | Staged release after separate production preflight; record actual image digest |

The supported high-value DEV topology is:

```text
Developer machine: latest GetNewsAPI source or immutable image
    |
    +--> remote DEV application MariaDB
    +--> remote DEV vector MariaDB 11.8
    +--> remote DEV WordPress REST and WordPress DB
    +--> explicitly configured sandbox/real providers and image/source hosts
```

The developer must have explicit VPN, tunnel, routing, DNS, firewall, and CA
access. Keep APScheduler off. This topology shortens the edit/validate loop while
exercising shared DEV state; it is not disposable, so its migrations use the
persistent-environment safety gate described below.

## Ownership Matrix

| Area | Application team | DevOps | Shared |
|---|---|---|---|
| Code and artifact | Dockerfile, application code, production Compose contract | Registry and artifact availability | Exact commit/image/digest freeze |
| Schema | Migration manifests, checksums, tooling, verification, repair design | DB instance/database/user provisioning and connectivity | Preflight, migration approval, backup/restore gate |
| Runtime | Job commands, feature behavior, rollout sequence, application troubleshooting | Host/VM, Docker or Dokploy, secrets injection, persistent storage | Staged activation and rollback decision |
| Network | Required endpoint/TLS contract | DNS, reverse proxy, TLS, firewall, VPN, private routing | Connectivity acceptance |
| Operations | Safe command and lock semantics | Scheduler product, log/metric platform, backup automation | Monitoring and incident response |

DevOps provisions databases and credentials, but does not write application or
vector tables manually. The application team does not manage hosts, DNS, secret
stores, firewall policy, or backup infrastructure.

## DevOps Input Checklist

Do not place values in a ticket or deployment log. Supply them through an approved
secret channel.

### Application Database

- [ ] DEV/production `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, and `DB_PASSWORD`
- [ ] MariaDB TLS requirement and `DB_SSL_ENABLED` policy
- [ ] CA file mounted at the configured `DB_SSL_CA` path when verification is on
- [ ] `DB_SSL_VERIFY_CERT` and `DB_SSL_VERIFY_IDENTITY` decision
- [ ] VPN, tunnel, private routing, DNS, and firewall requirements
- [ ] Existing legacy base tables confirmed; no manual GetNewsAPI migration work
- [ ] Persistent storage, off-server backup, retention, and restore capability

### WordPress

- [ ] DEV/production `WP_API_URL`, `WP_USERNAME`, and `WP_APP_PASSWORD`
- [ ] `WP_HTTP_CONNECT_TIMEOUT_SECONDS` and `WP_HTTP_READ_TIMEOUT_SECONDS`
  reviewed; defaults are 10 and 60 seconds
- [ ] `WP_DB_HOST`, `WP_DB_PORT`, `WP_DB_NAME`, `WP_DB_USER`, and `WP_DB_PASSWORD`
- [ ] WordPress DB TLS/CA/verification policy through `WP_DB_SSL_*`
- [ ] REST HTTPS trust, network routes, and DB firewall access
- [ ] Account permissions and environment isolation reviewed

### Vector Database

- [ ] MariaDB 11.8 with native vector capability
- [ ] `VECTOR_DB_HOST`, `VECTOR_DB_PORT`, `VECTOR_DB_NAME`, `VECTOR_DB_USER`, and
  `VECTOR_DB_PASSWORD`
- [ ] Vector provisioning/root credentials retained only by the separately
  managed database resource; no `VECTOR_MARIADB_*` values in API runtime
- [ ] Database name is `coincourier_vectors`, or a guarded disposable name that
  starts with `coincourier_vectors_` and ends with `_test`
- [ ] TLS/CA/verification policy through `VECTOR_DB_SSL_*`
- [ ] Private network only; no public DB port
- [ ] Persistent storage, capacity monitoring, backup, retention, and restore plan
- [ ] Empty database is acceptable; no vector tables are created manually

### Providers And Images

- [ ] `CRYPTO_NEWS_TOKEN`
- [ ] `GROK_API_KEY` or its compatibility alias `XAI_API_KEY`
- [ ] `OPENAI_API_KEY`
- [ ] Credentials for each enabled stock/image provider, including Pexels,
  Pixabay, or Openverse where selected
- [ ] Written decision whether DEV uses isolated DEV credentials or approved
  production credentials, including spend/rate limits
- [ ] `PRIMARY_LLM_PROVIDER`, fallback, model, and image routing values reviewed
- [ ] OpenAI enrichment configuration reviewed: `ENRICHMENT_MODEL=gpt-5.6-luna`,
  `ENRICHMENT_REASONING_EFFORT=low`, `ENRICHMENT_SEARCH_CONTEXT_SIZE=low`, and
  `ENRICHMENT_MAX_OUTPUT_TOKENS=1200`
- [ ] `IMAGE_SEARCH_ENGINE=v1` retained unless V2 has separate approval

Processing and pipeline profiles require `OPENAI_API_KEY` for enrichment,
independently of writer routing. Enrichment uses the Responses API with only the
hosted `web_search` tool, `tool_choice="required"`, and `store=False`. The result
is bounded factual context for the existing writer; Grok remains the primary
writer and OpenAI its configured fallback. `ENRICHMENT_MAX_OUTPUT_TOKENS` accepts
1 through 4096, and search context accepts `low`, `medium`, or `high`; the reviewed
DEV defaults above use low reasoning and low search context. Model must be
non-empty, and this deployment accepts only `low` reasoning. Existing embedding
and image settings are independent. See the [official model contract](https://developers.openai.com/api/docs/models/gpt-5.6-luna)
and [hosted web-search documentation](https://developers.openai.com/api/docs/guides/tools-web-search).

### Infrastructure

- [ ] Host/VM or container platform and immutable registry access
- [ ] Reverse proxy, DNS, certificate, and TLS termination
- [ ] Private DB routing plus required provider/WordPress egress
- [ ] Persistent `/data` and vector storage
- [ ] Backup and restore infrastructure with named owners
- [ ] Dokploy owns one set of external jobs and the selected API service identity
- [ ] Canonical stdout/stderr collection and alerting destination
- [ ] Deployment, migration, rollback, and incident owners

## Secrets And Local Environment Files

Run every checkout command in this runbook from the repository root. Direct
source task commands use `python GetNewsAPI/tasks.py ...`; the web process uses
`python GetNewsAPI/app.py`. The runtime calls `load_dotenv()` with the standard
filename and finds the ignored configuration at `GetNewsAPI/.env`. Do not invent
`.env.dev.local`; the current runtime does not select it automatically. If
`GetNewsAPI/.env` already exists, do not overwrite it. Use `.env.example` only as
the sanitized application-runtime reference and populate secrets through the
approved secret workflow.

The canonical remote contracts are:

| File | Purpose | Database model |
|---|---|---|
| `docker-compose.dev.yml` | Remote DEV API, `getnewsapi-dev` | External application DB, WordPress/DB, and MariaDB 11.8 vector DB |
| `docker-compose.yml` | Remote production/LIVE API, `getnewsapi-prod` | External application DB, WordPress/DB, and MariaDB 11.8 vector DB |
| `maintenance/vector/docker-compose.vector.yml` | Local-only vector testing/provisioning | Never persistent remote DEV or production infrastructure |

Dokploy writes its Compose runtime variables into an uncommitted `.env` next to
the selected Compose file. Each service loads
`env_file: ${GETNEWSAPI_RUNTIME_ENV_FILE:-.env}`. CLI `--env-file` supplies
interpolation values; it does not automatically inject every variable into the
container. The service `env_file` supplies the complete application environment.
For local sanitized validation or an approved external runtime file, set the shell
override `GETNEWSAPI_RUNTIME_ENV_FILE` to that file's absolute path.

The platform-generated file contains only API runtime values. Do not inject
`VECTOR_MARIADB_*`, database root credentials, or local provisioning defaults.
Databases own their own lifecycle; the API Compose files provision none. Both API
services join external `dokploy-network` and must reach the existing managed
resources through runtime-configured private hostnames. Source is never remotely
bind-mounted. The standalone `.devcontainer` helper is local-only and is not a
deployment override. Containers started directly from a candidate image can
receive an approved ignored local file with `--env-file GetNewsAPI/.env`.

Never commit either local environment file. `.dockerignore` excludes `.env` and
`.env.*` files recursively. Do not print passwords, API keys, WordPress application
passwords, bearer tokens, certificates, or complete secret DSNs.

For a genuinely new, unaccepted environment, begin with these source-default
rollout values. For the accepted DEV resource's Compose cutover, preserve its
reviewed runtime flag values, freshness boundaries, endpoints, and secrets; do not
replace them with this bootstrap list. Both remote Compose contracts enforce
`APP_ENV=production`, `API_DOCS_ENABLED=false`, and `ENABLE_APSCHEDULER=false`.

```text
ENABLE_APSCHEDULER=false
PROCESS_DURABLE_CLAIMS_ENABLED=false
PUBLISH_DURABLE_STATE_ENABLED=false
DUPLICATE_SHADOW_ENABLED=false
VECTOR_ENABLED=false
EMBEDDING_ENABLED=false
SEMANTIC_SHADOW_ENABLED=false
IMAGE_SEARCH_ENGINE=v1
RUN_GROK_TEXT_SMOKE=false
RUN_GROK_IMAGE_SMOKE=false
```

## Artifact Build And Execution

Build once from the selected commit. Use a registry-qualified immutable tag in a
shared environment and record the resulting digest:

```text
git rev-parse HEAD
docker build --tag getnewsapi:<git-sha> .
docker image inspect getnewsapi:<git-sha> --format '{{json .RepoDigests}}'
```

A local source process against remote DEV uses the local environment file:

```text
python GetNewsAPI/tasks.py config_check web
python GetNewsAPI/app.py
```

An immutable local container against the same remote services uses:

```text
docker run --rm --env-file GetNewsAPI/.env \
  -p 127.0.0.1:5001:5000 getnewsapi:<git-sha>
```

Remote DEV and production use the same reviewed root Dockerfile/build definition,
`python app.py` command, `/app` working directory, and port 5000. Record the actual
image digest for each build; separate builds are not guaranteed to have the same
digest. Endpoints, secrets, project-scoped storage, and domain routing remain
environment-specific. Use standard Dokploy Docker Compose mode, not Stack mode,
because the contract includes `build`.

For static validation, create a temporary environment file outside tracked paths
containing only synthetic values. Set the calling shell's
`GETNEWSAPI_RUNTIME_ENV_FILE` to its absolute path so the service reads that file,
not any real `.env`. Validate from the repository root:

```text
docker compose --env-file <sanitized-temp-env> \
  -f docker-compose.dev.yml config --quiet

docker compose --env-file <sanitized-temp-env> \
  -f docker-compose.yml config --quiet
```

Inspect rendered configuration only with sanitized values: one API service, no
database/scheduler container, complete runtime injection, external network,
persistent `/data`, no host-published port, and no source mount. Delete temporary
artifacts and restore the shell override afterward. `config --quiet` does not
start containers or contact application services. See the [Dokploy Compose environment/storage documentation](https://docs.dokploy.com/docs/core/docker-compose).

Both services retain non-root Dockerfile UID/GID 10001:10001, init, read-only root,
all capabilities dropped, `no-new-privileges`, restart `unless-stopped`, and a
64 MiB `/tmp` tmpfs with mode 1777. `/health` is liveness; `/ready` is an operator
readiness check. `/data` is a named persistent volume: `getnewsapi-dev-state` or
`getnewsapi-prod-state`, with physical names scoped by Compose project. Keep the
Dokploy project identity stable across redeploys. Normal rebuild/recreate retains
state; never delete its volume or use `down -v` during cutover.

Inspect the existing Application mount before deciding to reuse it safely or copy
it to the new Compose volume. Do not guess its Docker name. A new volume inherits
the image's owned `/data`; reused/restored storage still requires ownership and
writability verification for UID/GID 10001:10001. Quiesce writers before a final
consistent copy, and enable new jobs only after verification. Follow the handoff's
parallel cutover; no remote copy is part of this repository task.

Run one-shot commands from the immutable image with the same effective
configuration. For the production Compose topology:

```text
GETNEWSAPI_RUNTIME_ENV_FILE=/secure/path/getnewsapi-runtime.env \
docker compose --env-file /secure/path/getnewsapi-runtime.env \
  -f docker-compose.yml run --rm getnewsapi-prod \
  python tasks.py job_catalog
```

For a stand-alone candidate image:

```text
docker run --rm --env-file GetNewsAPI/.env \
  getnewsapi:<git-sha> python tasks.py job_catalog
```

## Vector Database Setup

### Case A: Remote DEV Vector MariaDB 11.8

Remote API Compose always uses a separately managed vector resource. DevOps
provisions a private, persistent MariaDB 11.8 instance when one is missing,
database, least-privilege runtime/migration user, network policy, credentials, and
backup coverage. DevOps does not create vector tables or indexes. Configure the
five `VECTOR_DB_*` connection values and TLS settings locally and in remote DEV.

GetNewsAPI owns the schema workflow:

```text
python GetNewsAPI/tasks.py migration_plan vector
python GetNewsAPI/tasks.py migration_check vector
python GetNewsAPI/tasks.py migration_verify vector
python GetNewsAPI/tasks.py migration_apply vector --backup-confirmed --restore-tested
python GetNewsAPI/tasks.py migration_verify vector
```

Run the first three commands before the apply command. A persistent remote DEV
database must use `APP_ENV=production` for the migration invocation so the tooling
requires the same backup/restore attestations as production. This is a migration
safety mode, not a claim that DEV is production. Do not use `--allow-disposable`
for retained remote DEV.

For the current populated DEV vector resource, preserve its data and verified
migration state; API Compose cutover creates no replacement and applies no schema.
For a genuinely new environment, repeat migration inspection, apply approval,
schema verification, small embedding runs, historical sample backfill, retrieval
validation, and semantic-shadow validation there even if local vector validation
already passed.

### Case B: Temporary Local MariaDB 11.8

The repository helper is LOCAL DEVELOPMENT / VECTOR VALIDATION ONLY, never
persistent Dokploy DEV, production, or remote shared infrastructure. It binds only
`127.0.0.1:13309` and persists a named local volume:

```text
docker compose -f maintenance/vector/docker-compose.vector.yml up -d
docker compose -f maintenance/vector/docker-compose.vector.yml ps
docker compose -f maintenance/vector/docker-compose.vector.yml down
```

For direct source commands, set `VECTOR_DB_HOST=127.0.0.1`,
`VECTOR_DB_PORT=13309`, matching name/user/password values, and
`VECTOR_DB_SSL_ENABLED=false` in the ignored local environment. The default
retained database is `coincourier_vectors`; applying to it requires the
persistent-environment gate (`APP_ENV=production`, backup and restore
attestations).

For an explicitly disposable test database, set the Compose provisioning name to
`coincourier_vectors_local_test`, use the same app-side `VECTOR_DB_NAME`, set
`APP_ENV=test` and `MIGRATION_TEST_MODE=true`, and apply only with:

```text
python GetNewsAPI/tasks.py migration_apply vector --allow-disposable
```

Non-production apply additionally refuses any connected database name that does
not end in `_test`. Only for an intentionally disposable local instance, remove
the container and volume with:

```text
docker compose -f maintenance/vector/docker-compose.vector.yml down -v
```

That command destroys local vector data. Never use it for retained validation
data. Local fallback success does not replace remote DEV verification.

## First Contact: Read-Only Preflight

The first contact with each real DEV or production environment is read-only.
From the repository root, or through the equivalent immutable-image wrapper, run:

```text
python GetNewsAPI/tasks.py config_check web
python GetNewsAPI/tasks.py config_check pipeline

python GetNewsAPI/tasks.py migration_plan app
python GetNewsAPI/tasks.py migration_check app
python GetNewsAPI/tasks.py migration_verify app

python GetNewsAPI/tasks.py migration_plan vector
python GetNewsAPI/tasks.py migration_check vector
python GetNewsAPI/tasks.py migration_verify vector

python GetNewsAPI/tasks.py feature_readiness
```

`config_check` is offline. The migration inspection and readiness commands open
read-only DB connections; they do not call providers or WordPress and do not
activate features. A nonzero `migration_verify` or `feature_readiness` result can
be expected before initial migration. Preserve complete non-secret output in the
change record.

Interpret migration state as follows:

| State/outcome | Meaning | Action |
|---|---|---|
| `pending` | No ledger row and no managed artifact exists | Eligible for reviewed apply after gates pass |
| `applied` | Ledger checksum and full schema artifacts agree | No mutation required |
| `drift` | Ledger, checksum, or verified schema disagrees | Stop; investigate immutable artifact and schema history |
| `untracked_applied` | Complete artifacts exist without a ledger row | Stop; do not auto-adopt or baseline |
| `ambiguous` | Partial artifacts exist without trustworthy ledger history | Stop; inspect partial/environment-specific history |
| `blocked` | The operation refused due to state, target, lock, or safety issues | Resolve the reported cause; do not bypass it |

An older CoinCourier database may legitimately predate
`getnewsapi_migration_ledger`. Do not invent an adoption procedure before its real
schema is inspected and a separate reconciliation plan is reviewed.

## Backup And Restore Gate

Before mutating a persistent DEV or production target:

1. Identify the exact database and migration target.
2. Create a fresh off-server backup or approved snapshot.
3. Record backup identifier, timestamp, owner, retention, and encryption status.
4. Confirm a restore has been tested using the environment's approved procedure.
5. Confirm recovery time, point objectives, available capacity, and rollback owner.
6. Pass both `--backup-confirmed` and `--restore-tested` only after those facts are
   true.

The switches are operator attestations. The application does not create, inspect,
or restore backups. An empty new vector database has little user data to lose, but
its durable service and future corpus still need backup ownership; the tooling
does not waive the persistent-environment gate because the database is empty.

## Application Migration Procedure

Prerequisites: the correct immutable image, existing legacy base tables, read-only
preflight with no blocked state, a fresh backup, tested restore, approval, and all
schema-dependent feature flags off.

The exact application execution sequence is:

| ID | Purpose | Apply behavior |
|---|---|---|
| `app-001` | Phase 2 identity preflight | Read-only preflight for `app-002` |
| `app-002` | Durable process/publish state and backfill | Forward DDL/data migration |
| `app-003` | Uniqueness preflight | Read-only preflight for `app-004` |
| `app-004` | Durable-state indexes | Forward DDL |
| `app-006` | Duplicate-table ownership preflight | Read-only preflight for `app-007` |
| `app-007` | Deterministic duplicate-shadow schema | Forward DDL |
| `app-008` | UTC daily publication capacity schema | Forward DDL; depends on `app-004` |

`migration_apply app` includes every pending forward migration in its plan,
including `app-008`. Review and approve the entire planned set before applying;
stop if any pending migration is outside the approved scope. Keep
`PUBLISH_DAILY_HARD_CAP_ENABLED=false` until the separate
[daily-cap activation procedure](GETNEWSAPI_DAILY_PUBLICATION_CAP.md) establishes
the verified UTC baseline and coordinated publisher activation.

Execute:

```text
python GetNewsAPI/tasks.py migration_plan app
python GetNewsAPI/tasks.py migration_check app
python GetNewsAPI/tasks.py migration_apply app --backup-confirmed --restore-tested
python GetNewsAPI/tasks.py migration_verify app
python GetNewsAPI/tasks.py migration_apply app --backup-confirmed --restore-tested
```

The second apply must report `NO_PENDING_MIGRATIONS` and perform no duplicate
mutation. A first successful apply reports `APPLIED_AND_VERIFIED`. An
`APPLY_SUCCEEDED_VERIFY_FAILED` or `APPLY_FAILED_PARTIAL_POSSIBLE` result is a
failure: stop because MariaDB DDL may have committed partial effects.

Application and vector applies use separate target-specific MariaDB advisory
locks. `MIGRATION_LOCK_TIMEOUT_SECONDS` defaults to five seconds. Lock contention
blocks the operation; do not launch a competing apply.

Never include these in a normal environment migration:

- `app-005`: claimed-state release/recovery utility only, not schema rollback
- `maintenance/sql/fresh_start_dry_run.sql`
- `maintenance/sql/fresh_start_apply.sql`
- `maintenance/testing/mariadb_phase2_baseline.sql`
- legacy `GetNewsAPI/crypto_news_db.sql`

## Vector Migration Procedure

Prerequisites: MariaDB 11.8, native vector support, guarded database name, no app
schema markers in the vector target, private persistence, read-only inspection,
backup/restore gate, approval, and vector-dependent flags off.

| ID | Purpose |
|---|---|
| `vector-001` | `vector_documents`, `vector_chunks`, and durable `embedding_jobs` schema |
| `vector-002` | Native cosine vector index |
| `vector-003` | Durable `semantic_shadow_assessments` evidence schema |

Execute:

```text
python GetNewsAPI/tasks.py migration_plan vector
python GetNewsAPI/tasks.py migration_check vector
python GetNewsAPI/tasks.py migration_apply vector --backup-confirmed --restore-tested
python GetNewsAPI/tasks.py migration_verify vector
python GetNewsAPI/tasks.py migration_apply vector --backup-confirmed --restore-tested
```

Verification must cover all three migrations, including the native index and
semantic assessment table. The second apply must report
`NO_PENDING_MIGRATIONS`. Use `--allow-disposable` only with the separate test-mode
gate described in the local fallback section.

## Health, Readiness, And API

After starting the web service, check through the intended proxy and, where
available, from inside the service network:

```text
curl -fsS https://<getnewsapi-host>/health
curl -fsS https://<getnewsapi-host>/ready
```

`GET /health` is unauthenticated liveness and performs no external I/O. It should
pass whenever the process is serving HTTP.

`GET /ready` validates effective web configuration and probes the application DB
with `SELECT 1`. It also probes the vector DB only when `VECTOR_ENABLED=true`. It
does not test schema/migration state, providers, WordPress REST, or scheduler jobs.
With all rollout flags off, readiness requires only valid web configuration and
the app DB probe. After vector enablement it requires both DB probes. Pair it with
`migration_verify` and `feature_readiness`; readiness alone is never rollout
approval.

API exposure remains:

- `GET /health`: public liveness; the proxy may rate-limit it.
- `GET /ready`: operational readiness; restrict at the proxy if policy requires.
- `POST /api/publish`: always Bearer-protected by `PUBLISH_API_TOKEN`.
- `GET /api/news`: current unauthenticated read-only behavior; restrict at the
  proxy if it is not intended to be public.
- `/docs`, `/redoc`, `/openapi.json`: development default on, production default
  off through `API_DOCS_ENABLED=false`.

Do not add or assume a new authentication system during this rollout.

## Operational Jobs And Scheduler

Every job runs once, emits structured JSON, and exits. Output work is bounded as
listed below; historical backfill can scan older rows to find that bounded work.
Inspect the offline catalog with:

```text
python GetNewsAPI/tasks.py job_catalog
```

| Command | Class | Key behavior |
|---|---|---|
| `python GetNewsAPI/tasks.py fetch_once` | Recurring baseline | Fetch, score, persist, and schedule one bounded candidate pool |
| `python GetNewsAPI/tasks.py pipeline_once` | Recurring baseline | Process one bounded due batch, then publish one bounded due batch |
| `python GetNewsAPI/tasks.py embedding_ingest [limit]` | Intended external DEV schedule | Register recent source/generated documents and jobs; no embedding provider call |
| `python GetNewsAPI/tasks.py embedding_worker [limit]` | Intended external DEV schedule | Claim and execute bounded embedding jobs; provider calls occur |
| `python GetNewsAPI/tasks.py process` | Manual | Process one bounded due batch |
| `python GetNewsAPI/tasks.py publish` | Manual | Publish one bounded due batch |
| `python GetNewsAPI/tasks.py embedding_backfill [source|generated] [limit]` | Manual | Register up to the limit of changed versions while scanning deterministic history; no provider call |

`fetch` aliases `fetch_once`; `chained` aliases `pipeline_once`. Prefer the
explicit names in scheduler configuration.

Dokploy owns scheduled execution for remote DEV and production. Keep
`ENABLE_APSCHEDULER=false`; no API-container cron, host cron, scheduler sidecar,
or scheduler Compose service is supplied. The intended DEV recurrence is UTC,
configured as Dokploy COMPOSE jobs targeting `getnewsapi-dev` in `/app`:

| UTC cron | Command inside the service |
|---|---|
| `0,30 * * * *` | `python tasks.py fetch_once` |
| `2,32 * * * *` | `python tasks.py embedding_ingest 25` |
| `3,33 * * * *` | `python tasks.py embedding_worker 5` |
| `5,35 * * * *` | `python tasks.py pipeline_once` |

These are operator responsibilities, not repository-created schedules. Create
new Compose jobs disabled, disable the old Application jobs, and wait for running
jobs to finish before enabling the new jobs. Never enable both sets. Verify one
complete sequence. Production scheduling targets `getnewsapi-prod` only after
separate production approval. Historical backfill remains manual.
A busy conflict group returns `SKIPPED_ALREADY_RUNNING` and exits zero.
Repeated skips are an operational signal to inspect duration, overlap, and
scheduler duplication, not permission to add competing schedules.

The fetcher retains its app-DB fetch lock. Process, publish, and pipeline share
the app-DB `pipeline-workflow` conflict group; publish also retains its WordPress
publisher lock. Ingest and backfill share the vector-DB
`embedding-registration` group. Workers use durable row claims and may be scaled
only after controlled validation.

## DEV Staged Validation

Change one stage at a time. Record effective non-secret configuration, exact
commands, JSON result, relevant logs, data evidence, and acceptance decision.
Revert or stop at the first unexplained result.

### G1A configuration migration before deployment or restart

Before deploying G1A code or restarting any G1A process, remove unsupported
`DUPLICATE_ENFORCE_MODE` entirely from the target environment. Leaving it blank
or alongside `DUPLICATE_ENFORCEMENT_MODE` causes configuration failure; neither
form is supported. For the DEV observation rollout, explicitly set
`DUPLICATE_ENFORCEMENT_MODE=shadow` and `PUBLIC_COPY_GATE_MODE=shadow`, following
the [G1A REMOVE/SET/KEEP checklist](audits/GETNEWSAPI_G1A_CONFIGURATION.md).
That checklist preserves an already accepted semantic-shadow DEV stage and the
disabled daily cap; it does not bypass new-environment prerequisites below.
Stage 0 and emergency shared-policy disable controls still use canonical `off`.

Run `config_check web` and `config_check pipeline` (and any other intended job
profiles) before enabling scheduled or manual execution. Configuration success
does not approve enforcement or production rollout.

### Stage 0: Everything Off

Keep every rollout flag false and APScheduler off. Set
`DUPLICATE_ENFORCEMENT_MODE=off` for this new-environment stage to stop shared
duplicate assessments; the legacy shadow flag alone does not stop them.

```text
python GetNewsAPI/tasks.py config_check web
python GetNewsAPI/tasks.py config_check pipeline
python GetNewsAPI/tasks.py migration_plan app
python GetNewsAPI/tasks.py migration_check app
python GetNewsAPI/tasks.py migration_verify app
python GetNewsAPI/tasks.py migration_plan vector
python GetNewsAPI/tasks.py migration_check vector
python GetNewsAPI/tasks.py migration_verify vector
python GetNewsAPI/tasks.py feature_readiness
python GetNewsAPI/tasks.py job_catalog
python GetNewsAPI/tasks.py --help
```

Validate `/health`, `/ready`, approved DB/VPN/TLS routes, proxy behavior, log
delivery, restart behavior, and that exactly one scheduler owner is configured.
Startup must perform no migration, provider call, fetch, process, publish,
embedding, or backfill. Do not use a pipeline job merely as a connectivity probe.

### Stage 1: Base Pipeline

After migrations are verified and an explicit live DEV/provider/WordPress test is
approved, invoke from the selected source checkout or immutable image:

```text
python GetNewsAPI/tasks.py fetch_once
python GetNewsAPI/tasks.py pipeline_once
```

Inspect bounded counts, exit status, raw article persistence, scoring and schedule
state, processing/generation, image handling, WordPress result, job locks, and
safe error classes. Do not require a fixed article count; no work is a valid
bounded outcome. Verify failures are visible and retries do not create unexplained
duplicate output.

### Stage 2: Durable Processing

Confirm `app-002` and `app-004` are verified, run `feature_readiness`, then set
only:

```text
PROCESS_DURABLE_CLAIMS_ENABLED=true
```

Restart/redeploy with the same image and run controlled `process` or
`pipeline_once` invocations. Observe claim owner/time, attempt transitions,
`PROCESS_CLAIM_TIMEOUT_MINUTES`, retryable failure release, stale-claim recovery,
replay behavior, throughput, and absence of duplicate concurrent processing.
Disabling this flag returns to the legacy selection path; it does not stop the
processor. Stop scheduler/manual invocations if processing itself must stop.

### Stage 3: Durable Publishing

After Stage 2 acceptance, keep durable processing on and set:

```text
PUBLISH_DURABLE_STATE_ENABLED=true
```

Run a controlled `publish` or `pipeline_once`. Observe deterministic publication
identity, claim/state transitions, saved WordPress post/media identity,
reconciliation after uncertain outcomes, retries/replay, duplicate prevention,
and publisher-lock behavior. Disabling this flag returns to legacy publishing; it
does not halt publishing. Stop job invocations when publication must stop, and
investigate WordPress side effects before replay.

### Stage 4: Deterministic Duplicate Shadow

Confirm `app-007` is verified, then use canonical `shadow` mode for nonblocking
shared assessments. The separate legacy flag enables only the older observer:

```text
DUPLICATE_ENFORCEMENT_MODE=shadow
DUPLICATE_SHADOW_ENABLED=true
```

Restart affected processes after changing these settings. Shared assessments
remain active in `shadow` mode even when `DUPLICATE_SHADOW_ENABLED=false`.
Run controlled processing and collect evidence for `exact_duplicate`,
`same_event_duplicate`, `material_update`, `related_event`, and
`broad_topic_overlap`. The assessment is shadow-only and fail-open. Confirm every
article continues through its normal processing decision and no article is
suppressed solely because of duplicate-shadow evidence.

Editorial adjudication is mandatory before any future enforcement approval:

```text
shadow -> observe -> adjudicate -> separately approve enforce
```

Collect bounded shadow decisions, then have a human/editorial reviewer
adjudicate representative would-block and would-continue cases. The review must
cover same-event cases, material updates, related events and uncertain cases.
Specifically examine false-positive blocking, legitimate material updates being
suppressed, related stories being incorrectly collapsed, and known duplicate
families continuing unexpectedly. Review false-positive risk and material-update
preservation before requesting a separate operator/release enforcement decision.

Do not change `DUPLICATE_ENFORCEMENT_MODE` from `shadow` to `enforce` until those
collected decisions have been editorially adjudicated and a separate enforcement
rollout has been explicitly approved after that review. Only then may `enforce`
be considered. Successful tests, schema readiness and a period of shadow
operation do not authorize enforcement. Classifier labels are not editorial
ground truth. Independent historical RAW duplicate accuracy remains unavailable
with a zero eligible denominator; RAW34778/34388 remains unlabeled and must not
be used as accuracy evidence. There is no automatic promotion from shadow to
enforce, and G1A does not approve production enforcement.

### Historical Vector Backfill

This is the corpus procedure to approve before activation. Execute the complete
registration-and-worker sequence only after Stages 5 and 6: registration requires
`VECTOR_ENABLED=true`, while worker execution requires both vector and embedding
flags true.

The historical source knowledge path is:

```text
eligible cryptonewsapi source rows
    -> embedding_backfill registration
    -> vector_documents
    -> embedding_jobs
    -> embedding_worker
    -> vector_chunks with VECTOR(1536)
```

`source` backfill scans stored source articles with nonempty text. Recent ingest
uses eligible selected source rows and generated rich rows. `generated` backfill
requires source linkage. Both registration commands are idempotent and make no
provider call; the worker performs embedding calls.

#### Optional embedding registration boundary

`EMBEDDING_FRESH_START_AFTER_UTC` is independent of the existing
`PIPELINE_FRESH_START_AFTER_UTC` processing/publishing boundary. Its default is
unset/blank, which preserves existing registration eligibility. Both may use the
same approved DEV value, for example `2026-10-04 18:00:00` UTC; the example is not
a source default or an automatically configured deployment boundary. UTC
timestamps with `Z` or an explicit offset are also accepted and normalized to UTC.

When set, recent `embedding_ingest` and source/generated `embedding_backfill`
registration require the underlying `cryptonewsapi.insertDate >=` the cutoff,
including rows exactly at the boundary. Generated eligibility follows the
existing `raw_article_id` link; unresolved links and missing raw insertion times
are excluded while enabled. Selection/publication timestamps do not substitute
for raw insertion time, and all other eligibility rules remain in place.

Only registration selection changes. Application history, existing vectors and
jobs are retained; already queued jobs remain eligible for the worker. This
setting neither starts backfill nor enables vector/embedding features. Review
and record the deployed commit, effective cutoff, and corpus decision before an
authorized registration run.

Use small controlled registration waves. The limit bounds changed document/job
registrations, not total historical rows scanned; a run may traverse prior
history to find eligible changed versions:

```text
python GetNewsAPI/tasks.py embedding_backfill source 10
python GetNewsAPI/tasks.py embedding_worker 5
python GetNewsAPI/tasks.py migration_verify vector

python GetNewsAPI/tasks.py embedding_backfill source 100
python GetNewsAPI/tasks.py embedding_worker 10
python GetNewsAPI/tasks.py migration_verify vector
```

The ingest limit bounds documents considered for recent registration. For
backfill, the default 25 and maximum 1000 bound changed registrations; the
`EMBEDDING_BACKFILL_PAGE_SIZE=100` default controls each keyset read, not a total
scan/page ceiling. Begin with small runs and measure DEV rows scanned, duration,
database load, and cost behavior before approving larger registration limits.
The worker default is 5 and maximum is 100 jobs per run, with 100 chunks per job
by default. Choose each next wave only after reviewing registered/existing job
counts, completed/retryable/failed/lost claims, provider calls and spend,
dimensions, index behavior, latency, and storage growth.

`source_article` is independent candidate evidence. `coincourier_generated` is
derivative content and must never be treated as independent factual
corroboration. Generated vectors may later support internal linking, historical
context, RAG, or event continuity, but not independent confirmation.

### Stage 5: Vector Enablement

After `vector-001..003` verify and connectivity is approved, set only:

```text
VECTOR_ENABLED=true
```

Restart/redeploy, check `/ready`, then run:

```text
python GetNewsAPI/tasks.py feature_readiness
```

Vector enablement makes vector-dependent paths and the vector readiness probe
available. It does not create schema, register documents, generate embeddings,
backfill history, schedule a worker, or enable semantic shadow automatically.
Review the vector readiness entry; the overall command can remain nonzero until
later feature prerequisites are present.

### Stage 6: Embedding

Confirm the approved `openai` provider, `text-embedding-3-small` model, 1536
dimensions, `chunk-v1`, API key, vector schema, spend limit, and retry monitoring.
Then set:

```text
EMBEDDING_ENABLED=true
```

Start small:

```text
python GetNewsAPI/tasks.py config_check embedding
python GetNewsAPI/tasks.py embedding_ingest 10
python GetNewsAPI/tasks.py embedding_worker 5
```

Verify `vector_documents`, durable jobs, completed chunks, exact model/version,
1536 dimensions, native index usability, idempotent rerun/no duplicate work,
retryable versus terminal behavior, and stale/lost claim handling. Increase only
in bounded approved steps. Keep historical backfill manual.

### Stage 7: Semantic Retrieval

There is no supported semantic retrieval or calibration command in `tasks.py`.
Do not add an ad hoc production CLI. Validate implementation mechanics locally:

```text
python -m unittest GetNewsAPI.tests.test_semantic_retrieval \
  GetNewsAPI.tests.test_semantic_shadow \
  GetNewsAPI.tests.test_semantic_calibration
```

For real DEV evidence, use approved read-only DB tooling and application logs to
inspect `vector_documents`, `vector_chunks`, `embedding_jobs`, and
`semantic_shadow_assessments`. Confirm a new source query returns ranked historical
`source_article` candidates using native cosine distance and chunk evidence;
respects lookback/publication time; excludes the query document, same source
article, and generated documents from independent candidate evidence; and uses the
current embedding version. Repository tests validate mechanics, but real DEV data
is required to validate usefulness.

### Stage 8: Semantic Shadow

Only after vector schema, embedded source data, and retrieval are accepted, set:

```text
SEMANTIC_SHADOW_ENABLED=true
```

Run controlled processing. Confirm retrieval and semantic assessment evidence are
persisted and the normal pipeline continues. Failures must remain fail-open. No
semantic threshold suppresses, selects, schedules, processes, or publishes an
article, and no production semantic decision policy exists.

Collect deterministic Phase 5 evidence, semantic shadow evidence, and
human-reviewed directed article pairs from real operation. Phase 6C2C remains
blocked until sufficient real labels and evidence exist. Synthetic fixture or
calibration results are research aids, not production cutoff evidence.

### Future: RAG And Event Continuity

Historical source vectors may later support prior-event context, timeline
continuity, related-story retrieval, internal linking, and RAG. None of those is
current rollout behavior, and this runbook does not authorize implementing or
enabling it.

## DEV Acceptance Checklist

- [ ] Application DB connectivity and TLS verified
- [ ] Application schema and migration ledger verified
- [ ] Vector DB connectivity, MariaDB 11.8, and TLS verified
- [ ] Full vector schema through `vector-003` verified
- [ ] `/health` and stage-appropriate `/ready` verified
- [ ] `fetch_once` and `pipeline_once` bounded behavior verified
- [ ] Durable processing claims, retries, replay, and recovery verified
- [ ] Durable publishing identity, reconciliation, and retries verified
- [ ] Deterministic duplicate shadow evidence verified as non-blocking
- [ ] Historical source-vector sample registered and embedded
- [ ] Embedding worker dimensions, retries, idempotency, and index use verified
- [ ] Semantic retrieval ranking, time/source/provenance exclusions verified
- [ ] Semantic shadow evidence and fail-open behavior verified
- [ ] Job conflict locks and `SKIPPED_ALREADY_RUNNING` behavior verified
- [ ] Exactly one scheduler owner; no duplicate recurrence
- [ ] Stdout/stderr logs and alerts verified without secret leakage
- [ ] Web/job restart behavior verified
- [ ] Application state and vector data persist across replacement/restart
- [ ] Provider and WordPress failures are visible and bounded
- [ ] Backup identifiers and tested restore evidence recorded for both DB targets
- [ ] Disk/capacity, restart, provider, DB, job, and shadow monitoring active
- [ ] Emergency flag and scheduler disable paths rehearsed

## Release Candidate Freeze

After DEV acceptance, stop changing the release candidate. Record:

```text
git rev-parse HEAD
docker image inspect <registry-image>:<tag> --format '{{json .RepoDigests}}'
```

Sign off the exact commit, Dockerfile/dependency definition, actual image digest,
migration manifest checksums, and DEV evidence. Production uses that reviewed
source/build definition and records its resulting digest. If the platform promotes
a prebuilt digest, use the accepted digest; do not assume two builds have identical
digests. Never add production-specific application source changes. Configuration,
endpoints, secrets, project storage, and domain routing differ by environment.

## Production Preflight And Migration

DEV success does not authorize production mutation. Start production with every
rollout flag off and independently run:

```text
python GetNewsAPI/tasks.py config_check web
python GetNewsAPI/tasks.py config_check pipeline
python GetNewsAPI/tasks.py migration_plan app
python GetNewsAPI/tasks.py migration_check app
python GetNewsAPI/tasks.py migration_verify app
python GetNewsAPI/tasks.py migration_plan vector
python GetNewsAPI/tasks.py migration_check vector
python GetNewsAPI/tasks.py migration_verify vector
python GetNewsAPI/tasks.py feature_readiness
```

Production may be `pending`, `untracked_applied`, `ambiguous`, or `drift` even when
DEV is clean. Inspect it independently and never copy ledger assumptions. Record a
fresh production backup and confirmed restore capability for each target. Resolve
all blocked states through a separately reviewed plan.

Only after approval, apply and verify one target at a time:

```text
python GetNewsAPI/tasks.py migration_apply app --backup-confirmed --restore-tested
python GetNewsAPI/tasks.py migration_verify app
python GetNewsAPI/tasks.py migration_apply app --backup-confirmed --restore-tested

python GetNewsAPI/tasks.py migration_apply vector --backup-confirmed --restore-tested
python GetNewsAPI/tasks.py migration_verify vector
python GetNewsAPI/tasks.py migration_apply vector --backup-confirmed --restore-tested
```

Both repeated applies must report `NO_PENDING_MIGRATIONS`. Stop on any nonzero
result or unexpected output.

## Production Staged Activation

Use a separate approval and observation window for each stage:

1. Deploy the reviewed DEV-tested commit/build definition and record its actual
   digest, with all rollout flags off for a new production environment.
2. Verify proxy, `/health`, stage-appropriate `/ready`, logs, restart, and one
   external scheduler owner.
3. Complete independent production app preflight; reconcile or apply approved app
   migrations and verify.
4. Provision and independently preflight the private MariaDB 11.8 vector target;
   reconcile or apply approved vector migrations and verify.
5. Enable durable processing, observe claims/retries/throughput, and accept.
6. Enable durable publishing, observe identity/reconciliation/replay, and accept.
7. Enable deterministic duplicate shadow, collect non-blocking evidence, and
   accept.
8. Enable vector connectivity, verify `/ready` and feature readiness, and accept.
9. Enable embeddings; run small controlled ingest/worker batches and accept.
10. Run controlled source historical-backfill waves with verification between
    waves.
11. Enable semantic shadow only after retrieval acceptance; observe fail-open
    evidence and normal pipeline continuation.

Never enable every flag together. Never enable semantic suppression or infer a
decision threshold from shadow/calibration output.

## Rollback And Disable Matrix

Schema migrations are forward/additive. "Disable" below means stop invocations or
change a runtime flag and redeploy/restart; it never means automatic schema-down.

| Problem | Immediate safe action | Flag/schedule action | Can app continue? | Data/code action |
|---|---|---|---|---|
| Web deployment failure | Stop rollout; preserve logs; restore previous known image digest | Keep all new flags off | Previous web may continue if healthy | No schema-down; investigate before retry |
| DB migration failure | Stop all later migration/activation work | Keep schema-dependent flags off | Only paths compatible with verified schema | Inspect partial DDL; restore verified backup or use reviewed repair |
| `APPLY_SUCCEEDED_VERIFY_FAILED` | Treat as failed mutation; stop | Keep target-dependent flags off | Unrelated verified paths only | Preserve output; inspect partial effects; restore/repair |
| Durable processing problem | Stop process/pipeline schedules while assessing claims | Set `PROCESS_DURABLE_CLAIMS_ENABLED=false` only to return to legacy behavior | Web and other jobs can continue; processing is not halted by flag alone | State remains; use only reviewed claim recovery; code rollback usually unnecessary |
| Durable publishing problem | Stop publish/pipeline; inspect WP before replay | Set `PUBLISH_DURABLE_STATE_ENABLED=false` only to return to legacy behavior | Web/non-publish jobs can continue | App/WP state remains; reconcile side effects; code rollback usually unnecessary |
| Duplicate shadow/policy problem | Disable the affected observer or shared policy and restart affected processes | `DUPLICATE_ENFORCEMENT_MODE=off` stops shared assessments and suppression; `DUPLICATE_SHADOW_ENABLED=false` stops only the legacy observer | Yes; pause job/manual/API invocations to halt base work | Existing evidence remains; investigate |
| Vector problem | Stop vector-dependent jobs and semantic rollout | `VECTOR_ENABLED=false`; also stop ingest/backfill/worker schedules | Base web/pipeline can continue; `/ready` stops vector probe | Vector data remains; investigate DB/network/index |
| Embedding problem | Stop worker and registration/backfill invocations | `EMBEDDING_ENABLED=false` disables worker execution | Base app/vector storage can continue | Existing vectors/jobs remain; ingest/backfill can still register if invoked, so stop those too |
| Semantic shadow problem | Disable semantic evidence path | `SEMANTIC_SHADOW_ENABLED=false` | Yes, normal pipeline continues | Existing evidence/vectors remain |
| Scheduler overlap | Disable duplicate schedule owner; inspect duration | Keep `ENABLE_APSCHEDULER=false`; pause affected external trigger | Web and unrelated jobs continue | `SKIPPED_ALREADY_RUNNING` preserves data; investigate repeated skips |
| Provider outage | Pause affected fetch/process/publish/worker trigger; retain backlog | No universal provider flag | Web/DB paths and unrelated jobs can continue | Retry after provider recovery; no code rollback by default |

`app-005` releases/reconciles Phase 2 claimed state only. It is not a general
schema rollback. After any migration failure: stop, do not continue, inspect the
possibility of committed partial DDL, and either restore from the verified backup
or execute an explicitly reviewed repair. Do not improvise a down migration.

## Emergency Switch Consequences

| Switch set false | Actual consequence |
|---|---|
| `ENABLE_APSCHEDULER` | Stops only in-process development scheduling; external schedules are unaffected |
| `PROCESS_DURABLE_CLAIMS_ENABLED` | Uses legacy processing selection; does not halt processing or erase claim state |
| `PUBLISH_DURABLE_STATE_ENABLED` | Uses legacy publication path; does not halt publishing or undo WordPress side effects |
| `DUPLICATE_SHADOW_ENABLED` | Stops only the optional legacy duplicate observer; shared policy still follows `DUPLICATE_ENFORCEMENT_MODE` |
| `VECTOR_ENABLED` | Disables vector-dependent runtime paths and vector readiness probe; stored vector data remains |
| `EMBEDDING_ENABLED` | Worker is disabled and new vector generation stops; stored vectors/jobs remain; explicit ingest/backfill registration still requires only vector enablement |
| `SEMANTIC_SHADOW_ENABLED` | Stops new semantic assessment evidence; normal pipeline continues |

`DUPLICATE_ENFORCEMENT_MODE=off` stops shared duplicate assessments and suppression;
`shadow` retains nonblocking assessments without suppression. Restart affected
processes after changing the mode. The legacy shadow flag does not override it.

To halt base recurring work, pause the external `fetch_once` and/or
`pipeline_once` schedules. Feature flags are not substitutes for scheduler stop
controls.

## Monitoring And Networking

Monitor and alert on:

- web container health, `/health`, `/ready`, restart count, and crash loops;
- application and vector DB connection/TLS failures, lock waits, migration failure,
  verification failure, capacity, and backup status;
- fetch, pipeline, process, publish, embedding worker, WordPress, and provider
  failures plus nonzero command exits;
- semantic-shadow failures and confirmation that fail-open processing continues;
- frequency/duration of `SKIPPED_ALREADY_RUNNING` and duplicate scheduler triggers;
- embedding queue/retry/failure/lost-claim counts, provider use/spend, vector row
  growth, index behavior, and persistent-vector disk usage;
- `/data` capacity and persistence of image reuse/licensing state.

Stdout/stderr is canonical. Dokploy logs, Loki, or another DevOps-selected
aggregation product may collect it; this runbook does not mandate a vendor. File
logging is compatibility-only and defaults off.

Network contract:

```text
Internet -> Dokploy reverse proxy/TLS -> getnewsapi-dev:5000 OR getnewsapi-prod:5000
API service and one-shot jobs -> external dokploy-network -> private application MariaDB
API service and vector jobs -> external dokploy-network -> private vector MariaDB 11.8
publish jobs -> WordPress REST and WordPress DB
jobs -> approved providers and image/source HTTPS hosts
```

The application and vector DBs must not be publicly exposed by GetNewsAPI
Compose. Vector MariaDB remains private. Developer access to remote DEV must be an
intentional VPN/tunnel/firewall grant, and the immutable local container must also
receive the required route and CA mount. Restrict outbound access to approved
destinations where practical.

## Do Not Do This

- Do not run `migration_apply` before `migration_plan` and `migration_check`.
- Do not auto-baseline or adopt untracked schema.
- Do not run fresh-start scripts on an existing environment.
- Do not use `app-005` as schema rollback.
- Do not manually create GetNewsAPI-managed app/vector schema.
- Do not enable every feature simultaneously.
- Do not enable production APScheduler alongside an external scheduler.
- Do not expose MariaDB publicly.
- Do not run historical embedding backfill without a small controlled
  registration limit and DEV scan/load measurement.
- Do not treat CoinCourier-generated content as independent corroboration.
- Do not choose a semantic duplicate cutoff from synthetic calibration data.
- Do not use production as the first end-to-end validation environment.
- Do not assume `/ready` proves provider or schema readiness.
- Do not rebuild different application code for production.

## Command Quick Reference

Run direct source commands from the repository root:

```text
python GetNewsAPI/tasks.py config_check [web|fetch|process|pipeline|publish|embedding]

python GetNewsAPI/tasks.py migration_plan [app|vector|all]
python GetNewsAPI/tasks.py migration_check [app|vector|all]
python GetNewsAPI/tasks.py migration_verify [app|vector|all]
python GetNewsAPI/tasks.py migration_apply [app|vector|all] \
  --backup-confirmed --restore-tested
python GetNewsAPI/tasks.py migration_apply [app|vector|all] --allow-disposable
python GetNewsAPI/tasks.py feature_readiness

python GetNewsAPI/tasks.py job_catalog
python GetNewsAPI/tasks.py fetch_once
python GetNewsAPI/tasks.py pipeline_once
python GetNewsAPI/tasks.py process
python GetNewsAPI/tasks.py publish
python GetNewsAPI/tasks.py embedding_ingest [limit]
python GetNewsAPI/tasks.py embedding_worker [limit]
python GetNewsAPI/tasks.py embedding_backfill [source|generated] [limit]
```

The disposable apply form also requires `APP_ENV=test`,
`MIGRATION_TEST_MODE=true`, and a connected `*_test` database. The production or
persistent-environment form requires `APP_ENV=production` and both attestations.
Do not combine the safety models.

Container and Compose wrappers:

```text
docker build --tag getnewsapi:<git-sha> .
docker run --rm --env-file GetNewsAPI/.env \
  getnewsapi:<git-sha> python tasks.py <supported-command>

docker compose --env-file <sanitized-temp-env> \
  -f docker-compose.dev.yml config --quiet

docker compose --env-file <sanitized-temp-env> \
  -f docker-compose.yml config --quiet

GETNEWSAPI_RUNTIME_ENV_FILE=/secure/path/getnewsapi-runtime.env \
docker compose --env-file /secure/path/getnewsapi-runtime.env \
  -f docker-compose.yml run --rm getnewsapi-prod \
  python tasks.py <supported-command>

docker compose -f maintenance/vector/docker-compose.vector.yml up -d
docker compose -f maintenance/vector/docker-compose.vector.yml ps
docker compose -f maintenance/vector/docker-compose.vector.yml down
```

Replace `<supported-command>` with the command arguments from one of the source
forms above, omitting the host-side `GetNewsAPI/` path inside the image. The
static validation forms require the calling shell's `GETNEWSAPI_RUNTIME_ENV_FILE`
to select the same sanitized temporary file. The external runtime-file form is an
operator override; ordinary Dokploy deployment loads its generated `.env`.
Only application runtime data is injected into web and one-shot job containers;
no `VECTOR_MARIADB_*` or root/provisioning values belong there. For DEV operations,
select `docker-compose.dev.yml` and `getnewsapi-dev` instead.

## DEV To Production Promotion Checklist

### DEV

- [ ] Exact Git commit recorded
- [ ] Immutable image digest recorded
- [ ] Application schema verified
- [ ] Vector schema verified through `vector-003`
- [ ] Base pipeline verified
- [ ] Durable processing and publishing verified
- [ ] Deterministic duplicate shadow verified
- [ ] Historical source vectors sampled
- [ ] Embeddings and native index verified
- [ ] Semantic retrieval verified on real data
- [ ] Semantic shadow and fail-open behavior verified
- [ ] External scheduler, one-shot jobs, and locks verified
- [ ] Monitoring and persistence verified
- [ ] Rollback, scheduler stop, and feature-disable paths verified

### Production

- [ ] Reviewed DEV-tested commit/build definition selected; actual digest recorded
- [ ] Production configuration validated offline
- [ ] Production app/vector state independently inspected
- [ ] Fresh backup confirmed for each mutation target
- [ ] Restore capability confirmed and owner identified
- [ ] Required migrations approved, applied, and verified
- [ ] All rollout flags initially off
- [ ] One-stage-at-a-time activation approved
- [ ] Monitoring and alerts active before activation
- [ ] Rollback/incident owner identified

## Repository Work And Remote Cutover Boundary

The earlier Phase 7D/7E planning was separate from the user's later live DEV
acceptance. This contract update starts no Docker service, performs no remote
deployment, runs no remote jobs, changes no scheduler setting, copies no `/data`,
and mutates no database. The existing working Application resource stays intact
until the parallel Compose resource passes the handoff's readiness, persistence,
schedule, and routing gates. Stop the old resource only after healthy replacement
operation; retain it for observation and do not delete it immediately.
