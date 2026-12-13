# Mission Agency Talent Dashboard

Static dashboard for the 17 host records. Paste updates merge by ID: matching IDs are updated and new IDs are added; talents not included in a later paste are kept.

For shared public updates, create a free Supabase project, run `supabase/schema.sql` in SQL Editor, and put the Supabase Project URL and anon/public key in the config block at the start of `index.html`. Never use the service_role key. Public writes are intentionally enabled, so any visitor can overwrite or add data.
