# OCI A1 retry bot
Retries every 3 minutes, rotating fault domains 1 → 2 → 3 (and availability domains),
until `sentinel arm flex` (`VM.Standard.A1.Flex`, 2 OCPU / 12 GB RAM / 100 GB boot)
is running with a public IP. Sends the IP to Telegram only, then disables its own workflow.

Exit codes:
- `0`: instance running with public IP (or already exists & stopped) → disables workflow
- `1`: missing setting, bad credentials, or fatal OCI config error → notifies Telegram & disables workflow
- `10`: 5.5-hour time slice reached → triggers the next run immediately
- Any other code (e.g., runner crash/preemption) → leaves workflow enabled so hourly cron recovers

## Setup
1. Push these files to a public repo (keep the `.github` folder).
2. Settings → Secrets and variables → Actions → **Secrets** → add:

| Secret | Where to find it |
|---|---|
| `OCI_USER_ID` | Profile → My profile → OCID |
| `OCI_TENANCY_ID` | Profile → Tenancy → OCID |
| `OCI_FINGERPRINT` | My profile → API keys → Add API key |
| `OCI_PRIVATE_KEY` | Full contents of the downloaded `.pem` |
| `OCI_COMPARTMENT_ID` | Optional (defaults to `OCI_TENANCY_ID`) |
| `OCI_REGION` | e.g. `ap-hyderabad-1` |
| `OCI_SUBNET_ID` | Networking → VCN → a PUBLIC subnet → OCID |
| `OCI_IMAGE_ID` | Ubuntu 24.04 aarch64 image OCID for your region |
| `OCI_PUBLIC_SSH_KEY` | Contents of your `.pub` file |
| `TELEGRAM_BOT_TOKEN` | Token from `@BotFather` |
| `TELEGRAM_CHAT_ID` | Group or chat ID (e.g. `-1005...`) |

3. Actions tab → **OCI Provisioner** → **Run workflow**.

To run again after success or a config error, re-enable the workflow in the Actions tab.
Optional overrides under Settings → Secrets and variables → Actions → **Variables**:
`INSTANCE_NAME` (default `sentinel arm flex`), `OCPUS` (`2`), `MEMORY_GB` (`12`), `BOOT_GB` (`100`), `GAP_SECONDS` (`180`).
