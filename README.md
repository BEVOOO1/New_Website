# Bavly Badr Portfolio — v13

A personal portfolio CMS built with vanilla HTML/CSS/JS, Supabase, and protected
Vercel admin functions. Configure the deployment as described below before
using the admin panel in production.

---

## Files

| File | Purpose |
|------|---------|
| `index.html` | Homepage with animated canvas background |
| `about.html` | About page with education, project context, and tools explored |
| `design.html` | Church design gallery with lightbox & skeletons |
| `video.html` | Video works — full-screen modal player |
| `violin.html` | Violin performances — full-screen music player with Canvas visualizer |
| `projects.html` | Software projects with PDF/link support |
| `competitions.html` | Competitions & initiatives |
| `blog.html` | Blog with rich-text post reader |
| `admin.html` | Admin CMS — **Google OAuth protected** |
| `shared.css` | Global design system |
| `shared.js` | Canvas, nav, reveal, lazy loading, utilities |
| `icons.js` / `icons.svg` | Allow-listed Lucide icon renderer and local SVG sprite |
| `LICENSES/LUCIDE.txt` | Lucide icon licenses |
| `db.js` | Supabase REST layer + image compression + 30s cache |
| `robots.txt` | Crawler rules; keeps the admin route out of discovery |
| `sitemap.xml` | Clean public URLs for search engines |

The site serves its Lucide icons locally; dynamic icon names are restricted to
the bundled symbol allow-list. The copied Lucide license file includes the
applicable ISC and MIT notices.

---

## Google Authentication and Vercel Setup

The admin API verifies Google ID tokens server-side and issues a signed,
HttpOnly, Secure, SameSite=Strict cookie. Admin writes and uploads require that
cookie; the service-role key is never sent to the browser. The production admin
API requires Vercel Functions and HTTPS.

1. In Google Cloud Console, create or select a **Web application** OAuth client.
   Add the production domain under **Authorised JavaScript origins**.
   If you create a new client, update `GOOGLE_CLIENT_ID` in `admin.html` to
   match the Vercel environment variable.
2. Set these Vercel environment variables for Production (and Preview if
   needed):
   - `SUPABASE_URL`
   - `SUPABASE_SERVICE_ROLE_KEY` — server-side only; never put this in HTML or
     `db.js`
   - `GOOGLE_CLIENT_ID` — must match the public client ID in `admin.html`
   - `ADMIN_EMAIL` — the single Google account allowed to administer the site
   - `ADMIN_SESSION_SECRET` — at least 32 characters; generate one with
     `py -c "import secrets; print(secrets.token_urlsafe(48))"`
   - `ADMIN_ALLOWED_ORIGINS` — comma-separated exact origins, e.g.
     `https://yourdomain.com,https://bavlybadr.vercel.app` (no trailing slash)
3. Run `supabase-setup.sql` in the Supabase SQL Editor. It retains public
   content reads but removes the previous anonymous write and audio upload /
   delete policies. Apply it to the live project before relying on the new
   server API.
4. Deploy this project to Vercel over HTTPS. Vercel installs the Python
   function dependency from `requirements.txt`.

The email allowlist is configured only with `ADMIN_EMAIL` in Vercel. The
browser-side client ID is public, but must be the same ID as the server value.
Do not host the production admin on GitHub Pages or another static-only host:
those hosts do not run the protected `/api/admin/*` functions.

---

## Before Publishing Checklist

1. Configure the Vercel environment variables listed above.
2. Set `ADMIN_EMAIL` to the intended Google account.
3. Add your photo as `myimage.jpg` in the same folder as the HTML files
4. Update name, bio, GitHub/Facebook links in `index.html`
5. Add your live domain to Google OAuth authorised origins and `ADMIN_ALLOWED_ORIGINS`
6. Add a `favicon.ico` (optional but recommended)

---

## Deployment

The public pages are static HTML, but protected CMS writes and uploads use
Vercel Python Functions. Deploy the production site to Vercel:

| Platform | How |
|----------|-----|
| Vercel | Connect the repository, configure the environment variables above, and deploy |

After deploying, add the production URL to the Google OAuth authorised
JavaScript origins and to `ADMIN_ALLOWED_ORIGINS`.

---

## Storage (Supabase)

All content lives in Supabase (PostgreSQL + Storage):

- Tables: design, video, violin, competitions, blog, projects
- Images and audio are stored in public Supabase Storage buckets (10MB images,
  50MB audio); the admin API issues short-lived signed upload URLs only after
  authenticating the admin session
- Images auto-compressed to WebP at max 900x900px / 78% quality
- 30-second in-memory cache — panel switching is instant on repeat visits

### Copy Supabase Storage files to Filebase

The migration script copies files from the Supabase `images` and `audio`
Storage buckets to Filebase S3-compatible storage. It downloads a local copy
to `supabase-downloads/` and uploads each object under the same bucket-name
prefix in the configured Filebase bucket. The Supabase database and its
stored URLs are not changed, and source files are not deleted.

1. Install Python and run `py -m pip install -r requirements-migrate.txt`.
2. Fill in `.env.migrate.local` with your Filebase access key, secret key, and
   existing destination bucket name. Keep this file private; never paste
   credentials into chat or `db.js`.
3. For a Supabase export ZIP, run
   `py migrate_supabase_to_filebase.py --archive "C:\path\to\storage-export.zip"`.
   The ZIP must contain the exported `images` and/or `audio` buckets. Files
   are also saved locally under `supabase-downloads/`.
4. To copy directly from a live Supabase project instead, also fill in its URL,
   **service-role** key, and bucket names in `.env.migrate.local`, then run
   `py migrate_supabase_to_filebase.py`.
5. To upload base64 images from `design.image` rows as files without changing
   the rows, run `py migrate_supabase_to_filebase.py --embedded-design-images`.
   This is useful for private buckets; public-site URLs still require a
   publicly readable bucket or a server that can provide signed URLs.
6. To convert embedded `design.image` values to JPEG data URLs for the website
   and upload private JPEG copies to Filebase, run
   `py migrate_supabase_to_filebase.py --convert-design-images-to-jpeg`.
   Transparent pixels are composited onto white. This mode updates the
   Supabase rows so the website continues loading images without public
   Filebase access.

The script uses the Supabase service-role key only for this local migration.
Do not expose that key in the website or deploy it. Check Filebase bucket
permissions and your application’s media URLs separately before switching
traffic to Filebase.

The Supabase anon key in `db.js` is public and used for public reads. Admin
writes are proxied through the Vercel API using the server-only service-role
key. Supabase RLS and table grants must be updated by running
`supabase-setup.sql` in the live project.

---

## Security Summary

The admin page is intentionally omitted from public navigation. Open `/admin`
directly when needed; the path is not a security control. Google authentication
and the protected server API enforce access, while `noindex` and `robots.txt`
are crawler hygiene only.

| Layer | How |
|-------|-----|
| Admin access | Google ID token verified server-side against `ADMIN_EMAIL` |
| Session | Signed 8-hour HttpOnly, Secure, SameSite=Strict cookie |
| Writes/uploads | Vercel API, server-only service-role key, allowlisted tables and buckets |
| Database | Public reads only; remove anonymous write policies with `supabase-setup.sql` |
| XSS | All user content uses sanitizeHTML() / escAttr() — no raw innerHTML from user input |
| URLs | Only https://, http://, data:image/ are accepted |
| Files | Type whitelist + 10MB image limit + 50MB audio limit |
| SEO | noindex, nofollow on admin.html so search engines skip it |
