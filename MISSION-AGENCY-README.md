# Mission Agency Talent Dashboard

Static dashboard for the 17 host records. Search, sort, talent level filter, reset, refresh, raw data preview/publish, and JSON backup are included.

## Free shared updates
The page works in local preview mode until a free Supabase project is connected. Create a Supabase project, run `supabase/schema.sql` in SQL Editor, then replace the empty `supabaseUrl` and `supabaseAnonKey` values near the start of the script in `index.html`. Use only the Supabase anon/public key, never service_role. The SQL policies deliberately allow public read and write: any visitor can replace the leaderboard.

## Deploy
This is a static HTML site. It can be hosted on a free static-site plan. Public updates require Supabase; without it, the browser stores updates locally only.
