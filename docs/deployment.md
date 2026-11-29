# Deployment and maintenance

## Hosting and domains

Cloudflare manages DNS for the public domains and answers all four retired domains itself with a single account-level Bulk Redirect. GitHub Pages is enabled and serves the `/docs` folder of the `master` branch (landing page `docs/index.html`, `.nojekyll`, URL https://vokativ.github.io/glasanje/). The retirement landing page is maintained in `docs/index.html`. Firebase Hosting is not in the public DNS path; the Firebase project is kept only for its release history and so that its `*.web.app` hostname still redirects (`firebase.json` no longer carries a catch-all redirect: once deployed, the `*.web.app` hostname serves the application).

After the 2026 election cycle (25 October 2026) the public domains are retired. Each zone has one proxied placeholder `A` record (`192.0.2.1`, originless; a DNS-only record would time out because nothing answers at that address). The Cloudflare account-level Bulk Redirect list `korakdoglasa_retired`, referenced by one account-level redirect rule, matches all four hostnames and answers HTTP 302 to the Pages landing page for every path:

| Domain | Public behavior |
| --- | --- |
| [korakdoglasa.org](https://korakdoglasa.org/) | Cloudflare edge redirect (HTTP 302) to `https://vokativ.github.io/glasanje/` |
| [korakdoglasa.com](https://korakdoglasa.com/) | Same |
| [korakdoglasa.rs](https://korakdoglasa.rs/) | Same |
| [коракдогласа.срб](https://коракдогласа.срб/) | Same; list source is the punycode name `xn--80aaake8abkwdst.xn--90a3ac/` (a Unicode name never matches) |

The list items use 302, subpath matching and include-subdomains on, and path and query preservation off, so deep links such as `/status` land on the landing page instead of 404ing under `/glasanje/`. Keep the target's trailing slash. Redirects must stay 302, never 301: an earlier 301 from the `.срб` domain to `.com` may still be cached in some browsers, so keep `.com` redirecting for as long as `.срб` matters. Single Redirect rules in a zone run before Bulk Redirects and would override the list, so do not leave zone-level redirect rules on these hostnames.

For complete rationale and lifecycle details, see [docs/retirement.md](retirement.md).
All four use Cloudflare nameservers; the Cloudflare account owns the DNS records, the Bulk list and the redirect rule. The `_acme-challenge` and `hosting-site=` TXT records are Firebase leftovers that are harmless to keep. Do not touch the SPF TXT record on `korakdoglasa.com`. Keep accounts, credentials, DNS verification values and project selection in ignored local `OPERATOR.md` and `.firebaserc`; use [OPERATOR.md.example](../OPERATOR.md.example) on a fresh machine.

The domains are the long-term risk: renewal lapses, nameserver drift away from Cloudflare, or a changed Pages URL (renamed repo, changed Pages source) would break the redirects without any alert. Keep auto-renew on at each registrar and consider a free uptime monitor on the four hostnames.

Email is not configured on these domains. Possible hardening to consider later, none of it done yet: a null MX (`0 .`), `v=spf1 -all` and a `_dmarc` record with `p=reject` on every zone, which stops others spoofing the domains. Confirm nobody sends mail as `@korakdoglasa.com` before replacing its Porkbun SPF record.

When the application is live, `firebase.json` serves `dist/glasanje` with SPA rewrites and cache/security headers. Vite builds from root `index.html`. `predev` and `build` generate ignored `public/pracenje/` resources from the maintained `content/follow-up/` package; those files are copied directly to Hosting, so Firebase serves them before the SPA rewrite. `public/sw.js` fetches `/pracenje/` from network without storing it in Cache Storage. Publishing raw repository files is not a working deployment.

Direct Markdown responses require `text/markdown; charset=utf-8`. Firebase headers and Vite development/preview middleware supply that header; verify decoding in the browser as well as response bytes. A working HTML guide does not prove the raw agent document is correctly decoded.

## Release procedure

1. Read `AGENTS.md`, verify the Firebase project/alias and confirm deployment scope. The follow-up guide is not a new hosting service and needs no DNS cutover. Keep `.firebaserc`, credentials and `OPERATOR.md` ignored.
2. Obtain the last deployed public dataset from a verified release snapshot or live application artifact. Record URL, fetch time and hash in a local release directory. Fetch the current HTML and its referenced bundle, not an assumed old filename; preserve the dataset extracted from that artifact. Neither the branch nor an arbitrary local build establishes what is deployed.
3. Run `bun run build:data`. Compare every stable station ID: removals, old/new email, old/new approval, resolved non-resident entries and total usable recipients. Report distinct-country counts separately. Follow the exact loss gate in `AGENTS.md`; a gain elsewhere cannot offset a loss. A follow-up-only release still requires this gate. Stop on missing baseline or unauthorized loss.
4. Run relevant [testing checks](testing.md), then `bun run build`. The build generates the complete follow-up HTML/Markdown/JSON from maintained content; never manually copy or edit generated `public/pracenje/` files. Check initial HTML, raw Markdown charset, disclosures, provider handoffs and active-draft behavior. Keep logs, screenshots, rendered PDFs and baseline snapshots in ignored `tmp/`, not `public/` or maintained docs.
5. Deploy the checked build to the verified target:

```bash
firebase deploy --only hosting --project YOUR_VERIFIED_PROJECT_OR_ALIAS --non-interactive
```

If the CLI reports expired or invalid authentication, stop that deployment and report the exact error. Do not start an interactive login on an unattended machine. Local documentation, tests, commits and pushes can still be completed; deployment remains pending until the maintainer restores access. Do not mark a failed deployment as a new verified release baseline.

6. Fetch live HTML and referenced assets from the Firebase hostname and public domain; compare their bytes or hashes with the local build. Fetch `/`, `/status`, `/pracenje/`, `/pracenje/latin/`, `/pracenje/agent.md`, every linked JSON/Markdown resource and both template Markdown variants. Confirm direct content and `text/markdown; charset=utf-8`, not a 200 response containing the SPA shell. Browser-check both scripts, manual/template/source disclosures, copying, provider handoffs, country continuation and resource readiness. Prefilling or mode selection alone does not verify the agent's case-handling behavior; use the separate [follow-up checks](testing.md#follow-up-service).
7. Recheck domains/redirects after hosting changes. Record the deployment result, verified public asset identity, recipient comparison and unresolved assistant/source limitations in the commit/PR or ignored local release record.

Keep a verified snapshot of the latest successful release until its replacement is independently verified. Save its public country/station dataset, fetched HTML/bundle and provenance together; this is the next deployment's preservation baseline, not evidence that each election contact remains current.

### Post-deadline cutover release safety rules

- **Never run `firebase hosting:disable`**: Disabling hosting serves an unhelpful English 404 error ("Site Not Found"), breaks citizen trust, and takes down the `/status` embassy contact directory. The cutover is managed in the application and edge caching.
- **Do not alter Cloudflare DNS or proxy settings on deadline night**: Avoid toggling proxy status, introducing edge redirects, or caching 301s.
- **Freeze `public/sw.js` byte-for-byte on deadline night**: No service-worker changes during the cutover. Its normal update waits for controlled clients to close before activating, so it does not force-reload an open memory-only registration draft. Verify this lifecycle with a returning profile before any planned worker change.
- **Soak period and deployment freeze**: Deploy the deadline release 24–48 hours ahead of the deadline (`TARGET_DEADLINE_MS`, currently `2026-12-05T23:00:00Z`) and freeze deployments from about 48 hours before it until after the deadline so visitors receive a thoroughly soaked build.
## Domain maintenance

For each domain inspect authoritative nameservers, the proxied placeholder record, the Bulk Redirect list and rule, and the HTTP response (one 302 hop to the Pages URL, for `http` and `https`, with a deep path and a query string). Local resolvers can cache the previous record for minutes; test against the Cloudflare edge IP with `curl --resolve` to confirm. When the application is live again, also check HTTPS certificates, application assets and `/status`.

For new or repaired custom domains use the current [Firebase procedure](https://firebase.google.com/docs/hosting/custom-domain) and exact generated records. Preserve unrelated mail and verification records. Inspect existing [Cloudflare proxy status](https://developers.cloudflare.com/dns/proxy-status/) rather than toggling it by assumption. Normal application releases need no DNS change.

## Preparing for another election

- **Revive the domains first.** For each of `korakdoglasa.org`, `.com` and `.rs`: re-point the apex `A` record to the Firebase address (DNS-only), re-verify the custom domain in Firebase (new `hosting-site=` and `_acme-challenge` records as generated), and remove the hostname from the Bulk list `korakdoglasa_retired` (or disable its redirect rule). Firebase does not support the Cyrillic domain, so `.срб` stays an edge redirect: replace its Bulk list item with a zone Single Redirect (302) to `https://korakdoglasa.com/`. The `redirects` block has already been removed from `firebase.json` for the presidential election; do not reintroduce it while the application is live. Never use 301.
- Verify the official form, election date, registration deadline and source links. Do not relabel old notices as current: stamp each maintained `electionNotice` with its `electionId` (and each `not-published` decision with `electionNoticeElectionId`), and update `CURRENT_ELECTION_ID` in both `src/lib/deadline.ts` and `scripts/election_contact_common.py`. Older notices stay in the data but are not published. Approved recipients carry over with their original provenance; replace one only through the normal review for the new election ID.
- Review `src/lib/deadline.ts`, `src/lib/missionInquiry.ts`, export/invitation copy, README and election ID/year in commands and provenance.
- Update versioned template references in `src/lib/pdf.ts` and `public/sw.js` together. Render every PDF page to check coordinates, glyphs and attachments; review public-asset cache versioning.
- Refresh all three MFA directory categories deliberately. Preserve stable IDs, parent/dependent relationships, separate consulates and office exceptions.
- Review recipients/notices with [maintained decisions](recipient-decisions.md). Preserve real source dates and recipient authorization; rollover must not silently downgrade coverage.
- Repeat the [testing matrix](testing.md) using current data, choosing partial/unconfirmed examples dynamically.
- Update procedures as commands/dependencies change. Remove superseded prose and unreferenced assets after checking continuing use; Git history retains old implementations.
