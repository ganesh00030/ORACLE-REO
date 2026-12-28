"""Retry until an OCI A1 instance with a public IP exists, then stop.
Exit codes: 0 = done, 10 = time slice over (restart me), 1 = config error."""
import os, sys, time, urllib.request, urllib.parse, urllib.error
import oci

def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), msg, flush=True)

def notify(msg):
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    chat = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    if not (token and chat):
        return
    try:
        data = urllib.parse.urlencode({"chat_id": chat, "text": msg}).encode()
        with urllib.request.urlopen(
            f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=20
        ):
            pass
    except urllib.error.HTTPError as e:
        log(f"Telegram failed: HTTP {e.code}")
    except Exception as e:
        log(f"Telegram failed: {type(e).__name__}")

def env(name, default=None):
    value = (os.getenv(name) or "").strip()
    if not value:
        value = default
    if value is None:
        log(f"Missing setting: {name}")
        notify(f"OCI bot stopped: missing setting {name}")
        sys.exit(1)
    return value

NAME = env("INSTANCE_NAME", "sentinel arm flex")
OCPUS = float(env("OCPUS", "2"))
MEMORY = float(env("MEMORY_GB", "12"))
BOOT_GB = int(env("BOOT_GB", "100"))
GAP = int(env("GAP_SECONDS", "180"))
MAX_RUNTIME = int(env("MAX_RUNTIME_SECONDS", "0"))  # 0 = no limit
FAULT_DOMAINS = ["FAULT-DOMAIN-1", "FAULT-DOMAIN-2", "FAULT-DOMAIN-3"]
FATAL = {400, 401, 403, 404}
START = time.time()

def pause(seconds=GAP):
    if MAX_RUNTIME and time.time() - START + seconds > MAX_RUNTIME:
        log("Time slice over, handing off to the next run.")
        sys.exit(10)
    time.sleep(seconds)

def fail(e):
    log(f"Config error {e.status} {e.code}: {e.message}")
    notify(f"OCI bot stopped: {e.status} {e.code}: {e.message}")
    sys.exit(1)

config = {
    "user": env("OCI_USER_ID"),
    "key_content": env("OCI_PRIVATE_KEY").replace("\\n", "\n"),
    "fingerprint": env("OCI_FINGERPRINT"),
    "tenancy": env("OCI_TENANCY_ID"),
    "region": env("OCI_REGION"),
}
compartment = env("OCI_COMPARTMENT_ID", config["tenancy"])
subnet_id, image_id = env("OCI_SUBNET_ID"), env("OCI_IMAGE_ID")
ssh_key = env("OCI_PUBLIC_SSH_KEY")

try:
    oci.config.validate_config(config)
    compute = oci.core.ComputeClient(config)
    network = oci.core.VirtualNetworkClient(config)
    identity = oci.identity.IdentityClient(config)
except Exception as e:
    log(f"Bad OCI credentials: {type(e).__name__}: {e}")
    notify(f"OCI bot stopped: bad OCI credentials ({type(e).__name__})")
    sys.exit(1)

def find_instance():
    """Existing instance with our name, so we never create a duplicate."""
    items = oci.pagination.list_call_get_all_results(
        compute.list_instances, compartment, display_name=NAME).data
    return next((i for i in items if i.lifecycle_state not in ("TERMINATING", "TERMINATED")), None)

def launch(ad, fd):
    details = oci.core.models.LaunchInstanceDetails(
        display_name=NAME, compartment_id=compartment,
        availability_domain=ad, fault_domain=fd,
        shape="VM.Standard.A1.Flex",
        shape_config=oci.core.models.LaunchInstanceShapeConfigDetails(ocpus=OCPUS, memory_in_gbs=MEMORY),
        source_details=oci.core.models.InstanceSourceViaImageDetails(
            image_id=image_id, boot_volume_size_in_gbs=BOOT_GB),
        create_vnic_details=oci.core.models.CreateVnicDetails(subnet_id=subnet_id, assign_public_ip=True),
        metadata={"ssh_authorized_keys": ssh_key},
    )
    return compute.launch_instance(details, retry_strategy=oci.retry.NoneRetryStrategy()).data

def public_ip(instance):
    """Return the public IP, attaching an ephemeral one if missing."""
    attachments = compute.list_vnic_attachments(compartment, instance_id=instance.id).data
    for a in attachments:
        if a.lifecycle_state != "ATTACHED":
            continue
        vnic = network.get_vnic(a.vnic_id).data
        if not vnic.is_primary:
            continue
        if vnic.public_ip:
            return vnic.public_ip
        primary = next(p for p in network.list_private_ips(vnic_id=vnic.id).data if p.is_primary)
        return network.create_public_ip(oci.core.models.CreatePublicIpDetails(
            compartment_id=compartment, lifetime="EPHEMERAL", private_ip_id=primary.id)).data.ip_address
    return None

ads, attempt = [], 0
while True:
    try:
        instance = find_instance()
        if instance is None:
            ads = ads or [a.name for a in identity.list_availability_domains(config["tenancy"]).data]
            # All 3 fault domains in one AD, then move to the next AD.
            ad = ads[(attempt // 3) % len(ads)]
            fd = FAULT_DOMAINS[attempt % 3]
            attempt += 1
            log(f"Attempt {attempt}: {ad.split(':')[-1]} {fd}")
            instance = launch(ad, fd)
            log("Allocated! Waiting for it to run.")
            notify("OCI instance allocated, waiting for public IP.")

        state = compute.get_instance(instance.id).data.lifecycle_state
        if state == "STOPPED":
            log("Instance exists but is stopped. Start it in the console.")
            notify("OCI instance exists but is stopped. Bot finished.")
            sys.exit(0)
        if state != "RUNNING":
            log(f"Instance state: {state}")
            pause(30)
            continue

        ip = public_ip(instance)
        if ip:
            # The IP goes to Telegram only: logs of a public repo are visible to everyone.
            log("SUCCESS: instance is running with a public IP. See Telegram or the OCI console.")
            notify(f"SUCCESS\n{NAME}\nssh ubuntu@{ip}")
            sys.exit(0)
        log("No public IP yet. Checking again in 30s")
        pause(30)
        continue
    except oci.exceptions.ServiceError as e:
        if e.status in FATAL:
            fail(e)
        reason = "no capacity" if "capacity" in str(e.message).lower() else f"{e.status} {e.code}"
        log(f"-> {reason}. Next try in {GAP}s")
    except Exception as e:  # network blips, timeouts
        log(f"-> {type(e).__name__}. Next try in {GAP}s")
    pause()
