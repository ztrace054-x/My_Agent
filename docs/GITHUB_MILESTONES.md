# MY_AGENT Git milestones

The source ZIP was requested as `MY_AGENT_Phase10A_Web_UI_Prototype(1).zip`. Verification used the retained copy named `MY_AGENT_Phase10A_Web_UI_Prototype.zip`. Its SHA-256 matches the supplied value exactly, `b4c6c2072b434e89ebfb603c4bf1bb6bd4b7d706acaecc4f7f635f8ffbe7ac77`.

| Milestone | Original commit | Original tree | Branch | Annotated tag |
|---|---|---|---|---|
| Phase 08A | 6f157970102422e3836ef621da0a11b5db4aee5b | 996c0f7a48a14c4a8a9b44f3151d0e1569e27b31 | phase08a-fixed | v0.8a-fixed |
| Phase 09B snapshot | ccc5aafef50bdae162ff6663b2f25cdc876da5b9 | fea40145fb79922109d67c8f7b5cbff39d111037 | phase09b-snapshot-import | v0.9b-candidate |
| S001-01 correction | ec906a91ec1cac33171bb576daecab1789cdb354 | 83e5d1b009e5b5607542a2397a829b15864d9fd5 | phase09b-s001-01-fixed-import | v0.9b-s001-01-fixed |
| Phase 10A UI | 675f90fe226260565008a23aa30a13f521c84508 | 2a64307d44ffa4db395bf45b607cbf77a6a179f3 | phase10a-web-ui-import | v0.10a-ui-prototype |

The 09B snapshot is a Git root. S001-01 has the 09B snapshot as its sole parent, and Phase 10A has S001-01 as its sole parent. The available history establishes no Git parent relationship between Phase 08A and the snapshot. The 08A object was checked separately against the retained Phase 08A bundle.

The ZIP passed its CRC check. Separately, git bundle verify accepted evidence/phase10a.bundle in an empty repository and reported complete history. The inherited top-level SHA256SUMS.txt verified 81 of 83 entries. README.md and docs/CHANGELOG.md failed their inherited digests. Both entries and the original commits are preserved. These checks establish archive and object identity. They do not authenticate upstream authorship.

## Engineering reports

- [Phase 10A UI implementation report](reports/MY_AGENT_Phase10A_UI_Implementation_Report.md)
- [S001-01 corrective implementation report](reports/MY_AGENT_S001-01_Corrective_Implementation_Report.md)

Documentation lives on github-milestones-docs, a separate descendant of the Phase 10A commit. The three import branch tips retain their original IDs. Remote publication requires an authenticated ref inventory and read-back. Local verification alone does not establish GitHub publication.
