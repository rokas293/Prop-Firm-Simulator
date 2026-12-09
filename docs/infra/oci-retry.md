# OCI VM retry

`.github/workflows/oci-vm-retry.yml` keeps trying to create the Oracle Always Free VM (the future Jenkins host, see `ROADMAP.md` and `jenkins/README.md`) until Oracle has capacity. Always Free ARM capacity is usually "Out of host capacity", so one try rarely works; every 10 minutes it tries again, by itself.

## What it does

Every 10 minutes (and on **Run workflow**), one run at a time:

1. **Auth check (read-only).** Reads the Resource Manager stack in `OCI_STACK_ID`. If that fails, the run fails with a message naming the secret that is probably wrong (never its value).
2. **Finds the VM's name from the stack.** It downloads the stack's Terraform configuration (read-only), takes the `display_name` of the stack's one `oci_core_instance` (a literal, or a `var.x` resolved from the stack's variables / the variable's default; the stack's state is a fallback). The name is **not** in the workflow file. The log says only `instance display name: found`. If the stack has no instance, more than one, a `count`/`for_each`, or a name that cannot be resolved, the run fails and nothing is applied.
3. **Preflight.** If an instance with that name exists in any live state (RUNNING, PROVISIONING, STARTING, STOPPED, ...), it does nothing. Same if another job on the stack is still running.
4. **Apply.** Creates an apply job on the stack (`AUTO_APPROVED`), waits up to 10 minutes, reads the result:
   - *Out of host capacity*: exits 0 quietly. The next run tries again.
   - Any other error: the run **fails** (red), with a redacted excerpt (OCIDs and IPs replaced by `<ocid>` / `<ip>`).
   - Success: opens the issue **"Oracle VM created"** (no IP, no OCIDs; "see the Oracle console") and runs `gh workflow disable oci-vm-retry.yml`.

The only thing it can create is that apply job on that stack, so it cannot create a second or paid instance outside what the stack's Terraform defines.

## Secrets (names only; values live in Settings -> Secrets and variables -> Actions)

`OCI_CLI_USER`, `OCI_CLI_TENANCY`, `OCI_CLI_FINGERPRINT`, `OCI_CLI_REGION`, `OCI_CLI_KEY_CONTENT` (the whole PEM private key), `OCI_STACK_ID`.

## This repository is public: what is kept out of the logs

No OCID, IP address, job id, or instance name is printed. Raw `oci` output goes to files in the runner's temp dir and is never echoed (its errors contain request URLs with OCIDs); ids it reads are masked with `::add-mask::`; there is no `set -x` and no `--debug`. `tests/test_oci_retry_workflow.py` checks these properties, and that every `oci` call is on the allowlist with exactly one mutating call (the apply).

## Stop it

- `gh workflow disable oci-vm-retry.yml`, or Actions -> "OCI VM retry" -> **...** -> **Disable workflow**.
- It also disables itself after it creates the VM.
- A run in progress finishes; an apply job already started at Oracle keeps going, and the next run (if any) skips while it runs.

## Re-enable it

- `gh workflow enable oci-vm-retry.yml`; to try right now: `gh workflow run oci-vm-retry.yml`.
- If the VM exists, a re-enabled workflow just logs "VM already exists" every 10 minutes. Leave it disabled once you have the VM.

## Reading the runs

| Run | Meaning |
| --- | --- |
| green, notice "Out of host capacity" | Oracle had no capacity; it will retry |
| green, notice "VM already exists" / "Stack busy" | nothing to do this time |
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
| "VM not found after a successful apply" | the apply succeeded but no instance with that name is RUNNING/PROVISIONING; check the console. The workflow disables itself anyway |

## Limits

- GitHub runs `schedule` only from the **default branch**: the loop starts when the file is merged to `main`. Until then only **Run workflow** works.
- GitHub **disables scheduled workflows after 60 days without repository activity**. Re-enable it if that happens.
- Schedules are best effort: runs can start late or be skipped.
- The workflow cannot check that the stack's shape is Always Free eligible; that is the stack's responsibility.
- The OCI CLI is pinned (`oci-cli==3.98.0`); its dependencies are not hash-locked. Bump the pin on purpose.
