# Compute Engine evaluation host

One Debian 12 VM runs the API and queue worker, Caddy and a private Ollama container. The Mumbai host uses an e2-standard-2, a 30 GB balanced persistent disk, a regional Standard Tier IPv4 address and a custom VPC. Only TCP 80 and 443 are open. The VM has no service account. Caddy handles certificates, redirects HTTP to HTTPS and flushes SSE frames immediately.

Caddy is the only public entry point. The API trusts forwarded client addresses from the private Docker network so evaluation rate limits distinguish clients. Keep the API port unpublished and the network restricted to the deployment containers.

## Package from a clean commit

Use Bash at the repository root. The archive contains only the runtime files. Instance metadata is readable from the VM, so never put credentials, databases or a local environment file in this archive.

```bash
set -euo pipefail
work=$(mktemp -d)
git archive --format=tar.gz -o "$work/api.tar.gz" HEAD Dockerfile .dockerignore pyproject.toml uv.lock tomato
base64 -w0 "$work/api.tar.gz" > "$work/source.b64"
test "$(wc -c < "$work/source.b64")" -lt 490000
split -n 2 "$work/source.b64" "$work/part-"
digest=$(sha256sum "$work/api.tar.gz" | cut -d' ' -f1)
bash -n deploy/gce-startup.sh
```

For a fresh project with Compute Engine enabled, reserve a regional Standard Tier address and create a subnet and a matching web firewall rule. Set `PROJECT`, `IP`, `SUBNET`, `DOMAIN`, `ALTERNATE` and `STOP_AT` in the same shell. Both DNS names should point to the reserved address. Use a future RFC 3339 timestamp for the scheduled stop. The command creates billable resources.

```bash
gcloud compute instances create tomato-api --project="$PROJECT" \
  --zone=asia-south1-a --machine-type=e2-standard-2 \
  --image-family=debian-12 --image-project=debian-cloud \
  --boot-disk-size=30GB --boot-disk-type=pd-balanced \
  --no-service-account --no-scopes --subnet="$SUBNET" \
  --network-tier=STANDARD --address="$IP" --tags=tomato-web \
  --metadata-from-file="startup-script=deploy/gce-startup.sh,tomato-source=$work/part-aa,tomato-source-tail=$work/part-ab" \
  --metadata="block-project-ssh-keys=true,tomato-domain=$DOMAIN,tomato-alternate=$ALTERNATE,tomato-sha256=$digest" \
  --termination-time="$STOP_AT" --instance-termination-action=STOP
```

The startup script checks the source digest and generates the signing key once in a root-only file on the VM. Named Docker volumes hold SQLite data, certificates and model files. The API can serve requests during the first model download. Support uses the local tool selector while the model is unavailable. Boot progress appears in the serial console. Look for `Tomato API healthy` and `Tomato model ready and preloaded`.

### GPS and proxy connections

Caddy retires an idle upstream connection after two seconds, before Uvicorn's five-second idle timeout. This avoids reusing a connection just as the server closes it during the next five-second GPS pulse. The timeout applies to idle pooled connections. Active SSE responses still flush immediately. The proxy does not replay failed POST requests.

On a reboot, the startup script checks the Caddy configuration even when the API archive is unchanged. It validates a changed configuration before reloading it. To exercise synchronized GPS updates and real route stops on a dedicated evaluation host, run the following command with no other online test riders in the area. The travel speed is accelerated. Allow 60 seconds of silence between runs in the same area.

```bash
WEBHOOK_SECRET=whsec_aiopen_r2_test uv run python -m scripts.simulate \
  --url "https://$DOMAIN" --orders 40 --riders 16 --mixed-capacity \
  --duration 22 --speed-kmh 600 --timeout 120
```

## Verify and retire

Run `uv run python -m scripts.contract --hosted "https://$DOMAIN"` on a dedicated evaluation instance with no other active riders. It creates disposable accounts and a test order, signs with the public test key and checks the entire delivery over HTTPS. Wait at least 60 seconds after this check before running the simulator in the same area.

[Recorded measurements](../README.md#verification-and-measurements) distinguish live runs from local simulations. The command below reproduces the paced workload. For the mixed burst replace `--duration 100` with `--mixed-capacity --ignore-riders 10`. Use separate fleets or wait for previous riders to go offline.

```bash
WEBHOOK_SECRET=whsec_aiopen_r2_test uv run python -m scripts.simulate \
  --url "https://$DOMAIN" --orders 300 --riders 100 --duration 100 --timeout 120
```

Stopping the VM retains the disk and address. Both can continue to incur charges. After evaluation, export any data you need, remove the DNS record, and release the instance, disk and address when safe. Deleting the boot disk destroys the signing key and local volumes.
