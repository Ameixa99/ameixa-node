# Run a host node and earn the hosting bonus

This guide takes you from nothing to a public node that serves the mining widget and earns a share of
the reward of everyone who mines through it. If you only want to follow the network on your own
computer, the main `README.md` is enough.

## 1. How the bonus works

When someone mines, the mining transaction can name a **host** address. If that host is eligible, the
network pays it a percentage of the reward and the miner keeps the rest. The total issued never changes.

| Phase | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|
| Host bonus | 1% | 0.7% | 0.5% | 0.3% | 0.2% | 0.15% | 0.1% |

- The percentage is fixed by the network rules (`ledger/phases.py`). Nobody can change it.
- The host address is signed by the miner inside the mining transaction, so it cannot be forged or swapped.
- **Eligibility:** an address earns the bonus if, within the last 30 days, it assembled a block that
  contained a mining transaction from a *different* address that named it as host. In practice: you run
  a node with a producer key, people mine through your widget, and your node assembles their
  transactions into blocks. Mining for yourself does not count.
- A mining transaction that names a host that is not yet eligible is still valid; that one reward goes
  entirely to the miner.

So the bonus comes from **people using your widget**. The more visitors mine through it, the more you earn.

## 2. What you need

| Item | Notes |
|---|---|
| A server that stays on | A small VPS (1 vCPU, 1-2 GB RAM, Ubuntu 24.04) is enough. A home computer works only if it can be reached from the internet. |
| A domain name | A free one from https://www.duckdns.org is fine. |
| HTTPS | Required: websites served over HTTPS only load iframes served over HTTPS. This guide uses a free Let's Encrypt certificate. |
| A producer key | A 64-character hexadecimal key that you generate in step 4. It is the key of the address that receives the bonus. |

## 3. Install the node on the server

Log in to the server (SSH) and run:

```
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git nginx certbot python3-certbot-nginx ufw
sudo useradd --system --create-home --shell /usr/sbin/nologin ameixa
sudo -u ameixa git clone https://github.com/Ameixa99/ameixa-node.git /home/ameixa/ameixa
cd /home/ameixa/ameixa
sudo -u ameixa python3 -m venv venv
sudo -u ameixa ./venv/bin/pip install --require-hashes -r requirements.txt
sudo -u ameixa ./venv/bin/python -m ledger.genesis_snapshot
```

The last command must print **OFFICIAL GENESIS INSTALLED** with a hash starting with `0a25a3ba4f9c6d7d`.

## 4. Create the producer key and read your address

```
cd /home/ameixa/ameixa
./venv/bin/python -c "import secrets; print(secrets.token_hex(32))"
```

Copy the 64 characters it prints and **store them somewhere safe outside the server** (a password manager).
Whoever has this key controls the address that receives the bonus. Then save it for the service:

```
sudo mkdir -p /etc/ameixa
echo 'AMEIXA_PRODUCER_KEY=PASTE_THE_64_CHARACTERS_HERE' | sudo tee /etc/ameixa/producer.env
sudo chmod 600 /etc/ameixa/producer.env
```

Now read the address that this key gives you (this is your **host address**):

```
sudo bash -c 'set -a; . /etc/ameixa/producer.env; set +a; cd /home/ameixa/ameixa && ./venv/bin/python -c "import os; from wallet.wallet import Wallet; print(Wallet.from_seed(os.environ[\"AMEIXA_PRODUCER_KEY\"]).address)"'
```

It prints something like `AMEIXA` followed by 40 characters. Write it down.

## 5. Run the node as a service

Create `/etc/systemd/system/ameixa.service`:

