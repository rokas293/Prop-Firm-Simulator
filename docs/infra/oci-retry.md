# OCI VM retry

`.github/workflows/oci-vm-retry.yml` keeps trying to create the Oracle Always Free VM (the future Jenkins host, see `ROADMAP.md` and `jenkins/README.md`) until Oracle has capacity. Always Free ARM capacity is usually "Out of host capacity", so one try rarely works; it is scheduled to try again every 10 minutes (GitHub often skips runs: see [Local trigger](#local-trigger-windows)).

## What it does

Every 10 minutes (and on **Run workflow**), one run at a time, each starting after a random 0-90 s delay so the laptop's and GitHub's triggers do not hit Oracle on the same second:

1. **Auth check (read-only).** Reads the Resource Manager stack in `OCI_STACK_ID`. If that fails, the run fails with a message naming the secret that is probably wrong (never its value).
2. **Finds the VM's name from the stack.** It downloads the stack's Terraform configuration (read-only), takes the `display_name` of the stack's one `oci_core_instance` (a literal, or a `var.x` resolved from the stack's variables / the variable's default; the stack's state is a fallback). The name is **not** in the workflow file. The log says only `instance display name: found`. If the stack has no instance, more than one, a `count`/`for_each`, or a name that cannot be resolved, the run fails and nothing is applied.
3. **Preflight.** If an instance with that name exists in any live state (RUNNING, PROVISIONING, STARTING, STOPPED, ...), it does nothing. Same if another job on the stack is still running.
4. **Apply.** Creates an apply job on the stack (`AUTO_APPROVED`), waits up to 10 minutes, reads the result:
   - *Out of host capacity*: exits 0 quietly. The next run tries again.
   - *Rate limited* (`429 TooManyRequests` on creating the job): green, with a notice and a line in the run summary.
   - *A job is already running* (it started after the preflight): green, the same way. Oracle documents no error code for this, so the workflow accepts an HTTP 409 only if a fresh job list shows an active job.
   - Any other error: the run **fails** (red), with a redacted excerpt (OCIDs and IPs replaced by `<ocid>` / `<ip>`).
   - Success: opens the issue **"Oracle VM created"** (no IP, no OCIDs; "see the Oracle console") and runs `gh workflow disable oci-vm-retry.yml`.
5. **Watchdog.** A refused attempt (the rate limit, or a job already running) completes the step "Attempt refused (no apply job created)". When this run and the 5 runs before it all did, the run fails (red), so a loop that is always refused does not stay green. It counts attempts, not hours: a night with the laptop off makes few attempts and trips nothing. A run that created a job (even one that ended in "Out of host capacity"), a red run, or a run from before this step existed ends the count; cancelled runs are not attempts. After a red run the count starts again, so while Oracle keeps refusing it is red every 6th attempt. If GitHub's run history cannot be read it warns and stays green.

The only thing it can create is that apply job on that stack, so it cannot create a second or paid instance outside what the stack's Terraform defines.

## Secrets (names only; values live in Settings -> Secrets and variables -> Actions)

`OCI_CLI_USER`, `OCI_CLI_TENANCY`, `OCI_CLI_FINGERPRINT`, `OCI_CLI_REGION`, `OCI_CLI_KEY_CONTENT` (the whole PEM private key), `OCI_STACK_ID`.

## This repository is public: what is kept out of the logs

No OCID, IP address, job id, or instance name is printed. Raw `oci` output goes to files in the runner's temp dir and is never echoed (its errors contain request URLs with OCIDs); ids it reads are masked with `::add-mask::`; there is no `set -x` and no `--debug`. `tests/test_oci_retry_workflow.py` checks these properties, and that every `oci` call is on the allowlist with exactly one mutating call (the apply).

## Local trigger (Windows)

GitHub's schedule is unreliable here: one scheduled run in about 16 hours. `scripts/oci-retry-local.ps1` makes a Windows laptop start the workflow instead. **It is temporary: uninstall it once the VM exists.**

```powershell
powershell -ExecutionPolicy RemoteSigned -File scripts\oci-retry-local.ps1 install
powershell -ExecutionPolicy RemoteSigned -File scripts\oci-retry-local.ps1 status
powershell -ExecutionPolicy RemoteSigned -File scripts\oci-retry-local.ps1 uninstall
```

How it works:

- `install` registers the Task Scheduler task **"OCI VM retry trigger"**, which runs `gh workflow run oci-vm-retry.yml --repo rokas293/Prop-Firm-Simulator --ref main` every 10 minutes. The first run is 10 minutes after installing; to run one now, `Start-ScheduledTask -TaskName 'OCI VM retry trigger'`.
- It runs only while you are logged on (a locked screen counts), on battery too. It does not wake the PC and opens no window. A sleeping or switched-off laptop triggers nothing.
- It uses the `gh` login you already have. No token is created or stored, and no password is saved with the task.
- The task runs a **copy** of the script in `%LOCALAPPDATA%\OciVmRetry\`. After changing the script, run `install` again.
- The log is `%LOCALAPPDATA%\OciVmRetry\trigger.log`, one line per run (`ok` or `FAILED`), rotated to `trigger.log.1` at 64 KB. **Read the log, not Task Scheduler's "Last Run Result"**: that is 0 even when `gh` fails.
- `ok` means GitHub accepted the request, not that a VM was created: see [Reading the runs](#reading-the-runs). The workflow's own schedule stays on; its one-run-at-a-time rule and preflight apply to both.

## Stop it

- **The local trigger:** `... oci-retry-local.ps1 uninstall` (the log stays). To pause it only: `Disable-ScheduledTask -TaskName 'OCI VM retry trigger'`.
- **The workflow:** `gh workflow disable oci-vm-retry.yml`, or Actions -> "OCI VM retry" -> **...** -> **Disable workflow**. The local trigger then logs `FAILED` every 10 minutes until it is uninstalled.
- The workflow also disables itself after it creates the VM. **That does not remove the local task: uninstall it** when the issue "Oracle VM created" appears.
- A run in progress finishes; an apply job already started at Oracle keeps going, and the next run (if any) skips while it runs.

## Re-enable it

- `gh workflow enable oci-vm-retry.yml`; to try right now: `gh workflow run oci-vm-retry.yml`.
- If the VM exists, a re-enabled workflow just logs "VM already exists" every 10 minutes. Leave it disabled once you have the VM.

## Reading the runs

| Run | Meaning |
| --- | --- |
| green, notice "Out of host capacity" | Oracle had no capacity; it will retry |
| green, notice "VM already exists" / "Stack busy" | nothing to do this time |
| green, notice "Rate limited by Oracle" | no apply job was created; it will retry |
| green, then issue "Oracle VM created" | done; the workflow has disabled itself |
| red | needs a look; the error annotation says what |

Troubleshooting the red ones:

| Annotation | Likely cause |
| --- | --- |
| "OCI secret missing" | the named secret is unset or empty |
| auth check, 401 | `OCI_CLI_FINGERPRINT` / `OCI_CLI_KEY_CONTENT` not a pair, else `OCI_CLI_USER` / `OCI_CLI_TENANCY` |
| auth check, 404 | `OCI_STACK_ID`, else `OCI_CLI_REGION` or a missing IAM policy for Resource Manager |
| auth check, key unreadable | `OCI_CLI_KEY_CONTENT` must be the whole PEM including header and footer lines |
| "Instance name not found in the stack" | the stack's Terraform must have exactly one `oci_core_instance` directly (not inside a module) with a literal or `var.` display name; see the reason line above the annotation |
| "Apply job ... not an out-of-capacity error" | read the redacted excerpt; quota/limit errors mean the stack asks for more than Always Free allows |
| "6 refused attempts in a row" | this attempt and the 5 before it were refused (read the run summaries: rate limit or busy stack), or a job is stuck on the stack: cancel it in the Oracle console |
| "VM not found after a successful apply" | the apply succeeded but no instance with that name is RUNNING/PROVISIONING; check the console. The workflow disables itself anyway |

## Limits

- GitHub runs `schedule` only from the **default branch**: the loop starts when the file is merged to `main`. Until then only **Run workflow** works.
- GitHub **disables scheduled workflows after 60 days without repository activity**. Re-enable it if that happens.
- Schedules are best effort: runs can start late or be skipped. That is why the [local trigger](#local-trigger-windows) exists.
- The workflow cannot check that the stack's shape is Always Free eligible; that is the stack's responsibility.
- The OCI CLI is pinned (`oci-cli==3.98.0`); its dependencies are not hash-locked. Bump the pin on purpose.
