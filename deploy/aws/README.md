# Hosting on AWS EC2

The production stack (Postgres, the app image and the Cloudflare tunnel) runs on one small EC2 instance, exactly as it runs on the laptop today. The tunnel keeps `app.nutechsolutions.online` and `hooks.nutechsolutions.online` unchanged, and no inbound HTTP ports are opened.

## 1. AWS account and instance (console, once)

1. Create an AWS account on the **Free plan** (no charges; it ends after 6 months or when the credit runs out). Turn on MFA for the root user and set a budget alert.
2. Region: **Asia Pacific (Mumbai) ap-south-1**.
3. EC2 → Key pairs → Import key pair, name `surge-aws`, paste the public key from `~/.ssh/surge_aws.pub`.
4. EC2 → Launch instance:
   - Name `surge-prod`, image **Ubuntu Server 24.04 LTS, 64-bit (Arm)**, type **t4g.small**.
   - Key pair `surge-aws`.
   - Security group: SSH (22) from **My IP** for the first set-up only; remove the rule once Session Manager works (section 4). No HTTP or HTTPS rules.
   - Storage: 20 GB gp3.
   - If AWS reports no `t4g.small` capacity, pick a subnet in another Availability Zone.
5. Note the instance's public IPv4 address.

## 2. Server set-up (from the laptop, repo root)

```bash
IP=<public IPv4>
SSH="ssh -i ~/.ssh/surge_aws ubuntu@$IP"

$SSH 'bash -s' < deploy/aws/bootstrap.sh
scp -i ~/.ssh/surge_aws deploy/aws/docker-compose.yml ubuntu@$IP:/opt/surge/
git archive main | $SSH 'mkdir -p /opt/surge/src && tar -x -C /opt/surge/src'
```

Secrets (never committed):

- `/opt/surge/production.env`: the laptop's `~/.config/surge/production.env`, plus `POSTGRES_USER`, `POSTGRES_PASSWORD` and `POSTGRES_DB` matching the user, password and database in its `DATABASE_URL`. That URL must point to `surge-prod-db:5432` and end in `?sslmode=disable`. Mode 600.
- `/opt/surge/cloudflared/`: the tunnel credentials JSON from `~/.cloudflared/`, and a `config.yml` copied from `~/.cloudflared/surge.yml` with `credentials-file: /etc/cloudflared/<tunnel-id>.json` and both ingress services set to `http://app:8095`.
  The container runs as uid 65532, so finish with `sudo chown -R 65532:65532 /opt/surge/cloudflared`.

## 3. Move the data and switch over (a few minutes of downtime)

Order matters: stop writes on the laptop, copy the database, then make sure only one tunnel connector is running, or requests would be split between the two hosts.

```bash
$SSH 'cd /opt/surge && docker compose build app && docker compose up -d surge-prod-db'
docker stop surge-prod-app                     # laptop: no more writes
docker exec surge-prod-db pg_dump -U surge -Fc surge \
  | $SSH 'cd /opt/surge && docker compose exec -T surge-prod-db pg_restore -U surge -d surge --clean --if-exists --no-owner'
systemctl --user disable --now surge-tunnel    # laptop tunnel off, also after a reboot
$SSH 'cd /opt/surge && docker compose up -d'   # AWS app and tunnel on
curl -s https://app.nutechsolutions.online/api/health
```

Then check a sign-in, a GitHub push and a Jira move end to end. To roll back: `docker compose stop cloudflared` on AWS, then `docker start surge-prod-db surge-prod-app` and `systemctl --user enable --now surge-tunnel` on the laptop. Data written on AWS since the switch must be copied back first.

## 4. Day-to-day use (people and coding agents)

Access goes through AWS Session Manager, so it works from any network. The server has no open inbound ports, port 22 included. If a command cannot connect, sign in again with `aws login --profile surge`.

| Task | Command |
|---|---|
| Deploy the checked-out commit | `deploy/aws/deploy.sh`, or name a branch or commit (goes back to the previous image if the new one is unhealthy) |
| Shell on the server | `ssh surge-aws` |
| App logs | `ssh surge-aws 'cd /opt/surge && docker compose logs --tail 100 app'` |
| Status | `ssh surge-aws 'cd /opt/surge && docker compose ps'` |
| Database backup to this machine | `ssh surge-aws 'cd /opt/surge && docker compose exec -T surge-prod-db pg_dump -U surge -Fc surge' > ~/.config/surge/backups/surge-$(date +%F).dump` |

`surge-aws` is defined in `~/.ssh/config` on the deployment laptop: host name = the instance ID, key = `~/.ssh/surge_aws`, and `ProxyCommand aws ssm start-session --target %h --document-name AWS-StartSSHSession --parameters portNumber=%p --profile surge --region ap-south-1`. It needs the `session-manager-plugin`, and an instance profile with `AmazonSSMManagedInstanceCore` (`surge-prod-ssm`) on the instance.

Rules: never print or commit `/opt/surge/production.env`; never run the laptop's `surge-tunnel` while AWS is live, or requests split between two databases; take a database backup before anything that changes data.
