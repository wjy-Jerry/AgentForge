# AgentForge v1.0 release readiness

The verified stable snapshot is `v1.0.0-rc1` at `65a117c35b1154dff2771fb42a6bb1190b8575f3`. The requested independent public repository and GitHub Release are on hold. The upstream hackathon repository, the current fork, and local historical branches remain available.

## Public distribution review

- The existing repository is a public GitHub fork of the team project. The fork, upstream default branch, and reachable local history supplied no project-level license or independent redistribution grant. Multiple historical contributor identities appear in the stored commits. GitHub's permission to view and use its fork feature does not establish permission to move all contributors' history into an independent repository. [Existing fork](https://github.com/wjy-Jerry/2026CityUDGHackathon) · [Upstream project](https://github.com/Tanlx473/2026CityUDGHackathon) · [GitHub licensing guidance](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository)
- Reachable history includes author metadata and tracked internal model configuration. The match paths were `docs/phase5-repository-agent.md`, `docs/phase6-evaluation.md`, `docs/phase8-release.md`, and `docs/v11-performance.md`. The sweep found zero configured secret-value matches and zero common credential signatures in 490 Git blobs and 129 previously prepared delivery objects. A follow-up redaction commit would leave the earlier values in the published Git objects.
- Visual inspection covered the existing checkpoint and memory screenshots. They show run identifiers, public source revision, and measured counts. The displayed content showed no login details or internal model endpoint. Publication review still needs to cover any additional asset selected for a future release.
- Third-party dependency and architectural attribution is already recorded. These licenses address the referenced libraries and do not grant distribution rights for the team project itself. [Dependency and contribution boundary](phase8-components.md)

Before creating an independent public repository, record the relevant rights holders' redistribution permission and the selected project license, approve the public attribution and author-metadata treatment, and decide how to publish approved history and evidence without exposing internal configuration. The original development refs can remain local while that decision is resolved.

## Stable materials available locally

- The English README, Quick Start, and Mermaid architecture were already frozen in `65a117c`. Use `git show 65a117c:README.md` for the exact release copy. The two existing screenshots cover the checkpoint and repository memory views. [Checkpoint image](release-assets/AgentForge-checkpoint-approval.png) · [Memory image](release-assets/AgentForge-memory-evidence.png)
- The Phase 8 release report contains measured comparative outcomes and reproduction commands. The local evidence archive and Git Bundle remain the stable handoff. [Phase 8 release report](phase8-release.md) · [Verified project facts](verified-project-facts.md)