```ini
[Unit]
Description=Ameixa node
After=network.target

[Service]
User=ameixa
WorkingDirectory=/home/ameixa/ameixa
EnvironmentFile=/etc/ameixa/producer.env
ExecStart=/home/ameixa/ameixa/venv/bin/python -m uvicorn web.app:app --host 127.0.0.1 --port 8000
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Then start it:

```
sudo systemctl daemon-reload
sudo systemctl enable --now ameixa
sudo journalctl -u ameixa -f
```

You should see a `[BOOTSTRAP]` line (on a new node: `Fast start verified: state at height ...`) and then the server starting. Press Ctrl+C to leave the log view.
The node listens only on the server itself; the next step puts HTTPS in front of it.

## 6. Domain and HTTPS

1. At https://www.duckdns.org create a name (for example `mynode.duckdns.org`) and point it to your server's public IP address.
2. Open the firewall and create the web server entry:

```
sudo ufw allow OpenSSH
sudo ufw allow 80
sudo ufw allow 443
sudo ufw --force enable
```

Create `/etc/nginx/sites-available/ameixa` (replace the name):

```nginx
server {
    listen 80;
    server_name mynode.duckdns.org;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

```
sudo ln -s /etc/nginx/sites-available/ameixa /etc/nginx/sites-enabled/ameixa
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d mynode.duckdns.org
```

Answer the certbot questions (e-mail, accept the terms; choose to redirect HTTP to HTTPS).
If your provider has its own network firewall (security groups), also allow ports 80 and 443 there.

3. Tell the node its public address, so its pages (the host guide, the sitemap) show it:

```
echo 'AMEIXA_PUBLIC_HOST=mynode.duckdns.org' | sudo tee -a /etc/ameixa/producer.env
sudo systemctl restart ameixa
```

## 7. Check that it works

- Open `https://mynode.duckdns.org/api/v1/status`: the `height` grows until it matches the other nodes of the network (open the same address on another node to compare; it can differ by 1 while a block arrives).
- Open `https://mynode.duckdns.org/widget`: the mining widget loads. Your host address is already built in.
- **Recommended:** introduce your node to the nodes you know, so they send you new blocks directly and pass your address on (replace `OTHER-NODE` with the address of a running node):

```
curl -X POST https://OTHER-NODE/p2p/peers -H "Content-Type: application/json" -d '{"url":"https://mynode.duckdns.org"}'
```

- Share your node's address. Anyone can add it to `config/seeds.json` to join the network through your node.

## 8. Put the widget on any website

Paste this into any page of any site (replace the name):

```html
<iframe src="https://mynode.duckdns.org/widget" width="360" height="280"
        style="border:1px solid #ddd; border-radius:8px;"></iframe>
```

The visitor's wallet key is created and kept inside their own browser; neither your node nor the site
hosting the iframe ever sees it. The website that shows the widget does not need to run anything.

You can also name your host address explicitly on a widget URL:
`https://mynode.duckdns.org/widget?host=YOUR_HOST_ADDRESS`. See `WIDGET.md`.

## 9. Check your earnings

Open `https://mynode.duckdns.org/explorer` or `https://mynode.duckdns.org/api/v1/address/YOUR_HOST_ADDRESS`
to see the balance of your host address. To move it to a quantum-resistant `AMEIXA1` address, use the
command-line wallet on your own computer (not on the server):

```
python ferramentas/carteira.py new my-wallet.json
python ferramentas/carteira.py upgrade my-wallet.json --node https://mynode.duckdns.org
```

The second command asks for the old key (the producer key, typed hidden) and moves the whole balance.

Your node assembles blocks only when mining or transfer transactions reach it. If nobody mines through
your widget, there is nothing to assemble and no bonus; bring visitors to the page that shows your widget.

## Updating and backups

- Update: `cd /home/ameixa/ameixa && sudo -u ameixa git pull && sudo systemctl restart ameixa`
- Keep a copy of the producer key. The chain data in `ledger/` can always be downloaded again from the network.
- To keep the disk small: `sudo systemctl stop ameixa && sudo -u ameixa ./venv/bin/python ferramentas/podar_historico.py && sudo systemctl start ameixa`.
