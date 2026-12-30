# Temporary version on Vercel

For use until your own server is ready. The same code runs both: Vercel starts `index.py`, your server uses the `Dockerfile` and [DEPLOY.md](DEPLOY.md).

| | Vercel | Your server |
|---|---|---|
| Largest file | 4 MB | 100 MB, or what you set |
| Favourites and last 10 files | No. Files stay only while the page is open | Yes |
| Log | Forgotten from time to time | Kept for 180 days |
| Signed in for | 1 day | 30 days |
| Undo in the PDF editor | May be lost if Vercel moves you to another copy | Always |
| Editing Hindi, Gujarati and similar text | No, Vercel has no fonts for it | Yes |

Everything else is the same.

## Set it up

1. On <https://vercel.com/new>, sign in with GitHub and import `file-bench`. Leave the build settings alone.
2. Before you deploy, open **Environment Variables** and add these two. Never put them in the code.
   - `APP_PASSWORD`: at least 10 characters. `{date}` in it becomes today's date. Don't use your name: the code may be public, and this is the only lock.
   - `SESSION_SECRET`: at least 32 random characters. It protects sign-ins. To make one, run this in PowerShell and copy the result:

     ```powershell
     $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); -join ($b | ForEach-Object { $_.ToString('x2') })
     ```

3. Press **Deploy**, then open the address it gives you.

To change the password or sign every device out, change `APP_PASSWORD` or `SESSION_SECRET` in the project's settings, then redeploy.

## If it doesn't start

Open the project's **Logs**. "Set SESSION_SECRET" or "Set APP_PASSWORD" means that value is missing or too short.

## When your own server is ready

Follow [DEPLOY.md](DEPLOY.md). Favourites, larger files and the full log are there without changing any code. Then delete the project on Vercel.
