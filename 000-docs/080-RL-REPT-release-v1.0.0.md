# CAD workstation v1.0.0 release report

The v1.0.0 release was published on 2026-12-06 UTC. It is a major upgrade from v0.12.0. The bundled Gemini and Vertex planners and their installation extras were retired. Drawing analysis and explicit edits run offline. The Docker Compose workstation runs at localhost and requires no domain. [Release and migration notes](https://github.com/jeremylongshore/cad-ai-agent/releases/tag/v1.0.0)

## Provenance

The maintainer approved base `3c624d0e26823399460258ab127a6098fc6cde68` at 06:52:16 UTC on December 6, 2026. The changeset included 219 commits since the previous tag before release preparation. PR #315 landed on that base. Its squash commit `f2b9cf3db195d68a572a86f34888f27d175513e7` has the exact tested tree `ef4989916414e7ea999f8832c36438c741279cb5`. Local signature verification succeeded for annotated SSH-signed tag object `b1c26b5b211681bb3508b800fd79e26d99edc681`. The remote tag peels to the same release commit. [Release PR](https://github.com/jeremylongshore/cad-ai-agent/pull/315) · [Release commit](https://github.com/jeremylongshore/cad-ai-agent/commit/f2b9cf3db195d68a572a86f34888f27d175513e7)

## Verification

| Check | Result |
|---|---|
| Python release candidate | 5,011 tests and six subtests passed. Coverage was 94.80%. All 41 documented classifier gaps remained expected failures. Zero ordinary skips. |
| Drawing trials | All 34 sourced-drawing E2Es and all 20 benchmarks passed. The original unreadable VIEWPORT fixture returned exit 2, empty stdout and a drawing diagnostic. |
| Browser and persistence | Four compiled Chromium journeys passed. The reopened DXF and the original seed both hashed to `f458d7807ee27b707f4447fa13b16d44fa8de4976004c0354f4c6fcf9ebc5d38` after both containers were replaced. Screenshots, traces and service logs were retained. |
| User examples | Fresh installations exported the office example. The slab yielded 1,200 ft² gross, 80 ft² deducted and 1,120 ft² net. Desktop open, apply and export passed. |
| Security and packaging | Dependency and candidate secret scans passed. Both distributions contain the matching changelog and license. The tagged artifacts passed archive inspection and strict Twine checks. |

The release PR passed 17 GitHub checks. Its benchmark job runs on pushes to main, where it passed after the merge. The Windows release job installed the tagged build, checked DXF and DWG associations, opened a quoted drawing path, preserved its source bytes, and uninstalled the editor. [Main CI](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/47622590055) · [Seeded browser CI](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/47622202443) · [Tagged Python build](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/47622610632) · [Windows installer verification](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/47622610628)

## Distribution

The public GitHub asset downloads matched the published SHA256SUMS. A clean Python 3.12 installation from the public wheel reported 1.0.0 and exported the packaged office example.

| GitHub asset | Bytes | SHA-256 |
|---|---:|---|
| cad-dxf-agent-setup-1.0.0.exe | 79,402,213 | `71668cb8029c2931ae982aeddf4e0f350667a5a8f7268eda186d755c671d85d7` |
| cad_dxf_agent-1.0.0-py3-none-any.whl | 415,668 | `e55726cc3e88a58cc553242d7763a8c1c50d8720cc55a690346bf55a08c0262c` |
| cad_dxf_agent-1.0.0.tar.gz | 358,497 | `10c6f4e09236f8dd77ae0124f7426cb4abc0a8466d8aa886e58c113e9e088de8` |
| SHA256SUMS | 292 | `37de12a797de4154098f726bcda79adb8e5efd900c72726420620d47fb5567fa` |

PyPI publication is blocked. The publish job built the package and verified its import. PyPI accepted the GitHub identity token and returned `invalid-publisher` because it found no matching publisher. The public version endpoint returned HTTP 404. The PyPI account owner must add a pending GitHub publisher for project `cad-dxf-agent`, owner `jeremylongshore`, repository `cad-ai-agent`, workflow `publish-pypi.yml` and environment `pypi`. Rerun the existing publish job after registration, compare both PyPI file digests with the release, and install version 1.0.0 in a fresh environment. [Publish job](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/47623269967) · [PyPI pending-publisher instructions](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)

The public plugin installation instructions use the complete release commit. Python 3.12 installed that Git revision in an empty environment, exported the office sample and showed both quantity-review commands. [Marketplace update](https://github.com/jeremylongshore/tons-of-skills-marketplace/pull/1919) · [Original submission](https://github.com/jeremylongshore/tons-of-skills-marketplace/pull/1340)

## Remediations and recovery

The candidate audit found that the API container lacked the changelog needed to build the wheel and that a legacy viewport decoder exception escaped from the CLI. Both fixes and their regression checks landed in the release PR. Fixtures were verified by SHA-256 before the final suite ran. Beads records `cad-dxf-agent-ydv` and `cad-dxf-agent-l83` hold the remediation and release evidence.

For a workstation rollback, export drawings and back up the workstation data volume before changing versions. For Windows, uninstall the editor and reinstall a previously verified installer. For Python, use a separate environment for a previous release. Preserve the published tag and package hashes. If a distributed file needs correction, ship a new patch version and identify the affected artifact in its release notes.
