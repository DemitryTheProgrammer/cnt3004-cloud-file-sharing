# Google Cloud Compute Engine Deployment

Replace placeholders in `<angle brackets>`. Commands assume the
[gcloud CLI](https://cloud.google.com/sdk/docs/install) is installed and you are
authenticated (`gcloud auth login`). Everything can also be done in the Cloud Console.

## 1. Project and defaults

```bash
gcloud config set project <PROJECT_ID>
gcloud config set compute/zone us-east1-b
```

## 2. Create the VM

An `e2-small` (2 vCPU burst, 2 GB RAM) is enough; record the machine type in the
report because it affects throughput.

```bash
gcloud compute instances create fileshare-server \
  --machine-type=e2-small \
  --image-family=debian-12 --image-project=debian-cloud \
  --boot-disk-size=20GB \
  --tags=fileshare-server
```

## 3. Open the server port

Restrict `--source-ranges` to the team's public IPs where possible
(find yours with `curl -s ifconfig.me`).

```bash
gcloud compute firewall-rules create allow-fileshare-5050 \
  --direction=INGRESS --action=allow --rules=tcp:5050 \
  --target-tags=fileshare-server \
  --source-ranges=<YOUR_IP>/32
```

## 4. Install the server

```bash
gcloud compute ssh fileshare-server
```

On the VM:

```bash
sudo apt-get update && sudo apt-get install -y git python3 python3-venv
git clone https://github.com/<OWNER>/cnt3004-cloud-file-sharing.git
cd cnt3004-cloud-file-sharing
scripts/setup.sh
source .venv/bin/activate
nano .env                         # set FS_HOST=0.0.0.0, FS_PORT=5050, limits
python -m server.auth add <username>
```

## 5. Start the server

Foreground (for debugging):

```bash
python -m server.server
```

Keep it running after you disconnect — either `tmux new -s server` then run the
command above, or install a systemd service:

```bash
sudo tee /etc/systemd/system/fileshare.service >/dev/null <<UNIT
[Unit]
Description=CNT3004 file-sharing server
After=network-online.target

[Service]
User=$USER
WorkingDirectory=$HOME/cnt3004-cloud-file-sharing
ExecStart=$HOME/cnt3004-cloud-file-sharing/.venv/bin/python -m server.server
Restart=on-failure

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now fileshare
journalctl -u fileshare -f        # follow logs
```

## 6. Connect from a client

```bash
gcloud compute instances describe fileshare-server \
  --format='get(networkInterfaces[0].accessConfigs[0].natIP)'
```

On your machine:

```bash
python -m client.client --host <EXTERNAL_IP> --user <username>
```

## 7. Collect results

Server CSVs are written to `results/raw/` on the VM. Copy them back:

```bash
gcloud compute scp 'fileshare-server:~/cnt3004-cloud-file-sharing/results/raw/*.csv' results/raw/
```

## 8. Stop paying

```bash
gcloud compute instances stop fileshare-server     # keeps the disk
gcloud compute instances delete fileshare-server   # removes everything
gcloud compute firewall-rules delete allow-fileshare-5050
```

## Troubleshooting

| Symptom | Check |
|---|---|
| `Connection refused` | Server running? `ss -ltnp | grep 5050`; `FS_HOST` must be `0.0.0.0`, not `127.0.0.1`. |
| Connection hangs / times out | Firewall rule target tag matches the VM; your IP is in `--source-ranges`. |
| `401 invalid username or password` | `python -m server.auth list` on the VM; users file is per-machine and not in git. |
| `server busy` | Raise `FS_MAX_CLIENTS` in `.env` and restart. |
