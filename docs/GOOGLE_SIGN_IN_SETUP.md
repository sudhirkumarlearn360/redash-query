# Google sign-in setup for Simple Dash

This guide creates the Google **Client ID** and **Client secret** that Simple Dash needs, puts them
in `.env`, and checks that sign-in works.

Time needed: about 15 minutes.

You need:
- a company Google account (for example `you@careers360.com`);
- permission to create a project in Google Cloud. If you get "You don't have permission", ask
  your Google Workspace / Google Cloud admin to do steps 1–6, or to give you the
  **Project Creator** role.

> **Keep the secret private.** The Client secret is a password for the app. Put it only in `.env`,
> which git never commits. Never put it in chat, email, a ticket, or `.env.example`.

---

## Step 1: Open Google Cloud console

1. Go to **https://console.cloud.google.com**.
2. Sign in with your **company** Google account, not a personal Gmail.
3. If this is your first visit, accept the terms of service.

## Step 2: Create a project for Simple Dash

1. Click the **project picker** at the top left, next to the Google Cloud logo, then **New project**.
2. **Project name:** `Simple Dash`.
3. **Organization:** pick your company organisation (for example `careers360.com`).
   - If you see "No organization", your account can't create organisation projects. Ask your
     admin. A project outside the organisation can't use the **Internal** option in step 3.
4. Click **Create**. Wait a few seconds, then select the new project in the project picker.
   The top bar should now show **Simple Dash**.

## Step 3: Set up the sign-in screen (Google Auth Platform)

1. Open the menu **☰** > **APIs & Services** > **OAuth consent screen**. Newer consoles call this
   page **Google Auth Platform**; it's the same thing.
