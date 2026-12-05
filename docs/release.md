# Component releases

This checkout publishes the SDD engine and provider-neutral assurance interfaces.
Consumers select an immutable `sdd-v*` tag rather than `main` or the repository's
newest release. The AIAL implementation and releases are planned, not available.

| Component | Version source | Tag | Artifact |
| --- | --- | --- | --- |
| SDD | `pyproject.toml` | `sdd-vVERSION` | Python wheel, source archive, checksums |

## Automatic patch releases

Every push to `main` (normally a merged PR) starts `Release SDD`. The workflow
queues merges without canceling older releases, selects the next unused patch
version in the major/minor series declared by `pyproject.toml`, and prepares a
release-only commit whose sole parent is that exact source commit. For example,
with base `0.9.0` and no public tags, the first automatic release is `sdd-v0.9.1`;
the next merge produces `sdd-v0.9.2`. Minor or major changes require a reviewed
change to the base version and compatibility contracts.

The release commit updates the package, module, skill, both plugin manifests,
lockfile and changelog together. It is attached to the release tag; the bot never
pushes a version-bump commit to `main`. Development checkouts therefore retain
the reviewed base version. `Source-Commit` in the release commit and changelog
records which merge was released. Only release metadata may differ from that
source. The normal GitHub token is sufficient; no personal access token or
branch-protection bypass is needed.

An uploaded Git bundle transfers the exact prepared release commit to all
validation and publication jobs. Formatting, lint, typing, license headers,
assets, installer dry run, package builds and the full Python 3.11–3.13 suite
must pass on that commit before the workflow pushes its annotated `sdd-v*` tag.
It builds the wheel/source archive and checksums, uploads them to a draft GitHub
release, and publishes only after all uploads succeed. These checks run inside
the release workflow, independently of the ordinary CI workflow.

The workflow publishes in the same run that creates the tag: GitHub suppresses
new push-triggered runs for tags created with `GITHUB_TOKEN`. No recursive run
or separate maintainer action is needed.

## Retry and manual recovery

Rerun a failed `Release SDD` workflow from its original run. If the tag was
already pushed, preparation finds the release for that source and reuses the
same version and commit. Draft releases resume their uploads; an already
published release and its assets are preserved. Automatic retries of an older
source are rejected once a newer source has been tagged, preventing a stale
retry from becoming the newest patch release. Rerun the newer workflow instead.
A failure before tagging leaves
no published version reserved. Never move, delete or reuse a published tag.

Manual `sdd-v*` tag pushes remain supported. The tag must match the package
version and point either to `main` history or to a version-only release commit
whose source belongs to `main`. They run the same validation and publication
jobs. A correct release is fixed by publishing the next version, not replacing
an existing release.

GitHub queues up to 100 pending runs in this release concurrency group. Queue
saturation or a failed/canceled workflow requires maintainer recovery; this is
not a guarantee that failing source changes will be published. Publication still
requires the approval/setup described in [publication readiness](publication.md).
Enable this automation only after those prerequisites are satisfied; merging
this workflow starts the first automatic patch release.

## Planned AIAL releases

There is no AIAL release command or workflow in this checkout. Before enabling
one, a reviewed implementation must supply its own version metadata, acceptance
tests, reproducible artifact builder, and release workflow. Reserve `aial-v*`
for that future component; do not publish placeholder tags.

The intended model keeps component releases independent. A future AIAL-only
release must not increment the SDD package version or trigger SDD consumer
updates. Assurance interfaces in the current Python package remain part of the
SDD package's compatibility contract.

Do not move or reuse a published tag. Correct a release by publishing the next
version of that component only.

## Core dependency changes

Routine dependency-update bots are intentionally disabled in this repository.
The core is consumed through immutable component releases, so dependency changes
must be proposed deliberately, reviewed with their compatibility impact, pass the
complete required CI matrix, and ship in a new `sdd-v*` release. Do not add a Dependabot or general-purpose Renovate schedule that
can create or auto-merge dependency changes independently of that release process.

## Consumer updates

Each consumer combines a compatibility range with one exact component tag.
For example, Acme SDD accepts `>=0.9,<0.10` and pins `sdd-v0.9.0`. Its Renovate
configuration extracts versions only from tags matching `^sdd-v`, updates the
runtime contract, Git source tag, and lockfile together, and ignores every
`aial-v*` release.

Compatible SDD patch updates may auto-merge only after the consumer's complete
required CI and branch protections pass. Minor or major compatibility changes
require an explicit compatibility-range update and owner review.
