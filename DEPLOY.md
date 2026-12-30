# Put File bench on your Oracle server

Works on Oracle's Ampere (ARM) and AMD machines, with Ubuntu or Oracle Linux.
Run every command on the server, over SSH, unless a step says otherwise.

## 1. Open the web ports in Oracle Cloud

In the Oracle Cloud console: **Networking > Virtual cloud networks >** your network **> Security Lists > Default Security List > Add Ingress Rules**.

| Source CIDR | Protocol | Destination port |
|---|---|---|
| `0.0.0.0/0` | TCP | `80` |
| `0.0.0.0/0` | TCP | `443` |

Port 80 is only used to get the HTTPS certificate and to redirect to HTTPS.

## 2. Open the same ports on the server

Oracle's images also block ports on the machine itself.

Ubuntu:

```bash
sudo iptables -I INPUT 5 -p tcp -m multiport --dports 80,443 -j ACCEPT
sudo netfilter-persistent save
```

Oracle Linux:

```bash
sudo firewall-cmd --permanent --add-service=http --add-service=https
sudo firewall-cmd --reload
```

## 3. Install Docker

Ubuntu:

```bash
curl -fsSL https://get.docker.com | sudo sh
```

Oracle Linux: follow <https://docs.docker.com/engine/install/centos/>, then `sudo systemctl enable --now docker`.

If the server has 1 GB of memory, add swap so large PDFs don't run out:

```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

## 4. Copy the project to the server

Either `git clone` your repository there, or run this **on your own computer** from the folder that holds `file-tool`. Use `opc@` in place of `ubuntu@` on Oracle Linux.

```bash
tar --exclude=.venv --exclude=data --exclude=.env -czf file-tool.tgz file-tool
scp -i YOUR_KEY_FILE file-tool.tgz ubuntu@YOUR_SERVER_IP:
```

Then on the server:

```bash
tar xzf file-tool.tgz
```

## 5. Set your password and address

```bash
cd file-tool    # or cd file-bench, if you cloned it
cp .env.example .env
nano .env
chmod 600 .env
```

- `APP_PASSWORD`: a long password you use nowhere else. It is the only lock on your files. If it contains a `$`, put the whole password in single quotes. `{date}` in it becomes today's date, such as `30_12_2026`. A dated password is easy to guess once someone knows the pattern, so use words that aren't your name.
- `TIMEZONE`: decides when the date in the password changes.
- `SITE_ADDRESS`: your domain, with its DNS A record pointing to the server. With no domain, use the server's IP with dashes followed by `.sslip.io`. For `140.238.1.2` that is `140-238-1-2.sslip.io`. This needs no sign-up.

## 6. Start it

```bash
sudo docker compose up -d --build
```

The first start takes a few minutes. Then open `https://YOUR_ADDRESS` and sign in. It starts again by itself after a reboot.

## Everyday tasks

| Task | Command, run inside `file-tool` |
|---|---|
| See what it is doing | `sudo docker compose logs -f --tail 50` |
| Update after copying new code | `sudo docker compose up -d --build` |
| Change the password (signs out every device) | edit `.env`, then `sudo docker compose up -d` |
| Back up your files | `sudo docker compose cp app:/data ./backup` |
| Stop it | `sudo docker compose down` |

`docker compose down -v` deletes all your saved files as well. Leave out `-v`.

## If the page doesn't open

- **It never loads:** a port is closed. Check steps 1 and 2.
- **Certificate warning:** run `sudo docker compose logs caddy`. It usually means port 80 is closed or the address doesn't point to this server.
- **"Set APP_PASSWORD" or it keeps restarting:** `.env` is missing, or the password is under 10 characters.

## Even more private

The site is on the public internet, behind your password. To hide it completely, install [Tailscale](https://tailscale.com) on the server and your devices, and remove the two rules from step 1. Then only your own devices can reach it. This needs a different `SITE_ADDRESS` and certificate setup, so set it up as a separate step.
