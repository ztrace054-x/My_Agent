# Mission Agency Talent Dashboard

A public leaderboard for Agency Talent. It starts with the 17 supplied host records. Visitors can search, sort, filter, preview pasted raw reports, and publish updates without signing in.

## Shared database setup (long-term free option)

The API uses PostgreSQL through `DATABASE_URL`. For a long-term free database, create a Neon Free project:
1. Sign in to Neon using GitHub (no Google/Gmail login is needed).
2. Create a PostgreSQL project in a nearby region.
3. Open **Connect**, enable the pooled connection option, and copy the connection string. Keep this secret private.
4. Open the Render API service's **Environment** page and add `DATABASE_URL` with that connection string.
5. Save changes and wait for the API service to redeploy.

The API creates its table and seeds the 17 initial records on first startup. The dashboard reads from the shared API and polls for new updates every 10 seconds.

Neon Free currently includes 1 GB PostgreSQL storage, 100 CU-hours per month, and 5 GB monthly network transfer per project. Compute sleeps after 5 minutes idle and resumes on demand. Quotas can suspend compute until the monthly reset; free-tier terms may change.

## Public editing and security

No login is required by design. Anyone who can access the page can publish data. The API merges records by talent ID: matching IDs are updated and new IDs are added; omitted existing IDs are retained. This means the endpoint is intentionally public-write and should only be used if the leaderboard is meant to be editable by every visitor. Basic rate limiting is enabled.

Never expose a database connection string, Neon password, or any service-role secret in the browser or public repository.

## Deploy

- Static site: `https://mission-agency-talent.onrender.com`
- API service: `https://mission-agency-api-14tv.onrender.com`
- API health check: `/health`