2. Click **Get started**.
3. **App information:**
   - **App name:** `Simple Dash` (people see this on Google's sign-in screen).
   - **User support email:** your email or a team address.
   - Click **Next**.
4. **Audience**: choose by how your company domains are set up:

   | Your setup | Choose |
   |---|---|
   | careers360.com, careers360.in, entrance360.com, entrance360.in and academia360.in are **all in one** Google Workspace (one admin console) | **Internal** |
   | Some of them are **separate** Google Workspaces | **External** |

   Not sure? Ask your Workspace admin: "Are all five domains in one Google Workspace
   organisation?" If you pick **Internal** and they aren't, people from the other domains get
   *"Error 403: org_internal"*. You can change this later under **Audience**.

   Simple Dash only lets in people an admin has added, with a listed domain, so **External**
   doesn't open it to the world.

   Click **Next**.
5. **Contact information:** your email. Click **Next**.
6. Tick **I agree to the Google API Services: User Data Policy**, then click **Continue** and
   **Create**.

You can check or change these later under **Branding** in the left menu:

| Field | What to put |
|---|---|
| **App name** | `Simple Dash`. People see this on Google's "Sign in to continue to …" screen, so don't leave a test name. |
| **User support email** | your email or a team address |
| **App logo** | Optional: square PNG/JPG, 120×120 px, under 1 MB. With **Internal** no verification is needed. With **External** + *In production*, uploading a logo makes Google ask for verification, so skip the logo there. |
| **App domain** (lower on the page) | Optional. Leave empty for local use. For production, add your home page, e.g. `https://dash.careers360.com`. |
| **Authorized domains** | Filled automatically from the redirect URIs you add in step 6. |
| **Developer contact information** | your email (required) |

Click **Save** at the bottom after any change.

The **Verification status** box on the right should say *"Verification is not required since your
app is configured with an Internal user type"* (Internal), or show no pending verification
(External with basic scopes).

## Step 4: Choose what Simple Dash may read (Data Access)

1. In the left menu of Google Auth Platform, click **Data Access**, then **Add or remove scopes**.
2. Tick these three. Use the filter box to find them.
   - `openid`
   - `.../auth/userinfo.email`: see your email address
   - `.../auth/userinfo.profile`: see your name
3. Click **Update**, then **Save**.

These are basic scopes, so Google needs no review. Simple Dash reads only the person's name and
email and whether they belong to a company domain. It never reads mail, Drive or anything else.

## Step 5 (External only): Publish the app

Skip this step if you chose **Internal**.

1. Left menu > **Audience**.
2. Under **Publishing status**, click **Publish app**, then **Confirm**. The status becomes
   **In production**.

If you leave it in **Testing**, only up to 100 "test users" you list can sign in, and their
sign-in stops working after 7 days. With only basic scopes, publishing needs no verification.

## Step 6: Create the Client ID and Client secret

1. Left menu > **Clients**, then **+ Create client**.
2. **Application type:** **Web application**.
3. Fill in the form like this:

   | Field on the form | What to enter |
   |---|---|
   | **Name**: "The name of your OAuth 2.0 client … will not be shown to end users" | `Simple Dash` |
   | **Authorized JavaScript origins**: "For use with requests from a browser" | **Leave empty.** Simple Dash signs in from the server, not from browser JavaScript. |
   | **Authorized redirect URIs**: "For use with requests from a web server" | Click **+ Add URI** and enter `http://127.0.0.1:8000/login/google/callback/` (the form then shows **URIs 1**) |
   | **Use this client for an AI-powered agent** | **Leave unticked.** |

   The redirect URI must match `SITE_URL` in `.env` *exactly*: `http`, `127.0.0.1` (not
   `localhost`), port `8000`, and the **slash at the end**.

   The form says *"The domains of the URIs you add below will be automatically added to your
   OAuth consent screen as authorized domains"*. That's fine: `127.0.0.1` is a local address, so
   nothing is added for it. Your real domain is added once you add a production URI.

   When you deploy to a server, come back and add a second URI (**URIs 2**), for example:

   ```
   https://dash.careers360.com/login/google/callback/
   ```

4. Click **Create**.

   > **Wait before testing.** Google notes: *"It may take 5 minutes to a few hours for settings to
   > take effect."* If step 9 shows **redirect_uri_mismatch** right after creating or editing the
   > client, wait 5–10 minutes and try again before changing anything.
5. A window shows your **Client ID** and **Client secret**:
   - Click **Download JSON** and keep the file somewhere safe, outside the project folder. Also
     copy both values now.
   - Google may show the **secret only once**. If you lose it, open the client and click
     **Add secret** to make a new one.

They look like this (shapes only, not real values):

```
Client ID:     <12 digits>-<32 letters and digits>.apps.googleusercontent.com
Client secret: GOCSPX-<28 letters, digits, - or _>
```

## Step 7: Put them in `.env`

Open `simple-dash/.env` and fill in these lines (they already exist; only the two values are
empty):

```dotenv
GOOGLE_CLIENT_ID=<paste your Client ID here>
GOOGLE_CLIENT_SECRET=<paste your Client secret here>
SSO_ALLOWED_DOMAINS=careers360.com,careers360.in,entrance360.com,entrance360.in,academia360.in
SITE_URL=http://127.0.0.1:8000
```

Rules:
- **No spaces** around `=`, and no quotes.
- **Each key once.** If a key appears twice, the last line wins.
- `SITE_URL` has **no slash at the end**, and its host must be in `ALLOWED_HOSTS`. Yours already
  has `localhost,127.0.0.1`.

## Step 8: Link your own account

Passwords are gone, so link your existing `admin` account to your Google email. This keeps its
queries, dashboards and history. In a terminal:

```bash
cd simple-dash
.venv/bin/python manage.py sso_set_owner you@careers360.com --existing admin
```

You should see:

```
you@careers360.com is now the Owner and can sign in with Google.
```

To give the old `admin1` test account an email too:

```bash
.venv/bin/python manage.py sso_add_user someone@careers360.com --role Analyst --existing admin1
```

## Step 9: Restart and sign in

`.env` is read only when the server starts, so restart it:

```bash
# stop the running server (Ctrl+C in its terminal), then:
.venv/bin/python manage.py runserver 127.0.0.1:8000
```

If the server refuses to start, it prints `ImproperlyConfigured: Sign-in settings: ...` saying
what's missing. See the troubleshooting table below.

Then:
1. Open **http://127.0.0.1:8000**.
2. Click **Sign in with Google**.
3. Pick your company account.
4. You land on **Dashboards** with your name at the top right.
5. Check **Admin** > **Login events**: your sign-in shows as *Google sign-in* ✓.

## Step 10: Add the other people

For each person, use either:
- **Admin** > **Users** > **Add user**: their company Google email plus a role, then **Save**.
  As the Owner you can choose **Admin**, Approver, Analyst or Viewer. Admins can add Approvers,
  Analysts and Viewers. Or:
- the command line, for several at once:

  ```bash
  .venv/bin/python manage.py sso_add_user a@careers360.com b@entrance360.in --role Analyst
  .venv/bin/python manage.py sso_add_user lead@careers360.com --role Admin
  ```

They then open Simple Dash and click **Sign in with Google**. There is nothing to send them and no
password.

---

## Troubleshooting

| What you see | Why | Fix |
|---|---|---|
| Google: **Error 400: redirect_uri_mismatch** | The redirect URI in step 6 doesn't exactly match `SITE_URL` + `/login/google/callback/` | Compare character by character: `http` vs `https`, `127.0.0.1` vs `localhost`, the port, and the slash at the end. If it matches, wait: Google says changes can take *5 minutes to a few hours*. |
| Google: **Error 403: org_internal** | Audience is **Internal**, but this person's domain is a different Workspace | Step 3: switch Audience to **External**, then step 5: publish. |
| Google: **Access blocked: app has not completed verification** / only some people can sign in | App is still in **Testing** | Step 5: **Publish app**. |
| Google: **Error 401: invalid_client** | Client ID or secret copied wrong, has a space, or the secret was deleted | Copy both values again into `.env`, or add a new secret in **Clients**, then restart. |
| Simple Dash: *"Google sign-in isn't set up yet"* | `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` are empty, or the server wasn't restarted | Fill them in (step 7) and restart (step 9). |
| Simple Dash: *"… hasn't been added to Simple Dash yet"* | No account has that email | Step 8 or step 10. The message shows the exact email Google sent: add that address, not an alias. |
| Simple Dash: *"… isn't a company Google account"* | A personal Gmail, or an email / Workspace domain not in `SSO_ALLOWED_DOMAINS` | Use the work account. If it's a real company domain, add it to `SSO_ALLOWED_DOMAINS` and restart. The message names the organisation Google reported. |
| Simple Dash: *"… linked to a different Google account"* | That email was linked to another Google account before (e.g. a recycled address) | Admin > Users > the person > delete the **Linked Google account** row, then they sign in again. |
| Simple Dash: *"Sign-in took too long or was started in another tab"* | Opened on `localhost` but finished on `127.0.0.1` (or the reverse), cookies blocked, or a sign-in left open for over an hour | Use **http://127.0.0.1:8000** and try again. |
| Simple Dash: *"Your Simple Dash access has been turned off"* | **Active** is unticked for that person | Admin > Users > tick **Active**. |
| Server won't start: `ImproperlyConfigured: Sign-in settings: …` | A required setting is missing or wrong | The message says which: both Google keys, `SSO_ALLOWED_DOMAINS`, `SITE_URL` (https and in `ALLOWED_HOSTS` when `DEBUG=0`). |
| Locked out completely (Google down, settings broken) | | On the server: `.venv/bin/python manage.py sso_login_link you@careers360.com`. Open the printed link within 10 minutes and click **Sign in**. It works once. |

## Going to production (a real server)

1. In Google (step 6), open the client and add the redirect URI
   `https://<your-host>/login/google/callback/`.
2. In the server's `.env`:

   ```dotenv
   DEBUG=0
   ALLOWED_HOSTS=dash.careers360.com
   SITE_URL=https://dash.careers360.com
   BEHIND_TLS_PROXY=1     # only if nginx / a load balancer handles HTTPS in front of Django
   ```

3. Use the same Client ID and secret, or create a separate client for production, which is
   cleaner.
4. Run `migrate`, then `sso_add_user` for yourself (step 8), then restart.

## Changing the secret (rotation)

If the secret may have leaked, or as routine hygiene:
1. Google Auth Platform > **Clients** > `Simple Dash` > **Add secret**.
2. Put the new secret in `.env` and restart Simple Dash.
3. Check that sign-in works, then **disable** and **delete** the old secret in the same page.

## What Simple Dash checks at every sign-in (for reference)

- Google's answer is genuine: signature, issuer `accounts.google.com`, audience = your Client ID,
  not expired, and the one-time `state`, `nonce` and PKCE values match.
- The email is verified by Google.
- Both the email's domain **and** the Google Workspace organisation are in `SSO_ALLOWED_DOMAINS`.
- An admin has added that person, and they are **Active**.
- The Google account is the one linked to that person at their first sign-in.

Every attempt, successful or refused, is recorded in **Admin** > **Login events**.
