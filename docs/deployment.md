# Deployment and maintenance

## Hosting and domains

The application is retired: the registration deadline for the presidential election of 27 December 2026 passed on 5 December 2026 at 24:00 (Serbian time), and every public URL redirects to the GitHub Pages project page. Cloudflare manages DNS; Firebase Hosting (project `korak-do-glasa-hosting-2026`, alias `glasanje-hosting`) answers on `korakdoglasa.org`, `korakdoglasa.com` and `korakdoglasa.rs` through apex `A` records at the Firebase address (`199.36.158.100`, DNS-only) plus the Firebase `hosting-site=` and `_acme-challenge` TXT records, and serves the redirect described below. The long-term retired state hands the redirect to Cloudflare's edge (retirement procedure below). The `.com` zone keeps its Porkbun SPF TXT record, which must not be touched.

| Domain | Public behavior |
| --- | --- |
| [korakdoglasa.org](https://korakdoglasa.org/) | HTTP 302 to the GitHub Pages page (Firebase Hosting redirect; Cloudflare edge redirect once the retirement procedure below is applied) |
| [korakdoglasa.com](https://korakdoglasa.com/) | Same as `.org` |
| [korakdoglasa.rs](https://korakdoglasa.rs/) | Same as `.org` |
| [коракдогласа.срб](https://коракдогласа.срб/) | Cloudflare edge redirect (HTTP 302) straight to the GitHub Pages page via the account Bulk Redirect list `korakdoglasa_retired` (one hop, no detour through `.com`). Firebase does not support the Cyrillic domain; the zone keeps one proxied placeholder `A` record (`192.0.2.1`, originless). The zone Single Redirect rule that pointed at `https://korakdoglasa.com` has been deleted, since Single Redirects run before Bulk Redirects. |

Redirects must stay 302, never 301, so browsers never pin them. The account-level Bulk Redirect list `korakdoglasa_retired` and its account redirect rule are the edge mechanism for retiring the domains. GitHub Pages serves the `/docs` folder of the `master` branch (landing page `docs/index.html`, `.nojekyll`, https://vokativ.github.io/glasanje/).

`firebase.json` publishes the tiny `retired/` directory (only `retired/sw.js`) instead of `dist/glasanje`, and redirects every path except `/sw.js` to `https://vokativ.github.io/glasanje/` with 302 (a `regex` redirect, since Firebase redirects take priority over static files and RE2 has no negative lookahead; the `*.web.app` hostname redirects too). `retired/sw.js` is a kill-switch: returning visitors have the application service worker registered. Navigations already pass the redirect through (network-first), but a worker update check refuses a redirected script, so `/sw.js` must stay a real file for the old worker to be replaced by one that deletes all caches, unregisters itself and reloads open pages. Keep the exclusion for as long as the redirect exists. `firebase deploy --only hosting` publishes exactly `retired/sw.js` plus the redirect and header rules; no build step is needed.

Current state: the three Latin hostnames are already on the account Bulk Redirect list `korakdoglasa_retired` (302, subpath matching, include-subdomains, path and query preservation off, target `https://vokativ.github.io/glasanje/`), together with the `.срб` punycode hostname. These items are inert while the apex `A` records stay DNS-only at Firebase, because traffic never reaches Cloudflare. The apex `A` records are at TTL 60. The remaining step is to point each Latin apex `A` record (`korakdoglasa.org`, `.com`, `.rs`) to `192.0.2.1` proxied. That moves the redirect to the edge and takes Firebase off the path, so the kill-switch stops reaching visitors. Do this on or after 2026-12-21, once returning visitors' service workers have had time to update, and check each host (http and https, deep path with query: one 302 to Pages). Rollback: restore the apex `A` record to `199.36.158.100`, DNS-only; TTL 60 makes this fast. Keep accounts, credentials, DNS verification values and project selection in ignored local `OPERATOR.md` and `.firebaserc`; use [OPERATOR.md.example](../OPERATOR.md.example) on a fresh machine.

The domains are the long-term risk: renewal lapses, nameserver drift away from Cloudflare, or a changed Pages URL (renamed repo, changed Pages source) would break the redirects without any alert. Keep auto-renew on at each registrar and consider a free uptime monitor on the four hostnames.

Email is not configured on these domains. Possible hardening to consider later, none of it done yet: a null MX (`0 .`), `v=spf1 -all` and a `_dmarc` record with `p=reject` on every zone, which stops others spoofing the domains. Confirm nobody sends mail as `@korakdoglasa.com` before replacing its Porkbun SPF record.

While the application is live, `firebase.json` must publish `dist/glasanje` with SPA rewrites and cache/security headers and no `redirects`. Vite builds from root `index.html`. `predev` and `build` generate ignored `public/pracenje/` resources from the maintained `content/follow-up/` package; those files are copied directly to Hosting, so Firebase serves them before the SPA rewrite. `public/sw.js` fetches `/pracenje/` from network without storing it in Cache Storage. Publishing raw repository files is not a working deployment.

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

- **Revive the domains first.** For each of `korakdoglasa.org`, `.com` and `.rs`: re-point the apex `A` record to the Firebase address (DNS-only), re-verify the custom domain in Firebase (new `hosting-site=` and `_acme-challenge` records as generated), and remove the hostname from the Bulk list `korakdoglasa_retired` (or disable its redirect rule). Firebase does not support the Cyrillic domain, so `.срб` stays an edge redirect: replace its Bulk list item with a zone Single Redirect (302) to `https://korakdoglasa.com/`. In `firebase.json` remove the `redirects` block, set `public` back to `dist/glasanje` and restore the SPA `rewrites` and the `/assets/**` and `**/*.md` header rules (see git history); do not leave the redirect in place while the application is live. Then restore the application service worker by deploying a normal build: `public/sw.js` has a new byte content, so visitors still holding the kill-switch (which unregistered itself) simply register it afresh. Never use 301.
- Verify the official form, election date, registration deadline and source links. Do not relabel old notices as current: stamp each maintained `electionNotice` with its `electionId` (and each `not-published` decision with `electionNoticeElectionId`), and update `CURRENT_ELECTION_ID` in both `src/lib/deadline.ts` and `scripts/election_contact_common.py`. Older notices stay in the data but are not published. Approved recipients carry over with their original provenance; replace one only through the normal review for the new election ID.
- Review `src/lib/deadline.ts`, `src/lib/missionInquiry.ts`, export/invitation copy, README and election ID/year in commands and provenance.
- Update versioned template references in `src/lib/pdf.ts` and `public/sw.js` together. Render every PDF page to check coordinates, glyphs and attachments; review public-asset cache versioning.
- Refresh all three MFA directory categories deliberately. Preserve stable IDs, parent/dependent relationships, separate consulates and office exceptions.
- Review recipients/notices with [maintained decisions](recipient-decisions.md). Preserve real source dates and recipient authorization; rollover must not silently downgrade coverage.
- Repeat the [testing matrix](testing.md) using current data, choosing partial/unconfirmed examples dynamically.
- Update procedures as commands/dependencies change. Remove superseded prose and unreferenced assets after checking continuing use; Git history retains old implementations.
