# EDUWatch on Vercel: the public front door

EDUWatch's pages are made by its Python server, and every class keeps a live connection (video, audio,
attendance) open for its whole length. Vercel only runs short-lived functions, so it can't run EDUWatch itself.

This small Vercel project gives you a Vercel address (for example `https://eduwatch-ioe.vercel.app`) that
forwards every link to your EDUWatch server:

* `https://eduwatch-ioe.vercel.app/` goes to the front page (teacher sign-in, student sign-in, Meeting ID)
* `https://eduwatch-ioe.vercel.app/join/EW-7K2QF` goes to that class
* `https://eduwatch-ioe.vercel.app/download` goes to the desktop app download page

The class itself then runs on the EDUWatch server.

## Deploy
1. Set up the EDUWatch server first (see `PUBLIC-DEMO.md` / `DEPLOYMENT.md`), so you have its address,
   e.g. `https://eduwatch-ioe.duckdns.org`.
2. In this folder, open `vercel.json` and replace both `https://eduwatch.example.com` with that address.
3. Deploy this folder:
   * **Website:** push this folder to a GitHub repository, then in Vercel choose *Add New → Project*, import it,
     set *Framework Preset* to **Other**, and click *Deploy*.
   * **Or the command line:** `npm i -g vercel`, then in this folder run `vercel --prod`.
4. On the EDUWatch server, set `PUBLIC_URL=https://<your-project>.vercel.app` in `.env` and restart EDUWatch.
   Invite links and QR codes then use the Vercel address.
5. Open `https://<your-project>.vercel.app/health`. It should show EDUWatch's status (`{"ok": true, ...}`).

The desktop app works with either address.
