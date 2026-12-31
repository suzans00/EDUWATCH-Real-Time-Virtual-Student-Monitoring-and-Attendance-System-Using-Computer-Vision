# Putting the EDUWatch website online

EDUWatch is a **website**, like teams.microsoft.com. Teachers and students open one link in Chrome, Edge or
Safari, on a laptop, tablet or phone, from any house or network, and sign in. Nobody installs anything.

The website runs on one computer: the **server**. For people on different networks to reach it, the server must
be reachable from the internet. Choose one way:

| | A. Permanent website (recommended) | B. Quick demo from your laptop |
|---|---|---|
| Address | One fixed address, e.g. `https://eduwatch-ioe.duckdns.org` | A new `https://….trycloudflare.com` address each time |
| Your laptop | Can be off | Must stay on during the class |
| Cost | Free (Oracle Cloud Always Free) | Free |
| Set-up time | About 1 hour, once | 10 minutes |

---

## A. Permanent website (free cloud server)

1. **Get a free server.**
   * Sign up at Oracle Cloud *Free Tier*; a card is needed for verification.
   * Create an instance: **Ubuntu 24.04**, shape **Ampere A1** (2–4 OCPUs, 12–24 GB). The small 1 GB machines are too small for the AI models.
   * Save the SSH key it gives you, and note the instance's **public IP**.
   * In *Networking → Virtual cloud network → Security list*, add these **Ingress rules**:
     * TCP 80 and 443 (the website)
     * TCP and UDP 3478, and UDP 49160–49200 (video on strict networks)
2. **Get a free name.** Sign in at **duckdns.org**, add a name such as `eduwatch-ioe`, and enter the server's
   public IP. Your website's address is now `eduwatch-ioe.duckdns.org`.
3. **Copy EDUWatch to the server.** On Windows, in PowerShell:
   ```powershell
   scp -i C:\path\to\key.pem D:\Downloads\eduwatch-v6.7.zip ubuntu@<public IP>:~
   ssh -i C:\path\to\key.pem ubuntu@<public IP>
   ```
4. **Install.** On the server, run these one line at a time:
   ```bash
   sudo apt-get update && sudo apt-get install -y unzip
   unzip eduwatch-v6.7.zip && cd eduwatch
   sudo bash deploy/install.sh --domain eduwatch-ioe.duckdns.org --email you@example.com --turn
   ```
   This takes 10–20 minutes. It installs everything:
   * the database;
   * the web server, with HTTPS and a free certificate;
   * the TURN video helper;
   * a service that starts EDUWatch automatically after a reboot.
5. Open **https://eduwatch-ioe.duckdns.org**. Click **For instructors** to create the teacher account. That link is
   your EDUWatch website.

Later:
* `sudo bash /opt/eduwatch/deploy/update.sh` installs a newer EDUWatch version, keeping all data.
* `sudo bash /opt/eduwatch/deploy/backup.sh` backs up the database, uploads and face data.

## B. Quick demo from your laptop

1. Set up EDUWatch on your laptop as usual (see `README.md`). Start **MySQL** in XAMPP.
2. Close EDUWatch if it is running, then double-click **`start-with-cloudflare.bat`**. It starts EDUWatch and
   prints an address like `https://word-word-word.trycloudflare.com`. That's the website for today.
3. Send that address to everyone. Keep both windows open until the class is over.

## Using the website
1. **Teacher:** open the address, click **Sign in** (or **For instructors** the first time), open the class, then
   click **Meet now** and **Join now**.
2. In **Monitor → Table**, click **Copy invite link** and send it to students (WhatsApp, email…).
3. **Students:** tap the link, sign in (or **Join as a student** the first time), then tap **Join now**.
4. During class, the teacher can:
   * turn each student's microphone or camera off, or ask them to turn it on (Monitor → Table);
   * record;
   * share the screen;
   * use the whiteboard and polls.

   After class, **Insights** has attendance and reports.
