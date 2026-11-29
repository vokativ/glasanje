# 2026 presidential-election evidence

`manifest.json` indexes the saved notices for the 2026 presidential election for diplomatic-consular missions, plus the national MFA and MDULS notices.

- `snapshots/` holds the exact bytes fetched for each source. Each file is named by `stationId` (or `national-*`). Identical snapshots are stored once, and the manifest's `snapshot` field points at the stored file.
- Each entry records `url`, `observedAt`, `snapshotFetchedAt` (when known), `snapshot`, `snapshotSha256`, `visibleEmails`, `mailtoTargets`, `submissionSentences`, and `waybackUrl` or `waybackStatus`.
- `visibleEmails` are addresses printed in the page text. `mailtoTargets` are addresses in `mailto:` links. They can differ. Both are recorded and neither replaces the other.
- `submissionSentences` are verbatim page text lines that contain an email address or a send verb. They are extracted automatically and have not been reviewed as the operative instruction.

## Verifying a snapshot

```sh
sha256sum data/evidence/2026-presidential/snapshots/<file>
```

The output must match `snapshotSha256` in `manifest.json`.

## Field notes

- `submissionSentences` is heuristic and unreviewed. See `submissionSentencesNote` in the manifest.
- `reviewedOperativeSentence` is the verbatim line naming the submission address. Set for the stations where it was checked by hand.
- `publicationDate` is the date line under the page H1, in ISO form. It is null when the page has no such line.
