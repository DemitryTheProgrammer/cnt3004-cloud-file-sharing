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

## 5. Run it as the central server

The VM is the project's **only** server: every client connects to it, and all
uploaded files live in `storage/` on the VM. Install it as a service so it
starts at boot and restarts if it crashes:

```bash
bash scripts/install-server.sh
```

If you started a server by hand earlier, stop it first (Ctrl+C in its window);
the script refuses to install while something else holds port 5050.

Useful afterwards:

```bash
sudo systemctl status fileshare     # is it running?
sudo journalctl -u fileshare -f     # follow the live log
.venv/bin/python -m server.auth add <username>   # new accounts work immediately
```

Users can also create their own accounts from the client (**Create account…**). Because port 5050
is open to the internet, set an invite code in `.env` and share it only with your users:

```bash
nano .env          # FS_REGISTRATION_CODE=<something only your users know>
sudo systemctl restart fileshare
```

Set `FS_ALLOW_REGISTRATION=false` instead to turn self-registration off entirely.

After changes are merged into `main`, update the VM with:

```bash
bash scripts/update-server.sh
```

`.env`, `users.json` and `storage/` are not in git, so updates never touch accounts or files.

## 6. Give the server a permanent address

By default the VM's external IP can change when it is stopped and started.
Promote the current address to a **static** one so it never changes:

```bash
gcloud compute instances describe fileshare-server \
  --format='get(networkInterfaces[0].accessConfigs[0].natIP)'
```

```bash
gcloud compute addresses create fileshare-ip \
  --addresses=<EXTERNAL_IP> --region=us-east1
```

Use the VM's region (its zone without the final letter, e.g. `us-east1-b` → `us-east1`).
A static IP attached to a running VM is free on most projects; it is billed only while it is
reserved but not in use.

Then set it as the clients' default in `common/config.py` and merge that change:

```python
CENTRAL_SERVER_HOST = "<EXTERNAL_IP>"
```

Every client (`python -m client.gui`, `python -m client.client`, and
`scripts/run_experiments.py`) now connects to the VM without being told the address. On the VM
itself, override it to talk to the local server: `FS_SERVER_HOST=127.0.0.1 python -m client.client`.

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
| `Connection refused` | `sudo systemctl status fileshare`; `FS_HOST` in `.env` must be `0.0.0.0`, not `127.0.0.1`. |
| Clients worked yesterday, not today | The VM's IP changed: reserve a static IP (step 6) and update `CENTRAL_SERVER_HOST`. |
| Connection hangs / times out | Firewall rule target tag matches the VM; your IP is in `--source-ranges`. |
| `401 invalid username or password` | `python -m server.auth list` on the VM; users file is per-machine and not in git. |
| `server busy` | Raise `FS_MAX_CLIENTS` in `.env` and restart. |
