# Supabase mode (not ready)

The website was originally built to run on a Supabase cloud project plus Vercel. That path is **not ready to use** from this repository, and I'd rather say so than have you lose an afternoon:

- `supabase/schema.sql` is **out of date** compared with what the app needs today (for example anonymous checkout, the `return_unit` name parameter, the take-notification function and `admin_set_member_password` are missing from it).
- `supabase/bookings.sql` has never been run against a real PostgreSQL database.
- `api/notify-take.js` (email alerts through Resend) only works in that setup.

**Use the installer instead** ([Quick start](quick-start.md)): it runs the same website against the built-in server and is what the guides describe.

If you want Supabase support, it needs a complete, tested schema first. That's a good contribution: the app's database calls are all in `app.js`, and the self-host server in `selfhost/devserver/rpc.py` documents the exact rules the SQL functions must follow.
